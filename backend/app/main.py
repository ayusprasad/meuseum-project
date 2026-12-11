import asyncio, copy, gzip, hashlib, json, logging, os, re, sqlite3, threading, time, uuid
from collections import OrderedDict, defaultdict, deque
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal
import httpx
from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, Field
from . import config
from . import access
from . import management
from . import dashboard
from . import reports
from .db import mysql as mysql_db
from .db.sqlite_util import connect_db, with_db_retry
from .db.catalog import PUBLIC_SQL, ensure_footprint, published
from .qr.util import decode_image, extract_accession_candidate, extract_artifact_candidate, match, normalize
from .rag.crag import groundedness, plan
from .rag.context import artifact_prefix, is_broad, select_verified_context, token_count
from .rag.generate import ProviderError, build_messages, fast_json, request_stats, stream_answer, warm_prefix
from .rag.integrity import pre_generation_gate
from .rag.roam import roam
from .rag.spans import materialize_spans
from .rag.structured import referenced_structured_answer, structured_answer
from .rag.trace import PipelineTrace, append_trace, find_trace
from .rag.web_fallback import OFF_TOPIC, init_registry, on_topic, search_web, tier2_plan, web_runtime_config, web_search_budget_s
from .qa_logging import QALogger, build_qa_record
from .scoring.scorer import METHOD as SCORING_METHOD, retain_supported_sentences, score_answer
from .scoring.worker import ScoringWorker
from .voice import stt

log = logging.getLogger('museum')
state = {}
limits = defaultdict(deque)
stt_limits = defaultdict(deque)
upload_limits = defaultdict(deque)

_SVG_PLACEHOLDER = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="320" height="240" viewBox="0 0 320 240">'
    '<rect width="320" height="240" fill="#e8e9df"/>'
    '<text x="160" y="115" text-anchor="middle" font-family="sans-serif" font-size="14" fill="#637066">Image unavailable</text>'
    '<text x="160" y="138" text-anchor="middle" font-family="sans-serif" font-size="11" fill="#879388">Museum record loaded</text>'
    '</svg>'
)


def _req_id(request: Request) -> str:
    return getattr(getattr(request, 'state', None), 'request_id', None) or uuid.uuid4().hex


def _client_ip(request: Request) -> str:
    direct = request.client.host if request.client else 'unknown'
    if direct in ('127.0.0.1', '::1', 'localhost'):
        forwarded = (request.headers.get('x-real-ip') or request.headers.get('x-forwarded-for') or '').split(',')[0].strip()
        if forwarded:
            return forwarded[7:] if forwarded.startswith('::ffff:') else forwarded
    return direct[7:] if direct.startswith('::ffff:') else direct


def _require_local_admin(request: Request) -> None:
    if not config.ADMIN_LOCALHOST_ONLY:
        return
    ip = _client_ip(request)
    if ip in ('127.0.0.1', '::1', 'localhost', 'testclient'):
        return
    raise HTTPException(403, 'Administrator endpoint is restricted to localhost')


def _error_json(status_code: int, code: str, message: str, request_id: str, detail=None, headers=None):
    hdrs = {'X-Request-ID': request_id}
    if headers:
        hdrs.update(headers)
    payload = {'code': code, 'message': message, 'detail': detail if detail is not None else message, 'request_id': request_id}
    return JSONResponse(payload, status_code=status_code, headers=hdrs)


def _load_local_resources(records):
    """Load unchanged local retrieval/scoring models; callers keep this off the event loop."""
    models = None
    index_error = None
    scoring_relevance = None
    if config.ENABLE_LOCAL_MODELS:
        try:
            from .rag.local_models import LocalModels
            models = LocalModels(config.DATA)
            stale = any(
                ident not in models.manifest
                or models.manifest[ident]['hash'] != r['hash']
                or models.manifest[ident].get('details_hash') != hashlib.sha256(r['details'].encode()).hexdigest()
                for ident, r in records.items()
            )
            if stale:
                models = None
                index_error = 'Vector indexes are stale. Run python -m ingest or scripts/doctor.ps1.'
        except Exception as exc:
            models = None
            index_error = f'Local vector store failed to load ({type(exc).__name__}). Run scripts/doctor.ps1 to diagnose.'
        if models is not None:
            try:
                from .scoring.relevance import OnnxRelevance
                scoring_relevance = OnnxRelevance(config.DATA)
            except Exception:
                log.info('Int8 scoring relevance model unavailable; lexical relevance will be used')
    return models, index_error, scoring_relevance


@asynccontextmanager
async def lifespan(app):
    config.validate_config()
    startup_started = time.perf_counter()
    db_path = config.DATA / 'museum.db'
    if not db_path.exists():
        raise RuntimeError('No museum database. Set DATASET_DIR and run python -m ingest first.')
    records, chunks, spans = {}, defaultdict(list), {}
    index_error = None
    try:
        db = connect_db(db_path, readonly=False)
        from ingest.runtime import folders, init_uploads, writer_lock
        with writer_lock(folders(config.DATA)):
            init_uploads(db, config.DATA)
            ensure_footprint(db, config.DATA, config.UPLOAD_DIR)
        db.row_factory = sqlite3.Row
        records = {r['id']: dict(r) for r in with_db_retry(lambda: db.execute('SELECT * FROM artifacts WHERE '+PUBLIC_SQL).fetchall())}
        for row in with_db_retry(lambda: db.execute('SELECT * FROM chunks ORDER BY rowid').fetchall()):
            chunks[row['artifact_id']].append(dict(row))
        spans = materialize_spans(db, chunks)
        init_registry(db)
        db.close()
    except (sqlite3.Error, OSError, ValueError) as exc:
        log.error('Database initialization failed: %s', type(exc).__name__)
        index_error = 'Database is unavailable or corrupt. Run scripts/doctor.ps1 to diagnose.'

    index = {}
    duplicates = set()
    for ident, r in records.items():
        key = r['normalized']
        if not key:
            continue
        if key in index and index[key] != ident:
            duplicates.add(key)
        else:
            index[key] = ident
    for key in duplicates:
        index.pop(key, None)
    index.update({normalize(ident): ident for ident in records})

    qr_urls = set()
    for ident, record in records.items():
        payload = record.get('payload') or ''
        qr_urls.add(normalize(payload))
        qr_urls.update(normalize(x.rstrip('.,;)')) for x in re.findall(r'https?://[^\s<>\"\']+', payload, re.I))
        if config.UPLOAD_QR_BASE_URL:
            qr_urls.add(normalize(f'{config.UPLOAD_QR_BASE_URL}/artifact/{ident}'))

    from urllib.parse import urlsplit
    local_provider = urlsplit(config.LLM_BASE_URL).hostname in {'localhost', '127.0.0.1', '::1'}
    database_ready = index_error is None
    model_stage = 'unavailable' if index_error else ('warming' if config.ENABLE_LOCAL_MODELS else 'disabled')
    llm_stage = 'warming' if config.LLM_BASE_URL and config.LLM_MODEL else 'not_configured'
    state.update(
        records=records, chunks=chunks, spans=spans, index=index, qr_urls=qr_urls,
        models=None, index_error=index_error,
        readiness={'database': 'ready' if database_ready else 'unavailable',
                   'records': 'ready' if database_ready else 'unavailable',
                   'indexes': model_stage, 'models': model_stage, 'ollama': llm_stage,
                   'mysql': 'warming' if config.MYSQL_ENABLED else 'disabled',
                   'started_at': time.time(),
                   'stage_ms': {'database_and_records': round((time.perf_counter() - startup_started) * 1000, 2)}},
        scoring=ScoringWorker(), scoring_relevance=None,
        client=httpx.AsyncClient(limits=httpx.Limits(max_keepalive_connections=20), trust_env=not local_provider),
        cache=OrderedDict(), cache_lock=threading.Lock(),
        llm_gate={'active': 0, 'queue': deque(), 'cond': asyncio.Condition()},
        metrics={'chat_requests': 0, 'cache_eligible': 0, 'cache_hits': 0},
        llm_state='warming' if llm_stage == 'warming' else 'not configured', chat_active=0,
        warm_task=None, model_task=None, llm_warm_task=None, last_warmed=None,
        upload_task=None, uploaded_artifacts=sum(ident.startswith('UPL-') for ident in records),
        preparing=set(), catalog_lock=asyncio.Lock(),
        qa_logger=None, qa_session_salt=config.MYSQL_SESSION_SALT or uuid.uuid4().hex,
        mail_task=None, stopping=False,
    )
    if config.MYSQL_ENABLED:
        try:
            from .qa_logging import apply_migrations, configured_connection
            conn = await asyncio.to_thread(configured_connection)
            try:
                await asyncio.to_thread(apply_migrations, conn)
                state['readiness']['mysql'] = 'ready'
            finally:
                conn.close()
        except Exception:
            state['readiness']['mysql'] = 'unavailable'
            log.warning('Optional MySQL access schema is unavailable; guest chat remains available')
        try:
            state['qa_logger'] = QALogger(data_dir=config.ROOT)
            state['qa_logger'].start()
        except Exception:
            state['qa_logger'] = None
            log.warning('Anonymous Q&A logging could not start; chat remains available')
        try:
            await asyncio.to_thread(dashboard.sync_catalog, records, True)
        except Exception:
            log.warning('Dashboard artifact catalog will refresh on next start')
        if reports._mail_configured():
            state['mail_task'] = asyncio.create_task(reports.outbox_worker())
    async def load_models():
        if index_error is not None:
            return
        if not config.ENABLE_LOCAL_MODELS:
            state['readiness']['models'] = state['readiness']['indexes'] = 'disabled'
            return
        started = time.perf_counter()
        try:
            models, model_error, relevance = await asyncio.to_thread(_load_local_resources, records)
            if state.get('stopping'):
                return
            state['models'] = models
            state['scoring_relevance'] = relevance
            if model_error:
                state['index_error'] = model_error
                state['readiness']['models'] = state['readiness']['indexes'] = 'unavailable'
                log.error(model_error)
            elif models is not None:
                state['readiness']['models'] = state['readiness']['indexes'] = 'ready'
                if config.UPLOAD_ENABLED:
                    from ingest.watch import watch_forever
                    state['upload_task'] = asyncio.create_task(watch_forever(
                        data=config.DATA, embed=models.embed, on_added=_register_uploaded,
                        on_sync=_sync_catalog, logger=state.get('qa_logger')))
            else:
                state['readiness']['models'] = state['readiness']['indexes'] = 'disabled'
        except Exception as exc:
            if not state.get('stopping'):
                state['index_error'] = f'Local vector store failed to load ({type(exc).__name__}). Run scripts/doctor.ps1 to diagnose.'
                state['readiness']['models'] = state['readiness']['indexes'] = 'unavailable'
                log.error('Local model initialization failed: %s', type(exc).__name__)
        finally:
            state['readiness']['stage_ms']['models'] = round((time.perf_counter() - started) * 1000, 2)

    async def warm_language_model():
        if not config.LLM_BASE_URL or not config.LLM_MODEL:
            state['readiness']['ollama'] = 'not_configured'
            state['llm_state'] = 'not configured'
            return
        started = time.perf_counter()
        try:
            async for _ in stream_answer(state['client'], 'What material?', '[page 1] Material: bronze.'):
                pass
            state['llm_state'] = 'warm'
            state['readiness']['ollama'] = 'ready'
        except ProviderError:
            log.warning('Language model warm-up failed; check provider status and configuration')
            state['llm_state'] = 'unavailable'
            state['readiness']['ollama'] = 'unavailable'
        finally:
            state['readiness']['stage_ms']['ollama'] = round((time.perf_counter() - started) * 1000, 2)

    if config.BACKGROUND_MODEL_STARTUP:
        state['model_task'] = asyncio.create_task(load_models())
        state['llm_warm_task'] = asyncio.create_task(warm_language_model())
    else:
        await load_models()
        await warm_language_model()
    yield
    state['stopping'] = True
    for task_name in ('model_task', 'llm_warm_task'):
        task = state.get(task_name)
        if task and not task.done():
            task.cancel()
    if state.get('upload_task'):
        state['upload_task'].cancel()
        try:
            await state['upload_task']
        except asyncio.CancelledError:
            pass
    if state.get('mail_task'):
        state['mail_task'].cancel()
        try:
            await state['mail_task']
        except asyncio.CancelledError:
            pass
    if state.get('warm_task') and not state['warm_task'].done():
        state['warm_task'].cancel()
    state['scoring'].close()
    if state.get('qa_logger'):
        state['qa_logger'].stop()
    mysql_db.dispose_engines()
    await state['client'].aclose()


