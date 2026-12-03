def classify(score, low, high):
    if score >= high: return 'CORRECT'
    if score < low: return 'INCORRECT'
    return 'AMBIGUOUS'
