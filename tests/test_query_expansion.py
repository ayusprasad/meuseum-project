from backend.app.rag.crag import expand_query, plan
from backend.app.rag.structured import structured_answer


def test_short_field_question_uses_exact_catalogue_value():
    answer = structured_answer('size of this artifact', {'Dimensions': '62.5 x 46.8 x 33.4 cm'})
    assert answer and '62.5 x 46.8 x 33.4 cm' in answer


def test_query_expansion_preserves_question_and_adds_field_terms():
    assert expand_query('how big is this object?').startswith('how big is this object?')
    assert 'dimensions' in expand_query('how big is this object?')
    assert expand_query('what does it symbolize?') == 'what does it symbolize?'


def test_weak_field_query_uses_expanded_retrieval_without_lowering_thresholds():
    class Models:
        def ranked(self, ident, question, chunks, trace):
            return [(0.8 if 'dimensions' in question else 0.1, chunks[0])]

    result = plan('how big is it?', [{'page': 1, 'text': 'Dimensions: 62 cm.'}], Models(), 'CMA-1')
    assert result['branch'] == 'CORRECT'
    assert '62 cm' in result['context']
