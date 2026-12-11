"""Copy only blobs referenced by the installed Ollama museum model."""
import json
import os
import shutil
from pathlib import Path

root = Path(__file__).resolve().parents[1]
source = Path(os.getenv('OLLAMA_MODELS') or Path.home() / '.ollama' / 'models')
target = root / 'docker' / 'ollama_models'
target.mkdir(parents=True, exist_ok=True)
names = ('museum-guide/1.5b', 'qwen2.5/1.5b-instruct-q4_K_M')
manifests = [source / 'manifests' / 'registry.ollama.ai' / 'library' / name for name in names]
if not manifests[0].is_file():
    print('Host museum model not found; Docker build will pull the pinned base and create it.')
    raise SystemExit(0)
count = 0
for path in manifests:
    if not path.is_file():
        continue
    doc = json.loads(path.read_text(encoding='utf-8'))
    relative = path.relative_to(source)
    output = target / relative
    output.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(path, output)
    for item in [doc.get('config', {}), *doc.get('layers', [])]:
        digest = item.get('digest', '')
        if not digest.startswith('sha256:'):
            raise SystemExit('Unexpected Ollama blob digest')
        blob = source / 'blobs' / digest.replace(':', '-')
        if not blob.is_file():
            raise SystemExit(f'Missing Ollama blob for {relative}')
        dest = target / 'blobs' / blob.name
        dest.parent.mkdir(parents=True, exist_ok=True)
        if not dest.is_file():
            shutil.copy2(blob, dest)
            count += 1
print(f'Exported Ollama manifest(s) and {count} referenced blobs.')
