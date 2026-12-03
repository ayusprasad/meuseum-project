"""Exercise the configured generation and fast-model OpenAI-compatible calls."""
import asyncio
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import httpx
from backend.app import config
from backend.app.rag.generate import stream_answer, fast_json

async def main():
    if not config.LLM_BASE_URL or not config.LLM_MODEL or not config.LLM_FAST_MODEL:
        raise RuntimeError('Missing LLM_BASE_URL, LLM_MODEL or LLM_FAST_MODEL')
    async with httpx.AsyncClient(trust_env=False) as client:
        tokens=[]
        async for token in stream_answer(client, 'What material is the object?', '[page 1] The object is made of bronze.'):
            tokens.append(token)
        answer=''.join(tokens)
        if not answer.strip(): raise RuntimeError('Generation returned no content')
        print('Generation smoke:',answer,flush=True)
        result=await fast_json(client,'Return JSON containing a boolean field named supported.',{'text':'bronze'})
        if not isinstance(result,dict) or not isinstance(result.get('supported'),bool):
            raise RuntimeError('Fast-model JSON smoke returned an invalid response')
        print('Fast-model JSON smoke:',result,flush=True)

if __name__=='__main__': asyncio.run(main())
