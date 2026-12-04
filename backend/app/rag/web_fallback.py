"""Optional search adapter. Only the configured provider is contacted."""
from urllib.parse import urlsplit
import httpx
from .. import config

async def search(client,query):
    if not config.ENABLE_WEB_FALLBACK or not config.WEB_SEARCH_URL:return None
    provider=urlsplit(config.WEB_SEARCH_URL)
    if provider.scheme!='https' or not provider.hostname or provider.username or provider.password:
        return None
    headers={'Authorization':f'Bearer {config.WEB_SEARCH_API_KEY}'} if config.WEB_SEARCH_API_KEY else {}
    try:
        response=await client.get(config.WEB_SEARCH_URL,params={'q':query},headers=headers,timeout=8,follow_redirects=False)
        response.raise_for_status();data=response.json()
        for item in data.get('results',[])[:5]:
            source=urlsplit(str(item.get('url','')))
            snippet=str(item.get('snippet','')).strip()
            if source.scheme in ('http','https') and source.hostname and not source.username and not source.password and snippet:
                return {'url':source.geturl(),'snippet':snippet[:1600]}
    except (httpx.HTTPError,ValueError,TypeError,AttributeError):return None
    return None
