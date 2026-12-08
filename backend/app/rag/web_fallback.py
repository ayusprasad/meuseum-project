"""Web search, public-address-pinned fetching, circuit breaker, persistent quota, and passage registry."""
import asyncio, datetime, hashlib, ipaddress, json, logging, math, re, socket, sqlite3, sys, threading, time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import parse_qsl, quote, urljoin, urlsplit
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
_CB_PROVIDERS = {}
_WIKI_RATE_LOCK = threading.Lock()
_WIKI_LAST_REQUEST = 0.0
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
    name = 'provider'

    def __init__(self):
        self.call_count = 0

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


def circuit_open(provider=None):
    with _CB_LOCK:
        state = _CB_STATE if provider is None else _CB_PROVIDERS.setdefault(provider, {'failures': 0, 'opened_at': 0.0})
        if state['failures'] < CB_THRESHOLD:
            return False
        if time.monotonic() - state['opened_at'] >= CB_COOLDOWN_S:
            state['failures'] = 0
            state['opened_at'] = 0.0
            return False
        return True


def record_provider_outcome(ok, provider=None):
    with _CB_LOCK:
        state = _CB_STATE if provider is None else _CB_PROVIDERS.setdefault(provider, {'failures': 0, 'opened_at': 0.0})
        if ok:
            state['failures'] = 0
            state['opened_at'] = 0.0
        else:
            state['failures'] += 1
            if state['failures'] >= CB_THRESHOLD:
                state['opened_at'] = time.monotonic()


class DDGSProvider(SearchProvider):
    name = 'ddgs'

    async def search(self, query):
        try:
            from ddgs import DDGS
            if not SLOTS.acquire(blocking=False):
                raise SearchFailure('search busy')
            self.call_count += 1

            def run():
                try:
                    return list(DDGS(timeout=min(config.WEB_FETCH_TIMEOUT_S, 3)).text(query, max_results=config.WEB_TOP_RESULTS, backend=config.WEB_DDGS_BACKENDS, safesearch='moderate'))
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
        super().__init__()
        self.name = name

    async def search(self, query):
        if not config.WEB_SEARCH_API_KEY:
            raise SearchFailure('provider key missing')
        try:
            self.call_count += 1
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


class OpenAIProvider(SearchProvider):
    name = 'openai'

    async def search(self, query):
        if not config.OPENAI_API_KEY:
            raise SearchFailure('OpenAI key missing')
        self.call_count += 1
        try:
            from .openai_search import discover_urls
            return await discover_urls(query)
        except (httpx.HTTPError, ValueError, TypeError, AttributeError, KeyError):
            # Never propagate provider response bodies or credentials to logs/UI.
            raise SearchFailure('OpenAI web search unavailable') from None


def _pace_wikipedia_request():
    global _WIKI_LAST_REQUEST
    with _WIKI_RATE_LOCK:
        wait = config.WIKIPEDIA_REQUEST_INTERVAL_S - (time.monotonic() - _WIKI_LAST_REQUEST)
        if wait > 0:
            time.sleep(wait)
        _WIKI_LAST_REQUEST = time.monotonic()


