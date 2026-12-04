import asyncio, json, logging, re, sqlite3, time, hashlib
from typing import Literal
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from pathlib import Path
import httpx
from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from . import config
from .qr.util import decode_image, match
from .rag.crag import plan, groundedness
from .rag.generate import stream_answer, fast_json, warm_prefix, ProviderError, request_stats
from .rag.context import artifact_prefix,select_context,is_broad,token_count
from .rag.structured import structured_answer
from .rag.web_fallback import search as search_web

log=logging.getLogger('museum')
state={}; limits=defaultdict(deque)

@asynccontextmanager
async def lifespan(app):
    if not (config.DATA/'museum.db').exists(): raise RuntimeError('No museum database. Set DATASET_DIR and run python -m ingest first.')
    db=sqlite3.connect(config.DATA/'museum.db'); db.row_factory=sqlite3.Row
    records={r['id']:dict(r) for r in db.execute('SELECT * FROM artifacts')}
    chunks=defaultdict(list)
    for row in db.execute('SELECT * FROM chunks'): chunks[row['artifact_id']].append(dict(row))
    db.close(); index={}; duplicates=set()
    for ident,r in records.items():
        key=r['normalized']
        if not key: continue
        if key in index and index[key]!=ident: duplicates.add(key)
        else: index[key]=ident
    for key in duplicates: index.pop(key,None)
    models=None
    if config.ENABLE_LOCAL_MODELS:
        from .rag.local_models import LocalModels
        models=LocalModels(config.DATA)
        if any(ident not in models.manifest or models.manifest[ident]['hash']!=r['hash'] or models.manifest[ident].get('details_hash')!=hashlib.sha256(r['details'].encode()).hexdigest() for ident,r in records.items()):
            raise RuntimeError('Vector indexes are stale. Run ingestion with ENABLE_LOCAL_MODELS=true.')
    from urllib.parse import urlsplit
    local_provider=urlsplit(config.LLM_BASE_URL).hostname in {'localhost','127.0.0.1','::1'}
    state.update(records=records,chunks=chunks,index=index,models=models,client=httpx.AsyncClient(limits=httpx.Limits(max_keepalive_connections=20),trust_env=not local_provider),cache={},metrics={'chat_requests':0,'cache_eligible':0,'cache_hits':0},llm_state='not configured',chat_active=0,warm_task=None,last_warmed=None)
    if config.LLM_BASE_URL and config.LLM_MODEL:
        state['llm_state']='warming'
        try:
            async for _ in stream_answer(state['client'],'What material?','[page 1] Material: bronze.'): pass
            state['llm_state']='warm'
        except ProviderError:
            log.warning('Language model warm-up failed; check provider status and configuration')
            state['llm_state']='unavailable'
    yield
    if state.get('warm_task') and not state['warm_task'].done():state['warm_task'].cancel()
    await state['client'].aclose()

app=FastAPI(title='Museum Artifact Guide',lifespan=lifespan)
app.add_middleware(CORSMiddleware,allow_origins=config.CORS_ORIGINS,allow_methods=['GET','POST'],allow_headers=['Content-Type'])
config.DATA.mkdir(exist_ok=True)
for folder in ('images','qrs'):
    (config.DATA/folder).mkdir(exist_ok=True)
    app.mount('/media/'+folder,StaticFiles(directory=config.DATA/folder),name=folder)

@app.middleware('http')
async def rate_limit(request,call_next):
    if request.url.path.startswith('/api/'):
        host=request.client.host if request.client else 'unknown'; now=time.monotonic(); queue=limits[host]
        while queue and queue[0]<now-60: queue.popleft()
        if len(queue)>=120:
            from fastapi.responses import JSONResponse
            return JSONResponse({'detail':'Too many requests'},status_code=429)
        queue.append(now)
    return await call_next(request)

class Match(BaseModel): payload:str=Field(min_length=1,max_length=4096)
class ChatTurn(BaseModel):
    role:Literal['user','assistant']
    text:str=Field(max_length=4000)

class Chat(BaseModel):
    artifact_id:str=Field(max_length=100)
    question:str=Field(min_length=1,max_length=2000)
    history:list[ChatTurn]=Field(default_factory=list,max_length=12)
    session_id:str=Field(default='',max_length=100)

