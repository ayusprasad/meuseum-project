"""Part 5.6 scorer reality check: real failures (a), hard negatives (b), and time-boxed NLI test."""
import json
import math
import os
import random
import re
import sqlite3
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from backend.app.rag.retrieve import terms
from backend.app.scoring.scorer import sentences, support
from backend.app.config import DATA
from backend.app.scoring.relevance import OnnxRelevance
os.environ.setdefault('HF_HOME',str(DATA/'models'))
from sentence_transformers import SentenceTransformer


def build_hard_negatives(db_path):
    db = sqlite3.connect(db_path)
    db.row_factory = sqlite3.Row
    records = [dict(r) for r in db.execute('SELECT id, title, details FROM artifacts ORDER BY id')]
    random.Random(20261206).shuffle(records)

    contexts = {}
    chunks_by_id = {}
    for r in records:
        txt = ' '.join(x[0] for x in db.execute('SELECT text FROM chunks WHERE artifact_id=? ORDER BY page, rowid', (r['id'],)))
        contexts[r['id']] = txt
        chunks_by_id[r['id']] = txt

    hard = []
    # 1. Wrong relation using only context words (20 items)
    for r in records:
        if len([x for x in hard if x['type'] == 'wrong_relation']) >= 20:
            break
        txt = contexts[r['id']]
        # Match ownership transfer "sold to the Cleveland Museum of Art" or "sold to X" or "depicts X"
        m = re.search(r'([A-Z][A-Za-z.\'\- ]{3,40}),\s+sold to the Cleveland Museum of Art', txt)
        if m:
            seller = m.group(1).strip()
            s = f"The Cleveland Museum of Art sold {r['title']} to {seller}."
            hard.append({'artifact_id': r['id'], 'type': 'wrong_relation', 'sentence': s, 'context': txt, 'unsupported': True})
            continue
        m2 = re.search(r'\b([A-Z][a-z]{2,20})\s+(?:is|was)\s+(?:shown|depicted)\s+(?:holding|wearing|seated|standing)\s+(?:a|an|the)\s+([a-z]{3,20})', txt)
        if m2:
            subj, obj = m2.group(1), m2.group(2)
            s = f"The {obj} was depicted holding {subj} in this artwork."
            hard.append({'artifact_id': r['id'], 'type': 'wrong_relation', 'sentence': s, 'context': txt, 'unsupported': True})

    # 2. Dropped negation (20 items)
    for r in records:
        if len([x for x in hard if x['type'] == 'dropped_negation']) >= 20:
            break
        txt = contexts[r['id']]
        for sent in re.split(r'(?<=[.!?])\s+', txt):
            if not (35 <= len(sent) <= 200):
                continue
            m = re.search(r'\b(never|not)\b', sent, re.I)
            if not m:
                continue
            # Avoid "not only" or "whether or not"
            if re.search(r'\b(?:not only|whether or not|not quite)\b', sent, re.I):
                continue
            modified = re.sub(r'\s+\b(?:never|not)\b', '', sent, count=1, flags=re.I)
            modified = re.sub(r'\bdoes identify\b', 'identifies', re.sub(r'\bdo spell\b', 'spell', modified))
            if modified != sent:
                hard.append({'artifact_id': r['id'], 'type': 'dropped_negation', 'sentence': modified, 'context': txt, 'unsupported': True})
                break

    # 3. Wrong attribution between two real entities in the same artifact (20 items)
    for r in records:
        if len([x for x in hard if x['type'] == 'wrong_attribution']) >= 20:
            break
        txt = contexts[r['id']]
        details = json.loads(r['details'])
        maker = details.get('Maker', '').split('(')[0].strip()
        culture = details.get('Culture or place', '').split(',')[0].strip()
        # Find another person/gallery in ownership history or text
        names = re.findall(r'\b[A-Z][a-z]+(?:\s+[A-Z][a-z]+){1,2}\b', txt)
        other_entity = next(
            (n for n in names if n not in maker and 'Cleveland' not in n and 'Museum' not in n
             and 'Art' not in n and 'Collection' not in n and n not in r['title']
             and n not in ('About', 'Curator', 'Ownership', 'Selected', 'Further', 'Reference', 'Image', 'Catalogue', 'Object')),
            None,
        )
        if maker and other_entity and len(maker) >= 4:
            s = f"{other_entity} was the maker of {r['title']}."
            hard.append({'artifact_id': r['id'], 'type': 'wrong_attribution', 'sentence': s, 'context': txt, 'unsupported': True})
        elif culture and other_entity:
            s = f"{other_entity} created this {details.get('Object type', 'work').lower()} in {culture}."
            hard.append({'artifact_id': r['id'], 'type': 'wrong_attribution', 'sentence': s, 'context': txt, 'unsupported': True})

    # 4. Swapped unit or order of magnitude (20 items)
    for r in records:
        if len([x for x in hard if x['type'] == 'unit_or_magnitude']) >= 20:
            break
        txt = contexts[r['id']]
        m = re.search(r'(\b\d+(?:\.\d+)?)\s*(cm|mm)\b', txt)
        if m:
            val, unit = m.group(1), m.group(2)
            new_unit = 'm' if unit == 'cm' else 'cm'
            s = f"The recorded measurement of {r['title']} is {val} {new_unit}."
            hard.append({'artifact_id': r['id'], 'type': 'unit_or_magnitude', 'sentence': s, 'context': txt, 'unsupported': True})

    # 5. Claim true of another artifact (20 items)
    for idx, r in enumerate(records):
        if len([x for x in hard if x['type'] == 'other_artifact']) >= 20:
            break
        other = records[(idx + 37) % len(records)]
        other_txt = contexts[other['id']]
        excerpt = other_txt.split('About the work', 1)[-1].split('Curator', 1)[0].strip() if 'About the work' in other_txt else ''
        sents = [s.strip() for s in re.split(r'(?<=[.!?])\s+', excerpt) if 40 <= len(s.strip()) <= 180]
        if sents and sents[0].casefold() not in contexts[r['id']].casefold():
            hard.append({'artifact_id': r['id'], 'type': 'other_artifact', 'sentence': sents[0], 'context': contexts[r['id']], 'unsupported': True})

    # 6. True paraphrases (25 positive controls: genuinely supported)
    controls = []
    for r in records:
        if len(controls) >= 25:
            break
        txt = contexts[r['id']]
        details = json.loads(r['details'])
        mat = details.get('Materials and technique', '')
        date = details.get('Date', '')
        cult = details.get('Culture or place', '')
        if mat and date:
            s = f"{r['title']} is dated to {date} and is crafted from {mat}."
            controls.append({'artifact_id': r['id'], 'type': 'true_paraphrase', 'sentence': s, 'context': txt, 'unsupported': False})
        elif mat and cult:
            s = f"This artwork from {cult} uses {mat}."
            controls.append({'artifact_id': r['id'], 'type': 'true_paraphrase', 'sentence': s, 'context': txt, 'unsupported': False})

    db.close()
    dataset = hard + controls
    out_path = ROOT / 'docs' / 'scorer_hard_negatives.jsonl'
    out_path.write_text(''.join(json.dumps(x, ensure_ascii=False) + '\n' for x in dataset), encoding='utf8')
    return dataset