class WikipediaProvider(SearchProvider):
    """Official MediaWiki Action API search + plain-text extracts; no HTML scraping."""
    name = 'wikipedia'
    api_url = 'https://en.wikipedia.org/w/api.php'

    async def search(self, query):
        transport = httpx.AsyncHTTPTransport(trust_env=False, retries=0)
        transport._pool._network_backend = PublicBackend()
        try:
            async with httpx.AsyncClient(
                transport=transport,
                timeout=config.WEB_FETCH_TIMEOUT_S,
                follow_redirects=False,
                headers={'User-Agent': config.WEB_USER_AGENT, 'Accept': 'application/json', 'Accept-Encoding': 'identity'},
            ) as client:
                await asyncio.to_thread(_pace_wikipedia_request)
                self.call_count += 1
                search_response = await client.get(self.api_url, params={
                    'action': 'query', 'list': 'search', 'srsearch': query,
                    'srlimit': config.WEB_TOP_RESULTS, 'srnamespace': 0, 'format': 'json',
                })
                search_response.raise_for_status()
                found = search_response.json().get('query', {}).get('search', [])
                if not found:
                    return []
                page_ids = '|'.join(str(item['pageid']) for item in found if item.get('pageid'))
                if not page_ids:
                    return []
                await asyncio.to_thread(_pace_wikipedia_request)
                self.call_count += 1
                extract_response = await client.get(self.api_url, params={
                    'action': 'query', 'pageids': page_ids, 'prop': 'extracts',
                    'explaintext': 1, 'exchars': 5000, 'format': 'json',
                })
                extract_response.raise_for_status()
                pages = extract_response.json().get('query', {}).get('pages', {})
                by_id = {str(key): value for key, value in pages.items()} if isinstance(pages, dict) else {str(item.get('pageid')): item for item in pages}
                results = []
                for item in found:
                    page = by_id.get(str(item.get('pageid')), {})
                    title = str(page.get('title') or item.get('title') or '').strip()
                    extract = str(page.get('extract') or '').strip()
                    if not title or not extract:
                        continue
                    results.append({
                        'url': 'https://en.wikipedia.org/wiki/' + quote(title.replace(' ', '_')),
                        'title': title,
                        'text': extract,
                    })
                return results
        except (httpx.HTTPError, ValueError, TypeError, AttributeError, KeyError) as exc:
            raise SearchFailure('Wikipedia search unavailable') from exc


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


class ProviderChain(SearchProvider):
    def __init__(self, providers):
        super().__init__()
        self.providers = providers
        self.name = 'provider_chain'
        self.active_provider = None
        self.provider_attempts = []

    async def search(self, query):
        for provider in self.providers:
            if circuit_open(provider.name):
                self.provider_attempts.append({'provider': provider.name, 'result': 'circuit_open'})
                continue
            try:
                results = await provider.search(query)
                self.call_count += provider.call_count
                if results:
                    record_provider_outcome(True, provider.name)
                    self.active_provider = provider.name
                    self.provider_attempts.append({'provider': provider.name, 'result': 'ok'})
                    return results
                record_provider_outcome(False, provider.name)
                self.provider_attempts.append({'provider': provider.name, 'result': 'empty'})
            except SearchFailure:
                self.call_count += provider.call_count
                record_provider_outcome(False, provider.name)
                self.provider_attempts.append({'provider': provider.name, 'result': 'failed'})
                log.warning('Search provider %s failed; trying the next configured provider', provider.name)
        raise SearchFailure('all configured search providers failed or returned no results')


def provider_chain_names():
    selected = config.WEB_SEARCH_PROVIDER
    if selected == 'auto':
        if config.OPENAI_API_KEY:
            return ['openai', 'wikipedia', 'ddgs']
        return ['tavily', 'wikipedia', 'ddgs'] if config.WEB_SEARCH_API_KEY else ['wikipedia', 'ddgs']
    if selected == 'openai':
        return ['openai', 'wikipedia', 'ddgs'] if config.OPENAI_API_KEY else ['wikipedia', 'ddgs']
    if selected == 'tavily':
        return ['tavily', 'wikipedia', 'ddgs'] if config.WEB_SEARCH_API_KEY else ['wikipedia', 'ddgs']
    if selected == 'brave':
        return ['brave', 'wikipedia', 'ddgs'] if config.WEB_SEARCH_API_KEY else ['wikipedia', 'ddgs']
    if selected == 'wikipedia':
        return ['wikipedia', 'ddgs']
    return ['ddgs']


