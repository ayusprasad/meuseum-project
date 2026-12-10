import pytest
import numpy as np  # noqa: F401

# Windows FAISS native DLL must initialize on the test runner's main thread.
import faiss  # noqa: F401
import re

@pytest.fixture(autouse=True)
def legacy_web_mode_for_existing_tests(monkeypatch, request):
    """Existing tests opt into pre-auth/offline-MySQL defaults; integration tests opt in explicitly."""
    from backend.app import config
    monkeypatch.setattr(config, 'ROAMING_RAG', False)
    monkeypatch.setattr(config, 'AUTH_ENABLED', False)
    # Keep TestClient startup deterministic; production launcher exercises the background path.
    monkeypatch.setattr(config, 'BACKGROUND_MODEL_STARTUP', False)
    if request.node.name != 'test_live_chat_persists_answer_scores_sources_and_feedback_to_mysql':
        monkeypatch.setattr(config, 'MYSQL_ENABLED', False)

@pytest.fixture
def traced_plan(monkeypatch):
    """A vector-stage double using actual stored chunks and explicit observations."""
    import backend.app.main as main
    from backend.app.rag.integrity import chunk_reference
    def install(branch='CORRECT', hits=True):
        def plan(question,chunks,models,ident,trace):
            row=next(c for c in chunks if c.get('section') != 'details')
            ref=chunk_reference(ident,row)
            if trace is not None:
                trace.data['vector_db'].update(queried=True,artifact_id=ident,collection='fake.faiss',embedder='fake-embedder',hits=[{'chunk_id':ref['id'],'distance':0.1}] if hits else [],chunk_ids=[ref['id']] if hits else [],pages=[row['page']] if hits else [])
                trace.data['bm25_hits']=[{'chunk_id':ref['id'],'score':1.0}]
                trace.data['reranker_scores']=[{'chunk_id':ref['id'],'score':1.0}]
                trace.data['crag_label']=branch
            return {'branch':branch,'score':0.5,'context':'','pages':[row['page']],'ranked':[(1.0,row)]}
        monkeypatch.setattr(main,'plan',plan)
    return install

@pytest.fixture
def successful_generation(monkeypatch):
    import backend.app.main as main
    from backend.app.rag.generate import request_stats, prompt_hash, build_messages
    calls=[]
    async def stream(client, question, context, record_prefix=None, history=None, trace=None, strict=False, temperature=None):
        stats=request_stats.get()
        if stats is None:
            yield 'ready'
            return
        calls.append('generate'); stats['llm_calls']+=1; stats['generation_calls']=1
        stats['response_model']=main.config.LLM_MODEL
        stats['usage']={'prompt_tokens':42,'completion_tokens':7}
        if trace is not None:
            trace.data['generation']['prompt_sha256']=prompt_hash(build_messages(question,context,record_prefix,history))
            trace.data['generation']['chunk_ids']=list(trace.data['refinement'].get('selected_chunk_ids',[]))
            trace.data['generation']['evidence']=list(trace.data['refinement'].get('selected_chunks',[]))
        source=re.sub(r'\[page\s+\d+\]\s*','',context,flags=re.I).strip()
        sentence=re.split(r'(?<=[.!?])\s+',source)[0]
        yield sentence
    monkeypatch.setattr(main,'stream_answer',stream)
    return calls
