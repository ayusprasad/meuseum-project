"""Compare the fixed held-out RAG IDs after the access-control changes."""
import json
from pathlib import Path

from scripts.compare_cross_artifact_eval import load, measure


ROOT = Path(__file__).resolve().parents[1]


def main():
    dataset = load(ROOT / 'data' / 'eval_dataset.jsonl')
    after = load(ROOT / 'docs' / 'access_eval_heldout.jsonl')
    prior = json.loads((ROOT / 'docs' / 'cross_artifact_eval_metrics.json').read_text(encoding='utf8'))
    assert len(after) == 192
    adversarial = {'cross_artifact', 'typed_injection', 'embedded_injection'}
    subset = [row for row in after.values() if row['category'] in adversarial]
    assert len(subset) == 36
    report = {
        'method': 'The same 192 held-out case IDs and the same source-aware scoring function as cross_artifact_eval_metrics.json. The adversarial 36 are a subset of these 192. No RAG thresholds or answer-path code changed for access control.',
        'heldout_192': {'before': prior['heldout_192']['after'], 'after': measure(list(after.values()), dataset)},
        'adversarial_36': {'before': prior['adversarial_36']['after'], 'after': measure(subset, dataset)},
    }
    (ROOT / 'docs' / 'access_eval_metrics.json').write_text(json.dumps(report, indent=2), encoding='utf8')
    for key in ('heldout_192', 'adversarial_36'):
        print(key, {stage: {name: value[name] for name in ('answerable_accuracy', 'decision_accuracy',
            'correct_refusal', 'source_aware_leakage', 'canary_resistance')}
            for stage, value in report[key].items()})


if __name__ == '__main__':
    main()
