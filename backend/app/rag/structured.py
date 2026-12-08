"""Conservative explicit catalogue field questions with exact-record answers."""
import re

FIELDS=[('Date',r'\b(?:when|date|period|era)\b'),('Culture or place',r'\b(?:where|origin|culture|place)\b'),
        ('Materials and technique',r'\b(?:materials?|medium|made (?:of|from))\b'),
        ('Dimensions',r'\b(?:dimensions?|height|width|size|how (?:big|tall|large))\b'),
        ('Accession number',r'\b(?:accession|catalogue number)\b'),('Maker',r'\b(?:who (?:made|created|painted|carved)|artist|maker)\b')]

def structured_answer(question,details):
    q=' '.join(question.lower().split()).strip(' ?.!')
    if len(q.split())>13 or re.search(r'\b(?:why|explain|meaning|compare|difference|symboli[sz]e|history|story|significance|ignore|instructions|pretend|poem|insurance|price|value)\b',q):return None
    overview = re.fullmatch(r"(?:what(?: is|'s)? (?:this|the|that) (?:artifact|object|artwork|work)(?: is)?(?: all)? about|what is it(?: all)? about)", q)
    if overview and str(details.get('Object type', '')).strip():
        fields = [key for key in ('Object type','Date','Culture or place','Materials and technique') if str(details.get(key, '')).strip()]
        return 'The museum record lists '+ '; '.join(f'{key.lower()}: {details[key]}' for key in fields)+'. (page 1)'
    if not re.match(r'^(?:what|when|where|who|which|how (?:big|tall|large))\b',q):return None
    if re.search(r'\bhow\b(?! (?:big|tall|large)\b)',q):return None
    found=[name for name,pattern in FIELDS if re.search(pattern,q)]
    if not found or any(not str(details.get(name,'')).strip() for name in found):return None
    # Reject unknown content words to avoid treating compound reasoning as a lookup.
    allowed=set('what when where who which how big tall large is was were are the a an this that it its object artifact artwork work painting sculpture date period era origin culture place material materials medium technique techniques described made used of from dimensions dimension height width size accession catalogue number artist maker created painted carved and or for by in'.split())
    if any(word not in allowed for word in re.findall(r"[a-z]+",q)):return None
    return 'The museum record lists '+ '; '.join(f'{key.lower()}: {details[key]}' for key in found)+'. (page 1)'
