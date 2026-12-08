"""Safe MySQL analytics checks for scripts/doctor.ps1."""
from __future__ import annotations

import json
import socket
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from backend.app import config
from backend.app.qa_logging import inspect_mysql, migration_files


def item(name, status, detail, fix=''):
    return {'name': name, 'status': status, 'detail': detail, 'fix': fix}


def main() -> int:
    results = []
    if not config.MYSQL_ENABLED:
        print(json.dumps([item('mysql_qa_logging', 'WARN', 'Optional Q&A logging is disabled', 'Run scripts/mysql_setup.ps1 to enable it.')]))
        return 0
    if config.MYSQL_HOST not in ('127.0.0.1', 'localhost'):
        results.append(item('mysql_host', 'FAIL', 'Database host is not localhost', 'Set MYSQL_HOST=127.0.0.1.'))
        print(json.dumps(results))
        return 0
    else:
        results.append(item('mysql_host', 'PASS', 'Database host is localhost-only'))
    try:
        with socket.create_connection(('127.0.0.1', config.MYSQL_PORT), timeout=1):
            results.append(item('mysql_loopback', 'PASS', 'MySQL accepts a loopback connection; PowerShell checks the listener binding scope'))
    except OSError:
        results.append(item('mysql_listener', 'FAIL', 'No TCP listener on 127.0.0.1:3306', 'Start MySQL80 and bind it to 127.0.0.1.'))
        print(json.dumps(results))
        return 0
    info = inspect_mysql()
    expected = max((version for version, _ in migration_files()), default=0)
    if not info['connected']:
        results.append(item('mysql_connection', 'FAIL', 'App account could not connect to museum_logs', 'Run scripts/mysql_setup.ps1.'))
    else:
        results.append(item('mysql_connection', 'PASS', 'Dedicated app account connects to museum_logs'))
        schema = info['schema_version'] or 0
        results.append(item('mysql_schema', 'PASS' if schema >= expected else 'FAIL',
                            f'Schema version {schema}; expected at least {expected}',
                            'Restart the backend or run scripts/mysql_setup.ps1 to apply migrations.'))
        results.append(item('mysql_last_write', 'PASS',
                            f'Last Q&A write: {info["last_write_at"] or "none yet"}'))
    print(json.dumps(results))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
