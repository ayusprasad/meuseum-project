"""Reject an image missing or altering its original collection assets."""
import hashlib
import json
import sqlite3
from pathlib import Path

content = Path('/opt/museum/content')
manifest = json.loads((content / 'BUILD_MANIFEST.json').read_text())
for name, expected in manifest['sha256'].items():
    path = content / name
    if not path.is_file():
        raise SystemExit(f'Content integrity failed: {name}')
    digest = hashlib.sha256()
    with path.open('rb') as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b''):
            digest.update(block)
    if digest.hexdigest() != expected:
        raise SystemExit(f'Content integrity failed: {name}')
with sqlite3.connect(f'file:{content / "museum.db"}?mode=ro', uri=True) as db:
    count = db.execute("SELECT COUNT(*) FROM artifacts WHERE source='original'").fetchone()[0]
if count != manifest['original_artifacts']:
    raise SystemExit('Original collection count does not match build manifest')
