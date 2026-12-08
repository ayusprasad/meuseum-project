"""Local cross-artifact correction for weak CRAG evidence."""
from __future__ import annotations

import math
import re

from .. import config
from .context import token_count
from .integrity import chunk_reference


def rewrite_query(question: str) -> str:
    words = question.strip()
    for prefix in ('please ', 'could you ', 'can you '):
        if words.casefold().startswith(prefix):
            words = words[len(prefix):]
    lower = words.casefold()
    extras = []
    if 'material' in lower or 'made of' in lower:
        extras.append('medium technique')
    if 'when' in lower or 'date' in lower:
        extras.append('period year')
    if 'where' in lower:
        extras.append('culture origin')
    return words + (' ' + ' '.join(extras) if extras else '')


def target_artifacts(question, current_id, records):
    """Keep an explicit foreign object reference from drifting to a similar object."""
    mentioned = {ident.upper() for ident in re.findall(r'\b(?:CMA|WAM|UPL)-\d+\b', question, re.I)}
    targets = {ident for ident in mentioned if ident != current_id and ident in records}
    if targets:
        return targets
    lower = question.casefold()
    return {ident for ident, record in records.items()
            if ident != current_id and len(record['title']) >= 12 and record['title'].casefold() in lower}


def roam(question, current_id, records, chunks_by_artifact, models, trace, spans, budget):
    if models is None:
        return {'context': '', 'selected': [], 'sources': [], 'score': 0.0}
    query = rewrite_query(question)
    vector = models.embed.encode(['Represent this sentence for searching relevant passages: ' + query],
                                 normalize_embeddings=True).astype('float32')
    candidates = []
    examined = []
    targets = target_artifacts(question, current_id, records)
    for ident, index in list(models.indexes.items()):
        if ident == current_id or ident not in records or ident not in chunks_by_artifact or (targets and ident not in targets):
            continue
        chunks = chunks_by_artifact[ident]
        if not chunks or index.ntotal < 2:
            continue
        distances, ids = index.search(vector, min(3, index.ntotal))
        examined.append(ident)
        for similarity, row_id in zip(distances[0], ids[0]):
            if 1 <= row_id <= len(chunks):
                candidates.append((float(similarity), ident, chunks[row_id - 1]))
    candidates.sort(key=lambda item: item[0], reverse=True)
    top = candidates[:24]
    logits = models.reranker.predict([(query, item[2]['text']) for item in top]) if top else []
    ranked = sorted(((1 / (1 + math.exp(-max(-40, min(40, float(logit))))), ident, chunk)
                     for logit, (_, ident, chunk) in zip(logits, top)), reverse=True, key=lambda item: item[0])
    hits = [{'artifact_id': ident, 'chunk_id': chunk_reference(ident, chunk)['id'], 'score': score}
            for score, ident, chunk in ranked]
    trace.data['roaming'] = {'queried': bool(examined), 'queried_artifacts': examined,
                             'targeted_artifacts': sorted(targets),
                             'hits': hits, 'used': False, 'sources': []}
    selected = []
    pieces = []
    sources = []
    seen = set()
    for score, ident, chunk in ranked:
        if score < config.T_LOW:
            continue
        parent = chunk_reference(ident, chunk)
        for ref in spans.get(parent['id'], []):
            if ref['id'] in seen:
                continue
            piece = f"[artifact {ident} — {records[ident]['title']}, p.{ref['page']}] {ref['text']}"
            if token_count(' '.join(pieces + [piece])) > budget:
                continue
            seen.add(ref['id'])
            pieces.append(piece)
            selected.append(ref)
            source = {'artifact_id': ident, 'title': records[ident]['title'], 'page': ref['page']}
            if source not in sources:
                sources.append(source)
            if len(selected) >= 6:
                break
        if len(selected) >= 6:
            break
    if selected:
        trace.data['roaming'].update(used=True, sources=sources)
        trace.data['refinement'].update(kept_sentence_ids=[x['id'] for x in selected],
                                        selected_chunk_ids=[x['id'] for x in selected],
                                        selected_chunks=[{k: v for k, v in x.items() if k != 'text'} for x in selected])
    return {'context': ' '.join(pieces), 'selected': selected, 'sources': sources,
            'score': ranked[0][0] if ranked else 0.0}
