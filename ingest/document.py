"""Text and chunk helpers shared by offline and runtime ingestion."""
import re

LABELS = {'ACCESSION NUMBER':'Accession number', 'DATE':'Date', 'MAKER':'Maker', 'CULTURE OR PLACE':'Culture or place', 'MATERIALS AND TECHNIQUE':'Materials and technique', 'DIMENSIONS':'Dimensions', 'OBJECT TYPE':'Object type', 'COLLECTION':'Collection', 'MEDIUM':'Medium'}


def parse_profile(text, ident):
    lines = [x.strip() for x in text.splitlines() if x.strip()]
    try:
        i = next(i for i,x in enumerate(lines) if re.fullmatch(r'Page\s+1',x,re.I)) + 1
        j = next(j for j in range(i,len(lines)) if lines[j] in ('The Cleveland Museum of Art','The Walters Art Museum'))
        title = ' '.join(lines[i:j])
    except StopIteration:
        title = ident
    details = {}
    for i, line in enumerate(lines):
        if line in LABELS:
            values = []
            for v in lines[i+1:]:
                if v in LABELS or v in {'About the work','Curator’s note',"Curator's note",'Other catalogue details','About the maker','Description'}: break
                values.append(v)
            if values: details[LABELS[line]] = ' '.join(values)
    return title, details


def page_chunks(pages, ident):
    for number, text in enumerate(pages, 1):
        words = ' '.join(text.split()).split()
        for start in range(0, len(words), 180):
            chunk = ' '.join(words[max(0, start - 35):start + 220])
            if chunk:
                yield {'artifact_id': ident, 'page': number, 'section': 'catalogue', 'text': chunk}
