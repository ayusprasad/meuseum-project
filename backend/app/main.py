import asyncio, copy, json, logging, re, sqlite3, time, hashlib
from typing import Literal
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from pathlib import Path
import httpx
from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from . import config
from .qr.util import decode_image, match, normalize
from .rag.crag import plan, groundedness
from .rag.generate import stream_answer, fast_json, warm_prefix, ProviderError, request_stats, build_messages
from .rag.context import artifact_prefix,select_verified_context,is_broad,token_count
from .rag.integrity import pre_generation_gate
from .rag.spans import materialize_spans
from .rag.trace import PipelineTrace, append_trace, find_trace
from .scoring.scorer import score_answer, METHOD as SCORING_METHOD
from .scoring.worker import ScoringWorker
from .voice import stt
from .rag.structured import structured_answer
from .rag.web_fallback import search_web, init_registry, on_topic, OFF_TOPIC, tier2_plan

log=logging.getLogger('museum')
state={}; limits=defaultdict(deque); stt_limits=defaultdict(deque)

@asynccontextmanager
async def lifespan(app):
    if not (config.DATA/'museum.db').exists(): raise RuntimeError('No museum database. Set DATASET_DIR and run python -m ingest first.')
    db=sqlite3.connect(config.DATA/'museum.db'); db.row_factory=sqlite3.Row
    records={r['id']:dict(r) for r in db.execute('SELECT * FROM artifacts')}
    chunks=defaultdict(list)
    for row in db.execute('SELECT * FROM chunks ORDER BY rowid'): chunks[row['artifact_id']].append(dict(row))
    spans=materialize_spans(db,chunks)
    init_registry(db)
    db.close(); index={}; duplicates=set()
    for ident,r in records.items():
        key=r['normalized']
        if not key: continue
        if key in index and index[key]!=ident: duplicates.add(key)
        else: index[key]=ident
    for key in duplicates: index.pop(key,None)
    qr_urls=set()
    for record in records.values():
        payload=record.get('payload') or ''
        qr_urls.add(normalize(payload))
        qr_urls.update(normalize(x.rstrip('.,;)')) for x in re.findall(r'https?://[^\s<>\"\']+',payload,re.I))
    models=None
    if config.ENABLE_LOCAL_MODELS:
        from .rag.local_models import LocalModels
        models=LocalModels(config.DATA)
        if any(ident not in models.manifest or models.manifest[ident]['hash']!=r['hash'] or models.manifest[ident].get('details_hash')!=hashlib.sha256(r['details'].encode()).hexdigest() for ident,r in records.items()):
            raise RuntimeError('Vector indexes are stale. Run ingestion with ENABLE_LOCAL_MODELS=true.')
    scoring_relevance=None
    if config.ENABLE_LOCAL_MODELS:
        try:
            from .scoring.relevance import OnnxRelevance
            scoring_relevance=OnnxRelevance(config.DATA)
        except Exception:
            log.info('Int8 scoring relevance model unavailable; lexical relevance will be used')
    from urllib.parse import urlsplit
    local_provider=urlsplit(config.LLM_BASE_URL).hostname in {'localhost','127.0.0.1','::1'}
    state.update(records=records,chunks=chunks,spans=spans,index=index,qr_urls=qr_urls,models=models,scoring=ScoringWorker(),scoring_relevance=scoring_relevance,client=httpx.AsyncClient(limits=httpx.Limits(max_keepalive_connections=20),trust_env=not local_provider),cache={},metrics={'chat_requests':0,'cache_eligible':0,'cache_hits':0},llm_state='not configured',chat_active=0,warm_task=None,last_warmed=None)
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
    state['scoring'].close()
    await state['client'].aclose()

