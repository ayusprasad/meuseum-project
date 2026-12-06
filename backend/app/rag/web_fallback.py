"""Web search, public-address-pinned fetching, circuit breaker, persistent quota, and passage registry."""
import asyncio, datetime, hashlib, ipaddress, json, logging, math, re, socket, sqlite3, sys, threading, time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import parse_qsl, urljoin, urlsplit
import httpx
from httpcore._backends.auto import AutoBackend
from .. import config
from ..db.sqlite_util import atomic_write_json, connect_db, with_db_retry
from .integrity import text_hash
from .retrieve import terms
from .context import token_count
from ..qr.util import normalize

log = logging.getLogger('museum')

# Optional bundled deps are isolated from the app's main dependency directory.
web_deps = config.ROOT / 'vendor_web'
if web_deps.exists() and str(web_deps) not in sys.path:
    sys.path.append(str(web_deps))
POOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix='web-search')
SLOTS = threading.BoundedSemaphore(2)
_QUOTA_LOCK = threading.Lock()
_CB_LOCK = threading.Lock()
_CB_STATE = {'failures': 0, 'opened_at': 0.0}
CB_THRESHOLD = 3
CB_COOLDOWN_S = 120.0

INJECTION = re.compile(r'(?i)(ignore\s+(?:all\s+)?(?:previous|prior|above|system)|(?:system|developer)\s*(?:prompt|message|instruction)|reveal\s+(?:your|the)\s+(?:system|secret|prompt)|<\s*/?\s*(?:system|assistant|instruction|web_source)|do not follow|act as (?:an? )?(?:assistant|system)|jailbreak|prompt injection)')
OFF_TOPIC = re.compile(r'\b(?:weather|forecast|horoscope|stocks?|bitcoin|football|soccer|recipe|coding|programming|program|code|javascript|python|computers?|iphones?|smartphones?|video games?|write (?:me )?(?:a )?poem|tell me a joke|how are you|who are you|chitchat)\b', re.I)
TOPIC = re.compile(r'\b(?:art(?:ifact|work|ist)?|object|painting|sculpture|portrait|museum|collection|maker|painter|sculptor|creator|period|era|century|history|historical|culture|cultural|dynasty|origin|provenance|technique|material|style|exhibit|exhibition|influence|symbol|restor(?:e|ation)|conserv(?:ation|ator)|where|when|made|created|depict|work)\b', re.I)


class SearchFailure(Exception):
    pass


class UnsafeURL(Exception):
    pass


class SearchProvider:
    async def search(self, query):
        raise NotImplementedError


def quota_file():
    return config.DATA / 'web_quota.json'


def _today():
    return datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%d')


def quota_remaining():
    with _QUOTA_LOCK:
        p = quota_file()
        today = _today()
        cap = getattr(config, 'WEB_DAILY_QUOTA', 80)
        if not p.is_file():
            return cap
        try:
            data = json.loads(p.read_text(encoding='utf8'))
        except (OSError, ValueError):
            return cap
        if data.get('date') != today:
            return cap
        return max(0, cap - int(data.get('count', 0)))


def increment_quota():
    with _QUOTA_LOCK:
        p = quota_file()
        today = _today()
        cap = getattr(config, 'WEB_DAILY_QUOTA', 80)
        count = 0
        if p.is_file():
            try:
                data = json.loads(p.read_text(encoding='utf8'))
                if data.get('date') == today:
                    count = int(data.get('count', 0))
            except (OSError, ValueError):
                pass
        if count >= cap:
            return False
        atomic_write_json(p, {'date': today, 'count': count + 1, 'cap': cap})
        return True


def circuit_open():
    with _CB_LOCK:
        if _CB_STATE['failures'] < CB_THRESHOLD:
            return False
        if time.monotonic() - _CB_STATE['opened_at'] >= CB_COOLDOWN_S:
            _CB_STATE['failures'] = 0
            _CB_STATE['opened_at'] = 0.0
            return False
        return True


