"""Stage a consistent SQLite/files snapshot while runtime writers are paused."""
import argparse
import shutil
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend.app import config
from ingest.runtime import folders, writer_lock


def stage_backup(destination, include_models=False):
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=True)
    with writer_lock(folders()):
        with sqlite3.connect(config.DATA / 'museum.db') as source, sqlite3.connect(destination / 'museum.db') as target:
            source.backup(target)
        names = ['vectors', 'images', 'qrs', 'documents', 'qr_overrides.json', 'scorer_calibration.json',
                 'web_quota.json', 'Modelfile', 'eval_dataset.jsonl', 'web_eval_dataset.jsonl']
        if include_models:
            names.extend(['models', 'tokenizers', 'ov_model'])
        for name in names:
            source = config.DATA / name
            if source.is_dir():
                shutil.copytree(source, destination / name, dirs_exist_ok=True)
            elif source.is_file():
                shutil.copy2(source, destination / name)
        shutil.copytree(config.UPLOAD_DIR, destination / 'uploads', dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns('.upload.lock', '*.part'))


def restore_external_uploads(source):
    """Restore normalized uploads into a separately configured upload directory."""
    source = Path(source).resolve()
    if source != config.UPLOAD_DIR.resolve() and source.is_dir():
        shutil.copytree(source, config.UPLOAD_DIR, dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns('.upload.lock'))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('destination', type=Path)
    parser.add_argument('--include-models', action='store_true')
    parser.add_argument('--restore-uploads', action='store_true')
    args = parser.parse_args()
    if args.restore_uploads:
        restore_external_uploads(args.destination)
    else:
        stage_backup(args.destination, args.include_models)
