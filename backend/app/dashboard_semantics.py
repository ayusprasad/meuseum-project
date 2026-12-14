"""Deterministic, read-only artifact facts and question vocabulary for the manager dashboard."""
from __future__ import annotations

import json
import re
from collections import Counter
from datetime import datetime, timezone
from difflib import SequenceMatcher
from pathlib import Path

from .db.sqlite_util import connect_db


# This catalog is the single source for dashboard entity/metric wording. It only
# names fields that are backed by the local artifact record or approved SQL views.
SEMANTIC_CATALOG = {
    'entities': {
        'artifact': ['artifact', 'object', 'exhibit', 'work'],
        'visitor': ['visitor', 'guest', 'person'],
        'question': ['question', 'query'],
        'answer': ['answer', 'response'],
        'upload': ['upload', 'document', 'pdf'],
        'report': ['report', 'issue'],
        'user': ['user', 'staff', 'curator', 'manager'],
    },
    'metrics': {
        'scans': {'view': 'v_dashboard_scans', 'column': 'id', 'unit': 'scans', 'synonyms': ['views', 'opens', 'visits']},
        'unique_visitors': {'view': 'v_dashboard_scans', 'column': 'session_hash', 'unit': 'visitors', 'synonyms': ['people visited']},
        'questions_asked': {'view': 'v_dashboard_questions', 'column': 'id', 'unit': 'questions', 'synonyms': ['asked', 'queries']},
        'faithfulness': {'view': 'v_dashboard_questions', 'column': 'faithfulness', 'unit': 'percent', 'synonyms': ['support score']},
        'latency': {'view': 'v_dashboard_questions', 'column': 'total_ms', 'unit': 'ms', 'synonyms': ['response time', 'slow']},
        'answer_length': {'view': 'v_dashboard_questions', 'column': 'answer_chars', 'unit': 'characters', 'synonyms': ['long answer', 'response length']},
        'uploads': {'view': 'v_dashboard_uploads', 'column': 'id', 'unit': 'uploads', 'synonyms': ['documents', 'pdfs']},
        'reports': {'view': 'v_dashboard_reports', 'column': 'id', 'unit': 'reports', 'synonyms': ['issues']},
        'feedback': {'view': 'v_dashboard_questions', 'column': 'thumbs_up', 'unit': 'ratings', 'synonyms': ['thumbs up', 'thumbs down']},
    },
    'artifact_attributes': {
        'length_cm': {'source': 'SQLite artifacts.details.Dimensions', 'unit': 'cm', 'synonyms': ['long', 'longest', 'large']},
        'width_cm': {'source': 'SQLite artifacts.details.Dimensions', 'unit': 'cm', 'synonyms': ['wide', 'widest']},
        'height_cm': {'source': 'SQLite artifacts.details.Dimensions', 'unit': 'cm', 'synonyms': ['tall', 'tallest']},
        'weight_kg': {'source': 'SQLite artifacts.details.Weight', 'unit': 'kg', 'synonyms': ['heavy', 'heaviest', 'lightest']},
        'material': {'source': 'SQLite artifacts.details.Materials and technique', 'unit': None},
        'period': {'source': 'SQLite artifacts.details.Date', 'unit': None},
        'origin': {'source': 'SQLite artifacts.details.Culture or place', 'unit': None},
        'accession_no': {'source': 'SQLite artifacts.details.Accession number', 'unit': None},
        'summary_length': {'source': 'SQLite artifacts.summary', 'unit': 'words or characters'},
        'viewing_duration': {'source': None, 'unit': None},
    },
    'operators': ['top', 'most', 'least', 'longest', 'shortest', 'heaviest', 'lightest', 'oldest', 'newest', 'count', 'average', 'total', 'list', 'lookup by artifact', 'compare', 'trend'],
    'time_ranges': ['today', 'yesterday', 'last N days', 'this week', 'this month', 'all time'],
    'adjective_maps': {
        'long': ['length_cm', 'summary_length', 'answer_length', 'viewing_duration'],
        'popular': ['scans'],
        'confusing': ['refusals', 'lowest_faithfulness'],
        'slow': ['latency'],
        'old': ['period/date'],
    },
}

