import logging
import ipaddress
import os
from urllib.parse import urlsplit
from pathlib import Path
from .env_loader import load_environment

ROOT=Path(__file__).resolve().parents[2]
load_environment(ROOT)
DATA=Path(os.getenv('MUSEUM_DATA_DIR',str(ROOT/'data'))).expanduser().resolve()

LLM_BASE_URL=os.getenv('LLM_BASE_URL','').rstrip('/')
LLM_API_KEY=os.getenv('LLM_API_KEY','')
LLM_MODEL=os.getenv('LLM_MODEL','')
LLM_FAST_MODEL=os.getenv('LLM_FAST_MODEL') or LLM_MODEL
T_HIGH=float(os.getenv('T_HIGH','0.65'))
T_LOW=float(os.getenv('T_LOW','0.25'))
T_VERY_LOW=float(os.getenv('T_VERY_LOW','0.000014'))
HALLUC_PASS=float(os.getenv('HALLUC_PASS','90'))
HALLUC_REVIEW=float(os.getenv('HALLUC_REVIEW','50'))
UNSUPPORTED_POLICY=os.getenv('UNSUPPORTED_POLICY','remove').strip().lower()
DEBUG_TRACE=os.getenv('DEBUG_TRACE','false').lower()=='true'
DEBUG=os.getenv('DEBUG','false').lower()=='true'
ENABLE_LOCAL_MODELS=os.getenv('ENABLE_LOCAL_MODELS','false').lower()=='true'
BACKGROUND_MODEL_STARTUP=os.getenv('BACKGROUND_MODEL_STARTUP','true').lower()=='true'
CONTEXT_BUDGET=int(os.getenv('CONTEXT_BUDGET','350'))
BROAD_CONTEXT_BUDGET=int(os.getenv('BROAD_CONTEXT_BUDGET','500'))
ENABLE_ANSWER_CACHE=os.getenv('ENABLE_ANSWER_CACHE','true').lower()=='true'
DASHBOARD_LLM_PLAN=os.getenv('DASHBOARD_LLM_PLAN','false').lower()=='true'
DASHBOARD_INTENT_HIGH=float(os.getenv('DASHBOARD_INTENT_HIGH','0.80'))
DASHBOARD_INTENT_LOW=float(os.getenv('DASHBOARD_INTENT_LOW','0.35'))
DASHBOARD_INTENT_MARGIN=float(os.getenv('DASHBOARD_INTENT_MARGIN','0.12'))
DASHBOARD_ASK_PER_MINUTE=max(1,int(os.getenv('DASHBOARD_ASK_PER_MINUTE','30')))
ENABLE_WEB_FALLBACK=os.getenv('ENABLE_WEB_FALLBACK','true').lower()=='true'
ROAMING_RAG=os.getenv('ROAMING_RAG','true').lower()=='true'
WEB_SEARCH_PROVIDER=os.getenv('WEB_SEARCH_PROVIDER','auto').lower()
DEFAULT_WEB_USER_AGENT='MuseumGuide/2.0 (https://github.com/ayusprasad/meuseum-project)'

def search_user_agent(value):
    agent=(value or '').strip()
    if not agent or ('configure' in agent.casefold() and 'contact' in agent.casefold()):
        return DEFAULT_WEB_USER_AGENT
    return agent