def web_search_budget_s():
    return max(config.WEB_TOTAL_BUDGET_S, config.OPENAI_WEB_TIMEOUT_S + config.WEB_FETCH_TIMEOUT_S + 2) if 'openai' in provider_chain_names() else config.WEB_TOTAL_BUDGET_S


def web_runtime_config():
    chain = provider_chain_names()
    active = chain[0] if config.ENABLE_WEB_FALLBACK and chain else 'disabled'
    message = None
    if active == 'wikipedia' and not config.WEB_SEARCH_API_KEY and not config.OPENAI_API_KEY:
        message = 'No API key set - using Wikipedia (keyless)'
    return {
        'enabled': config.ENABLE_WEB_FALLBACK,
        'configured_provider': config.WEB_SEARCH_PROVIDER,
        'provider': active,
        'provider_chain': chain if config.ENABLE_WEB_FALLBACK else [],
        'api_key_set': bool(config.OPENAI_API_KEY) if active == 'openai' else bool(config.WEB_SEARCH_API_KEY),
        'message': message,
        'allow_web_default': True,
        'quota_remaining': quota_remaining(),
        'quota_daily_limit': config.WEB_DAILY_QUOTA,
        'total_budget_s': web_search_budget_s(),
        'fetch_timeout_s': config.WEB_FETCH_TIMEOUT_S,
        'max_results': config.WEB_TOP_RESULTS,
    }


def make_provider():
    if config.ROAMING_RAG:
        log.warning('Offline roaming blocked outbound web provider construction')
        raise RuntimeError('Web search is disabled during offline roaming')
    factories = {
        'openai': OpenAIProvider,
        'tavily': lambda: APIProvider('tavily'),
        'brave': lambda: APIProvider('brave'),
        'wikipedia': WikipediaProvider,
        'ddgs': DDGSProvider,
    }
    return ProviderChain([factories[name]() for name in provider_chain_names()])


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
        if any(host == d or host.endswith('.' + d) for d in config.WEB_BLOCK_DOMAINS):
            return False
        return any(host == d or host.endswith('.' + d) for d in config.WEB_ALLOW_DOMAINS)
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
    async with httpx.AsyncClient(transport=transport, timeout=config.WEB_FETCH_TIMEOUT_S, follow_redirects=False, headers={'User-Agent': config.WEB_USER_AGENT, 'Accept': 'text/html', 'Accept-Encoding': 'identity'}) as client:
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
    generic = {'artifact', 'artwork', 'painting', 'portrait', 'sculpture', 'museum', 'collection', 'object', 'work', 'head', 'period'}
    words = []
    for value in (record.get('title', ''), details.get('Culture or place', '')):
        for word in terms(str(value)):
            if word in generic or re.fullmatch(r'\d{2,}s?', word) or word in words:
                continue
            words.append(word)
    # Search by the artifact and its recorded culture. The full visitor question
    # often over-constrains MediaWiki; the reranker still scores passages against it.
    return ' '.join(words[:10])[:240]