@app.get('/api/health')
async def health():
    result={'status':'ok' if state.get('llm_state')!='unavailable' else 'degraded','artifacts':len(state.get('records',{})), 'llm_configured':bool(config.LLM_BASE_URL and config.LLM_MODEL),'llm_state':state.get('llm_state','starting')}
    if config.DEBUG_TRACE:result.update(warm_in_flight=bool(state.get('warm_task') and not state['warm_task'].done()),last_warmed_id=state['last_warmed'][0] if state.get('last_warmed') else None)
    return result

@app.get('/api/metrics')
async def metrics():
    data=state.get('metrics',{}).copy();eligible=data.get('cache_eligible',0)
    data['cache_hit_rate']=data.get('cache_hits',0)/eligible if eligible else None
    return data

@app.post('/api/match')
async def match_qr(body:Match):
    ident=match(body.payload,state['index'])
    if not ident: raise HTTPException(404,'QR code not found in the museum records')
    return {'artifact_id':ident}

@app.post('/api/decode-qr')
async def decode(file:UploadFile=File(...)):
    if file.content_type not in {'image/png','image/jpeg','image/webp','image/gif','image/bmp'}: raise HTTPException(415,'Please upload an image')
    data=await file.read(8*1024*1024+1)
    if len(data)>8*1024*1024: raise HTTPException(413,'Image must be 8 MB or smaller')
    try: payload=await asyncio.to_thread(decode_image,data)
    except Exception: raise HTTPException(400,'Could not read image')
    if not payload: raise HTTPException(422,'No QR code found in image')
    return {'payload':payload}

@app.get('/api/artifacts/{ident}')
async def artifact(ident:str):
    r=state['records'].get(ident)
    if not r: raise HTTPException(404,'Artifact not found')
    return {'id':ident,'name':r['title'],'details':json.loads(r['details']),'summary':r['summary'],'suggested_questions':json.loads(r['questions']),'image_url':f'/media/images/{ident}.webp','qr_url':f'/media/qrs/{ident}.png','confidence':r['confidence']}

@app.post('/api/artifacts/{ident}/warm',status_code=202)
async def warm_artifact(ident:str):
    r=state['records'].get(ident)
    if not r:raise HTTPException(404,'Artifact not found')
    if not config.LLM_BASE_URL or not config.LLM_MODEL:return {'status':'not configured'}
    if state['chat_active'] or (state['warm_task'] and not state['warm_task'].done()):return {'status':'busy'}
    if state['last_warmed'] and state['last_warmed'][0]==ident and time.monotonic()-state['last_warmed'][1]<60:return {'status':'already warm'}
    async def run_warm():
        try:
            await warm_prefix(state['client'],artifact_prefix(r));state['last_warmed']=(ident,time.monotonic())
        except (ProviderError,ValueError):log.info('Artifact prefix warm-up failed')
    state['warm_task']=asyncio.create_task(run_warm())
    return {'status':'scheduled'}

def event(kind,data): return f'event: {kind}\ndata: {json.dumps(data,ensure_ascii=False)}\n\n'

