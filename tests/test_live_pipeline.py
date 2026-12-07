import json
import pytest
from fastapi.testclient import TestClient
import backend.app.main as main
from backend.app.rag.integrity import chunk_reference
from backend.app.rag.generate import request_stats


def events(response):
    result={}
    for block in response.text.split('\n\n'):
        lines=block.splitlines()
        if len(lines)>=2 and lines[0].startswith('event: ') and lines[1].startswith('data: '):
            result.setdefault(lines[0][7:],[]).append(json.loads(lines[1][6:]))
    return result


@pytest.fixture
def client(monkeypatch, successful_generation):
    monkeypatch.setattr(main.config,'LLM_BASE_URL','http://provider.invalid/v1')
    monkeypatch.setattr(main.config,'LLM_MODEL','mock')
    monkeypatch.setattr(main.config,'LLM_FAST_MODEL','mock')
    monkeypatch.setattr(main.config,'ENABLE_ANSWER_CACHE',False)
    with TestClient(main.app) as c:
        main.limits.clear()
        yield c


def chat(client,question='Describe the figure on the horse'):
    return events(client.post('/api/chat',json={'artifact_id':'CMA-101358','question':question}))


@pytest.mark.parametrize('failure', ['empty_hits','unknown_id','tampered_hash','other_artifact','missing_verbatim','empty_context'])
def test_live_gate_blocks_all_model_calls(client,monkeypatch,traced_plan,successful_generation,failure):
    traced_plan(hits=failure!='empty_hits')
    if failure!='empty_hits':
        original=main.select_verified_context
        def altered(ident,question,ranked,budget,trace,spans):
            context,pages,refs=original(ident,question,ranked,budget,trace,spans)
            assert refs
            if failure=='unknown_id': refs[0]['id']='unknown'
            elif failure=='tampered_hash': refs[0]['text_sha256']='0'*64
            elif failure=='other_artifact':
                foreign=main.state['chunks']['CMA-102578'][0]
                refs[0]=chunk_reference('CMA-102578',foreign)
                context=foreign['text']
            elif failure=='missing_verbatim': context='A different passage.'
            elif failure=='empty_context': context=''
            return context,pages,refs
        monkeypatch.setattr(main,'select_verified_context',altered)
    ev=chat(client)
    done=ev['done'][0]
    assert not successful_generation and done['pipeline']['path']=='refusal_no_llm'
    assert done['pipeline']['llm']['used'] is False
    assert done['pipeline']['integrity']['passed'] is False
    assert any(not c['ok'] for c in done['pipeline']['integrity']['checks'])
    assert not ev.get('error')


def test_structured_fast_path_and_trace_endpoint(client,monkeypatch,successful_generation):
    monkeypatch.setattr(main.config,'DEBUG',True)
    ev=chat(client,'What materials were used?')
    done=ev['done'][0]; pipeline=done['pipeline']
    assert pipeline['path']=='structured_fast_path' and pipeline['source']=='structured record'
    assert pipeline['llm']['used'] is False and not successful_generation
    fetched=client.get('/api/trace/'+done['request_id'])
    assert fetched.status_code==200 and fetched.json()['request_id']==done['request_id']
    monkeypatch.setattr(main.config,'DEBUG',False)
    assert client.get('/api/trace/'+done['request_id']).status_code==404


def test_generic_overview_stays_on_record_without_web_or_llm(client,successful_generation):
    ev=chat(client,'what this artifact is about')
    pipeline=ev['done'][0]['pipeline']
    assert pipeline['path']=='structured_fast_path' and pipeline['source']=='structured record'
    assert pipeline['integrity']['passed'] and not pipeline['web']['used'] and not successful_generation


def test_persisted_trace_excludes_visitor_question(client,monkeypatch,traced_plan):
    traced_plan();monkeypatch.setattr(main.config,'DEBUG',True)
    marker='PRIVATE_VISITOR_SECRET_96a2c1'
    ev=chat(client,'Describe this figure '+marker)
    stored=client.get('/api/trace/'+ev['done'][0]['request_id']).json()
    assert marker not in json.dumps(stored)