app = FastAPI(title='Museum Artifact Guide', lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=config.CORS_ORIGINS, allow_methods=['GET', 'POST', 'PATCH', 'DELETE'], allow_headers=['Content-Type', 'X-CSRF-Token'])
app.include_router(access.router)
app.include_router(management.router)
app.include_router(dashboard.router)
app.include_router(reports.router)
config.DATA.mkdir(exist_ok=True)
for folder in ('images', 'qrs'):
    (config.DATA / folder).mkdir(exist_ok=True)


@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException):
    return _error_json(exc.status_code, f'http_{exc.status_code}', str(exc.detail), _req_id(request), detail=exc.detail, headers=exc.headers)


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    errs = exc.errors()
    msg = 'Invalid request input.'
    if errs and 'max_length' in str(errs[0].get('type', '')) and 'question' in str(errs[0].get('loc', '')):
        msg = 'Question must be 2000 characters or fewer.'
        return _error_json(422, 'question_too_long', msg, _req_id(request), detail=errs)
    return _error_json(422, 'validation_error', msg, _req_id(request), detail=errs)


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    rid = _req_id(request)
    log.error('Unhandled error on %s [%s]: %s', request.url.path, rid, type(exc).__name__)
    return _error_json(500, 'internal_error', 'An unexpected server error occurred. Please retry.', rid)


@app.middleware('http')
async def guard_and_headers(request: Request, call_next):
    rid = uuid.uuid4().hex
    request.state.request_id = rid
    request.state.visitor_session = request.cookies.get('museum_visitor') or uuid.uuid4().hex

    try:
        await access.authorize(request)
    except HTTPException as exc:
        return _error_json(exc.status_code, f'http_{exc.status_code}', str(exc.detail), rid)

    if request.url.path.startswith('/api/'):
        host = _client_ip(request)
        now = time.monotonic()
        queue = limits[host]
        while queue and queue[0] < now - 60:
            queue.popleft()
        if len(queue) >= 120:
            return _error_json(429, 'rate_limited', 'Too many requests', rid)
        queue.append(now)
        if request.url.path in ('/api/upload', '/api/upload-events', '/api/upload-and-ask'):
            length = request.headers.get('content-length', '')
            if length.isdigit() and int(length) > 10 * (config.UPLOAD_MAX_MB * 1024 * 1024 + 4096):
                return _error_json(413, 'upload_too_large', 'Upload request is too large', rid)

    try:
        if request.url.path in ('/api/chat', '/api/upload', '/api/upload-and-ask'):
            response = await call_next(request)
        else:
            response = await asyncio.wait_for(call_next(request), timeout=config.REQUEST_TIMEOUT_S)
    except asyncio.TimeoutError:
        log.warning('Request timeout on %s [%s]', request.url.path, rid)
        return _error_json(504, 'request_timeout', 'The request timed out. Please retry.', rid)
    except Exception as exc:
        log.error('Middleware caught error on %s [%s]: %s', request.url.path, rid, type(exc).__name__)
        return _error_json(500, 'internal_error', 'An unexpected server error occurred. Please retry.', rid)

    if 'X-Request-ID' not in response.headers:
        response.headers['X-Request-ID'] = rid
    response.headers.setdefault('X-Content-Type-Options', 'nosniff')
    response.headers.setdefault('Referrer-Policy', 'strict-origin-when-cross-origin')
    response.headers.setdefault('Permissions-Policy', 'camera=(self), microphone=(self)')
    response.headers.setdefault('X-Frame-Options', 'DENY')
    if request.url.scheme == 'https' or request.headers.get('x-forwarded-proto') == 'https':
        response.headers.setdefault('Strict-Transport-Security', 'max-age=31536000')
    if 'museum_visitor' not in request.cookies:
        response.set_cookie('museum_visitor', request.state.visitor_session, httponly=True,
                            secure=request.url.scheme == 'https' or request.headers.get('x-forwarded-proto') == 'https',
                            samesite='lax', path='/')

    ctype = response.headers.get('content-type', '')
    if 'text/html' in ctype:
        response.headers.setdefault(
            'Content-Security-Policy',
            "default-src 'self'; img-src 'self' data: blob:; media-src 'self' blob:; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src 'self' https://fonts.gstatic.com; connect-src 'self'; script-src 'self'; object-src 'none'; base-uri 'self'",
        )

    if (
        request.url.path != '/api/chat'
        and not request.url.path.startswith('/api/auth/')
        and 'gzip' in request.headers.get('accept-encoding', '').lower()
        and not response.headers.get('content-encoding')
        and 'text/event-stream' not in ctype
        and not ctype.startswith('image/')
    ):
        body = b''
        async for chunk in response.body_iterator:
            body += chunk
        headers = dict(response.headers)
        if len(body) >= 500:
            compressed = gzip.compress(body)
            headers['content-encoding'] = 'gzip'
            headers['content-length'] = str(len(compressed))
            headers['vary'] = 'Accept-Encoding'
            return Response(content=compressed, status_code=response.status_code, headers=headers, media_type=response.media_type)
        headers['content-length'] = str(len(body))
        return Response(content=body, status_code=response.status_code, headers=headers, media_type=response.media_type)

    return response


@app.get('/media/{folder}/{filename:path}')
async def media_file(folder: str, filename: str, request: Request):
    rid = _req_id(request)
    if folder not in ('images', 'qrs', 'uploads', 'documents') or not filename or '\x00' in filename or '/' in filename or '\\' in filename or '..' in filename:
        return _error_json(400, 'invalid_media_path', 'Invalid media path', rid)
    if filename.startswith('UPL-'):
        ident = filename.split('_')[0].split('.')[0]
        record = await _resolve_artifact(ident)
        if not record:
            raise HTTPException(404, 'Artifact not found')
    base_dir = ((config.DATA / 'documents') if folder == 'uploads' else (config.DATA / folder)).resolve()
    target = (base_dir / filename).resolve()
    if not target.is_relative_to(base_dir):
        return _error_json(400, 'invalid_media_path', 'Invalid media path', rid)
    if target.is_file():
        if folder in ('uploads','documents') and target.suffix.lower() != '.pdf':
            return _error_json(400, 'invalid_media_path', 'Invalid media path', rid)
        return FileResponse(target, headers={'Cache-Control': 'no-store' if filename.startswith('UPL-') else 'public, max-age=86400'}, filename=filename if folder in ('uploads','documents') else None)
    if folder in ('uploads','documents'):
        return _error_json(404, 'file_not_found', 'Uploaded PDF not found', rid)
    if target.suffix.lower() == '.webp':
        for ext in ('.png', '.jpg', '.jpeg'):
            alt = target.with_suffix(ext)
            if alt.is_file():
                return FileResponse(alt, headers={'Cache-Control': 'public, max-age=86400'})
    log.warning('Missing media file %s/%s [%s]; returning placeholder', folder, filename, rid)
    return Response(content=_SVG_PLACEHOLDER, media_type='image/svg+xml', headers={'Cache-Control': 'no-cache'})


class Match(BaseModel):
    payload: str = Field(min_length=1, max_length=4096)
    source: Literal['camera', 'upload', 'paste', 'link'] = 'camera'


class ChatTurn(BaseModel):
    role: Literal['user', 'assistant']
    text: str = Field(max_length=4000)


class Chat(BaseModel):
    artifact_id: str = Field(min_length=1, max_length=100)
    question: str = Field(min_length=1, max_length=2000)
    history: list[ChatTurn] = Field(default_factory=list, max_length=12)
    session_id: str = Field(default='', max_length=100)
    allow_web: bool = True
    language: Literal['en-IN', 'en-US'] = 'en-IN'
    input_mode: Literal['text', 'voice'] = 'text'


class ChatFeedback(BaseModel):
    qa_id: str = Field(min_length=32, max_length=32, pattern=r'^[0-9a-f]{32}$')
    rating: Literal[-1, 1]
    comment: str | None = Field(default=None, max_length=1000)