WEB_USER_AGENT=search_user_agent(os.getenv('WEB_USER_AGENT'))
WEB_DDGS_BACKENDS=os.getenv('WEB_DDGS_BACKENDS','bing,duckduckgo')
WIKIPEDIA_REQUEST_INTERVAL_S=1.0
WEB_TOTAL_BUDGET_S=float(os.getenv('WEB_TOTAL_BUDGET_S','5'))
WEB_FETCH_TIMEOUT_S=float(os.getenv('WEB_FETCH_TIMEOUT_S','3'))
WEB_MAX_BYTES=int(os.getenv('WEB_MAX_BYTES','1000000'))
WEB_TOP_RESULTS=min(5,max(1,int(os.getenv('WEB_TOP_RESULTS','5'))))
WEB_ALLOW_DOMAINS=tuple(x.strip().lower().lstrip('*.') for x in os.getenv('WEB_ALLOW_DOMAINS','wikipedia.org,wikimedia.org,britannica.com,edu,gov,artmuseum.org,museum.org,clevelandart.org,metmuseum.org,si.edu,nga.gov').split(',') if x.strip())
WEB_BLOCK_DOMAINS=tuple(x.strip().lower().lstrip('*.') for x in os.getenv('WEB_BLOCK_DOMAINS','facebook.com,instagram.com,reddit.com,tiktok.com,x.com,twitter.com,quora.com,pinterest.com,stackoverflow.com,stackexchange.com,ehow.com,answers.com,buzzfeed.com').split(',') if x.strip())
WEB_SEARCH_API_KEY=os.getenv('WEB_SEARCH_API_KEY','')
OPENAI_API_KEY=os.getenv('OPENAI_API_KEY','')
OPENAI_WEB_MODEL=os.getenv('OPENAI_WEB_MODEL','gpt-6.1-terra')
OPENAI_WEB_TIMEOUT_S=float(os.getenv('OPENAI_WEB_TIMEOUT_S','18'))
LAN_MODE=os.getenv('LAN_MODE','false').lower()=='true'
ADMIN_LOCALHOST_ONLY=os.getenv('ADMIN_LOCALHOST_ONLY','true').lower()=='true'
_RAW_ORIGINS=os.getenv('ALLOWED_ORIGINS') or os.getenv('CORS_ORIGINS') or 'http://localhost:5173,http://127.0.0.1:5173'
CORS_ORIGINS=[x.strip().rstrip('/') for x in _RAW_ORIGINS.split(',') if x.strip() and x.strip()!='*']
ALLOWED_ORIGINS=CORS_ORIGINS

STT_BACKEND=os.getenv('STT_BACKEND','auto').lower()
STT_MODEL=os.getenv('STT_MODEL','small.en')
SERVE_FRONTEND=os.getenv('SERVE_FRONTEND','false').lower()=='true'

REQUEST_TIMEOUT_S=float(os.getenv('REQUEST_TIMEOUT_S','30'))
FIRST_TOKEN_TIMEOUT_S=float(os.getenv('FIRST_TOKEN_TIMEOUT_S','35'))
MAX_CONCURRENT_LLM=max(1,int(os.getenv('MAX_CONCURRENT_LLM','2')))
MAX_LLM_QUEUE=max(1,int(os.getenv('MAX_LLM_QUEUE','8')))
WEB_DAILY_QUOTA=max(1,int(os.getenv('WEB_DAILY_QUOTA','80')))
UPLOAD_ENABLED=os.getenv('UPLOAD_ENABLED','false' if LAN_MODE else 'true').lower()=='true'
UPLOAD_REQUIRE_ADMIN_APPROVAL=os.getenv('UPLOAD_REQUIRE_ADMIN_APPROVAL','true' if LAN_MODE else 'false').lower()=='true'
UPLOAD_RATE_LIMIT_PER_HOUR=max(1,int(os.getenv('UPLOAD_RATE_LIMIT_PER_HOUR','30')))
UPLOAD_MAX_MB=max(1,int(os.getenv('UPLOAD_MAX_MB','25')))
UPLOAD_MAX_PAGES=max(1,int(os.getenv('UPLOAD_MAX_PAGES','40')))
UPLOAD_MIN_WORDS=max(1,int(os.getenv('UPLOAD_MIN_WORDS','20')))
UPLOAD_RELEVANCE_TERMS=tuple(x.strip().lower() for x in os.getenv('UPLOAD_RELEVANCE_TERMS','museum,artifact,artefact,collection,gallery,painting,sculpture,ceramic,vessel,portrait,artwork,art,exhibit,artist,bronze,textile,manuscript,inscription').split(',') if x.strip())
DUP_SIM_THRESHOLD=float(os.getenv('DUP_SIM_THRESHOLD','0.985'))
DUP_CHUNK_OVERLAP=float(os.getenv('DUP_CHUNK_OVERLAP','0.90'))
WATCH_INTERVAL_S=max(1.0,float(os.getenv('WATCH_INTERVAL_S','2')))
_upload_dir=Path(os.getenv('UPLOAD_DIR',str(DATA/'uploads')))
UPLOAD_DIR=(_upload_dir if _upload_dir.is_absolute() else ROOT/_upload_dir).resolve()
PUBLIC_BASE_URL=(os.getenv('PUBLIC_BASE_URL') or os.getenv('UPLOAD_QR_BASE_URL') or 'http://localhost:5174').rstrip('/')
UPLOAD_QR_BASE_URL=PUBLIC_BASE_URL

