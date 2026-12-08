"""Poll incoming PDFs until their size is stable, then use runtime ingestion."""
import argparse
import asyncio
import logging
import os
import shutil
import time
import uuid
from pathlib import Path

from backend.app import config
from .runtime import folders, safe_name
from backend.agents.doc_intake import process_document

log = logging.getLogger('museum.uploads')


def queue_documents(source):
    """Copy a manual import into the configured queue, publishing complete files."""
    source = Path(source).resolve(strict=True)
    files = sorted(source.glob('*.pdf')) if source.is_dir() else [source]
    incoming = folders() / 'incoming'
    for path in files:
        if path.suffix.lower() != '.pdf':
            raise ValueError('Only PDF files are accepted')
        target = incoming / f'{uuid.uuid4().hex[:12]}_{safe_name(path.name)}'
        temporary = target.with_suffix('.part')
        try:
            shutil.copyfile(path, temporary)
            os.replace(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)
    return len(files)


async def watch_forever(*, data=None, embed=None, on_added=None, on_sync=None, once=False, stop=None):
    root = folders(data)
    observed = {}
    interval = config.WATCH_INTERVAL_S
    while True:
        if on_sync:
            await on_sync()
        now = time.monotonic()
        files = list((root / 'incoming').glob('*.pdf'))
        for path in files:
            try:
                size = path.stat().st_size
            except OSError:
                continue
            previous = observed.get(path)
            if not previous or previous[0] != size:
                observed[path] = (size, now)
                continue
            if now - previous[1] < interval:
                continue
            observed.pop(path, None)
            try:
                result = await asyncio.to_thread(process_document, path, data=data, embed=embed)
                if result['status'] == 'added' and on_added:
                    await on_added(result['artifact_id'])
                log.info('Upload watcher result: %s %s', result['status'], result.get('artifact_id'))
            except Exception:
                log.exception('Upload watcher could not process %s', path.name)
        for path in list(observed):
            if path not in files:
                observed.pop(path)
        if once and not files and not observed:
            return
        if stop is not None and stop.is_set():
            return
        await asyncio.sleep(interval)


def main():
    parser = argparse.ArgumentParser(description='Ingest stable PDFs from data/uploads/incoming')
    parser.add_argument('--once', action='store_true')
    parser.add_argument('--add', help='Queue a file or folder using UPLOAD_DIR')
    parser.add_argument('--queue-only', action='store_true')
    args = parser.parse_args()
    if not config.UPLOAD_ENABLED:
        raise SystemExit('Document uploads are disabled')
    if args.add:
        print(f'Queued {queue_documents(args.add)} PDF(s)', flush=True)
    if args.queue_only:
        return
    if not config.ENABLE_LOCAL_MODELS:
        raise SystemExit('ENABLE_LOCAL_MODELS=true is required for upload ingestion')
    logging.basicConfig(level=logging.INFO, format='%(levelname)s %(message)s')
    from backend.app.rag.local_models import LocalModels
    models = LocalModels(config.DATA)
    asyncio.run(watch_forever(data=config.DATA, embed=models.embed, once=args.once))


if __name__ == '__main__':
    main()