app=FastAPI(title='Museum Artifact Guide',lifespan=lifespan)
app.add_middleware(CORSMiddleware,allow_origins=config.CORS_ORIGINS,allow_methods=['GET','POST'],allow_headers=['Content-Type'])
_gzip_mw=GZipMiddleware(app,minimum_size=500)
@app.middleware('http')
async def conditional_gzip(request,call_next):
    if request.url.path=='/api/chat':
        return await call_next(request)
    # Apply gzip to static assets, HTML, and JSON endpoints without buffering SSE streams.
    response=await call_next(request)
    if 'gzip' not in request.headers.get('accept-encoding','').lower() or response.headers.get('content-encoding') or 'text/event-stream' in response.headers.get('content-type',''):
        return response
    import gzip
    body=b''
    async for chunk in response.body_iterator:
        body+=chunk
    if len(body)<500:
        from fastapi.responses import Response
        headers=dict(response.headers); headers['content-length']=str(len(body))
        return Response(content=body,status_code=response.status_code,headers=headers,media_type=response.media_type)
    compressed=gzip.compress(body)
    from fastapi.responses import Response
    headers=dict(response.headers); headers['content-encoding']='gzip'; headers['content-length']=str(len(compressed)); headers['vary']='Accept-Encoding'
    return Response(content=compressed,status_code=response.status_code,headers=headers,media_type=response.media_type)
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
    allow_web:bool=True

@app.get('/api/health')
async def health():
    result={'status':'ok' if state.get('llm_state')!='unavailable' else 'degraded','artifacts':len(state.get('records',{})), 'llm_configured':bool(config.LLM_BASE_URL and config.LLM_MODEL),'llm_state':state.get('llm_state','starting')}
    if config.DEBUG_TRACE:result.update(warm_in_flight=bool(state.get('warm_task') and not state['warm_task'].done()),last_warmed_id=state['last_warmed'][0] if state.get('last_warmed') else None)
    return result

@app.get('/api/voice/config')
async def voice_config():
    mode=config.STT_BACKEND if config.STT_BACKEND in ('auto','browser','server') else 'browser'
    return {'stt_backend':mode,'server_available':mode!='browser' and stt.available(),'languages':['en-IN','en-US']}

@app.post('/api/stt')
async def speech_to_text(request:Request):
    if config.STT_BACKEND not in ('auto','server'):raise HTTPException(404,'Server speech recognition is disabled')
    if not stt.available():raise HTTPException(503,'Local speech recognition is unavailable')
    host=request.client.host if request.client else 'unknown';now=time.monotonic();queue=stt_limits[host]
    while queue and queue[0]<now-60:queue.popleft()
    if len(queue)>=10:raise HTTPException(429,'Too many speech requests; try again shortly')
    queue.append(now)
    if state.get('chat_active'):raise HTTPException(409,'Wait for the current answer before transcribing')
    mime=request.headers.get('content-type','').split(';')[0].strip().lower()
    if mime not in {'audio/webm','audio/ogg','audio/wav','audio/x-wav','audio/wave','audio/mp4','audio/mpeg'}:
        raise HTTPException(415,'Unsupported audio format')
    try:length=int(request.headers.get('content-length','0'))
    except ValueError:raise HTTPException(400,'Invalid audio length')
    if length>stt.MAX_BYTES:raise HTTPException(413,'Audio must be 2 MB or smaller')
    data=bytearray()
    try:
        async for chunk in request.stream():
            data.extend(chunk)
            if len(data)>stt.MAX_BYTES:raise HTTPException(413,'Audio must be 2 MB or smaller')
        try:return await asyncio.to_thread(stt.transcribe,data)
        except stt.AudioTooLong:raise HTTPException(413,'Audio must be 15 seconds or shorter')
        except stt.VoiceBusy:raise HTTPException(429,'Speech recognition is busy')
        except stt.VoiceUnavailable:raise HTTPException(503,'Local speech recognition is unavailable')
        except stt.VoiceError as exc:raise HTTPException(422,str(exc))
    finally:
        data.clear()

@app.get('/api/metrics')
async def metrics():
    data=state.get('metrics',{}).copy();eligible=data.get('cache_eligible',0)
    data['cache_hit_rate']=data.get('cache_hits',0)/eligible if eligible else None
    return data

@app.get('/api/trace/{request_id}')
async def get_trace(request_id:str):
    if not config.DEBUG: raise HTTPException(404, 'Not found')
    result=await asyncio.to_thread(find_trace,config.DATA,request_id)
    if result is None: raise HTTPException(404, 'Not found')
    return result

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

