from scripts.eval import norm,refusal,specifics,sample_stratified

def test_normalization_and_refusal():
    assert norm('Oil-on Canvas!')=='oil on canvas'
    assert refusal("I don't know; the museum records don't cover that.")
    assert not refusal('It was created in 1900.')

def test_number_check_does_not_flag_question_or_source():
    assert specifics('In 1900, maybe 2040.','Date: 1900','What happened in 2040?')==[]
    assert specifics('It was made in 1977.','Date: 1900','When?')==['1977']

def test_pilot_is_deterministic_and_stratified():
    rows=[{'category':x,'id':f'{x}-{i}'} for x in ('field','off_topic','narrative') for i in range(4)]
    result=sample_stratified(rows,6)
    assert result==sample_stratified(rows,6)
    assert {x['category'] for x in result}=={'field','off_topic','narrative'}
