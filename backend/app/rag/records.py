import json


def details_chunk(record):
    details = json.loads(record['details'])
    return {'page': 1, 'text': record['title'] + '. ' + ' '.join(f'{k}: {v}.' for k, v in details.items()), 'section': 'details'}