_VALUE_RE = re.compile(r'(?<![\w/])(?:\d+\s+\d+/\d+|\d+/\d+|\d+(?:\.\d+)?)(?![\w/])')
_UNIT_RE = re.compile(
    r'(?P<unit>millimeters?|mm|centimeters?|cm|meters?|m|inches|inch|in|feet|foot|ft)'
    r'(?:\.(?=\s|$))?(?=\s|[),;]|$)', re.I,
)
_AXIS_RE = re.compile(
    r'\b(?P<label>height|width|length|depth|diameter|h|w|l|d)\b\s*[.:]?\s*'
    r'(?P<value>\d+\s+\d+/\d+|\d+/\d+|\d+(?:\.\d+)?)', re.I,
)
_WEIGHT_RE = re.compile(
    r'(?P<value>\d+\s+\d+/\d+|\d+/\d+|\d+(?:\.\d+)?)\s*'
    r'(?P<unit>kg|kilograms?|g|grams?|lb|lbs|pounds?|oz|ounces?)\b', re.I,
)


def _number(raw: str) -> float | None:
    value = raw.strip()
    if '/' in value:
        try:
            if ' ' in value:
                whole, fraction = value.split(None, 1)
                numerator, denominator = fraction.split('/', 1)
                return float(whole) + float(numerator) / float(denominator)
            numerator, denominator = value.split('/', 1)
            return float(numerator) / float(denominator)
        except (ValueError, ZeroDivisionError):
            return None
    try:
        return float(value)
    except ValueError:
        return None


def _unit_factor(unit: str) -> float | None:
    normalized = unit.casefold().rstrip('.')
    if normalized in {'mm', 'millimeter', 'millimeters', 'millimetre', 'millimetres'}:
        return 0.1
    if normalized in {'cm', 'centimeter', 'centimeters', 'centimetre', 'centimetres'}:
        return 1.0
    if normalized in {'m', 'meter', 'meters', 'metre', 'metres'}:
        return 100.0
    if normalized in {'in', 'inch', 'inches'}:
        return 2.54
    if normalized in {'ft', 'foot', 'feet'}:
        return 30.48
    return None


def _inside_parentheses(text: str, position: int) -> bool:
    return text[:position].count('(') > text[:position].count(')')


def parse_dimensions(raw: str | None) -> dict:
    """Convert explicitly unit-bearing dimensions to cm without guessing axis order."""
    values_cm: list[float] = []
    axes: dict[str, float] = {}
    has_unit = False
    raw = str(raw or '').strip()
    for segment in re.split(r'\s*;\s*', raw):
        visible = list(segment)
        depth = 0
        for index, char in enumerate(visible):
            if char == '(':
                depth += 1
            elif char == ')':
                depth = max(0, depth - 1)
            elif depth:
                visible[index] = ' '
        searchable = ''.join(visible)
        unit_matches = list(_UNIT_RE.finditer(searchable))
        # Imperial parentheticals are an alternate display of the metric value.
        # Use them only when the record has no explicit unit outside parentheses.
        if not unit_matches:
            searchable = segment
            unit_matches = list(_UNIT_RE.finditer(searchable))
        if not unit_matches:
            continue
        has_unit = True
        number_matches = list(_VALUE_RE.finditer(searchable))
        for number in number_matches:
            following = next((unit for unit in unit_matches if unit.start() >= number.end()), None)
            previous = next((unit for unit in reversed(unit_matches) if unit.end() <= number.start()), None)
            unit_match = following or previous
            factor = _unit_factor(unit_match.group('unit')) if unit_match else None
            value = _number(number.group(0))
            if factor is not None and value is not None and value > 0:
                values_cm.append(round(value * factor, 4))
        for match in _AXIS_RE.finditer(searchable):
            label = match.group('label').casefold()
            axis = {'h': 'height', 'w': 'width', 'l': 'length', 'd': 'depth'}.get(label, label)
            value = _number(match.group('value'))
            following = next((unit for unit in unit_matches if unit.start() >= match.end()), None)
            previous = next((unit for unit in reversed(unit_matches) if unit.end() <= match.start()), None)
            unit_match = following or previous
            factor = _unit_factor(unit_match.group('unit')) if unit_match else None
            if axis in {'height', 'width', 'length', 'depth'} and value is not None and value > 0 and factor is not None:
                axes[axis] = round(value * factor, 4)
    max_dim = max(values_cm) if values_cm else None
    return {
        'raw': raw or None,
        'dimensions_cm': values_cm,
        'max_dimension_cm': round(max_dim, 2) if max_dim is not None else None,
        'height_cm': axes.get('height'),
        'width_cm': axes.get('width'),
        'length_cm': axes.get('length'),
        'depth_cm': axes.get('depth'),
        'parse_confidence': 0.98 if values_cm and axes else (0.94 if values_cm else 0.0),
    }