class ResponseIntegrityError(ProviderError):
    pass

def post_generation_check(stats, answer):
    """Provider evidence is required; an attempted request alone is not enough."""
    usage=stats.get('usage') or {}
    checks=[
        {'name':'llm_called','ok':stats.get('generation_calls',0)>0},
        {'name':'model_matches_config','ok':stats.get('response_model')==config.LLM_MODEL},
        {'name':'output_tokens_positive','ok':isinstance(usage.get('completion_tokens'),int) and usage['completion_tokens']>0},
        {'name':'answer_valid','ok':bool(answer.strip()) and not bool(re.match(r'^\s*(?:error\b|internal server error\b|the language model (?:is unavailable|timed out|returned an error))',answer,re.I))},
    ]
    return checks

@app.post('/api/chat')
async def chat(body:Chat):
    trace=PipelineTrace(body.artifact_id)
    if body.artifact_id not in state['records']:
        trace.data['path']='refusal_no_llm'
        trace.data['integrity']={'passed':False,'checks':[{'name':'artifact_exists','ok':False}]}
        try:append_trace(config.DATA,trace)
        except OSError:log.error('Could not persist pipeline trace')
        raise HTTPException(404,'Artifact not found',headers={'X-Request-ID':trace.data['request_id']})
    state['last_warmed']=None
    state['chat_active']+=1
    async def generate():
        t=trace.data
        answer=''; stats={'llm_calls':0}; context_token=request_stats.set(stats); started=time.perf_counter()
        state['metrics']['chat_requests']+=1
        error=False; result=None; original_branch=None; corrective='none'; retrieval_ms=0; context=''; pages=[]; cache_key=None; off_topic=False; web_docs=[]; web_failure=None
        def mark_first():
            if 'ttft_ms' not in stats: stats['ttft_ms']=round((time.perf_counter()-started)*1000,2)
        def status(branch,source_pages,**extra):
            if 'status_ms' not in stats: stats['status_ms']=round((time.perf_counter()-started)*1000,2)
            return event('status',{'branch':branch,'pages':source_pages,'request_id':t['request_id'],**extra})
        def static_integrity():
            t['integrity']={'passed':True,'checks':[{'name':'no_generation_required','ok':True}]}
        try:
            question=' '.join(body.question.split()); visitor_question=question; r=state['records'][body.artifact_id]
            configured=bool(config.LLM_BASE_URL and config.LLM_MODEL)
            followup=bool(body.history and re.search(r'\b(it|its|they|them|their|this|that|these|those|he|she|his|her)\b',question,re.I))
            mentioned_ids={x.upper() for x in re.findall(r'\b(?:CMA|WAM)-\d+\b',question,re.I)}
            foreign_ids={x for x in mentioned_ids if x in state['records'] and x!=body.artifact_id}
            if not foreign_ids:
                lower=question.casefold()
                foreign_ids={ident for ident,record in state['records'].items() if ident!=body.artifact_id and record['title']!=r['title'] and len(record['title'])>=12 and record['title'].casefold() in lower}
            details=json.loads(r['details']); exact=structured_answer(question,details) if not foreign_ids else None
            if foreign_ids:
                original_branch='INCORRECT'; t['path']='refusal_no_llm'; static_integrity()
                answer="I can only answer about the scanned artifact. Please scan the other object's QR code to ask about it."
                yield status(original_branch,[]); mark_first(); yield event('token',answer); yield event('sources',[])
            elif exact:
                original_branch='structured_fast_path'; t['path']='structured_fast_path'; t['source']='structured record'; static_integrity()
                pages=[1]; answer=exact
                yield status(original_branch,pages); mark_first(); yield event('token',answer); yield event('sources',pages)
                context=chunks_context(details)
            else:
                if followup:
                    previous=next((x.text for x in reversed(body.history[-8:]) if x.role=='user'),'')
                    if previous: question=question+' '+previous[:300]
                chunks=[{'page':1,'text':r['title']+'. '+' '.join(f'{k}: {v}.' for k,v in details.items()),'section':'details'}]+state['chunks'][body.artifact_id]
                retrieval_started=time.perf_counter()
                result=await asyncio.to_thread(plan,question,chunks,state['models'],body.artifact_id,trace)
                retrieval_ms=(time.perf_counter()-retrieval_started)*1000
                original_branch=result['branch']; budget=config.BROAD_CONTEXT_BUDGET if is_broad(question) else config.CONTEXT_BUDGET
                context,pages,selected=select_verified_context(body.artifact_id,question,result['ranked'],budget,trace,state['spans'])
                yield status(original_branch,pages if original_branch!='INCORRECT' else [],tentative=original_branch!='CORRECT')
                off_topic=bool(OFF_TOPIC.search(visitor_question))
                web_eligible=(configured and config.ENABLE_WEB_FALLBACK and body.allow_web and not off_topic and original_branch in ('INCORRECT','AMBIGUOUS') and on_topic(visitor_question,r) and t['vector_db']['queried'] and bool(t['vector_db']['hits']))
                if web_eligible:
                    context,pages,selected=select_verified_context(body.artifact_id,question,result['ranked'],max(50,budget//3),trace,state['spans'])
                    web_budget=max(50,budget-token_count(context)-60)
                    if original_branch=='INCORRECT':
                        # Deterministic query rewrite preserves intent and uses no model call.
                        rewritten=re.sub(r'^(?:please\s+|could you\s+|can you\s+)', '', visitor_question,flags=re.I).strip()
                        rewritten=r['title']+' '+rewritten
                        retry=await asyncio.to_thread(plan,rewritten,chunks,state['models'],body.artifact_id,None)
                        if retry['branch']=='CORRECT':
                            result=retry;context,pages,selected=select_verified_context(body.artifact_id,question,result['ranked'],budget,trace,state['spans']);web_eligible=False
                    if web_eligible:
                        rewritten=locals().get('rewritten',visitor_question)
                        yield status('searching_web',pages,message='Searching the web...')
                        if original_branch=='AMBIGUOUS':
                            # Run same-artifact Tier-2 search alongside the web operation.
                            try:
                                web_result,tier2=await asyncio.wait_for(asyncio.gather(search_web(r,rewritten,body.artifact_id,t['request_id'],state['models'],budget=web_budget,blocked_urls=state['qr_urls']),asyncio.to_thread(tier2_plan,visitor_question,chunks,state['models'],trace)),timeout=config.WEB_TOTAL_BUDGET_S)
                            except asyncio.TimeoutError:
                                web_result={'status':'web_unreachable','provider':config.WEB_SEARCH_PROVIDER,'provider_calls':None};tier2={'branch':'AMBIGUOUS','ranked':[]}
                            t['tier2_reranker_scores']=tier2.get('tier2_reranker_scores',[])
                            if tier2['branch']=='CORRECT':
                                result=tier2;context,pages,selected=select_verified_context(body.artifact_id,question,result['ranked'],max(50,budget//3),trace,state['spans'])
                        else:web_result=await search_web(r,rewritten,body.artifact_id,t['request_id'],state['models'],budget=web_budget,blocked_urls=state['qr_urls'])
                        if web_result.get('status')=='ok':
                            web_docs=web_result['passages'];urls=list(dict.fromkeys(x['url'] for x in web_docs));labels={u:'W'+str(i+1) for i,u in enumerate(urls)}
                            web_context='\n'.join('<web_source id="'+labels[x['url']]+'">'+x['text']+'</web_source>' for x in web_docs)
                            context=context+'\n'+web_context
                            t['web']={'used':True,'urls':urls,'provider':web_result['provider'],'query':web_result['query'],'cache_hit':web_result.get('cache_hit',False),'provider_calls':web_result.get('provider_calls',0),'attempted':True,'passages':[{k:v for k,v in x.items() if k!='text'} for x in web_docs]}
                            if web_result.get('original_request_id'):t['web']['original_request_id']=web_result['original_request_id']
                        else:
                            web_failure=None if original_branch=='AMBIGUOUS' and result['branch']=='CORRECT' else web_result.get('status','web_unreachable')
                            t['web'].update(attempted=True,provider=web_result.get('provider',config.WEB_SEARCH_PROVIDER),query=web_result.get('query'),provider_calls=web_result.get('provider_calls',0),failure=web_result.get('status'))
                gate_ok=True
                # Gate before any grader, rewrite, or generation call. Only the exact
                # selected persisted text is allowed into the model prompt.
                if configured and not off_topic:
                    messages=build_messages(visitor_question,context,artifact_prefix(r),[x.model_dump() for x in body.history[-8:]])
                    gate_started=time.perf_counter()
                    t['integrity']=pre_generation_gate(config.DATA/'museum.db',body.artifact_id,t['vector_db'],messages[-1]['content'],selected,context=context,web_docs=web_docs)
                    fits=token_count(messages[0]['content'])+token_count(messages[1]['content'])+200 <= 2048
                    t['integrity']['checks'].append({'name':'prompt_fits_model_context','ok':fits})
                    t['integrity']['passed']=t['integrity']['passed'] and fits
                    t['gate_ms']=round((time.perf_counter()-gate_started)*1000,3)
                    gate_ok=t['integrity']['passed']
                    if not gate_ok:
                        log.warning('Pipeline gate failed: %s', ','.join(c['name'] for c in t['integrity']['checks'] if not c['ok']))
                else: static_integrity()
                if not gate_ok:
                    t['path']='refusal_no_llm'; corrective='integrity gate refused'
                    answer="I can't verify the museum evidence for that answer. Please try another question."
                elif off_topic or (result['score']<config.T_VERY_LOW and not web_docs):
                    t['path']='refusal_no_llm'; corrective='off-topic or very low confidence'
                    answer="I don't know; the museum records available for this object don't cover that question."
                else:
                    cache_key=(body.artifact_id,question.casefold())
                    cached=state['cache'].get(cache_key) if configured and not followup and config.ENABLE_ANSWER_CACHE and not web_docs and not web_failure else None
                    if configured and not followup and config.ENABLE_ANSWER_CACHE:
                        state['metrics']['cache_eligible']+=1
                        if cached:state['metrics']['cache_hits']+=1
                    if cached:
                        cached_gate=pre_generation_gate(config.DATA/'museum.db',body.artifact_id,t['vector_db'],cached['context'],cached['chunks'],context=cached['context'])
                        t['integrity']['checks'].extend({'name':'cached_'+c['name'],'ok':c['ok']} for c in cached_gate['checks'])
                        t['integrity']['passed']=t['integrity']['passed'] and cached_gate['passed']
                        if not cached_gate['passed']:
                            log.warning('Pipeline gate failed: %s', ','.join('cached_'+c['name'] for c in cached_gate['checks'] if not c['ok']))
                            t['path']='refusal_no_llm';answer="I can't verify the museum evidence for that answer. Please try another question."
                        else:
                            t['path']='cache_hit';t['original_request_id']=cached['request_id'];t['source']='museum record'
                            t['original_provenance']=cached['provenance'];answer=cached['answer'];pages=cached['pages']
                    else:
                        branch='CORRECT' if web_docs else result['branch']
                        if web_failure:
                            branch='INCORRECT';corrective=web_failure
                        if configured and branch=='AMBIGUOUS' and not web_failure:
                            grade=await fast_json(state['client'],'Decide whether the museum context contains evidence sufficient to answer the question. Return {"supported": true or false}.',{'question':question,'context':context})
                            branch='CORRECT' if grade and grade.get('supported') is True else 'INCORRECT'; corrective='LLM graded'
                        elif configured and branch=='INCORRECT' and not web_failure:
                            rewrite=await fast_json(state['client'],'Rewrite this question once for searching the museum record. Preserve its intent. Return {"question": string}.',{'question':question,'artifact':r['title']})
                            if rewrite and isinstance(rewrite.get('question'),str) and rewrite['question'].strip():
                                # This branch remains a conservative refusal; web is reserved for Part 3.
                                corrective='rewrite; conservative refusal'
                        if branch!='CORRECT' or not context:
                            t['path']='refusal_with_llm' if stats['llm_calls'] else 'refusal_no_llm'
                            answer="I don't know; the museum records available for this object don't cover that question."
                        elif configured:
                            t['path']='corrective_rag_web' if web_docs else 'corrective_rag_local';t['source']='web and museum records' if web_docs else 'museum record'
                            if web_docs:
                                answer="This isn't in the museum's records; based on web sources: "+' '.join('[W'+str(i+1)+']' for i in range(len(t['web']['urls'])))+' ';mark_first();yield event('token',answer)
                            generated_answer=''
                            async for token in stream_answer(state['client'],visitor_question,context,record_prefix=artifact_prefix(r),history=[x.model_dump() for x in body.history[-8:]],trace=trace):
                                generated_answer+=token;answer+=token;mark_first();yield event('token',token)
                            checks=post_generation_check(stats,generated_answer)
                            if web_docs:
                                cited=re.findall(r'\[W([1-9]\d*)\]',answer)
                                checks.append({'name':'valid_web_citations','ok':bool(cited) and all(int(n)<=len(t['web']['urls']) for n in cited)})
                            t['integrity']['checks'].extend(checks)
                            t['integrity']['passed']=t['integrity']['passed'] and all(c['ok'] for c in checks)
                            if not t['integrity']['passed']:
                                raise ResponseIntegrityError('The language model response could not be verified. Please retry.')
                            state['llm_state']='warm'
                            if answer and not followup and config.ENABLE_ANSWER_CACHE and not web_docs:
                                if len(state['cache'])>=512: state['cache'].pop(next(iter(state['cache'])))
                                state['cache'][cache_key]={'answer':answer,'pages':pages,'request_id':t['request_id'],
                                    'context':context,'chunks':copy.deepcopy(selected),
                                    'provenance':{'vector_db':t['vector_db'].copy(),'generation':t['generation'].copy(),'integrity':t['integrity'].copy()}}
                        else:
                            t['path']='refusal_no_llm'; answer="I can't verify the museum evidence for that answer. Please try another question."
                if t['path'] not in ('corrective_rag_local','corrective_rag_web'):
                    mark_first();yield event('token',answer)
                yield event('sources',pages if t['path'] in ('corrective_rag_local','corrective_rag_web','cache_hit') else [])
            check=await asyncio.to_thread(groundedness,answer,context+' '+artifact_prefix(r)+' '+' '.join(map(str,pages))) if answer else {'ok':True}
        except ProviderError as exc:
            error=True;check={'ok':False,'note':'Provider error'}
            if not isinstance(exc,ResponseIntegrityError):t['integrity']['checks'].append({'name':'provider_completed','ok':False})
            t['integrity']['passed']=False
            log.warning('Language model request failed');state['llm_state']='unavailable'
            yield event('error',str(exc))
        except Exception:
            error=True;check={'ok':False,'note':'Pipeline error'}
            t['integrity']['checks'].append({'name':'pipeline_completed','ok':False})
            t['integrity']['passed']=False
            log.error('Chat stream failed; details omitted to protect provider credentials')
            yield event('error','The answer could not be generated. Please retry.')
        finally:
            usage=stats.get('usage') or {}
            t['llm'].update(used=stats['llm_calls']>0,model=stats.get('response_model') or (stats['fast_responses'][-1]['model'] if stats.get('fast_responses') else None),prompt_tokens=usage.get('prompt_tokens'),output_tokens=usage.get('completion_tokens'))
            if stats.get('fast_responses'):t['fast_responses']=stats['fast_responses']
            if stats.get('native_timing'):
                t['generation']['prompt_eval_count']=stats['native_timing'].get('prompt_eval_count')
                t['generation']['eval_count']=stats['native_timing'].get('eval_count')
            t['llm_calls']=stats['llm_calls'];t['ttft_ms']=stats.get('ttft_ms');t['status_ms']=stats.get('status_ms');t['retrieval_ms']=round(retrieval_ms,2)
            if t['path'] is None:t['path']='refusal_with_llm' if stats['llm_calls'] else 'refusal_no_llm'
            if t['path'] in ('refusal_no_llm','refusal_with_llm'):
                t['refusal_reason']='off_topic' if off_topic else (web_failure if web_failure else ('low_confidence' if corrective in ('integrity gate refused','off-topic or very low confidence') else 'not_in_records'))
            t['scoring']={'method':SCORING_METHOD,'calibrated':False}
            if not error and cache_key is not None:
                entry=state['cache'].get(cache_key)
                if entry and entry['request_id']==t['request_id']:entry['provenance']=copy.deepcopy(t)
            try: append_trace(config.DATA,trace)
            except OSError: log.error('Could not persist pipeline trace')
            request_stats.reset(context_token);state['chat_active']-=1
        job=None
        if not error:
            snapshot=copy.deepcopy(t); prefix=artifact_prefix(r); fields=chunks_context(details)
            reranker=state.get('scoring_relevance')
            job=state['scoring'].submit(body.session_id or t['request_id'],lambda:score_answer(config.DATA/'museum.db',body.artifact_id,visitor_question,answer,snapshot,prefix,fields,snapshot.get('refusal_reason'),reranker))
        if config.DEBUG_TRACE:
            yield event('trace',{'request_id':t['request_id'],'branch':original_branch,'initial_branch':original_branch,'corrective':corrective,'llm_calls':stats['llm_calls'],'usage':stats.get('usage'),'ollama_timing':stats.get('native_timing'),'fast_timings':stats.get('fast_timings',[]),'finish_reason':stats.get('finish_reason'),'retrieval_ms':round(retrieval_ms,2),'gate_ms':t.get('gate_ms'),'status_ms':stats.get('status_ms'),'ttft_ms':stats.get('ttft_ms'),'total_ms':round((time.perf_counter()-started)*1000,2),'context_tokens':token_count(context),'context':context,'chunks':[{'page':chunk['page'],'section':chunk.get('section','')} for _,chunk in (result['ranked'] if result else [])], 'pipeline':trace.pipeline()})
        yield event('done',{'request_id':t['request_id'],'groundedness':check,'pipeline':trace.pipeline(),**({'error':True} if error else {})})
        if error: scores={'status':'unavailable','reason':'Answer unavailable'}
        elif job is None:scores={'status':'unavailable','reason':'Scorer busy'}
        else:
            try:scores=await asyncio.wait_for(asyncio.shield(asyncio.wrap_future(job)),timeout=1.5)
            except asyncio.TimeoutError:scores={'status':'unavailable','reason':'Scoring timed out'}
            except Exception:scores={'status':'unavailable','reason':'Scoring failed'}
        yield event('scores',scores)
    return StreamingResponse(generate(),media_type='text/event-stream',headers={'Cache-Control':'no-cache','X-Accel-Buffering':'no','X-Request-ID':trace.data['request_id']})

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

_DIST=config.ROOT/'frontend'/'dist'
if config.SERVE_FRONTEND and (_DIST/'index.html').is_file():
    @app.get('/assets/{asset_path:path}')
    async def prod_assets(asset_path:str):
        assets_root=(_DIST/'assets').resolve()
        target=(assets_root/asset_path).resolve()
        if not target.is_relative_to(assets_root) or not target.is_file():
            raise HTTPException(404,'Not found')
        return FileResponse(target,headers={'Cache-Control':'public, max-age=31536000, immutable'})

    @app.get('/{full_path:path}')
    async def spa_fallback(full_path:str):
        if full_path.startswith(('api/','media/')) or full_path in ('api','media'):
            raise HTTPException(404,'Not found')
        dist_root=_DIST.resolve()
        target=(dist_root/full_path).resolve() if full_path else dist_root/'index.html'
        if target.is_relative_to(dist_root) and target.is_file() and target!=dist_root/'index.html':
            return FileResponse(target)
        return FileResponse(dist_root/'index.html',headers={'Cache-Control':'no-cache, no-store, must-revalidate'})
