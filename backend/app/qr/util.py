from io import BytesIO
import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from PIL import Image, ImageOps
import zxingcpp

Image.MAX_IMAGE_PIXELS = 25000000
_ARTIFACT_ID_RE = re.compile(r'^[A-Za-z][A-Za-z0-9]*-\d+$')
_PATH_ID_RE = re.compile(r'(?:^|/)(?:artifact|exhibits?|e)/([A-Za-z][A-Za-z0-9]*-\d+)$', re.I)
_EXT_ART_RE = re.compile(r'(?:^|/)(?:art|object)/([0-9]+(?:\.[0-9A-Za-z]+)+)$', re.I)


def normalize(value: str) -> str:
    value = value.strip().lower()
    parts = urlsplit(value)
    if parts.scheme and parts.netloc:
        query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
                 if not (k.startswith('utm_') or k in {'gclid', 'fbclid', 'mc_cid', 'mc_eid'})]
        return urlunsplit((parts.scheme, parts.netloc, parts.path.rstrip('/'), urlencode(query), ''))
    return value.rstrip('/')


def extract_artifact_candidate(payload: str) -> str | None:
    """Extract a canonical artifact ID from bare IDs, relative paths, or URLs with any host/port."""
    if not isinstance(payload, str) or '\x00' in payload:
        return None
    raw = ' '.join(payload.split()).strip()
    if not raw:
        return None
    if _ARTIFACT_ID_RE.fullmatch(raw):
        return raw.upper()
    parts = urlsplit(raw)
    path = (parts.path or raw).strip().strip('/')
    if _ARTIFACT_ID_RE.fullmatch(path):
        return path.upper()
    hit = _PATH_ID_RE.search('/' + path)
    if hit:
        return hit.group(1).upper()
    for key, val in parse_qsl(parts.query, keep_blank_values=False):
        if key.lower() in {'id', 'artifact', 'artifact_id'} and _ARTIFACT_ID_RE.fullmatch(val.strip()):
            return val.strip().upper()
    return None


def extract_accession_candidate(payload: str) -> str | None:
    """Extract an accession number from external museum URLs like /art/1914.639."""
    if not isinstance(payload, str) or '\x00' in payload:
        return None
    raw = ' '.join(payload.split()).strip()
    if not raw:
        return None
    path = (urlsplit(raw).path or '').strip().strip('/')
    hit = _EXT_ART_RE.search('/' + path)
    return hit.group(1) if hit else None


def decode_image(data: bytes):
    if not data:
        raise ValueError('Empty image')
    with Image.open(BytesIO(data)) as img:
        if img.width * img.height > 25000000 or img.width <= 0 or img.height <= 0:
            raise ValueError('Image dimensions are invalid or too large')
        if getattr(img, 'is_animated', False) or getattr(img, 'n_frames', 1) > 1:
            img.seek(0)
        img.load()
        img = ImageOps.exif_transpose(img).convert('RGB')
        variants = [img, ImageOps.grayscale(img), ImageOps.autocontrast(ImageOps.grayscale(img))]
        if max(img.size) < 1000:
            variants.append(img.resize((img.width * 2, img.height * 2)))
        for variant in variants:
            found = zxingcpp.read_barcodes(variant, formats=zxingcpp.BarcodeFormat.QRCode)
            if found:
                return found[0].text
    return None


def match(payload, index):
    if not isinstance(payload, str) or '\x00' in payload:
        return None
    key = normalize(payload)
    if key in index:
        return index[key]
    cand = extract_artifact_candidate(payload)
    if cand:
        cand_key = normalize(cand)
        if cand_key in index:
            return index[cand_key]
    if len(key) < 12:
        return None
    values = {v for k, v in index.items() if k.startswith(key)}
    return next(iter(values)) if len(values) == 1 else None
