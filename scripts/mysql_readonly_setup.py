"""Create and verify the localhost-only, view-only museum_readonly MySQL account."""
from __future__ import annotations

import argparse
import os
import re
import secrets
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from backend.app.qa_logging import apply_migrations, mysql_connection

READONLY_VIEWS = (
    'v_top_questions',
    'v_unanswered',
    'v_artifact_popularity',
    'v_daily_volume',
    'v_band_distribution',
    'v_latency_p50_p95',
    'v_hallucination_rate',
    'v_upload_outcomes',
    'v_roaming_rate',
    'v_questions_per_uploaded_artifact',
    'v_unanswered_after_roaming',
    'v_dashboard_artifacts',
    'v_dashboard_visitors',
    'v_dashboard_scans',
    'v_dashboard_questions',
    'v_dashboard_failed',
    'v_dashboard_reports',
    'v_dashboard_uploads',
)


def read_env(path: Path) -> list[str]:
    return path.read_text(encoding='utf-8-sig').splitlines() if path.exists() else []


def env_values(lines: list[str]) -> dict[str, str]:
    result = {}
    for line in lines:
        match = re.match(r'^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$', line)
        if match:
            result[match.group(1)] = match.group(2).strip().strip('"\'')
    return result


def write_readonly_env(path: Path, readonly_user: str, readonly_password: str):
    """Update only MYSQL_READONLY_USER and MYSQL_READONLY_PASSWORD in .env."""
    keys = {
        'MYSQL_READONLY_USER': readonly_user,
        'MYSQL_READONLY_PASSWORD': readonly_password,
    }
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


def verify_readonly_grants(grants: list[str], database: str = 'museum_logs') -> None:
    """Ensure grants contain ONLY USAGE on *.* and SELECT on approved views."""
    db_upper = database.upper()
    allowed_views = {v.upper() for v in READONLY_VIEWS}
    granted_views = set()
    for raw in grants:
        upper = raw.upper()
        if 'USAGE ON *.*' in upper:
            continue
        match = re.search(rf'GRANT SELECT ON `{re.escape(db_upper)}`\.`([A-Z0-9_]+)` TO ', upper)
        if not match or match.group(1) not in allowed_views:
            raise RuntimeError(f'Unexpected grant scope for museum_readonly: {raw}')
        granted_views.add(match.group(1))
    if granted_views != allowed_views:
        missing = sorted(allowed_views - granted_views)
        raise RuntimeError(f'Missing view SELECT grants for museum_readonly: {missing}')


def verify_readonly_connection(readonly_conn, views=READONLY_VIEWS) -> None:
    """Verify museum_readonly can SELECT views and CANNOT read base tables or write."""
    with readonly_conn.cursor() as cur:
        for view in views:
            cur.execute(f'SELECT 1 FROM {view} LIMIT 1')
            cur.fetchall()
        for statement in (
            'SELECT COUNT(*) FROM users',
            'SELECT COUNT(*) FROM qa_log',
            'SELECT COUNT(*) FROM user_sessions',
            "INSERT INTO settings(name,value_text,updated_at) VALUES ('probe','x',UTC_TIMESTAMP())",
            "UPDATE qa_log SET question='x' WHERE 1=0",
            'DELETE FROM scan_events WHERE 1=0',
            'CREATE TABLE _readonly_probe (id INT)',
        ):
            try:
                cur.execute(statement)
            except Exception:
                continue
            raise RuntimeError(f'museum_readonly unexpectedly succeeded on restricted SQL: {statement}')


def setup_readonly(*, root_password: str, env_path: Path, rotate: bool = False,
                   connect_fn=mysql_connection, check_gitignore: bool = True) -> int:
    if check_gitignore:
        checked = subprocess.run(['git', 'check-ignore', '--quiet', str(env_path.name)], cwd=env_path.parent,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if checked.returncode != 0:
            raise RuntimeError('Project .env is not Git-ignored')

    existing = env_values(read_env(env_path))
    host = existing.get('MYSQL_HOST', '127.0.0.1')
    if host not in ('127.0.0.1', 'localhost'):
        raise RuntimeError('MYSQL_HOST must be localhost')
    port = int(existing.get('MYSQL_PORT', '3306'))
    database = existing.get('MYSQL_DB', 'museum_logs')
    if not re.fullmatch(r'[A-Za-z0-9_]+', database):
        raise RuntimeError('MYSQL_DB must be an alphanumeric/underscore identifier')
    readonly_user = existing.get('MYSQL_READONLY_USER', 'museum_readonly') or 'museum_readonly'
    if not re.fullmatch(r'[A-Za-z0-9_]+', readonly_user):
        raise RuntimeError('MYSQL_READONLY_USER must be an alphanumeric/underscore identifier')
    readonly_password = existing.get('MYSQL_READONLY_PASSWORD', '')
    if rotate or len(readonly_password) < 32 or readonly_password.startswith('replace-'):
        readonly_password = secrets.token_urlsafe(48)

    app_user = existing.get('MYSQL_USER', '')
    app_password = existing.get('MYSQL_PASSWORD', '')
    if app_user and app_password and not app_password.startswith('replace-'):
        app_conn = connect_fn(host=host, port=port, database=database, user=app_user, password=app_password, timeout=3)
        try:
            apply_migrations(app_conn)
        finally:
            app_conn.close()

    root = connect_fn(host=host, port=port, database=database, user='root', password=root_password, timeout=3)
    try:
        with root.cursor() as cur:
            cur.execute(f"CREATE DATABASE IF NOT EXISTS {database} CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci")
            cur.execute("CREATE USER IF NOT EXISTS %s@'localhost' IDENTIFIED BY %s", (readonly_user, readonly_password))
            cur.execute("ALTER USER %s@'localhost' IDENTIFIED BY %s", (readonly_user, readonly_password))
            try:
                cur.execute("REVOKE ALL PRIVILEGES, GRANT OPTION FROM %s@'localhost'", (readonly_user,))
            except Exception as exc:
                if not (getattr(exc, 'args', None) and exc.args[0] == 1141):
                    raise
            for view in READONLY_VIEWS:
                cur.execute(f"GRANT SELECT ON {database}.{view} TO %s@'localhost'", (readonly_user,))
            cur.execute("SHOW GRANTS FOR %s@'localhost'", (readonly_user,))
            grants = [str(row[0]) for row in cur.fetchall()]
            verify_readonly_grants(grants, database)
        root.commit()
    finally:
        root.close()

    write_readonly_env(env_path, readonly_user, readonly_password)

    ro_conn = connect_fn(host=host, port=port, database=database, user=readonly_user, password=readonly_password, timeout=3)
    try:
        verify_readonly_connection(ro_conn)
    finally:
        ro_conn.close()
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description='Provision and verify the localhost-only museum_readonly MySQL account.')
    parser.add_argument('--rotate', action='store_true', help='Generate a fresh password even if .env already has one.')
    args = parser.parse_args()
    root_password = os.environ.get('MYSQL_ROOT_PASSWORD')
    if not root_password:
        import getpass
        root_password = getpass.getpass('Local MySQL root password (hidden): ')
    try:
        setup_readonly(root_password=root_password, env_path=ROOT / '.env', rotate=args.rotate)
        print('OK: museum_readonly@localhost verified (view SELECT only; base-table reads and writes denied).')
        return 0
    except Exception as exc:
        print(f'FAIL: museum_readonly setup failed ({type(exc).__name__}); no credential values were printed.')
        return 1
    finally:
        root_password = None


if __name__ == '__main__':
    raise SystemExit(main())