@app.post('/api/chat')
async def chat(body:Chat):
    if body.artifact_id not in state['records']: raise HTTPException(404,'Artifact not found')
    # A completed chat may replace the provider's single-slot prompt prefix.
    state['last_warmed']=None
    state['chat_active']+=1
    async def generate():
        answer='';stats={'llm_calls':0}; context_token=request_stats.set(stats);started=time.perf_counter()
        state['metrics']['chat_requests']+=1
        def mark_first():
            if 'ttft_ms' not in stats:stats['ttft_ms']=round((time.perf_counter()-started)*1000,2)
        def status(branch,pages,**extra):
            if 'status_ms' not in stats:stats['status_ms']=round((time.perf_counter()-started)*1000,2)
            return event('status',{'branch':branch,'pages':pages,**extra})
        try:
            question=' '.join(body.question.split()); visitor_question=question;r=state['records'][body.artifact_id]
            configured=bool(config.LLM_BASE_URL and config.LLM_MODEL)
            followup=bool(body.history and re.search(r'\b(it|its|they|them|their|this|that|these|those|he|she|his|her)\b',question,re.I))
            mentioned_ids={x.upper() for x in re.findall(r'\b(?:CMA|WAM)-\d+\b',question,re.I)}
            foreign_ids={x for x in mentioned_ids if x in state['records'] and x!=body.artifact_id}
            if not foreign_ids:
                lower=question.casefold()
                foreign_ids={ident for ident,record in state['records'].items() if ident!=body.artifact_id and record['title']!=r['title'] and len(record['title'])>=12 and record['title'].casefold() in lower}
            if foreign_ids:
                yield status('INCORRECT',[]);mark_first();yield event('token',"I can only answer about the scanned artifact. Please scan the other object's QR code to ask about it.")
                yield event('sources',[])
                if config.DEBUG_TRACE:yield event('trace',{'initial_branch':'INCORRECT','branch':'INCORRECT','corrective':'cross-artifact request refused','llm_calls':0,'ttft_ms':stats['ttft_ms'],'status_ms':stats['status_ms'],'context':'','chunks':[]})
                yield event('done',{'groundedness':{'ok':True,'note':'Static refusal'}});return
            details=json.loads(r['details'])
            exact=structured_answer(question,details)
            if exact:
                yield status('structured_fast_path',[1]);mark_first();yield event('token',exact);yield event('sources',[1])
                if config.DEBUG_TRACE:yield event('trace',{'branch':'structured_fast_path','initial_branch':'structured_fast_path','llm_calls':0,'ttft_ms':stats['ttft_ms'],'status_ms':stats['status_ms'],'retrieval_ms':0,'context':chunks_context(details),'chunks':[{'page':1,'section':'details'}]})
                check=await asyncio.to_thread(groundedness,exact,chunks_context(details)+' page 1')
                yield event('done',{'groundedness':check});return
            if followup:
                # Include the most recent visitor question as retrieval context without
                # spending a model call before the relevance decision.
                previous=next((x.text for x in reversed(body.history[-8:]) if x.role=='user'),'')
                if previous:question=question+' '+previous[:300]
            chunks=[{'page':1,'text':r['title']+'. '+' '.join(f'{k}: {v}.' for k,v in details.items()),'section':'details'}]+state['chunks'][body.artifact_id]
            retrieval_started=time.perf_counter()
            result=await asyncio.to_thread(plan,question,chunks,state['models'],body.artifact_id)
            retrieval_ms=(time.perf_counter()-retrieval_started)*1000
            original_branch=result['branch'];corrective='none';web_source=None
            budget=config.BROAD_CONTEXT_BUDGET if is_broad(question) else config.CONTEXT_BUDGET
            result['context'],result['pages']=select_context(question,result['ranked'],budget)
            yield status(original_branch,result['pages'] if original_branch!='INCORRECT' else [],tentative=original_branch!='CORRECT')
            off_topic=bool(re.search(r'\b(?:weather|horoscope|stock price|football score|write (?:me )?a poem|recipe|bitcoin)\b',visitor_question,re.I)) and not followup
            if off_topic or result['score']<config.T_VERY_LOW:
                result['branch']='INCORRECT';corrective='immediate low-confidence or off-topic refusal'
            elif configured and result['branch']=='AMBIGUOUS':
                grade=await fast_json(state['client'],'Decide whether the museum context contains evidence sufficient to answer the question. Return {"supported": true or false}.',{'question':question,'context':result['context']})
                # A malformed grader result does not override the reranker's band;
                # an ambiguous verdict is conservatively refused.
                result['branch']='CORRECT' if grade and grade.get('supported') is True else 'INCORRECT'
                corrective='LLM graded' if grade else 'grader invalid; ambiguous reranker verdict retained for refusal'
            elif configured and result['branch']=='INCORRECT':
                instruction=('Classify whether the question concerns this artifact or its historical or cultural context, and rewrite it for searching. Return {"supported": boolean, "question": string}.' if config.ENABLE_WEB_FALLBACK else 'Rewrite this question once for searching the museum record. Preserve its intent. Return {"question": string}.')
                rewrite=await fast_json(state['client'],instruction,{'question':question,'artifact':r['title']})
                if rewrite and isinstance(rewrite.get('question'),str) and rewrite['question'].strip():
                    retried=await asyncio.to_thread(plan,rewrite['question'][:2000],chunks,state['models'],body.artifact_id)
                    corrective='rewritten search; conservative refusal' if retried['branch']!='CORRECT' else 'rewritten search found evidence; conservative refusal'
                    if config.ENABLE_WEB_FALLBACK and rewrite.get('supported') is True and retried['branch']=='INCORRECT':
                        web_source=await search_web(state['client'],rewrite['question'][:500])
                        if web_source:corrective='outside museum records';result['pages']=[]
            cache_key=(body.artifact_id,question.casefold())
            direct=offline_answer(question,details) if not configured else None
            cached=state['cache'].get(cache_key) if configured and not followup and config.ENABLE_ANSWER_CACHE else None
            if configured and not followup and config.ENABLE_ANSWER_CACHE:
                state['metrics']['cache_eligible']+=1
                if cached:state['metrics']['cache_hits']+=1
            if cached:
                answer=cached['answer'];result['pages']=cached['pages'];mark_first();yield event('token',answer)
            elif direct:
                answer=direct
                result['pages']=[1]
                mark_first();yield event('token',answer)
            elif web_source:
                answer='Outside museum records — '+web_source['url']+'\n'
                mark_first();yield event('token',answer)
                async for token in stream_answer(state['client'],visitor_question,'[outside museum records] '+web_source['snippet']):
                    answer+=token;yield event('token',token)
            elif result['branch']!='CORRECT' or not result['context']:
                suggestions=json.loads(r['questions'])[:3]
                answer="I don't know; the museum records available for this object don't cover that question. Try asking: "+' '.join(suggestions)
                mark_first();yield event('token',answer)
            elif configured:
                async for token in stream_answer(state['client'],visitor_question,result['context'],record_prefix=artifact_prefix(r),history=[x.model_dump() for x in body.history[-8:]]):
                    answer+=token;mark_first();yield event('token',token)
                state['llm_state']='warm'
                if answer and not followup and config.ENABLE_ANSWER_CACHE:
                    if len(state['cache'])>=512: state['cache'].pop(next(iter(state['cache'])))
                    state['cache'][cache_key]={'answer':answer,'pages':result['pages']}
            else:
                answer='A relevant excerpt from the museum record: '+result['context'][:600]+' …'
                mark_first();yield event('token',answer)
            yield event('sources',result['pages'])
            check=await asyncio.to_thread(groundedness,answer,result['context']+' '+artifact_prefix(r)+' '+' '.join(map(str,result['pages']))+(' '+web_source['url']+' '+web_source['snippet'] if web_source else ''))
            if not check['ok']: log.warning('Groundedness warning: %s',check)
            if config.DEBUG_TRACE: yield event('trace',{'branch':result['branch'],'initial_branch':original_branch,'score':result['score'],'corrective':corrective,'groundedness':check,'grader':'cross-encoder' if state['models'] else 'lexical fallback','llm_calls':stats['llm_calls'],'usage':stats.get('usage'),'ollama_timing':stats.get('native_timing'),'fast_timings':stats.get('fast_timings',[]),'finish_reason':stats.get('finish_reason'),'retrieval_ms':round(retrieval_ms,2),'status_ms':stats.get('status_ms'),'ttft_ms':stats.get('ttft_ms'),'total_ms':round((time.perf_counter()-started)*1000,2),'context_tokens':token_count(result['context']),'context':result['context'],'chunks':[{'page':chunk['page'],'section':chunk.get('section','')} for _,chunk in result['ranked']]})
            yield event('done',{'groundedness':check})
        except ProviderError as exc:
            log.warning('Language model request failed');state['llm_state']='unavailable';yield event('error',str(exc));yield event('done',{'error':True})
        except Exception:
            log.error('Chat stream failed; details omitted to protect provider credentials');yield event('error','The answer could not be generated. Please retry.');yield event('done',{'error':True})
        finally: request_stats.reset(context_token);state['chat_active']-=1
    return StreamingResponse(generate(),media_type='text/event-stream',headers={'Cache-Control':'no-cache','X-Accel-Buffering':'no'})

def chunks_context(details):return '[page 1] '+' '.join(f'{k}: {v}.' for k,v in details.items())

def offline_answer(question, details):
    q=question.lower()
    rules=[(('material','medium','made of','made from','technique'),('Materials and technique','Medium')),
           (('when','date','year','period'),('Date',)),
           (('where','origin','culture','place'),('Culture or place',)),
           (('who made','artist','maker','created','painted','sculptor'),('Maker',)),
           (('size','dimension','height','width','tall','large'),('Dimensions',)),
           (('accession','catalogue number'),('Accession number',))]
    found=[]
    for words,fields in rules:
        if any(w in q for w in words):
            for field in fields:
                if details.get(field) and field not in found: found.append(field)
    if found: return 'The museum record lists '+ '; '.join(f'{key.lower()}: {details[key]}' for key in found)+'. (page 1)'
    return None
