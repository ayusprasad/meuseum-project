"""Per-request provenance. Never record questions, prompt text, or credentials."""
import json
import os
import threading
import uuid
from pathlib import Path

_lock = threading.Lock()
MAX_BYTES = 5 * 1024 * 1024
BACKUPS = 3


class PipelineTrace:
    def __init__(self, artifact_id):
        self.data = {
            'request_id': uuid.uuid4().hex, 'artifact_id': artifact_id,
            'path': None, 'source': None,
            'vector_db': {'queried': False, 'artifact_id': None, 'collection': None,
                          'embedder': None, 'hits': [], 'chunk_ids': [], 'pages': []},
            'bm25_hits': [], 'reranker_scores': [], 'crag_label': None,
            'refinement': {'kept_sentence_ids': []},
            'generation': {'prompt_sha256': None, 'chunk_ids': []},
            'llm': {'used': False, 'model': None, 'prompt_tokens': None, 'output_tokens': None},
            'web': {'used': False, 'urls': []},
            'integrity': {'passed': None, 'checks': []},
        }

    def pipeline(self):
        result={key: self.data[key] for key in ('path', 'source', 'vector_db', 'llm', 'web', 'integrity')}
        if 'roaming' in self.data: result['roamed']=self.data['roaming']
        if 'original_request_id' in self.data: result['original_request_id']=self.data['original_request_id']
        return result


def append_trace(directory, trace):
    path = Path(directory) / 'traces.jsonl'
    line = json.dumps(trace.data, ensure_ascii=False, separators=(',', ':')) + '\n'
    encoded = line.encode('utf8')
    with _lock:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() and path.stat().st_size + len(encoded) > MAX_BYTES:
            for n in range(BACKUPS - 1, 0, -1):
                source = path.with_name(path.name + f'.{n}')
                if source.exists(): os.replace(source, path.with_name(path.name + f'.{n + 1}'))
            os.replace(path, path.with_name(path.name + '.1'))
        with path.open('a', encoding='utf8') as handle:
            handle.write(line)
            handle.flush()
            os.fsync(handle.fileno())


def find_trace(directory, request_id):
    if len(request_id) != 32 or any(c not in '0123456789abcdef' for c in request_id):
        return None
    path = Path(directory) / 'traces.jsonl'
    with _lock:
        for candidate in [path] + [path.with_name(path.name + f'.{i}') for i in range(1, BACKUPS + 1)]:
            if not candidate.exists(): continue
            with candidate.open(encoding='utf8', errors='ignore') as handle:
                for line in handle:
                    try: value = json.loads(line)
                    except ValueError: continue
                    if value.get('request_id') == request_id: return value
    return None
