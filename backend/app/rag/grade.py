def classify(score, low, high, trace=None):
    label='CORRECT' if score >= high else ('INCORRECT' if score < low else 'AMBIGUOUS')
    if trace is not None: trace.data['crag_label']=label
    return label