@app.get('/api/health')
async def health():
    await _sync_catalog()
    idx_err = state.get('index_error')
    llm_st = state.get('llm_state', 'starting')
    overall = 'degraded' if (idx_err or llm_st == 'unavailable') else 'ok'
    readiness = state.get('readiness', {})
    result = {'status': overall, 'artifacts': len(state.get('records', {})), 'uploaded_artifacts': state.get('uploaded_artifacts', 0), 'upload_watcher_running': bool(state.get('upload_task') and not state['upload_task'].done()), 'llm_configured': bool(config.LLM_BASE_URL and config.LLM_MODEL), 'llm_state': llm_st, 'readiness': {**readiness, 'stage_ms': dict(readiness.get('stage_ms', {}))}, 'qa_logging_enabled': config.MYSQL_ENABLED, 'roaming_rag': config.ROAMING_RAG, 'web': web_runtime_config()}
    if os.getenv('DOCKER_CONTAINER') == 'true':
        result['build'] = {'commit': os.getenv('MUSEUM_BUILD_COMMIT', 'unknown'), 'date_utc': os.getenv('MUSEUM_BUILD_DATE', 'unknown')}
    if config.ROAMING_RAG:
        result['web'] = {'provider': 'disabled', 'message': 'Offline roaming RAG is active', 'allow_web_default': False, 'used': False}
    if idx_err:
        result['index_error'] = 'Local search index unavailable; run scripts/doctor.ps1'
    if config.DEBUG_TRACE:
        result.update(warm_in_flight=bool(state.get('warm_task') and not state['warm_task'].done()), last_warmed_id=state['last_warmed'][0] if state.get('last_warmed') else None)
    return result


@app.get('/api/health/deep')
async def deep_health(request: Request):
    principal = getattr(request.state, 'principal', {}) or {}
    if not config.AUTH_ENABLED or principal.get('role') != 'MANAGER':
        _require_local_admin(request)

    timings = {}
    sqlite_started = time.perf_counter()
    try:
        def probe_sqlite():
            db = connect_db(config.DATA / 'museum.db', readonly=True)
            try:
                return int(db.execute('SELECT 1').fetchone()[0]) == 1
            finally:
                db.close()
        sqlite_ok = await asyncio.to_thread(probe_sqlite)
    except Exception:
        sqlite_ok = False
    timings['sqlite_ms'] = round((time.perf_counter() - sqlite_started) * 1000, 2)

    mysql_started = time.perf_counter()
    try:
        mysql_result = await asyncio.to_thread(mysql_db.inspect_mysql)
    except Exception:
        mysql_result = {'enabled': config.MYSQL_ENABLED, 'connected': False, 'schema_version': None, 'last_write_at': None}
    timings['mysql_ms'] = round((time.perf_counter() - mysql_started) * 1000, 2)

    ollama_result = {'configured': bool(config.LLM_BASE_URL and config.LLM_MODEL), 'reachable': False}
    ollama_started = time.perf_counter()
    if config.LLM_BASE_URL and config.LLM_MODEL:
        from urllib.parse import urlsplit
        parsed = urlsplit(config.LLM_BASE_URL)
        if parsed.hostname in {'localhost', '127.0.0.1', '::1'}:
            api_root = config.LLM_BASE_URL.rstrip('/')
            if api_root.endswith('/v1'):
                api_root = api_root[:-3]
            try:
                response = await asyncio.wait_for(state['client'].get(api_root + '/api/tags', timeout=2.0), timeout=2.5)
                ollama_result.update(reachable=response.is_success, status_code=response.status_code)
            except Exception:
                ollama_result['reachable'] = False
        else:
            ollama_result['skipped'] = 'non-local provider; no outbound probe made'
    timings['ollama_ms'] = round((time.perf_counter() - ollama_started) * 1000, 2)

    models = state.get('models')
    readiness = state.get('readiness', {})
    return {
        'sqlite': {'ok': sqlite_ok},
        'mysql': mysql_result,
        'ollama': ollama_result,
        'indexes': {'status': readiness.get('indexes'), 'count': len(getattr(models, 'indexes', {})) if models else 0},
        'readiness': readiness,
        'timings_ms': timings,
    }


@app.post('/api/feedback', status_code=202)
async def submit_feedback(body: ChatFeedback):
    logger = state.get('qa_logger')
    if logger is not None:
        try:
            logger.enqueue_feedback(body.qa_id, body.rating, body.comment)
        except Exception:
            log.warning('Anonymous feedback could not be queued; chat remains available')
    return {'accepted': True}


@app.get('/api/voice/config')
async def voice_config():
    mode = config.STT_BACKEND if config.STT_BACKEND in ('auto', 'browser', 'server') else 'browser'
    return {'stt_backend': mode, 'server_available': mode != 'browser' and stt.available(), 'languages': ['en-IN', 'en-US']}


@app.post('/api/stt')
async def speech_to_text(request: Request):
    if config.STT_BACKEND not in ('auto', 'server'):
        raise HTTPException(404, 'Server speech recognition is disabled')
    if not stt.available():
        raise HTTPException(503, 'Local speech recognition is unavailable')
    host = _client_ip(request)
    now = time.monotonic()
    queue = stt_limits[host]
    while queue and queue[0] < now - 60:
        queue.popleft()
    if len(queue) >= 10:
        raise HTTPException(429, 'Too many speech requests; try again shortly')
    queue.append(now)
    if state.get('chat_active'):
        raise HTTPException(409, 'Wait for the current answer before transcribing')
    mime = request.headers.get('content-type', '').split(';')[0].strip().lower()
    if mime not in {'audio/webm', 'audio/ogg', 'audio/wav', 'audio/x-wav', 'audio/wave', 'audio/mp4', 'audio/mpeg'}:
        raise HTTPException(415, 'Unsupported audio format')
    try:
        length = int(request.headers.get('content-length', '0'))
    except ValueError:
        raise HTTPException(400, 'Invalid audio length')
    if length < 0 or length > stt.MAX_BYTES:
        raise HTTPException(413, 'Audio must be 2 MB or smaller')
    data = bytearray()
    try:
        async for chunk in request.stream():
            data.extend(chunk)
            if len(data) > stt.MAX_BYTES:
                raise HTTPException(413, 'Audio must be 2 MB or smaller')
        if not data:
            raise HTTPException(400, 'Empty audio')
        try:
            return await asyncio.to_thread(stt.transcribe, data)
        except stt.AudioTooLong:
            raise HTTPException(413, 'Audio must be 15 seconds or shorter')
        except stt.VoiceBusy:
            raise HTTPException(429, 'Speech recognition is busy')
        except stt.VoiceUnavailable:
            raise HTTPException(503, 'Local speech recognition is unavailable')
        except stt.VoiceError as exc:
            raise HTTPException(422, str(exc))
    finally:
        data.clear()


@app.get('/api/metrics')
async def metrics(request: Request):
    if not access.enabled():
        _require_local_admin(request)
    await _sync_catalog()
    data = state.get('metrics', {}).copy()
    data.update(artifacts=len(state.get('records', {})), uploaded_artifacts=state.get('uploaded_artifacts', 0))
    eligible = data.get('cache_eligible', 0)
    data['cache_hit_rate'] = data.get('cache_hits', 0) / eligible if eligible else None
    return data


@app.get('/api/trace/{request_id}')
async def get_trace(request_id: str, request: Request):
    if not access.enabled():
        _require_local_admin(request)
    if not config.DEBUG:
        raise HTTPException(404, 'Not found')
    result = await asyncio.to_thread(find_trace, config.DATA, request_id)
    if result is None:
        raise HTTPException(404, 'Not found')
    return result


@app.post('/api/match')
async def match_qr(body: Match, request: Request):
    if '\x00' in body.payload:
        raise HTTPException(422, 'Invalid QR payload')
    await _sync_catalog()
    ident = match(body.payload, state['index'])
    if not ident:
        ident = extract_artifact_candidate(body.payload)
    if not ident:
        acc = extract_accession_candidate(body.payload)
        if acc:
            hits = []
            for rec_id, rec in state['records'].items():
                try:
                    rec_acc = json.loads(rec.get('details') or '{}').get('Accession number')
                except ValueError:
                    rec_acc = None
                if rec_acc and rec_acc.strip().casefold() == acc.strip().casefold():
                    hits.append(rec_id)
            if len(hits) == 1:
                ident = hits[0]
    if ident:
        record = await _resolve_artifact(ident)
        if not record:
            ident = None
    if not ident:
        raise HTTPException(404, 'QR code not found in the museum records')
    _record_scan(ident, request, body.source)
    return {'artifact_id': ident}


def _record_scan(ident, request, source):
    logger = state.get('qa_logger')
    if logger is None:
        return
    try:
        who = getattr(request.state, 'principal', {}) or {}
        logger.enqueue_scan(ident, request.state.visitor_session, source,
                            user_id=who.get('id'), role=who.get('role', 'AUDIENCE'),
                            session_salt=state.get('qa_session_salt') or config.MYSQL_SESSION_SALT)
    except Exception:
        log.warning('Scan analytics could not be queued')


def _invalidate_artifact_cache(ident: str):
    with state['cache_lock']:
        for key in list(state['cache']):
            entry = state['cache'].get(key)
            used_other = False
            if isinstance(entry, dict):
                used_other = any(isinstance(c, dict) and c.get('artifact_id') == ident for c in (entry.get('chunks') or []))
                if not used_other and isinstance(entry.get('context'), str) and f'[artifact {ident} ' in entry['context']:
                    used_other = True
            if (isinstance(key, tuple) and key[0] == ident) or used_other:
                del state['cache'][key]


async def _register_uploaded(ident: str, sync_mysql: bool = True):
    """Publish a committed upload to the in-memory paths used by match, collection, roam, and chat."""
    import faiss
    db = connect_db(config.DATA / 'museum.db', readonly=True)
    db.row_factory = sqlite3.Row
    try:
        record = db.execute('SELECT * FROM artifacts WHERE id=?', (ident,)).fetchone()
        if record is None:
            raise RuntimeError('Committed upload is missing its artifact row')
        record = dict(record)
        if not published(record):
            _remove_uploaded(ident)
            return
        chunks = [dict(row) for row in db.execute('SELECT * FROM chunks WHERE artifact_id=? ORDER BY rowid', (ident,))]
        spans = defaultdict(list)
        for row in db.execute('SELECT * FROM evidence_spans WHERE artifact_id=? ORDER BY sentence_index', (ident,)):
            ref = dict(row)
            ref['kind'] = 'span'
            spans[ref['parent_id']].append(ref)
        init_registry(db)
    finally:
        db.close()
    manifest = json.loads((config.DATA / 'vectors' / 'manifest.json').read_text(encoding='utf8'))
    index = faiss.read_index(str(config.DATA / 'vectors' / f'{ident}.faiss'))
    if index.ntotal != len(chunks) + 1 or ident not in manifest:
        raise RuntimeError('Committed upload has incomplete vectors')
    if manifest[ident].get('hash') != record['hash'] or manifest[ident].get('details_hash') != hashlib.sha256(record['details'].encode()).hexdigest():
        raise RuntimeError('Committed upload has stale vectors')
    models = state['models']
    if models is not None:
        models.indexes[ident] = index
        models.manifest[ident] = manifest[ident]
        if not hasattr(models, 'corpora'):
            models.corpora = {}
        models.corpora[ident] = json.loads((config.DATA / 'vectors' / f'{ident}.bm25.json').read_text(encoding='utf8'))
    state['chunks'][ident] = chunks
    state['spans'].update(spans)
    state['index'][record['normalized']] = ident
    state['index'][normalize(ident)] = ident
    state['index'][normalize(f'/artifact/{ident}')] = ident
    state['index'][normalize(f'/e/{ident}')] = ident
    if config.UPLOAD_QR_BASE_URL:
        state['index'][normalize(f'{config.UPLOAD_QR_BASE_URL}/artifact/{ident}')] = ident
        state['qr_urls'].add(normalize(f'{config.UPLOAD_QR_BASE_URL}/artifact/{ident}'))
    state['qr_urls'].add(normalize(record['payload']))
    _invalidate_artifact_cache(ident)
    state['records'][ident] = record
    state['uploaded_artifacts'] = sum(x.startswith('UPL-') for x in state['records'])
    state.get('preparing', set()).discard(ident)
    if sync_mysql and config.MYSQL_ENABLED:
        async def catalog_update():
            try:
                await asyncio.to_thread(dashboard.sync_catalog, {ident: record})
            except Exception:
                log.warning('Dashboard artifact catalog update delayed')
        asyncio.create_task(catalog_update())


