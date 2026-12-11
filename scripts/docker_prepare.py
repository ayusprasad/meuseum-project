"""Build a public, original-artifact-only Docker content snapshot."""
import hashlib
import json
import shutil
import sqlite3
import subprocess
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'data'
OUT = ROOT / 'docker' / 'build-content'


def main():
    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir(parents=True)
    source = sqlite3.connect(f'file:{SOURCE / "museum.db"}?mode=ro', uri=True)
    dest = sqlite3.connect(OUT / 'museum.db')
    source.backup(dest)
    source.close()
    original = {row[0] for row in dest.execute("SELECT id FROM artifacts WHERE source='original'")}
    if len(original) != 200:
        raise SystemExit(f'Expected 200 original artifacts; found {len(original)}')
    dest.execute("DELETE FROM artifacts WHERE source!='original'")
    for table in ('chunks', 'evidence_spans'):
        cols = {row[1] for row in dest.execute(f'PRAGMA table_info({table})')}
        if 'artifact_id' in cols:
            dest.execute(f'DELETE FROM {table} WHERE artifact_id NOT IN (SELECT id FROM artifacts)')
    for table in ('uploads', 'web_documents', 'web_search_cache'):
        dest.execute(f'DELETE FROM {table}')
    dest.commit()
    dest.execute('VACUUM')
    dest.close()
    for folder in ('images', 'qrs'):
        target = OUT / folder
        target.mkdir()
        for path in (SOURCE / folder).iterdir():
            if path.is_file() and any(path.name.startswith(ident + '.') for ident in original):
                shutil.copy2(path, target / path.name)
    vectors = OUT / 'vectors'
    vectors.mkdir()
    manifest = json.loads((SOURCE / 'vectors' / 'manifest.json').read_text(encoding='utf-8'))
    selected = {key: value for key, value in manifest.items() if key in original}
    if len(selected) != 200:
        raise SystemExit(f'Expected 200 original vector indexes; found {len(selected)}')
    (vectors / 'manifest.json').write_text(json.dumps(selected, sort_keys=True), encoding='utf-8')
    for ident in selected:
        for suffix in ('.faiss', '.bm25.json'):
            path = SOURCE / 'vectors' / f'{ident}{suffix}'
            if not path.is_file():
                raise SystemExit(f'Missing vector asset: {path.name}')
            shutil.copy2(path, vectors / path.name)
    shutil.copytree(SOURCE / 'models', OUT / 'models', ignore=shutil.ignore_patterns('.locks'))
    for name in ('scoring_calibration.json',):
        if (SOURCE / name).is_file():
            shutil.copy2(SOURCE / name, OUT / name)
    hashes = {}
    for path in sorted(OUT.rglob('*')):
        if path.is_file():
            hashes[path.relative_to(OUT).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    commit = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()
    (OUT / 'BUILD_MANIFEST.json').write_text(json.dumps({'git_commit': commit, 'build_date_utc': datetime.now(timezone.utc).isoformat(), 'original_artifacts': 200, 'sha256': hashes}, indent=2), encoding='utf-8')
    print(f'Prepared {len(original)} original artifacts and {len(hashes)} content files for Docker.')


if __name__ == '__main__':
    main()