def parse_weight(raw: str | None) -> dict:
    raw = str(raw or '').strip()
    match = _WEIGHT_RE.search(raw)
    value = _number(match.group('value')) if match else None
    unit = match.group('unit').casefold() if match else ''
    factor = 1.0
    if unit in {'g', 'gram', 'grams'}:
        factor = 0.001
    elif unit in {'lb', 'lbs', 'pound', 'pounds'}:
        factor = 0.45359237
    elif unit in {'oz', 'ounce', 'ounces'}:
        factor = 0.028349523125
    kg = round(value * factor, 4) if value is not None and value > 0 else None
    return {'raw': raw or None, 'weight_kg': kg, 'parse_confidence': 0.95 if kg is not None else 0.0}


def _detail(details: dict, *names: str) -> str | None:
    by_key = {re.sub(r'[^a-z0-9]', '', str(k).casefold()): v for k, v in details.items()}
    for name in names:
        value = by_key.get(re.sub(r'[^a-z0-9]', '', name.casefold()))
        if value is not None and str(value).strip():
            return str(value).strip()
    return None


def _source_page(chunks: dict[str, list[tuple[int, str]]], ident: str, raw: str | None) -> int | None:
    if not raw:
        return None
    target = re.sub(r'\s+', ' ', raw.casefold()).strip()
    for page, text in chunks.get(ident, []):
        folded = re.sub(r'\s+', ' ', text.casefold())
        if target and target in folded:
            return page
    return None


def load_artifact_facts(data_dir: Path) -> tuple[list[dict], dict]:
    """Read published artifact facts from the existing SQLite catalog, strictly read-only."""
    db_path = Path(data_dir) / 'museum.db'
    if not db_path.is_file():
        return [], {'sql': None, 'params': [], 'data_as_of': None}

    query = 'SELECT id, pdf, title, details, summary FROM artifacts ORDER BY id'
    with connect_db(db_path, readonly=True) as db:
        columns = {row[1] for row in db.execute('PRAGMA table_info(artifacts)').fetchall()}
        if {'source', 'publication', 'deleted_at'} <= columns:
            query = (
                "SELECT id, pdf, title, details, summary FROM artifacts "
                "WHERE source <> 'uploaded' OR (publication = 'published' AND deleted_at IS NULL) ORDER BY id"
            )
        rows = db.execute(query).fetchall()
        chunk_rows = db.execute('SELECT artifact_id, page, text FROM chunks ORDER BY artifact_id, page').fetchall()
        chunk_map: dict[str, list[tuple[int, str]]] = {}
        for ident, page, text in chunk_rows:
            chunk_map.setdefault(str(ident), []).append((int(page), str(text or '')))

    facts = []
    for ident, pdf, title, raw_details, summary in rows:
        try:
            details = json.loads(raw_details or '{}')
        except (TypeError, ValueError):
            details = {}
        if not isinstance(details, dict):
            details = {}
        dim_raw = _detail(details, 'Dimensions', 'Dimension')
        weight_raw = _detail(details, 'Weight', 'Object weight')
        parsed_dimensions = parse_dimensions(dim_raw)
        parsed_weight = parse_weight(weight_raw)
        accession = _detail(details, 'Accession number', 'Accession no.')
        period = _detail(details, 'Date', 'Period', 'Date or period')
        origin = _detail(details, 'Culture or place', 'Origin', 'Place')
        material = _detail(details, 'Materials and technique', 'Material')
        maker = _detail(details, 'Maker', 'Artist')
        image_path = Path(data_dir) / 'images' / f'{ident}.webp'
        facts.append({
            'artifact_id': str(ident),
            'artifact_no': str(ident),
            'accession_no': accession,
            'name': str(title or ident),
            'period': period,
            'origin': origin,
            'material': material,
            'maker': maker,
            'dimensions': parsed_dimensions,
            'weight': parsed_weight,
            'summary': str(summary or '').strip(),
            'summary_words': len(str(summary or '').split()),
            'summary_chars': len(str(summary or '')),
            'source_pdf': str(pdf) if pdf else None,
            'source_page': _source_page(chunk_map, str(ident), dim_raw),
            'image_url': f'/media/images/{ident}.webp' if image_path.is_file() else None,
            'page_url': f'/artifact/{ident}',
            'raw_details': details,
        })
    stat = db_path.stat()
    data_as_of = datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat(timespec='seconds')
    return facts, {'sql': query, 'params': [], 'data_as_of': data_as_of}


