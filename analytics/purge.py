"""Purge Q&A rows past the configured anonymous-log retention window."""
from __future__ import annotations

import argparse
import re
from datetime import datetime, timezone
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from backend.app import config
from backend.app.qa_logging import configured_connection, purge_buffer, purge_expired, retention_cutoff


def _configured_days(connection):
    with connection.cursor() as cur:
        cur.execute('SELECT COALESCE(MAX(version),0) FROM schema_migrations')
        if int(cur.fetchone()[0]) < 4:
            return config.MYSQL_LOG_RETENTION_DAYS
        cur.execute("SELECT value_text FROM settings WHERE name='retention_days'")
        row = cur.fetchone()
        return int(row[0]) if row else config.MYSQL_LOG_RETENTION_DAYS


def _purge_access(connection, days):
    cutoff = retention_cutoff(days).replace(tzinfo=None).strftime('%Y-%m-%d %H:%M:%S.%f')
    with connection.cursor() as cur:
        cur.execute('SELECT COALESCE(MAX(version),0) FROM schema_migrations')
        if int(cur.fetchone()[0]) < 4:
            return {}
        cur.execute('SELECT screenshot_path FROM problem_reports WHERE created_at < %s', (cutoff,))
        screenshots = [row[0] for row in cur.fetchall() if row[0]]
        counts = {}
        for key, sql in (
            ('scan_events', 'DELETE FROM scan_events WHERE created_at < %s'),
            ('audit_log', 'DELETE FROM audit_log WHERE created_at < %s'),
            ('email_outbox', 'DELETE FROM email_outbox WHERE created_at < %s'),
            ('problem_reports', 'DELETE FROM problem_reports WHERE created_at < %s'),
            ('curator_tasks', "DELETE FROM curator_tasks WHERE created_at < %s AND status='done'"),
        ):
            cur.execute(sql, (cutoff,))
            counts[key] = cur.rowcount
        cur.execute('DELETE FROM user_sessions WHERE expires_at < %s',
                    (datetime.now(timezone.utc).replace(tzinfo=None),))
        counts['expired_sessions'] = cur.rowcount
    connection.commit()
    folder = config.DATA / 'report_screenshots'
    for name in screenshots:
        if re.fullmatch(r'[0-9a-f]{32}\.jpg', name):
            (folder / name).unlink(missing_ok=True)
    return counts


def main() -> int:
    parser = argparse.ArgumentParser(description='Purge local Q&A logs past their retention period.')
    parser.add_argument('--days', type=int, default=None,
                        help='Retention period in days (defaults to manager Settings, then MYSQL_LOG_RETENTION_DAYS).')
    args = parser.parse_args()
    if args.days is not None and args.days < 1:
        parser.error('--days must be at least 1')
    connection = None
    try:
        connection = configured_connection()
        days = args.days if args.days is not None else _configured_days(connection)
        removed = purge_expired(connection, days)
        access_removed = _purge_access(connection, days)
        buffered = purge_buffer(ROOT / 'logs' / 'qa_buffer.jsonl', days)
        replayed = purge_buffer(ROOT / 'logs' / 'qa_buffer.replay.jsonl', days)
        print(f'Purged {removed["qa"]} Q&A rows, {removed["sources"]} sources, {removed["feedback"]} feedback rows, {removed["conversations"]} empty conversations, {sum(access_removed.values())} access/dashboard rows, and {buffered + replayed} buffered rows older than {days} days.')
        return 0
    except Exception as exc:
        print(f'Q&A retention purge failed ({type(exc).__name__}); no credential values were printed.')
        return 1
    finally:
        if connection is not None:
            connection.close()


if __name__ == '__main__':
    raise SystemExit(main())