# Optional anonymous MySQL Q&A analytics. Keep this service bound to localhost.
MYSQL_ENABLED=os.getenv('MYSQL_ENABLED','false').lower()=='true'
MYSQL_HOST=os.getenv('MYSQL_HOST','127.0.0.1').strip()
MYSQL_PORT=int(os.getenv('MYSQL_PORT','3306'))
MYSQL_DB=os.getenv('MYSQL_DB','museum_logs').strip()
MYSQL_USER=os.getenv('MYSQL_USER','museum_app').strip()
MYSQL_PASSWORD=os.getenv('MYSQL_PASSWORD','')
MYSQL_SESSION_SALT=os.getenv('MYSQL_SESSION_SALT','')
MYSQL_LOG_RETENTION_DAYS=max(1,int(os.getenv('MYSQL_LOG_RETENTION_DAYS','365')))
AUTH_ENABLED=os.getenv('AUTH_ENABLED','true').lower()=='true'
AUDIENCE_LOGIN_REQUIRED=os.getenv('AUDIENCE_LOGIN_REQUIRED','false').lower()=='true'
PASSWORD_FORCE_CHANGE=os.getenv('PASSWORD_FORCE_CHANGE','false').lower()=='true'
AUTH_SESSION_HOURS=max(1,min(168,int(os.getenv('AUTH_SESSION_HOURS','8'))))
AUTH_IDLE_MINUTES=max(1,min(1440,int(os.getenv('AUTH_IDLE_MINUTES','30'))))
SMTP_ENABLED=os.getenv('SMTP_ENABLED','false').lower()=='true'
SMTP_HOST=os.getenv('SMTP_HOST','').strip()
SMTP_PORT=int(os.getenv('SMTP_PORT','587'))
SMTP_USER=os.getenv('SMTP_USER','').strip()
SMTP_PASSWORD=os.getenv('SMTP_PASSWORD','')
SMTP_FROM=os.getenv('SMTP_FROM','').strip()
MANAGER_NOTIFY_EMAIL=os.getenv('MANAGER_NOTIFY_EMAIL','').strip()
MUSEUM_NAME=os.getenv('MUSEUM_NAME','Museum Guide').strip() or 'Museum Guide'
MYSQL_READONLY_USER=os.getenv('MYSQL_READONLY_USER','museum_readonly').strip()
MYSQL_READONLY_PASSWORD=os.getenv('MYSQL_READONLY_PASSWORD','')
_STARTUP_READONLY_USER=MYSQL_READONLY_USER
_STARTUP_READONLY_PASSWORD=MYSQL_READONLY_PASSWORD


def _readonly_env_values(env_path: Path | None = None) -> tuple[str, str]:
    target: dict[str, str] = {}
    path = env_path or (ROOT / '.env')
    if path.is_file():
        from .env_loader import load_environment
        if env_path is None:
            load_environment(ROOT, target)
        else:
            load_environment(path.parent, target)
    user = (target.get('MYSQL_READONLY_USER') or os.getenv('MYSQL_READONLY_USER') or 'museum_readonly').strip()
    password = target.get('MYSQL_READONLY_PASSWORD')
    if password is None:
        password = os.getenv('MYSQL_READONLY_PASSWORD', '')
    return user, password


def resolve_readonly_credentials(env_path: Path | None = None) -> tuple[str, str]:
    """Resolve read-only credentials, lazily re-reading .env if unconfigured at startup or rotated on disk."""
    global MYSQL_READONLY_USER, MYSQL_READONLY_PASSWORD
    current_user = (MYSQL_READONLY_USER or 'museum_readonly').strip()
    current_pw = MYSQL_READONLY_PASSWORD or ''
    # Respect explicit in-process overrides (such as test monkeypatches).
    if current_pw != _STARTUP_READONLY_PASSWORD or current_user != _STARTUP_READONLY_USER:
        return current_user, current_pw
    disk_user, disk_pw = _readonly_env_values(env_path)
    if disk_pw and not disk_pw.startswith('replace-'):
        return disk_user, disk_pw
    return current_user, current_pw


