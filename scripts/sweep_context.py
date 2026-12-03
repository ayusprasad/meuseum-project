"""Small deterministic dev sweep of evidence budgets, using real local generation."""
import asyncio,json,sqlite3,sys,time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
import httpx
from backend.app import config
from backend.app.rag.local_models import LocalModels,details_chunk
from backend.app.rag.context import artifact_prefix,select_context,token_count
from backend.app.rag.generate import stream_answer,request_stats

CASES=[('CMA-159840','What was covering the altar?',['kusha','grass']),
       ('CMA-101358','What appears behind Shah Jahan’s nape?',['signature']),
       ('CMA-102578','What did Wheeler design for the decorating firm?',['textile']),
       ('CMA-103669','What shape does the bottle have?',['neck','spherical']),
       ('CMA-105998','Which Greek sculptural style influenced this head?',['classical'])]

async def main():
    db=sqlite3.connect(ROOT/'data/museum.db');db.row_factory=sqlite3.Row
    models=LocalModels(ROOT/'data');rows=[]
    async with httpx.AsyncClient(trust_env=False) as client:
        for offset,(ident,question,facts) in enumerate(CASES):
            record=dict(db.execute('select * from artifacts where id=?',(ident,)).fetchone())
            chunks=[details_chunk(record)]+[dict(x) for x in db.execute('select * from chunks where artifact_id=? order by rowid',(ident,))]
            started=time.perf_counter();ranked=models.ranked(ident,question,chunks);retrieval=time.perf_counter()-started
            budgets=[250,350,500,800];budgets=budgets[offset%4:]+budgets[:offset%4]
            for budget in budgets:
                context,pages=select_context(question,ranked,budget); stats={'llm_calls':0};handle=request_stats.set(stats)
                first=None;answer='';t=time.perf_counter()
                try:
                    async for token in stream_answer(client,question,context,record_prefix=artifact_prefix(record),history=[]):
                        if first is None:first=time.perf_counter()-t
                        answer+=token
                finally:request_stats.reset(handle)
                result={'id':ident,'question':question,'budget':budget,'context_tokens':token_count(context),'ttft_ms':round((first+retrieval)*1000,1),'retrieval_ms':round(retrieval*1000,1),'total_ms':round((time.perf_counter()-t+retrieval)*1000,1),'required_facts':facts,'facts_in_context':[x for x in facts if x.casefold() in context.casefold()],'facts_in_answer':[x for x in facts if x.casefold() in answer.casefold()],'finish_reason':stats.get('finish_reason'),'timing':stats.get('native_timing'),'answer':answer}
                rows.append(result);print(json.dumps(result,ensure_ascii=False),flush=True)
    (ROOT/'docs/context_budget_sweep.json').write_text(json.dumps(rows,indent=2,ensure_ascii=False),encoding='utf8')

if __name__=='__main__':asyncio.run(main())
