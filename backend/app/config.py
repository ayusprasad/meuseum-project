import os
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]
DATA=ROOT/'data'
env_file=ROOT/'.env'
if env_file.exists():
    for line in env_file.read_text(encoding='utf8').splitlines():
        if '=' in line and not line.lstrip().startswith('#'):
            key,value=line.split('=',1)
            os.environ.setdefault(key.strip(),value.strip().strip('"').strip("'"))
LLM_BASE_URL=os.getenv('LLM_BASE_URL','').rstrip('/')
LLM_API_KEY=os.getenv('LLM_API_KEY','')
LLM_MODEL=os.getenv('LLM_MODEL','')
LLM_FAST_MODEL=os.getenv('LLM_FAST_MODEL') or LLM_MODEL
T_HIGH=float(os.getenv('T_HIGH','0.65'))
T_LOW=float(os.getenv('T_LOW','0.25'))
T_VERY_LOW=float(os.getenv('T_VERY_LOW','0.000014'))
DEBUG_TRACE=os.getenv('DEBUG_TRACE','false').lower()=='true'
DEBUG=os.getenv('DEBUG','false').lower()=='true'
ENABLE_LOCAL_MODELS=os.getenv('ENABLE_LOCAL_MODELS','false').lower()=='true'
CONTEXT_BUDGET=int(os.getenv('CONTEXT_BUDGET','350'))
BROAD_CONTEXT_BUDGET=int(os.getenv('BROAD_CONTEXT_BUDGET','500'))
ENABLE_ANSWER_CACHE=os.getenv('ENABLE_ANSWER_CACHE','true').lower()=='true'
ENABLE_WEB_FALLBACK=os.getenv('ENABLE_WEB_FALLBACK','true').lower()=='true'
WEB_SEARCH_PROVIDER=os.getenv('WEB_SEARCH_PROVIDER','ddgs').lower()
WEB_TOTAL_BUDGET_S=float(os.getenv('WEB_TOTAL_BUDGET_S','5'))
WEB_FETCH_TIMEOUT_S=float(os.getenv('WEB_FETCH_TIMEOUT_S','3'))
WEB_MAX_BYTES=int(os.getenv('WEB_MAX_BYTES','1000000'))
WEB_TOP_RESULTS=min(5,max(1,int(os.getenv('WEB_TOP_RESULTS','5'))))
WEB_ALLOW_DOMAINS=tuple(x.strip().lower().lstrip('*.') for x in os.getenv('WEB_ALLOW_DOMAINS','wikipedia.org,britannica.com,edu,gov,artmuseum.org,museum.org,clevelandart.org,metmuseum.org,si.edu,nga.gov').split(',') if x.strip())
WEB_BLOCK_DOMAINS=tuple(x.strip().lower().lstrip('*.') for x in os.getenv('WEB_BLOCK_DOMAINS','facebook.com,instagram.com,reddit.com,tiktok.com,x.com,twitter.com,quora.com,pinterest.com,stackoverflow.com,stackexchange.com,ehow.com,answers.com,buzzfeed.com').split(',') if x.strip())
WEB_SEARCH_API_KEY=os.getenv('WEB_SEARCH_API_KEY','')
CORS_ORIGINS=os.getenv('CORS_ORIGINS','http://localhost:5173,http://127.0.0.1:5173').split(',')

STT_BACKEND=os.getenv('STT_BACKEND','auto').lower()
STT_MODEL=os.getenv('STT_MODEL','tiny.en')
SERVE_FRONTEND=os.getenv('SERVE_FRONTEND','false').lower()=='true'
