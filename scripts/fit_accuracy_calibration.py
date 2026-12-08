"""Fit path-specific isotonic accuracy maps from the existing 192-row evaluation.

The source target is the stored deterministic correctness label, not human truth.
Only rows with every runtime feature for that path are used.
"""
import json
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
SOURCE=ROOT/'docs'/'eval_heldout_v2.jsonl'
TARGET=ROOT/'data'/'scoring_calibration.json'

def raw_score(faith,ratio,reranker,crag,answerable):
    return max(0.0,min(1.0,.35*faith/100+.15*ratio+.20*reranker+.15*crag+.15*answerable))

def pav(points):
    groups=[]
    ordered=sorted(points)
    for x in sorted({p[0] for p in ordered}):
        same=[y for value,y in ordered if value==x]
        groups.append({'x_min':x,'x_max':x,'sum':sum(same),'n':len(same)})
        while len(groups)>1 and groups[-2]['sum']/groups[-2]['n'] > groups[-1]['sum']/groups[-1]['n']:
            b=groups.pop();a=groups.pop()
            groups.append({'x_min':a['x_min'],'x_max':b['x_max'],'sum':a['sum']+b['sum'],'n':a['n']+b['n']})
    return [{'x_max':round(b['x_max'],6),'prob':round((b['sum']+1)/(b['n']+2),6),'n':b['n']} for b in groups]

def main():
    rows=[json.loads(line) for line in SOURCE.read_text(encoding='utf8').splitlines() if line.strip()]
    points_by_path={}
    for row in rows:
        score=row.get('scores')
        if row.get('refused') or not isinstance(score,dict):continue
        features=score.get('accuracy_features') or {}
        path=row.get('path')
        faith=score.get('faithfulness')
        ratio=features.get('supported_ratio')
        reranker=features.get('reranker')
        crag=features.get('crag_band')
        answerable=features.get('question_answerable_proxy')
        if any(not isinstance(x,(int,float)) for x in (faith,ratio,reranker,crag,answerable)):continue
        target=row.get('correct')
        if not isinstance(target,bool):continue
        raw=raw_score(faith,ratio,float(reranker),crag,answerable)
        features['raw_score']=round(raw,6)
        score['accuracy_features']=features
        points_by_path.setdefault(path,[]).append((raw,int(target)))
    if not points_by_path:raise SystemExit('No usable evaluated rows found.')
    by_path={path:pav(points) for path,points in points_by_path.items()}
    sample_counts={path:len(points) for path,points in points_by_path.items()}
    result={
        'method':'isotonic_pav',
        'feature_names':['faithfulness','supported_ratio','top_reranker_score','crag_band','question_answerable_proxy'],
        'raw_weights':[.35,.15,.20,.15,.15],
        'isotonic_by_path':by_path,
        'sample_counts':sample_counts,
        'source':'docs/eval_heldout_v2.jsonl; deterministic correctness labels (not human adjudication)',
        'source_rows':len(rows),
        'calibration_n':sum(sample_counts.values()),
        'calibrated':True,
        'uncalibrated_paths':['structured_fast_path','corrective_rag_web'],
        'note':'This held-out set is now used for calibration; it is no longer an independent validation set.'
    }
    TARGET.write_text(json.dumps(result,indent=2)+'\n',encoding='utf8')
    for row in rows:
        score=row.get('scores')
        if not isinstance(score,dict):continue
        features=score.get('accuracy_features') or {}
        path=row.get('path')
        raw=features.get('raw_score')
        blocks=by_path.get(path) or []
        if isinstance(raw,(int,float)) and blocks:
            block=next((item for item in blocks if raw<=item['x_max']),blocks[-1])
            score['estimated_accuracy']=round(block['prob']*100)
            score['calibrated']=True
            features['calibration_path']=path
            features['calibration_n']=sample_counts[path]
        else:
            score['estimated_accuracy']=None
            score['calibrated']=False
            features['calibration_path']=None
            features['calibration_n']=None
        score['accuracy_features']=features
    SOURCE.write_text(''.join(json.dumps(row,ensure_ascii=False)+'\n' for row in rows),encoding='utf8')
    print(json.dumps({'source_rows':len(rows),'fit_rows':sum(sample_counts.values()),'by_path':by_path,'sample_counts':sample_counts},indent=2))

if __name__=='__main__':main()
