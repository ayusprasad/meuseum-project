import numpy as np
from backend.app.scoring import scorer


def test_one_sentence_supported_material_is_passed():
    result=scorer.score_answer('unused','A-1','What material?','Material: bronze.',{'path':'structured_fast_path'},'', 'Materials and technique: bronze.')
    assert result['faithfulness']==100
    assert result['supported_count']==1 and result['scored_sentence_count']==1
    assert result['hallucination_check']=='Passed'


def test_three_supported_sentences_are_counted_individually():
    text='Material: bronze. Date: 1888. Place: India.'
    result=scorer.score_answer('unused','A-1','What are the details?',text,{'path':'structured_fast_path'},'', 'Materials: bronze. Date: 1888. Culture or place: India.')
    assert result['faithfulness']==100
    assert result['supported_count']==3 and result['scored_sentence_count']==3


def test_changed_number_or_date_is_unsupported():
    assert not scorer.support('The object dates to 1889.','Date: 1888.')['supported']
    assert not scorer.support('The figure is 17 cm tall.','Dimensions: 18 cm.')['supported']


def test_one_supported_plus_one_invented_is_one_of_two():
    result=scorer.score_answer('unused','A-1','What details?','Material: bronze. It was made on Mars.',{'path':'structured_fast_path'},'', 'Materials: bronze.')
    assert result['faithfulness']==50
    assert result['supported_count']==1 and result['unsupported_count']==1
    assert result['hallucination_check']=='Review needed'


def test_score_changes_with_the_evidence_support_of_the_answer():
    trace={'path':'structured_fast_path'}
    supported=scorer.score_answer('unused','A-1','What material?','Material: bronze.',trace,'','Materials: bronze.')
    unsupported=scorer.score_answer('unused','A-1','What material?','Material: glass.',trace,'','Materials: bronze.')
    assert supported['faithfulness']==100
    assert unsupported['faithfulness']==0
    assert supported['hallucination_check']=='Passed'
    assert unsupported['hallucination_check']=='Likely unsupported'


def test_refusals_greetings_and_source_lines_are_not_claims():
    assert scorer.sentences('Hello!\nI can’t find that in the record.\nSources: https://example.com')==[]
    result=scorer.score_answer('unused','A-1','Hi','Hello!',{'path':'structured_fast_path'},'', 'Material: bronze.')
    assert result['scored_sentence_count']==0 and result['faithfulness'] is None
    refused=scorer.score_answer('unused','A-1','Unknown','I do not know.',{'path':'refusal_no_llm'},'', '')
    assert refused['faithfulness'] is None and refused['hallucination_check']=='N/A'


def test_abbreviations_bullets_and_citations_split_without_claim_loss():
    assert scorer.sentences('Dr. Rao lists bronze [p.1].\n- Date: 1888. See Fig. 2.') == ['Dr. Rao lists bronze.', 'Date: 1888.', 'See Fig. 2.']


def test_swapped_subject_object_relation_is_unsupported():
    answer='The Cleveland Museum of Art sold this portrait to London.'
    context='David Tremayne Ltd., London, sold to the Cleveland Museum of Art.'
    result=scorer.support(answer,context)
    assert result['relation_mismatch'] and not result['supported']


def test_embedding_and_minilm_only_break_a_lexical_tie():
    class Embedder:
        def encode(self,texts,normalize_embeddings=True):
            return np.asarray([[1.0,0.0],[0.99,0.01]],dtype='float32')
    class CrossEncoder:
        def predict(self,pairs):return [2.0]
    result=scorer.support('A statuette portrays a ruler.','The small figure depicts a leader.',embedder=Embedder(),cross_encoder=CrossEncoder())
    assert result['support_method']=='semantic_tiebreaker' and result['supported']
    guarded=scorer.support('The figure is from Mars in 1889.','The figure dates to 1888.',embedder=Embedder(),cross_encoder=CrossEncoder())
    assert not guarded['supported'] and guarded['number_mismatch']


def test_estimated_accuracy_is_monotonic_and_missing_inputs_are_na(monkeypatch):
    monkeypatch.setattr(scorer,'_CALIBRATION',{'method':'isotonic_pav','isotonic_blocks':[{'x_max':0.3,'prob':0.4},{'x_max':0.7,'prob':0.8},{'x_max':1,'prob':0.95}]})
    low,_=scorer.estimate_accuracy(10,.1,.2,.5,.5)
    high,_=scorer.estimate_accuracy(90,.9,.2,.5,.5)
    assert low==40 and high==80 and high>low
    assert scorer.estimate_accuracy(90,.9,None,.5,.5)==(None,None)


def test_path_calibration_uses_the_matching_monotonic_fit(monkeypatch):
    monkeypatch.setattr(scorer,'_CALIBRATION',{'method':'isotonic_pav','isotonic_by_path':{
        'corrective_rag_local':[{'x_max':0.55,'prob':0.4},{'x_max':1,'prob':0.6}]}})
    low,_=scorer.estimate_accuracy(10,.1,.2,.5,.5,'corrective_rag_local')
    high,_=scorer.estimate_accuracy(90,.9,.2,.5,.5,'corrective_rag_local')
    assert low==40 and high==60
    uncalibrated,_=scorer.estimate_accuracy(90,.9,.2,.5,.5,'corrective_rag_web')
    assert uncalibrated is None


def test_sparse_or_extrapolated_accuracy_is_not_presented_as_a_number(monkeypatch):
    monkeypatch.setattr(scorer, '_CALIBRATION', {'method': 'isotonic_pav', 'isotonic_by_path': {
        'corrective_rag_local': [{'x_max': .8, 'prob': .4, 'n': 8},
                                 {'x_max': .81, 'prob': .54, 'n': 11}]}})
    assert scorer._calibrate(.7, 'corrective_rag_local') is None
    assert scorer._calibrate(.95, 'corrective_rag_local') is None