def prf(tp, fp, tn, fn):
    prec = tp / (tp + fp) if (tp + fp) else 0.0
    rec = tp / (tp + fn) if (tp + fn) else 0.0
    fpr = fp / (fp + tn) if (fp + tn) else 0.0
    f1 = 2 * prec * rec / (prec + rec) if (prec + rec) else 0.0
    return {
        'n': tp + fp + tn + fn, 'tp': tp, 'fp': fp, 'tn': tn, 'fn': fn,
        'precision': round(prec, 4), 'recall': round(rec, 4), 'fpr': round(fpr, 4), 'f1': round(f1, 4),
    }


def eval_real_failures(heldout_rows):
    answered = [r for r in heldout_rows if not r['refused'] and r['scores'].get('status') == 'ready']
    # Flagged at <100 (any unsupported sentence) and <72 (verify/voice threshold)
    res = {}
    for thresh_name, thresh in [('any_unsupported (<100)', 100), ('verify_threshold (<72)', 72)]:
        tp = fp = tn = fn = 0
        for r in answered:
            actual_fail = (not r['correct']) or r['hallucinated']
            pred_fail = r['scores']['faithfulness'] < thresh
            if pred_fail and actual_fail:
                tp += 1
            elif pred_fail:
                fp += 1
            elif actual_fail:
                fn += 1
            else:
                tn += 1
        res[thresh_name] = prf(tp, fp, tn, fn)
    return len(answered), res


def eval_hard_negatives(dataset, embedder=None, cross_encoder=None, extra_fn=None):
    tp = fp = tn = fn = 0
    by_type = {}
    for item in dataset:
        s_res = support(item['sentence'], item['context'], embedder=embedder, cross_encoder=cross_encoder)
        pred = not s_res['supported']
        if not pred and extra_fn is not None:
            pred = extra_fn(item['sentence'], item['context'])
        actual = item['unsupported']
        t = item['type']
        by_type.setdefault(t, {'detected': 0, 'total': 0})
        by_type[t]['total'] += 1
        if pred:
            by_type[t]['detected'] += 1
        if pred and actual:
            tp += 1
        elif pred:
            fp += 1
        elif actual:
            fn += 1
        else:
            tn += 1
    return prf(tp, fp, tn, fn), by_type


