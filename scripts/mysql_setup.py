"""Create the localhost-only analytics schema and least-privilege account."""
from __future__ import annotations

import os
import re
import secrets
import subprocess
import sys
import tempfile
import argparse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from backend.app.qa_logging import apply_migrations, mysql_connection


def read_env(path: Path) -> list[str]:
    return path.read_text(encoding='utf-8-sig').splitlines() if path.exists() else []


def env_values(lines: list[str]) -> dict[str, str]:
    result = {}
    for line in lines:
        match = re.match(r'^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$', line)
        if match:
            result[match.group(1)] = match.group(2).strip().strip('"\'')
    return result


def write_app_env(path: Path, app_password: str, session_salt: str, readonly_password: str = ''):
    keys = {
        'MYSQL_ENABLED': 'true', 'MYSQL_HOST': '127.0.0.1', 'MYSQL_PORT': '3306',
        'MYSQL_DB': 'museum_logs', 'MYSQL_USER': 'museum_app',
        'MYSQL_PASSWORD': app_password, 'MYSQL_SESSION_SALT': session_salt,
        'MYSQL_LOG_RETENTION_DAYS': '365',
    }
    if readonly_password:
        keys['MYSQL_READONLY_USER'] = 'museum_readonly'
        keys['MYSQL_READONLY_PASSWORD'] = readonly_password
    lines = read_env(path)
    seen = set()
    out = []
    for line in lines:
        match = re.match(r'^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=', line)
        key = match.group(1) if match else None
        if key in keys:
            if key not in seen:
                out.append(f'{key}={keys[key]}')
                seen.add(key)
        else:
            out.append(line)
    for key, value in keys.items():
        if key not in seen:
            out.append(f'{key}={value}')
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix='.env.', suffix='.tmp', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as handle:
            handle.write('\n'.join(out).rstrip() + '\n')
        os.replace(temp_name, path)
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)


def main() -> int:
    parser = argparse.ArgumentParser(description='Set up local MySQL Q&A analytics.')
    parser.add_argument('--prepare-only', action='store_true', help='Generate local app credentials without using the root account.')
    args = parser.parse_args()
    env_path = ROOT / '.env'
    try:
        checked = subprocess.run(['git', 'check-ignore', '--quiet', '.env'], cwd=ROOT,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if checked.returncode != 0:
            raise RuntimeError('Project .env is not Git-ignored')
        lines = read_env(env_path)
        existing = env_values(lines)
        app_password = existing.get('MYSQL_PASSWORD', '')
        if len(app_password) < 32 or app_password.startswith('replace-'):
            app_password = secrets.token_urlsafe(48)
        session_salt = existing.get('MYSQL_SESSION_SALT', '')
        if len(session_salt) < 32 or session_salt.startswith('replace-'):
            session_salt = secrets.token_hex(32)
        readonly_password = existing.get('MYSQL_READONLY_PASSWORD', '')
        if len(readonly_password) < 32 or readonly_password.startswith('replace-'):
            readonly_password = secrets.token_urlsafe(48)
        if args.prepare_only:
            write_app_env(env_path, app_password, session_salt, readonly_password)
            print('OK: random app credentials stored in the Git-ignored .env; database setup is pending.')
            return 0
    except Exception as exc:
        print(f'FAIL: local credential preparation failed ({type(exc).__name__}); no credential values were printed.')
        return 1

    root_password = os.environ.get('MYSQL_ROOT_PASSWORD')
    if not root_password:
        import getpass
        root_password = getpass.getpass('Local MySQL root password (hidden): ')
    try:
        import pymysql
        root = pymysql.connect(host='127.0.0.1', port=3306, user='root', password=root_password,
                               charset='utf8mb4', autocommit=True, connect_timeout=3, read_timeout=3, write_timeout=3)
        try:
            with root.cursor() as cur:
                cur.execute('CREATE DATABASE IF NOT EXISTS museum_logs CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci')
                cur.execute('ALTER DATABASE museum_logs CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci')
                cur.execute("CREATE USER IF NOT EXISTS 'museum_app'@'localhost' IDENTIFIED BY %s", (app_password,))
                cur.execute("ALTER USER 'museum_app'@'localhost' IDENTIFIED BY %s", (app_password,))
                try:
                    cur.execute("REVOKE ALL PRIVILEGES, GRANT OPTION FROM 'museum_app'@'localhost'")
                except pymysql.err.OperationalError as exc:
                    if not exc.args or exc.args[0] != 1141:
                        raise
                cur.execute('''GRANT SELECT, INSERT, UPDATE, DELETE, CREATE, ALTER, INDEX, CREATE VIEW, DROP
                               ON museum_logs.* TO 'museum_app'@'localhost' ''')
                cur.execute("SHOW GRANTS FOR 'museum_app'@'localhost'")
                grants = [str(row[0]).upper() for row in cur.fetchall()]
                allowed = [grant for grant in grants if 'USAGE ON *.*' in grant or 'ON `MUSEUM_LOGS`.*' in grant]
                if len(allowed) != len(grants) or not any('ON `MUSEUM_LOGS`.*' in grant for grant in grants):
                    raise RuntimeError('App account privileges are not scoped to museum_logs.*')
        finally:
            root.close()

        write_app_env(env_path, app_password, session_salt, readonly_password)
        app_connection = mysql_connection(host='127.0.0.1', port=3306, database='museum_logs',
                                          user='museum_app', password=app_password, timeout=3)
        try:
            version = apply_migrations(app_connection)
        finally:
            app_connection.close()
        if version < 2:
            raise RuntimeError('Expected insight view migration was not applied')
        from scripts.mysql_readonly_setup import READONLY_VIEWS, verify_readonly_connection, verify_readonly_grants
        root = pymysql.connect(host='127.0.0.1', port=3306, user='root', password=root_password,
                               charset='utf8mb4', autocommit=True, connect_timeout=3, read_timeout=3, write_timeout=3)
        try:
            with root.cursor() as cur:
                cur.execute("CREATE USER IF NOT EXISTS 'museum_readonly'@'localhost' IDENTIFIED BY %s", (readonly_password,))
                cur.execute("ALTER USER 'museum_readonly'@'localhost' IDENTIFIED BY %s", (readonly_password,))
                try:
                    cur.execute("REVOKE ALL PRIVILEGES, GRANT OPTION FROM 'museum_readonly'@'localhost'")
                except pymysql.err.OperationalError as exc:
                    if not exc.args or exc.args[0] != 1141:
                        raise
                for view in READONLY_VIEWS:
                    cur.execute(f"GRANT SELECT ON museum_logs.{view} TO 'museum_readonly'@'localhost'")
                cur.execute("SHOW GRANTS FOR 'museum_readonly'@'localhost'")
                verify_readonly_grants([str(row[0]) for row in cur.fetchall()], 'museum_logs')
        finally:
            root.close()
        readonly = mysql_connection(host='127.0.0.1', port=3306, database='museum_logs',
                                    user='museum_readonly', password=readonly_password, timeout=3)
        try:
            verify_readonly_connection(readonly)
        finally:
            readonly.close()
        print('OK: localhost MySQL connection, scoped grants, generated app credentials, and schema verified.')
        return 0
    except Exception as exc:
        print(f'FAIL: MySQL setup failed ({type(exc).__name__}); no credential values were printed.')
        return 1
    finally:
        root_password = None
        app_password = None
        readonly_password = None


if __name__ == '__main__':
    raise SystemExit(main())