def validate_config():
    """Validate configuration ranges and degrade misconfigured optional keys safely."""
    global WEB_SEARCH_PROVIDER
    log = logging.getLogger('museum')
    if MYSQL_HOST not in ('127.0.0.1', 'localhost') and not (os.getenv('DOCKER_CONTAINER') == 'true' and MYSQL_HOST == 'db'):
        raise ValueError('MYSQL_HOST must be localhost; Q&A logging is local-only.')
    if not (0.75 <= DUP_SIM_THRESHOLD <= 1):
        raise ValueError('DUP_SIM_THRESHOLD must be between 0.75 and 1.')
    if not (0.5 <= DUP_CHUNK_OVERLAP <= 1):
        raise ValueError('DUP_CHUNK_OVERLAP must be between 0.5 and 1.')
    if not UPLOAD_RELEVANCE_TERMS:
        raise ValueError('UPLOAD_RELEVANCE_TERMS must contain at least one term.')
    PUBLIC_BASE_URL_val = (UPLOAD_QR_BASE_URL or PUBLIC_BASE_URL).rstrip('/')
    qr_origin = urlsplit(PUBLIC_BASE_URL_val)
    local_host = qr_origin.hostname == 'localhost'
    try:
        address = ipaddress.ip_address(qr_origin.hostname or '')
        local_host = address.is_private and not address.is_unspecified and not address.is_multicast
    except ValueError:
        pass
    if not qr_origin.hostname or qr_origin.username or qr_origin.password or qr_origin.scheme not in ('http','https') or (qr_origin.scheme=='http' and not local_host):
        raise ValueError('PUBLIC_BASE_URL / UPLOAD_QR_BASE_URL must be HTTPS or a local/LAN origin.')
    for env_name in ('ALLOWED_ORIGINS', 'CORS_ORIGINS'):
        raw_val = os.getenv(env_name, '')
        if any(part.strip() == '*' for part in raw_val.split(',')):
            raise ValueError(f'{env_name} cannot contain wildcard "*".')
    if LAN_MODE and not CORS_ORIGINS:
        raise ValueError('ALLOWED_ORIGINS must specify at least one explicit origin when LAN_MODE=true.')
    if not (0.0 <= T_VERY_LOW < T_LOW < T_HIGH <= 1.0):
        raise ValueError(f'Invalid CRAG thresholds: require 0 <= T_VERY_LOW ({T_VERY_LOW}) < T_LOW ({T_LOW}) < T_HIGH ({T_HIGH}) <= 1.')
    if not (0.0 <= DASHBOARD_INTENT_LOW <= DASHBOARD_INTENT_HIGH <= 1.0):
        raise ValueError('DASHBOARD_INTENT_LOW and DASHBOARD_INTENT_HIGH must satisfy 0 <= LOW <= HIGH <= 1.')
    if not (0.0 <= DASHBOARD_INTENT_MARGIN <= 1.0):
        raise ValueError('DASHBOARD_INTENT_MARGIN must be between 0 and 1.')
    if not (0 <= HALLUC_REVIEW <= HALLUC_PASS <= 100):
        raise ValueError('HALLUC_REVIEW and HALLUC_PASS must satisfy 0 <= REVIEW <= PASS <= 100.')
    if UNSUPPORTED_POLICY not in ('flag','remove'):
        raise ValueError("UNSUPPORTED_POLICY must be 'flag' or 'remove'.")
    if CONTEXT_BUDGET <= 0 or BROAD_CONTEXT_BUDGET < CONTEXT_BUDGET:
        raise ValueError(f'Invalid context budgets: CONTEXT_BUDGET={CONTEXT_BUDGET}, BROAD_CONTEXT_BUDGET={BROAD_CONTEXT_BUDGET}.')
    if WEB_TOTAL_BUDGET_S <= 0 or WEB_FETCH_TIMEOUT_S <= 0 or WEB_MAX_BYTES <= 0:
        raise ValueError('WEB_TOTAL_BUDGET_S, WEB_FETCH_TIMEOUT_S, and WEB_MAX_BYTES must be positive.')
    if OPENAI_WEB_TIMEOUT_S <= 0:
        raise ValueError('OPENAI_WEB_TIMEOUT_S must be positive.')
    if STT_BACKEND not in ('auto', 'browser', 'server'):
        raise ValueError(f"Invalid STT_BACKEND '{STT_BACKEND}'; expected auto, browser, or server.")
    if WEB_SEARCH_PROVIDER not in ('auto', 'ddgs', 'wikipedia', 'tavily', 'brave', 'openai'):
        raise ValueError(f"Invalid WEB_SEARCH_PROVIDER '{WEB_SEARCH_PROVIDER}'; expected auto, ddgs, wikipedia, tavily, or brave, or openai.")
    if WEB_SEARCH_PROVIDER == 'tavily' and not WEB_SEARCH_API_KEY:
        log.warning("WEB_SEARCH_PROVIDER='tavily' has no API key; using Wikipedia (keyless) then ddgs")
    if WEB_SEARCH_PROVIDER == 'brave' and not WEB_SEARCH_API_KEY:
        log.warning("WEB_SEARCH_PROVIDER='brave' has no API key; using Wikipedia (keyless) then ddgs")