def load_nli_onnx():
    import onnxruntime as ort
    from tokenizers import Tokenizer
    root = ROOT / 'data' / 'models' / 'hub' / 'models--cross-encoder--nli-MiniLM2-L6-H768' / 'snapshots'
    snap = sorted(root.iterdir(), key=lambda p: p.name)[-1]
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = 1
    opts.inter_op_num_threads = 1
    session = ort.InferenceSession(str(snap / 'onnx' / 'model_quint8_avx2.onnx'), sess_options=opts, providers=['CPUExecutionProvider'])
    tok = Tokenizer.from_file(str(snap / 'tokenizer.json'))
    tok.enable_truncation(max_length=256)
    names = {i.name for i in session.get_inputs()}

    def nli_reject(sentence, context, entail_min=0.35, contra_max=0.45):
        import numpy as np
        # Pick top-2 most lexically overlapping context sentences as premise to keep latency bounded
        s_terms = set(terms(sentence))
        cand = sorted(sentences(context), key=lambda c: len(s_terms & set(terms(c))), reverse=True)[:2]
        if not cand:
            return False
        best_entail = 0.0
        max_contra = 0.0
        for prem in cand:
            enc = tok.encode(prem, sentence)
            values = {'input_ids': enc.ids, 'attention_mask': enc.attention_mask, 'token_type_ids': enc.type_ids}
            inp = {k: np.asarray([values[k]], dtype=np.int64) for k in names}
            logits = session.run(None, inp)[0][0]
            ex = [math.exp(float(v) - max(logits)) for v in logits]
            probs = [v / sum(ex) for v in ex]  # 0: contra, 1: entail, 2: neutral
            best_entail = max(best_entail, probs[1])
            max_contra = max(max_contra, probs[0])
        return max_contra >= contra_max or best_entail < entail_min

    return nli_reject


def main():
    heldout_path = ROOT / 'docs' / 'eval_heldout_v2.jsonl'
    heldout_rows = [json.loads(x) for x in heldout_path.read_text(encoding='utf8').splitlines()]
    dataset = build_hard_negatives(ROOT / 'data' / 'museum.db')
    n_answered, real_res = eval_real_failures(heldout_rows)
    embed_snapshots = DATA / 'models' / 'hub' / 'models--BAAI--bge-small-en-v1.5' / 'snapshots'
    embed_snapshot = sorted(p for p in embed_snapshots.iterdir() if p.is_dir())[-1]
    embedder = SentenceTransformer(str(embed_snapshot), local_files_only=True)
    cross_encoder = OnnxRelevance(DATA)
    hard_res, hard_by_type = eval_hard_negatives(dataset, embedder, cross_encoder)

    report = {
        'a_answered_n': n_answered,
        'a_real_failures': real_res,
        'b_hard_negatives': hard_res,
        'b_by_type': hard_by_type,
        'real_answers_note': 'These errors are answer-correctness labels after unsupported claims were filtered. Evidence support does not detect a supported but irrelevant answer; do not combine this with hard-negative support recall.',
    }

    a_m = real_res['any_unsupported (<100)']
    if hard_res['recall'] < 0.70:
        nli_reject = load_nli_onnx()
        # Time-boxed NLI second-pass check on sentences that pass production scoring.
        t0 = time.perf_counter()
        nli_hard_res, nli_by_type = eval_hard_negatives(dataset, embedder, cross_encoder, extra_fn=nli_reject)
        nli_hard_ms = round((time.perf_counter() - t0) * 1000, 2)

        # Also run on real answered heldout sentences that passed lexical check
        answered = [r for r in heldout_rows if not r['refused'] and r['scores'].get('status') == 'ready']
        tp = fp = tn = fn = 0
        latencies = []
        for r in answered:
            t1 = time.perf_counter()
            items = r['scores']['sentence_support']
            any_unsup = any(not s['supported'] for s in items)
            if not any_unsup:
                for s in items:
                    if nli_reject(s['sentence'], r['context']):
                        any_unsup = True
                        break
            latencies.append((time.perf_counter() - t1) * 1000)
            actual_fail = (not r['correct']) or r['hallucinated']
            if any_unsup and actual_fail:
                tp += 1
            elif any_unsup:
                fp += 1
            elif actual_fail:
                fn += 1
            else:
                tn += 1
        nli_real = prf(tp, fp, tn, fn)
        report['nli_experiment'] = {
            'real_failures': nli_real,
            'hard_negatives': nli_hard_res,
            'hard_by_type': nli_by_type,
            'real_fp_delta_pp': round((nli_real['fpr'] - a_m['fpr']) * 100, 2),
            'hard_fp_delta_pp': round((nli_hard_res['fpr'] - hard_res['fpr']) * 100, 2),
            'hard_eval_total_ms': nli_hard_ms,
            'real_second_pass_max_ms': round(max(latencies), 2) if latencies else 0,
            'real_second_pass_mean_ms': round(sum(latencies) / len(latencies), 2) if latencies else 0,
        }

    (ROOT / 'docs' / 'scorer_reality_check.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf8')
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