def _remove_uploaded(ident):
    state['records'].pop(ident, None)
    state['index'] = {key: value for key, value in state['index'].items() if value != ident}
    state['chunks'].pop(ident, None)
    for key in [k for k in state.get('spans', {}) if str(k).startswith(f'{ident}#') or any(s.get('artifact_id') == ident for s in (state['spans'][k] or []))]:
        state['spans'].pop(key, None)
    models = state.get('models')
    if models is not None:
        models.indexes.pop(ident, None)
        models.manifest.pop(ident, None)
        if hasattr(models, 'corpora'):
            models.corpora.pop(ident, None)
    _invalidate_artifact_cache(ident)
    state['uploaded_artifacts'] = sum(x.startswith('UPL-') for x in state['records'])


async def _resolve_artifact(ident):
    record = state['records'].get(ident)
    if record and record.get('source', 'original') == 'original':
        return record
    if not ident.startswith('UPL-'):
        return record
    if ident in state.get('preparing', set()):
        raise HTTPException(409, 'This artifact is still being prepared. Please try again in a moment.')
    db = connect_db(config.DATA / 'museum.db', readonly=True)
    db.row_factory = sqlite3.Row
    try:
        row = db.execute('SELECT * FROM artifacts WHERE id=?', (ident,)).fetchone()
        current = dict(row) if row else None
    finally:
        db.close()
    if current is None:
        _remove_uploaded(ident)
        return None
    if current['publication'] == 'pending' and not current['deleted_at']:
        raise HTTPException(409, 'This artifact is awaiting museum approval. Please try again later.')
    if not published(current):
        _remove_uploaded(ident)
        raise HTTPException(404, 'This artifact is not currently available.')
    models = state.get('models')
    has_faiss = (config.DATA / 'vectors' / f'{ident}.faiss').is_file()
    index_missing = has_faiss and models is not None and ident not in getattr(models, 'indexes', {})
    if record is None or ident not in state.get('chunks', {}) or index_missing:
        await _register_uploaded(ident)
    return state['records'].get(ident)


async def _sync_catalog():
    db = connect_db(config.DATA / 'museum.db', readonly=True)
    try:
        rows = list(db.execute("SELECT id FROM artifacts WHERE source='uploaded' AND "+PUBLIC_SQL))
    finally:
        db.close()
    visible = {row[0] for row in rows}
    for ident in list(state['records']):
        if ident.startswith('UPL-') and ident not in visible:
            _remove_uploaded(ident)
    models = state.get('models')
    for ident in visible:
        has_faiss = (config.DATA / 'vectors' / f'{ident}.faiss').is_file()
        missing_in_state = ident not in state['records'] or ident not in state.get('chunks', {})
        missing_in_models = has_faiss and models is not None and ident not in getattr(models, 'indexes', {})
        if missing_in_state or missing_in_models:
            await _register_uploaded(ident)


async def _apply_catalog_transition(ident: str, action: str):
    """Synchronize SQLite publication change into memory, caches, and MySQL immediately."""
    lock = state.get('catalog_lock')
    if lock is None:
        lock = asyncio.Lock()
        state['catalog_lock'] = lock
    async with lock:
        if action in ('approve', 'restore'):
            state.get('preparing', set()).discard(ident)
            await _register_uploaded(ident, sync_mysql=False)
            await _sync_catalog()
            if config.MYSQL_ENABLED and ident in state['records']:
                try:
                    await asyncio.to_thread(dashboard.sync_catalog, {ident: state['records'][ident]})
                except Exception:
                    log.warning('Dashboard artifact catalog update delayed')
        elif action in ('unpublish', 'delete'):
            _remove_uploaded(ident)
            await _sync_catalog()
            if config.MYSQL_ENABLED:
                try:
                    await asyncio.to_thread(dashboard.remove_catalog, ident)
                except Exception:
                    log.warning('Dashboard artifact catalog removal delayed')


@app.get('/api/artifacts')
async def browse_artifacts(search: str = '', offset: int = 0, limit: int = 24):
    if len(search) > 200 or offset < 0 or not 1 <= limit <= 100:
        raise HTTPException(422, 'Invalid collection search')
    await _sync_catalog()
    rows = [r for r in state['records'].values() if search.casefold() in (r['id']+' '+r['title']).casefold()]
    rows.sort(key=lambda r: (r.get('uploaded_at') or 0, r['id']), reverse=True)
    return {'total': len(rows), 'items': [{'id': r['id'], 'name': r['title'], 'source': r['source'], 'uploaded_at': r.get('uploaded_at'), 'image_url': '/media/images/'+r['id']+'.webp'} for r in rows[offset:offset+limit]]}


def _upload_guard(request, count):
    if not config.UPLOAD_ENABLED:
        raise HTTPException(404, 'Document uploads are disabled')
    if state.get('models') is None or state.get('index_error'):
        message = 'Local search models are warming up. Please retry shortly.' if state.get('readiness', {}).get('models') == 'warming' else 'Local search model is unavailable.'
        raise HTTPException(503, message)
    if not 1 <= count <= 10:
        raise HTTPException(422, 'Upload between 1 and 10 PDFs at a time')
    expected_max = count * (config.UPLOAD_MAX_MB * 1024 * 1024 + 8192)
    if request.headers.get('content-length', '').isdigit() and int(request.headers['content-length']) > expected_max:
        raise HTTPException(413, 'Upload request is too large')
    host = _client_ip(request)
    queue = upload_limits[host]
    now = time.monotonic()
    while queue and queue[0] < now - 3600:
        queue.popleft()
    if len(queue) + count > config.UPLOAD_RATE_LIMIT_PER_HOUR or sum(t > now - 60 for t in queue) + count > 10:
        raise HTTPException(429, 'Too many document uploads; please try again later')
    queue.extend([now] * count)


async def _process_upload(file, progress=None, override_near=False, actor=None):
    from ingest.runtime import folders, safe_name
    from backend.agents.doc_intake import process_document
    staging = folders(config.DATA) / 'processing'
    filename = safe_name(file.filename or 'document.pdf')
    staged = staging / f'{uuid.uuid4().hex}_{filename}'
    staged_temp = staged.with_name(staged.name + '.part')
    upload_started = time.perf_counter()
    result = None
    loop = asyncio.get_running_loop()
    prepared = []
    def observed(phase, ident=None):
        def update():
            if phase == 'indexing' and ident:
                state['preparing'].add(ident)
                prepared.append(ident)
            if progress:
                progress(phase, ident)
        if not loop.is_closed():
            loop.call_soon_threadsafe(update)
    try:
        content = await file.read(config.UPLOAD_MAX_MB * 1024 * 1024 + 1)
        if len(content) > config.UPLOAD_MAX_MB * 1024 * 1024:
            result = {'filename': filename, 'status': 'rejected', 'outcome': 'REJECTED', 'artifact_id': None,
                      'reason': f'PDF exceeds {config.UPLOAD_MAX_MB} MB'}
            return result
        staged_temp.write_bytes(content)
        staged_temp.replace(staged)
        result = await asyncio.to_thread(process_document, staged, data=config.DATA, embed=state['models'].embed,
                                         original_name=filename, progress=observed, override_near=override_near)
        result['filename'] = filename
        if result.get('artifact_id'):
            await _register_uploaded(result['artifact_id'])
        return result
    except Exception:
        log.exception('Upload processing failed')
        result = {'filename': filename, 'status': 'rejected', 'outcome': 'REJECTED', 'artifact_id': None,
                  'reason': 'The document could not be processed. Please try again.'}
        return result
    finally:
        if result is not None and state.get('qa_logger') is not None:
            try:
                result.setdefault('duration_ms', round((time.perf_counter() - upload_started) * 1000, 3))
                state['qa_logger'].enqueue_upload({**result, 'user_id': (actor or {}).get('id'),
                                                     'role': (actor or {}).get('role')})
            except Exception:
                log.warning('Anonymous upload logging failed; upload remains available')
        if result is not None and actor and actor.get('id'):
            try:
                await asyncio.to_thread(access.audit, 'upload', result.get('artifact_id') or filename,
                                        result.get('status', 'unknown'), actor,
                                        {'outcome': result.get('outcome') or result.get('status')})
            except Exception:
                log.warning('Upload audit could not be written')
        for ident in prepared:
            state['preparing'].discard(ident)
        staged.unlink(missing_ok=True)
        staged_temp.unlink(missing_ok=True)
        await file.close()


@app.post('/api/upload')
async def upload_documents(request: Request, files: list[UploadFile] = File(...), override_near: bool = Form(False)):
    _upload_guard(request, len(files))
    if override_near:
        _require_local_admin(request)
    return {'results': [await _process_upload(file, override_near=override_near,
                        actor=getattr(request.state, 'principal', None)) for file in files]}


