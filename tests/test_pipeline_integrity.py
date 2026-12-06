import sqlite3

from backend.app.rag.integrity import chunk_reference, pre_generation_gate


def fixture(tmp_path):
    path = tmp_path / 'museum.db'
    with sqlite3.connect(path) as db:
        db.execute('CREATE TABLE chunks (artifact_id TEXT, page INTEGER, section TEXT, text TEXT)')
        db.execute('INSERT INTO chunks VALUES (?, ?, ?, ?)', ('A', 2, 'catalogue', 'The vessel is bronze.'))
    ref = chunk_reference('A', {'page': 2, 'section': 'catalogue', 'text': 'The vessel is bronze.'})
    vector = {'queried': True, 'artifact_id': 'A', 'hits': [{'id': ref['id'], 'distance': 0.1}]}
    return path, ref, vector


def test_valid_chunk_rechecked_and_exactly_present(tmp_path):
    path, ref, vector = fixture(tmp_path)
    assert pre_generation_gate(path, 'A', vector, '[page 2] The vessel is bronze.', [ref])['passed']


def test_empty_vector_hits_fail(tmp_path):
    path, ref, vector = fixture(tmp_path)
    vector['hits'] = []
    result = pre_generation_gate(path, 'A', vector, ref['text'], [ref])
    assert not result['passed']
    assert {'name': 'vector_hits_nonempty', 'ok': False} in result['checks']


def test_tampered_or_nonexistent_chunk_fails(tmp_path):
    path, ref, vector = fixture(tmp_path)
    for altered in ({**ref, 'text_sha256': '0' * 64}, {**ref, 'id': 'missing'},
                    chunk_reference('A', {'page': 2, 'section': 'catalogue', 'text': 'Invented text.'})):
        assert not pre_generation_gate(path, 'A', vector, altered['text'], [altered])['passed']


def test_wrong_artifact_or_missing_verbatim_text_fails(tmp_path):
    path, ref, vector = fixture(tmp_path)
    assert not pre_generation_gate(path, 'B', vector, ref['text'], [ref])['passed']
    assert not pre_generation_gate(path, 'A', vector, 'The vessel is gold.', [ref])['passed']


def test_visitor_question_cannot_substitute_for_missing_context(tmp_path):
    path, ref, vector = fixture(tmp_path)
    result=pre_generation_gate(path,'A',vector,'Question: '+ref['text'],[ref],context='')
    assert not result['passed']
    assert {'name':'context_nonempty','ok':False} in result['checks']


def test_trace_rotation_and_lookup(tmp_path,monkeypatch):
    from backend.app.rag import trace as module
    monkeypatch.setattr(module,'MAX_BYTES',1)
    first=module.PipelineTrace('A');second=module.PipelineTrace('B')
    module.append_trace(tmp_path,first);module.append_trace(tmp_path,second)
    assert (tmp_path/'traces.jsonl.1').exists()
    assert module.find_trace(tmp_path,first.data['request_id'])['artifact_id']=='A'
    assert module.find_trace(tmp_path,second.data['request_id'])['artifact_id']=='B'
    assert module.find_trace(tmp_path,'../traces.jsonl') is None