def test_success_and_cache_have_original_provenance(client,monkeypatch,traced_plan,successful_generation):
    traced_plan();monkeypatch.setattr(main.config,'ENABLE_ANSWER_CACHE',True)
    a=chat(client)['done'][0]; b=chat(client)['done'][0]
    assert a['pipeline']['path']=='corrective_rag_local' and a['pipeline']['integrity']['passed'] is True
    assert a['pipeline']['llm']['used'] and a['pipeline']['llm']['output_tokens']==7
    assert b['pipeline']['path']=='cache_hit' and not b['pipeline']['llm']['used']
    assert b['pipeline']['original_request_id']==a['request_id']
    monkeypatch.setattr(main.config,'DEBUG',True)
    trace=client.get('/api/trace/'+b['request_id']).json()
    assert trace['original_request_id']==a['request_id'] and trace['original_provenance']['generation']['chunk_ids']
    assert trace['original_provenance']['request_id']==a['request_id'] and trace['original_provenance']['llm']['output_tokens']==7
    assert len(successful_generation)==1


def test_sse_order_for_generated_answer(client,traced_plan):
    traced_plan()
    response=client.post('/api/chat',json={'artifact_id':'CMA-101358','question':'Describe the figure on the horse'})
    kinds=[line[7:] for line in response.text.splitlines() if line.startswith('event: ')]
    assert kinds[0]=='status' and kinds.index('token')<kinds.index('sources')<kinds.index('done')
    assert response.headers['x-request-id']==events(response)['done'][0]['request_id']


def test_unknown_artifact_has_request_id(client,monkeypatch):
    monkeypatch.setattr(main.config,'DEBUG',True)
    response=client.post('/api/chat',json={'artifact_id':'missing','question':'Describe it'})
    assert response.status_code==404
    trace=client.get('/api/trace/'+response.headers['x-request-id']).json()
    assert trace['integrity']['passed'] is False and trace['path']=='refusal_no_llm'


def test_cache_rechecks_original_evidence(client,monkeypatch,traced_plan,tmp_path,successful_generation):
    import shutil, sqlite3
    traced_plan();monkeypatch.setattr(main.config,'ENABLE_ANSWER_CACHE',True)
    shutil.copy2(main.config.DATA/'museum.db',tmp_path/'museum.db')
    monkeypatch.setattr(main.config,'DATA',tmp_path)
    ident='CMA-101358'; original=list(main.state['chunks'][ident])
    try:
        first=chat(client)['done'][0]
        assert first['pipeline']['path']=='corrective_rag_local' and len(original)>1
        with sqlite3.connect(tmp_path/'museum.db') as db:
            db.execute('DELETE FROM chunks WHERE artifact_id=? AND page=? AND section=? AND text=?',
                       (ident,original[0]['page'],original[0]['section'],original[0]['text']))
        main.state['chunks'][ident]=original[1:]
        second=chat(client)['done'][0]
        assert second['pipeline']['path']=='refusal_no_llm' and not second['pipeline']['integrity']['passed']
        assert {'name':'cached_chunk_database_match','ok':False} in second['pipeline']['integrity']['checks']
        assert len(successful_generation)==1
    finally:
        main.state['chunks'][ident]=original


@pytest.mark.parametrize('mode',['empty_usage','wrong_model','error_text'])
def test_postcheck_rejects_unverifiable_provider_response(client,monkeypatch,traced_plan,mode):
    traced_plan()
    async def invalid(*args,**kwargs):
        stats=request_stats.get(); stats['llm_calls']+=1; stats['generation_calls']=1
        stats['response_model']='wrong' if mode=='wrong_model' else 'mock'
        stats['usage']={'prompt_tokens':3,'completion_tokens':0 if mode=='empty_usage' else 2}
        yield 'Error: provider failed' if mode=='error_text' else 'A purported answer.'
    monkeypatch.setattr(main,'stream_answer',invalid)
    ev=chat(client)
    assert ev.get('error') and ev['done'][0]['error'] is True
    assert ev['done'][0]['pipeline']['integrity']['passed'] is False