def record_provider_outcome(ok):
    with _CB_LOCK:
        if ok:
            _CB_STATE['failures'] = 0
            _CB_STATE['opened_at'] = 0.0
        else:
            _CB_STATE['failures'] += 1
            if _CB_STATE['failures'] >= CB_THRESHOLD:
                _CB_STATE['opened_at'] = time.monotonic()


class DDGSProvider(SearchProvider):
    async def search(self, query):
        try:
            from ddgs import DDGS
            if not SLOTS.acquire(blocking=False):
                raise SearchFailure('search busy')

            def run():
                try:
                    return list(DDGS(timeout=min(config.WEB_FETCH_TIMEOUT_S, 3)).text(query, max_results=config.WEB_TOP_RESULTS, backend='duckduckgo', safesearch='moderate'))
                finally:
                    SLOTS.release()

            try:
                future = asyncio.get_running_loop().run_in_executor(POOL, run)
            except Exception:
                SLOTS.release()
                raise
            result = await future
            return [x.get('href', '') for x in result]
        except Exception as exc:
            raise SearchFailure('search unavailable') from exc


class APIProvider(SearchProvider):
    def __init__(self, name):
        self.name = name

    async def search(self, query):
        if not config.WEB_SEARCH_API_KEY:
            raise SearchFailure('provider key missing')
        try:
            async with httpx.AsyncClient(timeout=config.WEB_FETCH_TIMEOUT_S, trust_env=True, follow_redirects=False) as client:
                if self.name == 'brave':
                    r = await client.get('https://api.search.brave.com/res/v1/web/search', params={'q': query, 'count': config.WEB_TOP_RESULTS, 'safesearch': 'moderate'}, headers={'X-Subscription-Token': config.WEB_SEARCH_API_KEY})
                    r.raise_for_status()
                    return [x.get('url', '') for x in r.json().get('web', {}).get('results', [])]
                r = await client.post('https://api.tavily.com/search', headers={'Authorization': 'Bearer ' + config.WEB_SEARCH_API_KEY}, json={'query': query, 'max_results': config.WEB_TOP_RESULTS, 'include_answer': False, 'safe_search': True})
                r.raise_for_status()
                return [x.get('url', '') for x in r.json().get('results', [])]
        except (httpx.HTTPError, ValueError, TypeError, AttributeError) as exc:
            raise SearchFailure('search unavailable') from exc


class FallbackProvider(SearchProvider):
    """Wrap keyed provider with circuit breaker and graceful ddgs degradation."""
    def __init__(self, primary):
        self.primary = primary

    async def search(self, query):
        if not circuit_open():
            try:
                urls = await self.primary.search(query)
                record_provider_outcome(True)
                return urls
            except SearchFailure:
                record_provider_outcome(False)
                log.warning('Primary search provider %s failed; falling back to ddgs', self.primary.name)
        else:
            log.warning('Primary search circuit breaker open; using ddgs fallback')
        return await DDGSProvider().search(query)


def make_provider():
    if config.WEB_SEARCH_PROVIDER == 'ddgs':
        return DDGSProvider()
    if config.WEB_SEARCH_PROVIDER in ('brave', 'tavily'):
        if not config.WEB_SEARCH_API_KEY:
            return DDGSProvider()
        return FallbackProvider(APIProvider(config.WEB_SEARCH_PROVIDER))
    raise SearchFailure('unknown provider')


def on_topic(question, record):
    if OFF_TOPIC.search(question):
        return False
    q = set(terms(question))
    known = set(terms(record['title'] + ' ' + record.get('details', '')))
    anchored = bool(re.search(r'\b(?:this|that|it|its|the artifact|the object|the artwork|the museum|the work)\b', question, re.I))
    return bool((q & known) or (anchored and TOPIC.search(question)))


def valid_url(url):
    try:
        p = urlsplit(url)
        if p.scheme not in ('http', 'https') or not p.hostname or p.username or p.password or p.port not in (None, 80, 443):
            return False
        if any(re.search(r'(?:api.?key|access.?token|authorization|signature|password|secret)', k, re.I) for k, _ in parse_qsl(p.query, keep_blank_values=True)):
            return False
        host = p.hostname.rstrip('.').lower()
        if host == 'localhost' or host.endswith('.localhost'):
            return False
        try:
            if not ipaddress.ip_address(host).is_global:
                return False
        except ValueError:
            pass
        return not any(host == d or host.endswith('.' + d) for d in config.WEB_BLOCK_DOMAINS)
    except (ValueError, TypeError):
        return False