@app.post('/api/upload-events')
async def upload_documents_events(request: Request, files: list[UploadFile] = File(...), override_near: bool = Form(False)):
    _upload_guard(request, len(files))
    if override_near:
        _require_local_admin(request)
    async def stream():
        for index, file in enumerate(files):
            updates = asyncio.Queue()
            task = asyncio.create_task(_process_upload(file, lambda phase, ident: updates.put_nowait((phase, ident)),
                                                       override_near, getattr(request.state, 'principal', None)))
            try:
                while not task.done() or not updates.empty():
                    try:
                        phase, ident = await asyncio.wait_for(updates.get(), .1)
                        yield event('status', {'branch': 'uploading', 'index': index, 'filename': file.filename,
                                               'phase': phase, 'artifact_id': ident})
                    except asyncio.TimeoutError:
                        continue
                yield event('report', {'index': index, **(await task)})
            finally:
                if not task.done():
                    task.add_done_callback(lambda completed: completed.exception() if not completed.cancelled() else None)
    return StreamingResponse(stream(), media_type='text/event-stream',
                             headers={'Cache-Control':'no-cache','X-Accel-Buffering':'no','X-Request-ID':_req_id(request)})


@app.post('/api/upload-and-ask')
async def upload_and_ask(request: Request, file: UploadFile = File(...), question: str = Form(...), allow_web: bool = Form(False)):
    if not question.strip() or len(question) > 2000 or '\x00' in question:
        raise HTTPException(422, 'Enter a question of 1 to 2000 characters')
    _upload_guard(request, 1)
    async def stream():
        updates = asyncio.Queue()
        task = asyncio.create_task(_process_upload(file, lambda phase, ident: updates.put_nowait((phase, ident)),
                                                   actor=getattr(request.state, 'principal', None)))
        try:
            while not task.done() or not updates.empty():
                try:
                    phase, ident = await asyncio.wait_for(updates.get(), .1)
                    yield event('status', {'branch': 'uploading', 'phase': phase, 'artifact_id': ident})
                except asyncio.TimeoutError:
                    continue
            result = await task
            phase = 'pending_approval' if result.get('publication') == 'pending' else 'duplicate' if result['status']=='duplicate' else 'ready'
            yield event('status', {**result, 'phase': phase})
            if not result.get('artifact_id') or result.get('publication') != 'published':
                yield event('error', {'message': 'This artifact is awaiting approval.' if result.get('publication')=='pending' else result.get('reason') or 'This artifact is not publicly available.'})
                return
            response = await chat(Chat(artifact_id=result['artifact_id'], question=question, allow_web=allow_web), request)
            async for block in response.body_iterator:
                yield block
        finally:
            if not task.done():
                # The ingestion transaction may finish after the client leaves.
                task.add_done_callback(lambda completed: completed.exception() if not completed.cancelled() else None)
    return StreamingResponse(stream(), media_type='text/event-stream', headers={'Cache-Control':'no-cache','X-Accel-Buffering':'no','X-Request-ID':_req_id(request)})


@app.post('/api/decode-qr')
async def decode(file: UploadFile = File(...)):
    if file.content_type not in {'image/png', 'image/jpeg', 'image/webp', 'image/gif', 'image/bmp'}:
        raise HTTPException(415, 'Please upload an image')
    data = await file.read(8 * 1024 * 1024 + 1)
    if not data:
        raise HTTPException(400, 'Uploaded image is empty')
    if len(data) > 8 * 1024 * 1024:
        raise HTTPException(413, 'Image must be 8 MB or smaller')
    try:
        payload = await asyncio.to_thread(decode_image, data)
    except Exception:
        raise HTTPException(400, 'Could not read image')
    if not payload:
        raise HTTPException(422, 'No QR code found in image')
    return {'payload': payload}


@app.get('/api/artifacts/{ident}')
async def artifact(ident: str, request: Request, via: str | None = Query(None)):
    if '\x00' in ident:
        raise HTTPException(400, 'Invalid artifact ID')
    r = await _resolve_artifact(ident)
    if not r:
        raise HTTPException(404, 'Artifact not found')
    if via != 'scan':
        _record_scan(ident, request, 'link')
    return {
        'id': ident, 'name': r['title'], 'details': json.loads(r['details']), 'summary': r['summary'],
        'suggested_questions': json.loads(r['questions']), 'image_url': f'/media/images/{ident}.webp',
        'qr_url': f'/media/qrs/{ident}.png', 'confidence': r['confidence'],
        'source': r.get('source', 'original'), 'uploaded_at': r.get('uploaded_at'),
        'pdf_url': f'/media/documents/{r["pdf"]}',
    }


@app.post('/api/artifacts/{ident}/warm', status_code=202)
async def warm_artifact(ident: str):
    r = await _resolve_artifact(ident)
    if not r:
        raise HTTPException(404, 'Artifact not found')
    if not config.LLM_BASE_URL or not config.LLM_MODEL:
        return {'status': 'not configured'}
    if state['chat_active'] or (state['warm_task'] and not state['warm_task'].done()):
        return {'status': 'busy'}
    if state['last_warmed'] and state['last_warmed'][0] == ident and time.monotonic() - state['last_warmed'][1] < 60:
        return {'status': 'already warm'}

    async def run_warm():
        try:
            await warm_prefix(state['client'], artifact_prefix(r))
            state['last_warmed'] = (ident, time.monotonic())
        except (ProviderError, ValueError):
            log.info('Artifact prefix warm-up failed')

    state['warm_task'] = asyncio.create_task(run_warm())
    return {'status': 'scheduled'}


def event(kind, data):
    return f'event: {kind}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n'


class ResponseIntegrityError(ProviderError):
    pass


def post_generation_check(stats, answer):
    """Provider evidence is required; an attempted request alone is not enough."""
    usage = stats.get('usage') or {}
    native = stats.get('native_timing')
    output_positive = (isinstance(native.get('eval_count'), int) and native['eval_count'] > 0) if isinstance(native, dict) else (isinstance(usage.get('completion_tokens'), int) and usage['completion_tokens'] > 0)
    checks = [
        {'name': 'llm_called', 'ok': stats.get('generation_calls', 0) > 0},
        {'name': 'model_matches_config', 'ok': stats.get('response_model') == config.LLM_MODEL},
        {'name': 'output_tokens_positive', 'ok': output_positive},
        {'name': 'answer_valid', 'ok': bool(answer.strip()) and not bool(re.match(r'^\s*(?:error\b|internal server error\b|the language model (?:is unavailable|timed out|returned an error))', answer, re.I))},
    ]
    return checks


def _cache_get(key):
    with state['cache_lock']:
        val = state['cache'].get(key)
        if val is not None and hasattr(state['cache'], 'move_to_end'):
            state['cache'].move_to_end(key)
        return copy.deepcopy(val) if val is not None else None


def _cache_set(key, value):
    with state['cache_lock']:
        cache = state['cache']
        cache[key] = value
        if hasattr(cache, 'move_to_end'):
            cache.move_to_end(key)
        while len(cache) > 512:
            if hasattr(cache, 'popitem'):
                cache.popitem(last=False)
            else:
                cache.pop(next(iter(cache)))


