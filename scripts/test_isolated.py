"""Run pytest against an isolated copy of the museum data and with MySQL disabled."""
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]


def copy_data(target: Path) -> None:
    source = ROOT / 'data'
    shutil.copytree(source, target, ignore=shutil.ignore_patterns('museum.db*', 'traces.jsonl*'))
    src = sqlite3.connect(source / 'museum.db')
    dst = sqlite3.connect(target / 'museum.db')
    try:
        src.backup(dst)
    finally:
        src.close()
        dst.close()


def main() -> int:
    (ROOT / 'logs').mkdir(exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix='pytest-', dir=ROOT / 'logs'))
    try:
        data = folder / 'data'
        copy_data(data)
        env = os.environ.copy()
        env.update(MUSEUM_DATA_DIR=str(data), MYSQL_ENABLED='false', BACKGROUND_MODEL_STARTUP='false', ENABLE_LOCAL_MODELS='false')
        pytest_args = sys.argv[1:] or ['tests', '-q']
        if '--basetemp' not in pytest_args:
            pytest_args.extend(['--basetemp', str(folder / 'pytest-tmp')])
        return subprocess.call([sys.executable, '-m', 'pytest', *pytest_args], cwd=ROOT, env=env)
    finally:
        for attempt in range(10):
            try:
                shutil.rmtree(folder)
                break
            except PermissionError:
                if attempt == 9:
                    raise
                time.sleep(.2)


if __name__ == '__main__':
    raise SystemExit(main())