def build_vocabularies(facts: list[dict]) -> dict[str, list[str]]:
    """Build named-entity vocabularies from the actual active artifact catalog."""
    vocab: dict[str, set[str]] = {'names': set(), 'materials': set(), 'origins': set(), 'periods': set()}
    for item in facts:
        if item.get('name'):
            vocab['names'].add(item['name'])
        for key, bucket in (('material', 'materials'), ('origin', 'origins'), ('period', 'periods')):
            value = item.get(key)
            if value:
                vocab[bucket].add(str(value).strip())
    return {key: sorted(values, key=str.casefold) for key, values in vocab.items()}


def match_artifact(question: str, facts: list[dict]) -> dict | None:
    q = question.casefold()
    id_match = re.search(r'\b((?:CMA|WAM|UPL)-\d+)\b', question, re.I)
    if id_match:
        target = id_match.group(1).casefold()
        return next((a for a in facts if a['artifact_id'].casefold() == target), None)
    accession_hits = [a for a in facts if a.get('accession_no') and a['accession_no'].casefold() in q]
    if accession_hits:
        return max(accession_hits, key=lambda a: len(a['accession_no']))
    exact = [a for a in facts if len(a.get('name', '').strip()) >= 4 and a['name'].casefold() in q]
    if exact:
        return max(exact, key=lambda a: len(a['name']))
    q_words = re.findall(r'[a-z0-9]+', q)
    stop = {'about', 'artifact', 'object', 'exhibit', 'made', 'what', 'which', 'from', 'the', 'this', 'with', 'details', 'tell', 'me'}
    q_words = [w for w in q_words if w not in stop]
    best, best_score = None, 0.0
    for item in facts:
        words = re.findall(r'[a-z0-9]+', item.get('name', '').casefold())
        if not words:
            continue
        width = len(words)
        windows = [' '.join(q_words[i:i + width]) for i in range(max(1, len(q_words) - width + 1))]
        score = max((SequenceMatcher(None, ' '.join(words), part).ratio() for part in windows), default=0.0)
        if score > best_score:
            best, best_score = item, score
    return best if best_score >= 0.84 else None


def extract_year(raw: str | None) -> tuple[int | None, float]:
    """Return an explicit leading year for approximate chronology; never infer missing dates."""
    if not raw:
        return None, 0.0
    q = raw.casefold()
    match = re.search(r'(?<!\d)(\d{1,4})(?:\s*[-–]\s*\d{1,4})?\s*(bce|bc|ce|ad)?\b', q)
    if not match:
        return None, 0.0
    year = int(match.group(1))
    if year <= 0:
        return None, 0.0
    if match.group(2) in {'bce', 'bc'}:
        year = -year
    confidence = 0.95 if match.group(2) else 0.72
    return year, confidence