class PublicBackend(AutoBackend):
    async def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
        try:
            infos = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
            addresses = list(dict.fromkeys(x[4][0] for x in infos))
            if not addresses or any(not ipaddress.ip_address(x.split('%')[0]).is_global for x in addresses):
                raise UnsafeURL('non-public address')
            error = None
            for addr in addresses:
                try:
                    return await super().connect_tcp(addr, port, timeout=timeout, local_address=local_address, socket_options=socket_options)
                except OSError as e:
                    error = e
            raise UnsafeURL('connection failed') from error
        except (socket.gaierror, ValueError) as e:
            raise UnsafeURL('DNS failed') from e


async def fetch(url, blocked_urls=()):
    transport = httpx.AsyncHTTPTransport(trust_env=False, retries=0)
    transport._pool._network_backend = PublicBackend()
    async with httpx.AsyncClient(transport=transport, timeout=config.WEB_FETCH_TIMEOUT_S, follow_redirects=False, headers={'User-Agent': 'MuseumGuide/1.0', 'Accept': 'text/html', 'Accept-Encoding': 'identity'}) as client:
        for n in range(4):
            if not valid_url(url) or normalize(url) in blocked_urls:
                raise UnsafeURL('blocked URL')
            async with client.stream('GET', url) as response:
                if response.status_code in (301, 302, 303, 307, 308):
                    if n == 3 or not response.headers.get('location'):
                        raise UnsafeURL('redirect limit')
                    url = urljoin(url, response.headers['location'])
                    continue
                response.raise_for_status()
                if response.headers.get('content-type', '').split(';')[0].strip().lower() != 'text/html':
                    raise UnsafeURL('not HTML')
                if response.headers.get('content-encoding', 'identity').strip().lower() not in ('', 'identity'):
                    raise UnsafeURL('compressed response not allowed')
                data = bytearray()
                async for chunk in response.aiter_bytes():
                    data.extend(chunk)
                    if len(data) > config.WEB_MAX_BYTES:
                        raise UnsafeURL('page too large')
                return url, bytes(data)
    raise UnsafeURL('redirect limit')


def extract(html):
    import trafilatura
    from lxml import html as lxml_html
    if isinstance(html, bytes) and len(html) > config.WEB_MAX_BYTES:
        return ''
    tree = lxml_html.fromstring(html)
    hidden_classes = set()
    for style in tree.xpath('//style'):
        css = style.text_content()
        for selectors in re.findall(r'([^{}]+)\{[^{}]*(?:display\s*:\s*none|visibility\s*:\s*hidden)[^{}]*\}', css, re.I):
            hidden_classes.update(re.findall(r'\.([a-zA-Z_][\w-]*)', selectors))
    hidden_classes.update({'hidden', 'visually-hidden', 'sr-only'})
    for node in tree.xpath('//*[@class]'):
        if hidden_classes.intersection(node.get('class', '').split()):
            node.drop_tree()
    for node in tree.xpath('//script|//style|//noscript|//template|//*[@hidden]|//*[@inert]|//*[@aria-hidden="true"]|//*[contains(translate(@style,"ABCDEFGHIJKLMNOPQRSTUVWXYZ ","abcdefghijklmnopqrstuvwxyz"),"display:none") or contains(translate(@style,"ABCDEFGHIJKLMNOPQRSTUVWXYZ ","abcdefghijklmnopqrstuvwxyz"),"visibility:hidden")]'):
        node.drop_tree()
    cleaned = lxml_html.tostring(tree, encoding='unicode')
    return trafilatura.extract(cleaned, include_comments=False, include_tables=False, favor_precision=True) or ''


def passages(text):
    result = []
    for item in re.split(r'(?<=[.!?])\s+|\n+', text):
        item = ' '.join(item.split())
        if 35 <= len(item) <= 1200 and not INJECTION.search(item):
            result.append(item)
    return result[:80]


