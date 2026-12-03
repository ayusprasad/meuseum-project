from backend.app.rag.crag import groundedness

def test_supported_dates_measurements_and_names():
    evidence='Shah Jahan, India, c. 1630. Dimensions: 5.4 x 3.7 cm.'
    assert groundedness('Shah Jahan is from India (c. 1630), measuring 5.4 cm.',evidence)['ok']

def test_flags_unsupported_numbers_and_names():
    result=groundedness('Shah Jahan met Napoleon in 1801.', 'Shah Jahan ruled in 1630.')
    assert not result['ok'] and '1801' in result['unsupported_numbers'] and 'Napoleon' in result['unsupported_names']