def _classify_artifact_question(question: str, facts: list[dict], vocabularies: dict | None = None) -> dict | None:
    """Classify supported object-fact questions; return None for unrelated analytics/content RAG."""
    q = question.casefold().strip()
    artifact = match_artifact(question, facts)
    is_rank = bool(re.search(r'\b(?:which|what|who|show|list|top|most|least|longest|shortest|heaviest|lightest|oldest|newest|biggest|largest|smallest|tallest|widest|fewest|highest|lowest)\b', q))
    is_long = bool(re.search(r'\b(?:long|longer|longest|too long|length|dimension|dimensions|size|largest|biggest|small|short|shorter|shortest|height|tall|tallest|width|wide|widest|depth|heav(?:y|ier|iest)|weight|lightest)\b', q))
    explicit_description = any(term in q for term in ('description', 'summary', 'catalog text', 'write-up', 'writeup'))
    explicit_answer = any(term in q for term in ('answer', 'response'))
    explicit_viewing = any(term in q for term in ('viewing time', 'viewing duration', 'time spent', 'dwell time'))

    # Activity questions belong to the SQL analytics planner. A material or
    # origin word embedded in a question about scans/visits must not override it.
    if not explicit_answer and not explicit_description and re.search(
        r'\b(?:scan|scans|visited|visits?|opened|opens|viewed|views?|visitor|visitors|question|questions|asked|upload|uploads|report|reports)\b', q,
    ):
        return None

    # The adjective "long" is ambiguous. Use physical size as the best default
    # when the question names an artifact, and return explicit alternative chips.
    if explicit_viewing:
        return {'intent': 'viewing_duration', 'metric': 'viewing_duration', 'artifact': artifact,
                'confidence': 0.99, 'status': 'unsupported'}
    if is_long and explicit_answer:
        return {'intent': 'answer_length', 'metric': 'answer_chars', 'artifact': artifact,
                'confidence': 0.96, 'status': 'answered'}
    if is_long and explicit_description:
        metric = 'summary_words' if 'word' in q else 'summary_chars'
        return {'intent': 'description_length', 'metric': metric, 'artifact': artifact,
                'confidence': 0.96, 'status': 'answered'}

    explicit_comparison = bool(re.search(
        r'\b(?:longest|shortest|largest|smallest|heaviest|lightest|oldest|newest|top|most|least|rank|biggest)\b', q,
    ))
    if artifact and not explicit_comparison and any(term in q for term in (
        'dimension', 'size', 'height', 'tall', 'width', 'wide', 'length', 'depth', 'weight',
    )):
        return {'intent': 'artifact_field_lookup', 'metric': 'dimensions' if 'weight' not in q else 'weight',
                'artifact': artifact, 'confidence': 0.97, 'status': 'answered'}

    if is_long and any(term in q for term in (
        'long', 'length', 'dimension', 'size', 'large', 'biggest', 'short', 'small',
        'height', 'tall', 'width', 'wide', 'depth',
    )):
        if 'height' in q or 'tall' in q:
            metric = 'height_cm'
        elif 'width' in q or 'wide' in q:
            metric = 'width_cm'
        elif 'depth' in q:
            metric = 'depth_cm'
        elif 'length' in q and artifact:
            metric = 'length_cm'
        else:
            metric = 'max_dimension_cm'
        reverse = not bool(re.search(r'\b(?:short|shorter|shortest|small|smallest|least)\b', q))
        direction = 'max' if reverse else 'min'
        alternatives = []
        ambiguous = ('long' in q and not explicit_description and not explicit_answer and not explicit_viewing)
        if ambiguous:
            alternatives = [
                {'label': 'Physical size', 'question': 'Which artifact has the longest recorded physical dimension?', 'available': True},
                {'label': 'Description length', 'question': 'Which artifact has the longest description?', 'available': True},
                {'label': 'Answer length', 'question': 'Which artifact has the longest recorded answer?', 'available': True},
                {'label': 'Viewing time', 'question': 'Which artifact has the longest viewing duration?', 'available': False},
            ]
        confidence = 0.87 if ambiguous else 0.96
        return {'intent': 'physical_dimension_rank', 'metric': metric, 'direction': direction,
                'artifact': artifact, 'confidence': confidence,
                'status': 'answered', 'alternatives': alternatives,
                'interpretation_margin': 0.26 if ambiguous else 1.0,
                'interpretation_label': 'largest recorded physical dimension in the collection' if metric == 'max_dimension_cm' else metric.replace('_', ' ')}

    if re.search(r'\b(?:heaviest|heavy|weight|lightest|light)\b', q):
        return {'intent': 'weight_rank', 'metric': 'weight_kg',
                'direction': 'min' if 'light' in q else 'max', 'artifact': artifact,
                'confidence': 0.96, 'status': 'answered'}

    if re.search(r'\b(?:oldest|newest|earliest|latest)\b', q):
        return {'intent': 'period_rank', 'metric': 'period_year',
                'direction': 'min' if any(w in q for w in ('oldest', 'earliest')) else 'max',
                'artifact': artifact, 'confidence': 0.9, 'status': 'answered'}

    if 'most common' in q or 'most frequent' in q or 'used most' in q:
        if re.search(r'\bmaterial|materials\b', q):
            return {'intent': 'facet_frequency', 'metric': 'material', 'direction': 'max',
                    'artifact': None, 'confidence': 0.94, 'status': 'answered'}
        if re.search(r'\b(?:origin|place|culture)\b', q):
            return {'intent': 'facet_frequency', 'metric': 'origin', 'direction': 'max',
                    'artifact': None, 'confidence': 0.94, 'status': 'answered'}

    # Entity values are discovered from the current records, so new materials,
    # places and periods become matchable without hand-maintained lists.
    vocabularies = vocabularies or build_vocabularies(facts)
    if not artifact:
        for attribute, bucket in (('material', 'materials'), ('origin', 'origins'), ('period', 'periods')):
            values = sorted(vocabularies.get(bucket, []), key=len, reverse=True)
            matched = next((value for value in values if len(value) >= 3 and value.casefold() in q), None)
            if matched and re.search(r'\b(?:artifact|artifacts|object|objects|exhibit|exhibits|how many|count|list|which|what)\b', q):
                return {'intent': 'facet_filter', 'metric': attribute, 'filter_value': matched,
                        'artifact': None, 'confidence': 0.92, 'status': 'answered'}

    if artifact:
        fields = [
            ('accession_no', ('accession',)), ('maker', ('maker', 'artist', 'who made')),
            ('material', ('material', 'made of', 'made from', 'technique')),
            ('period', ('date', 'period', 'when was', 'when made')),
            ('origin', ('origin', 'where from', 'culture or place', 'place')),
            ('dimensions', ('dimension', 'size', 'height', 'width', 'length', 'weight')),
        ]
        for field, needles in fields:
            if any(word in q for word in needles):
                return {'intent': 'artifact_field_lookup', 'metric': field, 'artifact': artifact,
                        'confidence': 0.97, 'status': 'answered'}
        if any(word in q for word in ('summary', 'description', 'about this', 'about the work')):
            return {'intent': 'artifact_summary', 'metric': 'summary', 'artifact': artifact,
                    'confidence': 0.94, 'status': 'answered'}
    return None


def classify_artifact_question(question: str, facts: list[dict], vocabularies: dict | None = None,
                               *, high: float = 0.80, low: float = 0.35,
                               margin: float = 0.12) -> dict | None:
    """Apply configured confidence and ambiguity thresholds to the deterministic catalog match."""
    plan = _classify_artifact_question(question, facts, vocabularies)
    if plan is None or plan['intent'] == 'viewing_duration':
        return plan
    confidence = float(plan.get('confidence') or 0.0)
    if confidence < low:
        plan['status'] = 'unsupported'
    elif confidence < high:
        plan['status'] = 'needs_clarification'
    elif plan.get('interpretation_margin', 1.0) < margin:
        plan['status'] = 'needs_clarification'
    else:
        plan['status'] = 'answered'
    return plan