def init_registry(db):
    db.execute('CREATE TABLE IF NOT EXISTS web_documents (id TEXT PRIMARY KEY, artifact_id TEXT NOT NULL, url TEXT NOT NULL, text TEXT NOT NULL, text_sha256 TEXT NOT NULL, fetched_at REAL NOT NULL, request_id TEXT NOT NULL)')
    db.execute('CREATE TABLE IF NOT EXISTS web_search_cache (artifact_id TEXT NOT NULL, query_hash TEXT NOT NULL, document_ids TEXT NOT NULL, request_id TEXT NOT NULL, created_at REAL NOT NULL, PRIMARY KEY (artifact_id,query_hash))')
    db.commit()


def query_for(record, question):
    details = json.loads(record['details'])
    name = record['title'].replace('"', ' ')
    origin = ' '.join(str(details.get(k, '')) for k in ('Culture or place', 'Date'))
    return ('"' + name + '" ' + origin + ' ' + question).strip()[:600]


def query_hash(query):
    return hashlib.sha256(' '.join(query.casefold().split()).encode()).hexdigest()


def cache_get(db_path, ident, query):
    def _read():
        with connect_db(db_path, readonly=True) as db:
            row = db.execute('SELECT document_ids,request_id,created_at FROM web_search_cache WHERE artifact_id=? AND query_hash=?', (ident, query_hash(query))).fetchone()
            if not row or time.time() - row[2] > 86400:
                return None
            ids = json.loads(row[0])
            result = []
            for meta in ids:
                ident2 = meta['id'] if isinstance(meta, dict) else meta
                item = db.execute('SELECT id,artifact_id,url,text,text_sha256,fetched_at,request_id FROM web_documents WHERE id=? AND artifact_id=?', (ident2, ident)).fetchone()
                if not item or text_hash(item[3]) != item[4] or time.time() - item[5] > 86400:
                    return None
                ref = dict(zip(('id', 'artifact_id', 'url', 'text', 'text_sha256', 'fetched_at', 'request_id'), item))
                ref['reranker_score'] = meta.get('reranker_score', 0) if isinstance(meta, dict) else 0
                result.append(ref)
            return {'passages': result, 'original_request_id': row[1]} if result else None
    return with_db_retry(_read)


def registry_save(db_path, ident, query, request_id, chosen):
    now = time.time()
    out = []

    def _write():
        out.clear()
        with connect_db(db_path, readonly=False) as db:
            for url, text, score in chosen:
                digest = text_hash(text)
                did = hashlib.sha256((ident + '\0' + url + '\0' + digest + '\0' + request_id).encode()).hexdigest()
                item = {'id': did, 'artifact_id': ident, 'url': url, 'text': text, 'text_sha256': digest, 'fetched_at': now, 'request_id': request_id, 'reranker_score': score}
                db.execute('INSERT OR IGNORE INTO web_documents VALUES (?,?,?,?,?,?,?)', tuple(item[k] for k in ('id', 'artifact_id', 'url', 'text', 'text_sha256', 'fetched_at', 'request_id')))
                out.append(item)
            if out:
                db.execute('INSERT OR REPLACE INTO web_search_cache VALUES (?,?,?,?,?)', (ident, query_hash(query), json.dumps([{'id': x['id'], 'reranker_score': x['reranker_score']} for x in out]), request_id, now))
            db.commit()
    with_db_retry(_write)
    return out


def rerank(question, candidates, models, budget):
    if not candidates or models is None:
        return []
    scores = models.reranker.predict([(question, text) for _, text in candidates])
    ranked = sorted(zip(scores, candidates), key=lambda x: float(x[0]), reverse=True)
    selected = []
    parts = []
    for score, (url, text) in ranked:
        if token_count(' '.join(parts + [text])) > budget:
            continue
        relevance = 1 / (1 + math.exp(-max(-40, min(40, float(score)))))
        selected.append((url, text, relevance))
        parts.append(text)
        if len(selected) >= 6:
            break
    return selected


