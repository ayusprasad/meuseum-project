"""Poll incoming PDFs until their size is stable, then use runtime ingestion."""
import argparse
import asyncio
import logging
import time

from backend.app import config
from .runtime import folders, ingest_new_document

log = logging.getLogger('museum.uploads')


async def watch_forever(*, data=None, embed=None, on_added=None, once=False, stop=None):
    root = folders(data)
    observed = {}
    interval = config.WATCH_INTERVAL_S
    while True:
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
                result = await asyncio.to_thread(ingest_new_document, path, data=data, embed=embed)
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
    args = parser.parse_args()
    if not config.ENABLE_LOCAL_MODELS:
        raise SystemExit('ENABLE_LOCAL_MODELS=true is required for upload ingestion')
    logging.basicConfig(level=logging.INFO, format='%(levelname)s %(message)s')
    from backend.app.rag.local_models import LocalModels
    models = LocalModels(config.DATA)
    asyncio.run(watch_forever(data=config.DATA, embed=models.embed, once=args.once))


if __name__ == '__main__':
    main()