@app.post('/api/chat')
async def chat(body: Chat, request: Request):
    rid = _req_id(request)
    if not body.session_id:
        body.session_id = request.state.visitor_session
    if '\x00' in body.artifact_id or '\x00' in body.question or '\x00' in body.session_id or any('\x00' in t.text for t in body.history):
        raise HTTPException(422, 'Invalid null byte in input')
    if not body.question.strip():
        raise HTTPException(422, 'Question cannot be empty')
    try:
        await _resolve_artifact(body.artifact_id)
    except HTTPException as exc:
        if exc.status_code != 409:
            raise
        message = exc.detail
        async def preparing():
            yield event('status', {'branch':'preparing','message':message})
            yield event('error', {'message':message})
        return StreamingResponse(preparing(), media_type='text/event-stream')

    trace = PipelineTrace(body.artifact_id)
    trace.data['request_id'] = rid
    web_status = web_runtime_config()
    trace.data['web'].update(provider=web_status['provider'], provider_message=web_status['message'])
    if config.ROAMING_RAG:
        trace.data['web'].update(provider='disabled', provider_message='Offline roaming RAG is active', blocked_reason='roaming_offline')
    elif not config.ENABLE_WEB_FALLBACK:
        trace.data['web']['blocked_reason'] = 'feature_disabled'
    elif not body.allow_web:
        trace.data['web']['blocked_reason'] = 'visitor_disabled'
    if body.artifact_id not in state['records']:
        trace.data['path'] = 'refusal_no_llm'
        trace.data['integrity'] = {'passed': False, 'checks': [{'name': 'artifact_exists', 'ok': False}]}
        try:
            append_trace(config.DATA, trace)
        except OSError:
            log.error('Could not persist pipeline trace')
        raise HTTPException(404, 'Artifact not found', headers={'X-Request-ID': rid})

    if state.get('index_error') and config.ENABLE_LOCAL_MODELS:
        raise HTTPException(503, state['index_error'])

    readiness = state.get('readiness', {})
    if config.ENABLE_LOCAL_MODELS and (
        readiness.get('models') == 'warming' or readiness.get('ollama') == 'warming'
    ):
        message = 'The local guide is warming up. Please retry in a moment.'
        async def warming():
            yield event('status', {'branch': 'warming', 'message': message, 'request_id': rid})
            yield event('error', {'message': message})
        return StreamingResponse(warming(), media_type='text/event-stream')

    state['last_warmed'] = None
    state['chat_active'] += 1

    async def generate():
        t = trace.data
        r = state.get('records', {}).get(body.artifact_id, {})
        answer = ''
        stats = {'llm_calls': 0}
        context_token = request_stats.set(stats)
        started = time.perf_counter()
        state['metrics']['chat_requests'] += 1
        error = False
        disconnected = False
        llm_slot_held = False
        ticket = object()
        result = None
        original_branch = None
        corrective = 'none'
        retrieval_ms = 0
        context = ''
        pages = []
        cache_key = None
        off_topic = False
        web_docs = []
        web_failure = None
        final_scores = None
        targeted_field_answer = None
        qa_logged = False

        def mark_first():
            if 'ttft_ms' not in stats:
                stats['ttft_ms'] = round((time.perf_counter() - started) * 1000, 2)

        async def score_with_timing(*args):
            scored = await asyncio.to_thread(score_answer, *args)
            elapsed = scored.get('scoring_ms', 0.0)
            t['scoring_ms'] = round(t.get('scoring_ms', 0.0) + elapsed, 3)
            scored['scoring_ms'] = t['scoring_ms']
            return scored

        def queue_qa_log(scores=None, is_error=False):
            nonlocal qa_logged
            logger = state.get('qa_logger')
            if qa_logged or logger is None:
                return None
            qa_logged = True
            try:
                usage = stats.get('usage') or {}
                t['llm'].update(used=stats['llm_calls'] > 0,
                                model=stats.get('response_model') or (stats['fast_responses'][-1]['model'] if stats.get('fast_responses') else None),
                                prompt_tokens=usage.get('prompt_tokens'), output_tokens=usage.get('completion_tokens'))
                t['ttft_ms'] = stats.get('ttft_ms')
                t['retrieval_ms'] = round(retrieval_ms, 2)
                record, sources = build_qa_record(
                    body=body, trace=trace, answer='' if is_error else answer, scores=scores,
                    artifact_source=r.get('source', 'original'), retrieval_ms=round(retrieval_ms, 2),
                    ttft_ms=stats.get('ttft_ms'), total_ms=round((time.perf_counter() - started) * 1000, 2),
                    error=is_error, session_salt=state.get('qa_session_salt') or config.MYSQL_SESSION_SALT or uuid.uuid4().hex,
                    user_id=(getattr(request.state, 'principal', {}) or {}).get('id'),
                    role=(getattr(request.state, 'principal', {}) or {}).get('role', 'AUDIENCE'),
                )
                return logger.enqueue_qa(record, sources)
            except Exception:
                log.warning('Anonymous Q&A logging failed; chat remains available')
                return None

        def status(branch, source_pages, **extra):
            if 'status_ms' not in stats:
                stats['status_ms'] = round((time.perf_counter() - started) * 1000, 2)
            return event('status', {'branch': branch, 'pages': source_pages, 'request_id': t['request_id'], **extra})

        def static_integrity():
            t['integrity'] = {'passed': True, 'checks': [{'name': 'no_generation_required', 'ok': True}]}

        async def acquire_llm_slot(pages_list):
            nonlocal llm_slot_held
            gate = state.get('llm_gate')
            if gate is None:
                return True
            async with gate['cond']:
                if gate['active'] < config.MAX_CONCURRENT_LLM and not gate['queue']:
                    gate['active'] += 1
                    llm_slot_held = True
                    return True
                if len(gate['queue']) >= config.MAX_LLM_QUEUE:
                    return False
                gate['queue'].append(ticket)
                pos = len(gate['queue'])
            return pos

        async def wait_for_llm_slot():
            nonlocal llm_slot_held
            gate = state['llm_gate']
            try:
                async with gate['cond']:
                    deadline = time.monotonic() + 45.0
                    while not (gate['active'] < config.MAX_CONCURRENT_LLM and gate['queue'] and gate['queue'][0] is ticket):
                        if await request.is_disconnected():
                            raise asyncio.CancelledError()
                        rem = deadline - time.monotonic()
                        if rem <= 0:
                            raise ProviderError('The guide is busy with other visitors. Please retry shortly.')
                        try:
                            await asyncio.wait_for(gate['cond'].wait(), timeout=min(rem, 1.0))
                        except asyncio.TimeoutError:
                            pass
                    gate['queue'].popleft()
                    gate['active'] += 1
                    llm_slot_held = True
            except BaseException:
                async with gate['cond']:
                    try:
                        gate['queue'].remove(ticket)
                    except ValueError:
                        pass
                    gate['cond'].notify_all()
                raise

        try:
            question = ' '.join(body.question.split())
            visitor_question = question
            r = state['records'][body.artifact_id]
            from urllib.parse import urlsplit
            local_llm = urlsplit(config.LLM_BASE_URL).hostname in {'localhost', '127.0.0.1', '::1'}
            configured = bool(config.LLM_BASE_URL and config.LLM_MODEL and (not config.ROAMING_RAG or local_llm))
            if config.ROAMING_RAG and not local_llm:
                log.warning('Offline roaming blocked a non-local language model endpoint')
            followup = bool(body.history and re.search(r'\b(it|its|they|them|their|this|that|these|those|he|she|his|her)\b', question, re.I))
            mentioned_ids = {x.upper() for x in re.findall(r'\b(?:CMA|WAM|UPL)-\d+\b', question, re.I)}
            foreign_ids = {x for x in mentioned_ids if x in state['records'] and x != body.artifact_id}
            if not foreign_ids:
                lower = question.casefold()
                foreign_ids = {ident for ident, record in state['records'].items() if ident != body.artifact_id and record['title'] != r['title'] and len(record['title']) >= 12 and record['title'].casefold() in lower}
            details = json.loads(r['details'])
            exact = structured_answer(question, details) if not foreign_ids else None
            if foreign_ids and not config.ROAMING_RAG:
                original_branch = 'INCORRECT'
                t['path'] = 'refusal_no_llm'
                static_integrity()
                answer = "I can only answer about the scanned artifact. Please scan the other object's QR code to ask about it."
                yield status(original_branch, [])
                mark_first()
                yield event('token', answer)
                yield event('sources', [])
            elif exact:
                original_branch = 'structured_fast_path'
                t['path'] = 'structured_fast_path'
                t['source'] = 'structured record'
                static_integrity()
                pages = [1]
                answer = exact
                yield status(original_branch, pages)
                mark_first()
                yield event('token', answer)
                yield event('sources', pages)
                context = chunks_context(details)
            else:
                if await request.is_disconnected():
                    disconnected = True
                    return
                if followup:
                    previous = next((x.text for x in reversed(body.history[-8:]) if x.role == 'user'), '')
                    if previous:
                        question = question + ' ' + previous[:300]
                chunks = [{'page': 1, 'text': r['title'] + '. ' + ' '.join(f'{k}: {v}.' for k, v in details.items()), 'section': 'details'}] + state['chunks'][body.artifact_id]
                retrieval_started = time.perf_counter()
                result = await asyncio.to_thread(plan, question, chunks, state['models'], body.artifact_id, trace)
                retrieval_ms = (time.perf_counter() - retrieval_started) * 1000
                if await request.is_disconnected():
                    disconnected = True
                    return
                original_branch = result['branch']
                if foreign_ids and config.ROAMING_RAG:
                    original_branch = result['branch'] = 'INCORRECT'
                t['initial_crag_label'] = original_branch
                budget = config.BROAD_CONTEXT_BUDGET if is_broad(question) else config.CONTEXT_BUDGET
                context, pages, selected = select_verified_context(body.artifact_id, question, result['ranked'], budget, trace, state['spans'])
                yield status(original_branch, pages if original_branch != 'INCORRECT' else [], tentative=original_branch != 'CORRECT')
                off_topic = bool(OFF_TOPIC.search(visitor_question))
                if config.ROAMING_RAG and configured and not off_topic and original_branch in ('INCORRECT', 'AMBIGUOUS'):
                    yield status('roaming_local', [], message='Checking other museum records...')
                    roamed = await asyncio.to_thread(roam, visitor_question, body.artifact_id, state['records'],
                                                     state['chunks'], state['models'], trace, state['spans'], budget)
                    if roamed['selected'] and roamed['score'] >= config.T_LOW:
                        context, selected, pages = roamed['context'], roamed['selected'], []
                        result['score'] = roamed['score']
                        result['branch'] = 'CORRECT' if roamed['score'] >= config.T_HIGH else 'AMBIGUOUS'
                        if len(foreign_ids) == 1:
                            target_id = next(iter(foreign_ids))
                            target_record = state['records'][target_id]
                            target_details = json.loads(target_record['details'])
                            field_result = referenced_structured_answer(
                                visitor_question, target_id, target_record['title'], target_details)
                            if field_result and all(ref['artifact_id'] == target_id for ref in selected):
                                field_answer, field_names = field_result
                                normalized_evidence = ' ' + re.sub(
                                    r'\W+', ' ', ' '.join(ref['text'] for ref in selected).casefold()).strip() + ' '
                                if all((' ' + re.sub(r'\W+', ' ', str(target_details[name]).casefold()).strip() + ' ')
                                       in normalized_evidence for name in field_names):
                                    targeted_field_answer = (field_answer, field_names)
                web_eligible = (not config.ROAMING_RAG and configured and config.ENABLE_WEB_FALLBACK and body.allow_web and not off_topic and original_branch in ('INCORRECT', 'AMBIGUOUS') and on_topic(visitor_question, r) and t['vector_db']['queried'] and bool(t['vector_db']['hits']))
                if web_eligible:
                    context, pages, selected = select_verified_context(body.artifact_id, question, result['ranked'], max(50, budget // 3), trace, state['spans'])
                    web_budget = max(50, budget - token_count(context) - 60)
                    if original_branch == 'INCORRECT':
                        rewritten = re.sub(r'^(?:please\s+|could you\s+|can you\s+)', '', visitor_question, flags=re.I).strip()
                        rewritten = r['title'] + ' ' + rewritten
                        retry = await asyncio.to_thread(plan, rewritten, chunks, state['models'], body.artifact_id, None)
                        if retry['branch'] == 'CORRECT':
                            result = retry
                            context, pages, selected = select_verified_context(body.artifact_id, question, result['ranked'], budget, trace, state['spans'])
                            web_eligible = False
                        else:
                            tier2 = await asyncio.to_thread(tier2_plan, visitor_question, chunks, state['models'], trace)
                            t['tier2_reranker_scores'] = tier2.get('tier2_reranker_scores', [])
                            if tier2['branch'] == 'CORRECT':
                                result = tier2
                                context, pages, selected = select_verified_context(body.artifact_id, question, result['ranked'], max(50, budget // 3), trace, state['spans'])
                                web_eligible = False
                    if web_eligible:
                        rewritten = locals().get('rewritten', visitor_question)
                        yield status('searching_web', pages, message='Searching the web...')
                        if original_branch == 'AMBIGUOUS':
                            try:
                                web_result, tier2 = await asyncio.wait_for(asyncio.gather(search_web(r, rewritten, body.artifact_id, t['request_id'], state['models'], budget=web_budget, blocked_urls=state['qr_urls']), asyncio.to_thread(tier2_plan, visitor_question, chunks, state['models'], trace)), timeout=web_search_budget_s())
                            except asyncio.TimeoutError:
                                web_result = {'status': 'web_unreachable', 'provider': web_runtime_config()['provider'], 'provider_calls': None, 'provider_attempts': []}
                                tier2 = {'branch': 'AMBIGUOUS', 'ranked': []}
                            t['tier2_reranker_scores'] = tier2.get('tier2_reranker_scores', [])
                            if tier2['branch'] == 'CORRECT':
                                result = tier2
                                context, pages, selected = select_verified_context(body.artifact_id, question, result['ranked'], max(50, budget // 3), trace, state['spans'])
                        else:
                            web_result = await search_web(r, rewritten, body.artifact_id, t['request_id'], state['models'], budget=web_budget, blocked_urls=state['qr_urls'])
                        if web_result.get('status') == 'ok':
                            web_docs = web_result['passages']
                            urls = list(dict.fromkeys(x['url'] for x in web_docs))
                            labels = {u: 'W' + str(i + 1) for i, u in enumerate(urls)}
                            web_context = '\n'.join('<web_source id="' + labels[x['url']] + '">' + x['text'] + '</web_source>' for x in web_docs)
                            context = context + '\n' + web_context
                            t['web'] = {'used': True, 'urls': urls, 'provider': web_result['provider'], 'provider_message': 'No API key set - using Wikipedia (keyless)' if web_result['provider'] == 'wikipedia' and not config.WEB_SEARCH_API_KEY else None, 'provider_attempts': web_result.get('provider_attempts', []), 'cache_hit': web_result.get('cache_hit', False), 'provider_calls': web_result.get('provider_calls', 0), 'attempted': True, 'passages': [{k: v for k, v in x.items() if k != 'text'} for x in web_docs]}
                            if web_result.get('original_request_id'):
                                t['web']['original_request_id'] = web_result['original_request_id']
                        else:
                            web_failure = None if original_branch == 'AMBIGUOUS' and result['branch'] == 'CORRECT' else web_result.get('status', 'web_unreachable')
                            failed_provider = web_result.get('provider', web_status['provider'])
                            t['web'].update(attempted=True, provider=failed_provider, provider_message='No API key set - using Wikipedia (keyless)' if failed_provider == 'wikipedia' and not config.WEB_SEARCH_API_KEY else None, provider_attempts=web_result.get('provider_attempts', []), provider_calls=web_result.get('provider_calls', 0), failure=web_result.get('status'))
                gate_ok = True
                answer_prefix = artifact_prefix(r)
                if t.get('roaming', {}).get('used'):
                    answer_prefix += '\nEvidence labelled with another artifact ID describes that other object. Do not attribute it to the scanned object.'
                if configured and not off_topic:
                    messages = build_messages(visitor_question, context, answer_prefix, [x.model_dump() for x in body.history[-8:]])
                    gate_started = time.perf_counter()
                    t['integrity'] = pre_generation_gate(config.DATA / 'museum.db', body.artifact_id, t['vector_db'], messages[-1]['content'], selected, context=context, web_docs=web_docs, roaming=t.get('roaming'))
                    fits = token_count(messages[0]['content']) + token_count(messages[1]['content']) + 200 <= 2048
                    t['integrity']['checks'].append({'name': 'prompt_fits_model_context', 'ok': fits})
                    t['integrity']['passed'] = t['integrity']['passed'] and fits
                    t['gate_ms'] = round((time.perf_counter() - gate_started) * 1000, 3)
                    gate_ok = t['integrity']['passed']
                    if not gate_ok:
                        log.warning('Pipeline gate failed: %s', ','.join(c['name'] for c in t['integrity']['checks'] if not c['ok']))
                else:
                    static_integrity()
                if not gate_ok:
                    t['path'] = 'refusal_no_llm'
                    corrective = 'integrity gate refused'
                    answer = "I can't verify the museum evidence for that answer. Please try another question."
                elif off_topic or (result['score'] < config.T_VERY_LOW and not web_docs):
                    t['path'] = 'refusal_no_llm'
                    corrective = 'off-topic or very low confidence'
                    answer = "I don't know; the museum records available for this object don't cover that question."
                elif targeted_field_answer:
                    # A foreign catalogue field is present verbatim in the selected,
                    # hash-checked local spans. The ambiguous reranker score does not
                    # need an LLM grader to decide this exact field lookup.
                    answer, field_names = targeted_field_answer
                    t['path'] = 'corrective_rag_local'
                    t['source'] = 'museum record'
                    t['crag_label'] = t['final_crag_label'] = 'CORRECT'
                    t['generation'].update(
                        chunk_ids=[ref['id'] for ref in selected],
                        evidence=[{key: value for key, value in ref.items() if key != 'text'} for ref in selected],
                        structured_field_names=list(field_names),
                    )
                    corrective = 'verified named-artifact catalogue field'
                    final_scores = await score_with_timing(
                        config.DATA / 'museum.db', body.artifact_id, visitor_question, answer,
                        copy.deepcopy(t), artifact_prefix(r), chunks_context(details), None,
                        state.get('scoring_relevance'), getattr(state.get('models'), 'embed', None))
                    if final_scores.get('unsupported_count') or not final_scores.get('scored_sentence_count'):
                        t['path'] = 'refusal_no_llm'
                        t['refusal_reason'] = 'structured_field_not_supported'
                        answer = "I can't verify that from the available museum evidence. Please try another question."
                        final_scores = await score_with_timing(
                            config.DATA / 'museum.db', body.artifact_id, visitor_question, answer,
                            copy.deepcopy(t), artifact_prefix(r), chunks_context(details), t['refusal_reason'])
                else:
                    cache_key = (body.artifact_id, question.casefold())
                    cached = _cache_get(cache_key) if configured and not followup and config.ENABLE_ANSWER_CACHE and not web_docs and not web_failure and not t.get('roaming', {}).get('used') else None
                    if configured and not followup and config.ENABLE_ANSWER_CACHE:
                        state['metrics']['cache_eligible'] += 1
                        if cached:
                            state['metrics']['cache_hits'] += 1
                    if cached:
                        cached_gate = pre_generation_gate(config.DATA / 'museum.db', body.artifact_id, t['vector_db'], cached['context'], cached['chunks'], context=cached['context'])
                        t['integrity']['checks'].extend({'name': 'cached_' + c['name'], 'ok': c['ok']} for c in cached_gate['checks'])
                        t['integrity']['passed'] = t['integrity']['passed'] and cached_gate['passed']
                        if not cached_gate['passed']:
                            log.warning('Pipeline gate failed: %s', ','.join('cached_' + c['name'] for c in cached_gate['checks'] if not c['ok']))
                            t['path'] = 'refusal_no_llm'
                            answer = "I can't verify the museum evidence for that answer. Please try another question."
                        else:
                            t['path'] = 'cache_hit'
                            t['original_request_id'] = cached['request_id']
                            t['source'] = 'museum record'
                            t['original_provenance'] = cached['provenance']
                            answer = cached['answer']
                            pages = cached['pages']
                            final_scores = cached.get('scores')
                    else:
                        branch = 'CORRECT' if web_docs else result['branch']
                        if web_failure:
                            branch = 'INCORRECT'
                            corrective = web_failure
                        # Acquire bounded LLM slot before any grader/rewrite/generation call
                        needs_llm = configured and not web_failure
                        if needs_llm:
                            slot = await acquire_llm_slot(pages)
                            if slot is False:
                                raise ProviderError('The guide is busy with other visitors. Please try again shortly.')
                            if slot is not True:
                                yield status('queued', pages, message='Waiting in queue...', position=slot)
                                await wait_for_llm_slot()

                        if configured and branch == 'AMBIGUOUS' and not web_failure:
                            try:
                                grade = await fast_json(state['client'], 'Decide whether the museum context contains evidence sufficient to answer the question. Return {"supported": true or false}.', {'question': question, 'context': context})
                                branch = 'CORRECT' if grade and grade.get('supported') is True else 'INCORRECT'
                                corrective = 'LLM graded'
                            except ProviderError:
                                # Grader failure falls back conservatively to cross-encoder refusal, never inventing an answer.
                                branch = 'INCORRECT'
                                corrective = 'grader failed; conservative refusal'
                        elif configured and branch == 'INCORRECT' and not web_failure:
                            try:
                                rewrite = await fast_json(state['client'], 'Rewrite this question once for searching the museum record. Preserve its intent. Return {"question": string}.', {'question': question, 'artifact': r['title']})
                                if rewrite and isinstance(rewrite.get('question'), str) and rewrite['question'].strip():
                                    corrective = 'rewrite; conservative refusal'
                            except ProviderError:
                                corrective = 'rewrite failed; conservative refusal'
                        t['crag_label'] = branch
                        t['final_crag_label'] = branch
                        if branch != 'CORRECT' or not context:
                            t['path'] = 'refusal_with_llm' if stats['llm_calls'] else 'refusal_no_llm'
                            answer = "I don't know; the museum records available for this object don't cover that question."
                        elif configured:
                            t['path'] = 'corrective_rag_web' if web_docs else 'corrective_rag_local'
                            t['source'] = 'web and museum records' if web_docs else 'museum record'
                            web_prefix = ("This isn't in the museum's records; based on web sources: " + ' '.join('[W' + str(i + 1) + ']' for i in range(len(t['web']['urls']))) + ' ') if web_docs else ''
                            generated_answer = ''
                            attempts = 0
                            support_model = state.get('scoring_relevance')
                            embedder = getattr(state.get('models'), 'embed', None)
                            while True:
                                generated_answer = ''
                                async for token in stream_answer(state['client'], visitor_question, context, record_prefix=answer_prefix, history=[x.model_dump() for x in body.history[-8:]], trace=trace, strict=attempts > 0, temperature=0.0 if attempts else 0.1):
                                    if await request.is_disconnected():
                                        disconnected = True
                                        return
                                    generated_answer += token
                                checks = post_generation_check(stats, generated_answer)
                                if web_docs:
                                    cited = re.findall(r'\[W([1-9]\d*)\]', generated_answer)
                                    checks.append({'name': 'valid_web_citations', 'ok': bool(cited) and all(int(n) <= len(t['web']['urls']) for n in cited)})
                                t['integrity']['checks'].extend(checks)
                                t['integrity']['passed'] = t['integrity']['passed'] and all(c['ok'] for c in checks)
                                if not t['integrity']['passed']:
                                    raise ResponseIntegrityError('The language model response could not be verified. Please retry.')
                                answer = web_prefix + generated_answer
                                final_scores = await score_with_timing(config.DATA / 'museum.db', body.artifact_id, visitor_question, answer, copy.deepcopy(t), artifact_prefix(r), chunks_context(details), t.get('refusal_reason'), support_model, embedder)
                                if attempts == 0 and isinstance(final_scores.get('faithfulness'), (int, float)) and final_scores['faithfulness'] < config.HALLUC_REVIEW:
                                    attempts = 1
                                    continue
                                break
                            if not final_scores.get('scored_sentence_count'):
                                t['path'] = 'refusal_with_llm'
                                t['refusal_reason'] = 'unsupported_generated_claims'
                                answer = "I can't verify that from the available museum evidence. Please try another question."
                                final_scores = await score_with_timing(config.DATA / 'museum.db', body.artifact_id, answer, answer, copy.deepcopy(t), artifact_prefix(r), chunks_context(details), 'unsupported_generated_claims', support_model, embedder)
                            removed_count = 0
                            if t['path'] in ('corrective_rag_local','corrective_rag_web') and config.UNSUPPORTED_POLICY == 'remove' and final_scores.get('unsupported_count', 0):
                                filtered = retain_supported_sentences(generated_answer, final_scores)
                                removed_count = final_scores['unsupported_count']
                                if filtered:
                                    generated_answer = filtered
                                    answer = web_prefix + filtered
                                    final_scores = await score_with_timing(config.DATA / 'museum.db', body.artifact_id, visitor_question, answer, copy.deepcopy(t), artifact_prefix(r), chunks_context(details), t.get('refusal_reason'), support_model, embedder)
                                    final_scores['filtered_unsupported_count'] = removed_count
                                else:
                                    t['path'] = 'refusal_with_llm'
                                    t['refusal_reason'] = 'unsupported_generated_claims'
                                    answer = "I can't verify that from the available museum evidence. Please try another question."
                                    final_scores = await asyncio.to_thread(score_answer, config.DATA / 'museum.db', body.artifact_id, answer, answer, copy.deepcopy(t), artifact_prefix(r), chunks_context(details), 'unsupported_generated_claims', support_model, embedder)
                                    final_scores['filtered_unsupported_count'] = removed_count
                            t['generation']['quality_control'] = {'attempts': attempts + 1, 'strict_retry_used': attempts > 0, 'filtered_unsupported_count': removed_count, 'policy': config.UNSUPPORTED_POLICY}
                            state['llm_state'] = 'warm'
                            if answer and not followup and config.ENABLE_ANSWER_CACHE and not web_docs and not t.get('roaming', {}).get('used'):
                                _cache_set(cache_key, {
                                    'answer': answer, 'pages': pages, 'request_id': t['request_id'],
                                    'context': context, 'chunks': copy.deepcopy(selected), 'scores': copy.deepcopy(final_scores),
                                    'provenance': {'vector_db': t['vector_db'].copy(), 'generation': t['generation'].copy(), 'integrity': t['integrity'].copy()},
                                })
                        else:
                            t['path'] = 'refusal_no_llm'
                            answer = "I can't verify the museum evidence for that answer. Please try another question."
                if t['path'] in ('corrective_rag_local', 'corrective_rag_web'):
                    mark_first()
                    yield event('token', answer)
                else:
                    mark_first()
                    yield event('token', answer)
                yield event('sources', pages if t['path'] in ('corrective_rag_local', 'cache_hit') else [])
            check = await asyncio.to_thread(groundedness, answer, context + ' ' + artifact_prefix(r) + ' ' + ' '.join(map(str, pages))) if answer else {'ok': True}
        except (asyncio.CancelledError, GeneratorExit):
            disconnected = True
            return
        except ProviderError as exc:
            error = True
            check = {'ok': False, 'note': 'Provider error'}
            if not isinstance(exc, ResponseIntegrityError):
                t['integrity']['checks'].append({'name': 'provider_completed', 'ok': False})
            t['integrity']['passed'] = False
            log.warning('Language model request failed')
            state['llm_state'] = 'unavailable'
            queue_qa_log(None, is_error=True)
            yield event('error', str(exc))
        except Exception as exc:
            error = True
            check = {'ok': False, 'note': 'Pipeline error'}
            t['integrity']['checks'].append({'name': 'pipeline_completed', 'ok': False})
            t['integrity']['passed'] = False
            log.exception('Chat stream failed; details omitted to protect provider credentials [%s]', type(exc).__name__)
            queue_qa_log(None, is_error=True)
            yield event('error', 'The answer could not be generated. Please retry.')
        finally:
            if llm_slot_held and state.get('llm_gate') is not None:
                gate = state['llm_gate']
                async with gate['cond']:
                    gate['active'] = max(0, gate['active'] - 1)
                    gate['cond'].notify_all()
                llm_slot_held = False
            usage = stats.get('usage') or {}
            t['llm'].update(used=stats['llm_calls'] > 0, model=stats.get('response_model') or (stats['fast_responses'][-1]['model'] if stats.get('fast_responses') else None), prompt_tokens=usage.get('prompt_tokens'), output_tokens=usage.get('completion_tokens'))
            if stats.get('fast_responses'):
                t['fast_responses'] = stats['fast_responses']
            if stats.get('native_timing'):
                t['generation']['prompt_eval_count'] = stats['native_timing'].get('prompt_eval_count')
                t['generation']['eval_count'] = stats['native_timing'].get('eval_count')
            t['llm_calls'] = stats['llm_calls']
            t['ttft_ms'] = stats.get('ttft_ms')
            t['status_ms'] = stats.get('status_ms')
            t['retrieval_ms'] = round(retrieval_ms, 2)
            if disconnected:
                t['disconnected'] = True
            if t['path'] is None:
                t['path'] = 'refusal_with_llm' if stats['llm_calls'] else 'refusal_no_llm'
            if t['path'] in ('refusal_no_llm', 'refusal_with_llm') and not t.get('refusal_reason'):
                if off_topic:
                    t['refusal_reason'] = 'off_topic'
                elif web_failure:
                    t['refusal_reason'] = web_failure
                elif t['web'].get('blocked_reason') == 'visitor_disabled' and on_topic(visitor_question, r):
                    t['refusal_reason'] = 'allow_web_disabled'
                elif t['web'].get('blocked_reason') == 'feature_disabled' and on_topic(visitor_question, r):
                    t['refusal_reason'] = 'web_fallback_disabled'
                elif corrective in ('integrity gate refused', 'off-topic or very low confidence'):
                    t['refusal_reason'] = 'low_confidence'
                else:
                    t['refusal_reason'] = 'not_in_records'
            t['scoring'] = {'method': SCORING_METHOD, 'calibrated': False}
            if not error and not disconnected and cache_key is not None:
                with state['cache_lock']:
                    entry = state['cache'].get(cache_key)
                    if entry and entry['request_id'] == t['request_id']:
                        entry['provenance'] = copy.deepcopy(t)
            try:
                append_trace(config.DATA, trace)
            except OSError:
                log.error('Could not persist pipeline trace')
            request_stats.reset(context_token)
            state['chat_active'] = max(0, state['chat_active'] - 1)

        if disconnected:
            return
        job = None
        if not error and final_scores is None:
            snapshot = copy.deepcopy(t)
            prefix = artifact_prefix(r)
            fields = chunks_context(details)
            reranker = state.get('scoring_relevance')
            job = state['scoring'].submit(body.session_id or t['request_id'], lambda: score_answer(config.DATA / 'museum.db', body.artifact_id, visitor_question, answer, snapshot, prefix, fields, snapshot.get('refusal_reason'), reranker))
        if config.DEBUG_TRACE:
            yield event('trace', {'request_id': t['request_id'], 'branch': original_branch, 'initial_branch': original_branch, 'corrective': corrective, 'llm_calls': stats['llm_calls'], 'usage': stats.get('usage'), 'ollama_timing': stats.get('native_timing'), 'fast_timings': stats.get('fast_timings', []), 'finish_reason': stats.get('finish_reason'), 'retrieval_ms': round(retrieval_ms, 2), 'gate_ms': t.get('gate_ms'), 'status_ms': stats.get('status_ms'), 'ttft_ms': stats.get('ttft_ms'), 'total_ms': round((time.perf_counter() - started) * 1000, 2), 'context_tokens': token_count(context), 'context': context, 'chunks': [{'page': chunk['page'], 'section': chunk.get('section', '')} for _, chunk in (result['ranked'] if result else [])], 'pipeline': trace.pipeline()})
        yield event('done', {'request_id': t['request_id'], 'groundedness': check, 'pipeline': trace.pipeline(), **({'error': True} if error else {})})
        if error:
            scores = {'status': 'unavailable', 'reason': 'Answer unavailable'}
        elif final_scores is not None:
            scores = final_scores
        elif job is None:
            scores = {'status': 'unavailable', 'reason': 'Scorer busy'}
        else:
            try:
                scores = await asyncio.wait_for(asyncio.shield(asyncio.wrap_future(job)), timeout=1.5)
            except asyncio.TimeoutError:
                scores = {'status': 'unavailable', 'reason': 'Scoring timed out'}
            except Exception:
                scores = {'status': 'unavailable', 'reason': 'Scoring failed'}
        qa_id = queue_qa_log(scores, is_error=error)
        if qa_id and isinstance(scores, dict):
            scores = {**scores, 'qa_id': qa_id}
        yield event('scores', scores)

    return StreamingResponse(generate(), media_type='text/event-stream', headers={'Cache-Control': 'no-cache', 'X-Accel-Buffering': 'no', 'X-Request-ID': trace.data['request_id']})


def chunks_context(details):
    return '[page 1] ' + ' '.join(f'{k}: {v}.' for k, v in details.items())


def offline_answer(question, details):
    q = question.lower()
    rules = [
        (('material', 'medium', 'made of', 'made from', 'technique'), ('Materials and technique', 'Medium')),
        (('when', 'date', 'year', 'period'), ('Date',)),
        (('where', 'origin', 'culture', 'place'), ('Culture or place',)),
        (('who made', 'artist', 'maker', 'created', 'painted', 'sculptor'), ('Maker',)),
        (('size', 'dimension', 'height', 'width', 'tall', 'large'), ('Dimensions',)),
        (('accession', 'catalogue number'), ('Accession number',)),
    ]
    found = []
    for words, fields in rules:
        if any(w in q for w in words):
            for field in fields:
                if details.get(field) and field not in found:
                    found.append(field)
    if found:
        return 'The museum record lists ' + '; '.join(f'{key.lower()}: {details[key]}' for key in found) + '. (page 1)'
    return None


_DIST = config.ROOT / 'frontend' / 'dist'
if config.SERVE_FRONTEND and (_DIST / 'index.html').is_file():
    @app.get('/assets/{asset_path:path}')
    async def prod_assets(asset_path: str):
        assets_root = (_DIST / 'assets').resolve()
        target = (assets_root / asset_path).resolve()
        if not target.is_relative_to(assets_root) or not target.is_file():
            raise HTTPException(404, 'Not found')
        return FileResponse(target, headers={'Cache-Control': 'public, max-age=31536000, immutable'})

    @app.get('/{full_path:path}')
    async def spa_fallback(full_path: str):
        if full_path.startswith(('api/', 'media/')) or full_path in ('api', 'media'):
            raise HTTPException(404, 'Not found')
        dist_root = _DIST.resolve()
        target = (dist_root / full_path).resolve() if full_path else dist_root / 'index.html'
        if target.is_relative_to(dist_root) and target.is_file() and target != dist_root / 'index.html':
            return FileResponse(target)
        return FileResponse(dist_root / 'index.html', headers={'Cache-Control': 'no-cache, no-store, must-revalidate'})