def wrong_entity_guard(record, title, text, url):
    """Reject passages that do not mention a distinctive artifact/title or record entity."""
    generic = {'artifact', 'artwork', 'painting', 'portrait', 'sculpture', 'museum', 'collection', 'object', 'work', 'head'}
    anchors = {x for x in terms(record.get('title', '')) if len(x) >= 3 and x not in generic}
    try:
        details = json.loads(record.get('details') or '{}')
    except (TypeError, ValueError):
        details = {}
    for key, value in details.items():
        if any(word in str(key).casefold() for word in ('culture', 'place', 'creator', 'artist', 'maker', 'period')):
            anchors.update(x for x in terms(str(value)) if len(x) >= 3 and x not in generic)
    candidate = set(terms(' '.join((title or '', text or '', url or ''))))
    return not bool(anchors and anchors.intersection(candidate))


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
    if config.ROAMING_RAG:
        log.warning('Offline roaming blocked outbound web search')
        return {'status': 'web_disabled', 'provider': 'disabled', 'provider_calls': 0,
                'provider_attempts': [], 'passages': []}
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
            return {'status': 'ok', 'query': query, 'provider': 'cache', 'provider_calls': 0, 'provider_attempts': [], 'cache_hit': True, 'original_request_id': cached['original_request_id'], 'passages': chosen}
    if not increment_quota():
        log.warning('Daily web search quota exhausted')
        return {'status': 'web_unreachable', 'query': query, 'provider': web_runtime_config()['provider'], 'provider_calls': 0, 'provider_attempts': []}
    search_provider = provider or make_provider()
    provider_name = getattr(search_provider, 'active_provider', None) or web_runtime_config()['provider']
    try:
        async with asyncio.timeout(web_search_budget_s()):
            results = await search_provider.search(query)
            provider_name = getattr(search_provider, 'active_provider', None) or getattr(search_provider, 'name', provider_name)
            provider_attempts = list(getattr(search_provider, 'provider_attempts', []))
            provider_calls = int(getattr(search_provider, 'call_count', 1))
            direct_text = bool(results and isinstance(results[0], dict))
            if direct_text:
                url_items = [(item.get('url', ''), item.get('title', ''), item.get('text', '')) for item in results]
            else:
                url_items = [(url, '', '') for url in dict.fromkeys(results)]
            url_items = [(u, title, text) for u, title, text in url_items if valid_url(u) and normalize(u) not in blocked_urls]
            urls = [item[0] for item in url_items]
            urls.sort(key=lambda u: 0 if any((urlsplit(u).hostname or '') == d or (urlsplit(u).hostname or '').endswith('.' + d) for d in config.WEB_ALLOW_DOMAINS) else 1)
            if not urls:
                return {'status': 'no_web_results', 'query': query, 'provider': provider_name, 'provider_calls': provider_calls, 'provider_attempts': provider_attempts}
            candidates = []
            successful = 0
            if direct_text:
                for url, title, text in url_items[:config.WEB_TOP_RESULTS]:
                    successful += 1
                    if wrong_entity_guard(record, title, text, url):
                        continue
                    candidates.extend((url, passage) for passage in passages(text))
            else:
                responses = await asyncio.gather(*(fetch(u, blocked_urls) for u in urls[:config.WEB_TOP_RESULTS]), return_exceptions=True)
                titles = {u: title for u, title, _ in url_items}
                for response in responses:
                    if isinstance(response, BaseException):
                        continue
                    url, html = response
                    successful += 1
                    try:
                        contents = await asyncio.to_thread(extract, html)
                    except Exception:
                        continue
                    if wrong_entity_guard(record, titles.get(url, ''), contents, url):
                        continue
                    candidates.extend((url, p) for p in passages(contents))
            if not candidates:
                return {'status': 'no_web_results' if successful else 'web_unreachable', 'query': query, 'provider': provider_name, 'provider_calls': provider_calls, 'provider_attempts': provider_attempts}
            chosen = await asyncio.to_thread(rerank, question, candidates[:80], models, budget if budget is not None else config.CONTEXT_BUDGET)
            if not chosen:
                return {'status': 'no_web_results', 'query': query, 'provider': provider_name, 'provider_calls': provider_calls, 'provider_attempts': provider_attempts}
            docs = await asyncio.to_thread(registry_save, config.DATA / 'museum.db', ident, query, request_id, chosen)
            return {'status': 'ok', 'query': query, 'provider': provider_name, 'provider_calls': provider_calls, 'provider_attempts': provider_attempts, 'cache_hit': False, 'passages': docs}
    except (TimeoutError, SearchFailure, httpx.HTTPError, OSError, ImportError):
        return {'status': 'web_unreachable', 'query': query, 'provider': provider_name, 'provider_calls': int(getattr(search_provider, 'call_count', 0)), 'provider_attempts': list(getattr(search_provider, 'provider_attempts', []))}