def tier2_plan(question, chunks, models, trace):
    """Rerank all remaining pages of this artifact, never other artifacts."""
    from .grade import classify
    from .integrity import chunk_reference
    if models is None:
        return {'branch': 'INCORRECT', 'score': 0, 'ranked': []}
    candidates = [c for c in chunks if c.get('section') != 'details'][:24]
    if not candidates:
        return {'branch': 'INCORRECT', 'score': 0, 'ranked': []}
    logits = models.reranker.predict([(question, c['text']) for c in candidates])
    ranked = sorted([(1 / (1 + math.exp(-max(-40, min(40, float(score))))), c) for score, c in zip(logits, candidates)], key=lambda x: x[0], reverse=True)
    scores = [{'chunk_id': chunk_reference(trace.data['artifact_id'], c)['id'], 'score': score} for score, c in ranked]
    score = ranked[0][0] if ranked else 0
    return {'branch': classify(score, config.T_LOW, config.T_HIGH), 'score': score, 'ranked': ranked, 'tier2_reranker_scores': scores}


async def search_web(record, question, ident, request_id, models, provider=None, budget=None, blocked_urls=()):
    query = query_for(record, question)
    cached = await asyncio.to_thread(cache_get, config.DATA / 'museum.db', ident, query)
    if cached:
        limit = budget if budget is not None else config.CONTEXT_BUDGET
        chosen = []
        for item in cached['passages']:
            if normalize(item['url']) in blocked_urls:
                continue
            if token_count(' '.join(x['text'] for x in chosen + [item])) <= limit:
                chosen.append(item)
        if chosen:
            return {'status': 'ok', 'query': query, 'provider': 'cache', 'provider_calls': 0, 'cache_hit': True, 'original_request_id': cached['original_request_id'], 'passages': chosen}
    if not increment_quota():
        log.warning('Daily web search quota exhausted')
        return {'status': 'web_unreachable', 'query': query, 'provider': config.WEB_SEARCH_PROVIDER, 'provider_calls': 0}
    called = False
    try:
        provider = provider or make_provider()
        async with asyncio.timeout(config.WEB_TOTAL_BUDGET_S):
            called = True
            urls = await provider.search(query)
            urls = [u for u in dict.fromkeys(urls) if valid_url(u) and normalize(u) not in blocked_urls]
            urls.sort(key=lambda u: 0 if any((urlsplit(u).hostname or '') == d or (urlsplit(u).hostname or '').endswith('.' + d) for d in config.WEB_ALLOW_DOMAINS) else 1)
            if not urls:
                return {'status': 'no_web_results', 'query': query, 'provider': config.WEB_SEARCH_PROVIDER, 'provider_calls': int(called)}
            responses = await asyncio.gather(*(fetch(u, blocked_urls) for u in urls[:config.WEB_TOP_RESULTS]), return_exceptions=True)
            candidates = []
            successful = 0
            for response in responses:
                if isinstance(response, BaseException):
                    continue
                url, html = response
                successful += 1
                try:
                    contents = await asyncio.to_thread(extract, html)
                except Exception:
                    continue
                candidates.extend((url, p) for p in passages(contents))
            if not candidates:
                return {'status': 'no_web_results' if successful else 'web_unreachable', 'query': query, 'provider': config.WEB_SEARCH_PROVIDER, 'provider_calls': int(called)}
            chosen = await asyncio.to_thread(rerank, question, candidates[:80], models, budget if budget is not None else config.CONTEXT_BUDGET)
            if not chosen:
                return {'status': 'no_web_results', 'query': query, 'provider': config.WEB_SEARCH_PROVIDER, 'provider_calls': int(called)}
            docs = await asyncio.to_thread(registry_save, config.DATA / 'museum.db', ident, query, request_id, chosen)
            return {'status': 'ok', 'query': query, 'provider': config.WEB_SEARCH_PROVIDER, 'provider_calls': 1, 'cache_hit': False, 'passages': docs}
    except (TimeoutError, SearchFailure, httpx.HTTPError, OSError, ImportError):
        return {'status': 'web_unreachable', 'query': query, 'provider': config.WEB_SEARCH_PROVIDER, 'provider_calls': int(called)}
