"""Purge Q&A rows past the configured anonymous-log retention window (SQLAlchemy Core)."""
from __future__ import annotations

import argparse
import re
from datetime import datetime, timezone
from pathlib import Path
import sys

from sqlalchemy import delete, func, select

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from backend.app import config
from backend.app.db import mysql as mysql_db
from backend.app.qa_logging import purge_buffer, retention_cutoff


def _purge_expired_core(conn, days: int, now: datetime | None = None) -> dict:
    cutoff = retention_cutoff(days, now).replace(tzinfo=None)
    uploads = conn.execute(delete(mysql_db.upload_log).where(mysql_db.upload_log.c.created_at < cutoff)).rowcount or 0
    old_qa_ids = select(mysql_db.qa_log.c.id).where(mysql_db.qa_log.c.created_at < cutoff)
    sources = conn.execute(delete(mysql_db.qa_sources).where(mysql_db.qa_sources.c.qa_id.in_(old_qa_ids))).rowcount or 0
    fb = conn.execute(delete(mysql_db.feedback).where(mysql_db.feedback.c.qa_id.in_(old_qa_ids))).rowcount or 0
    qa = conn.execute(delete(mysql_db.qa_log).where(mysql_db.qa_log.c.created_at < cutoff)).rowcount or 0
    used_convs = select(mysql_db.qa_log.c.conversation_id)
    convs = conn.execute(delete(mysql_db.conversations).where(~mysql_db.conversations.c.id.in_(used_convs))).rowcount or 0
    return {'qa': qa, 'sources': sources, 'feedback': fb, 'conversations': convs, 'uploads': uploads}


def _purge_access(conn, days: int, now: datetime | None = None):
    cutoff = retention_cutoff(days, now).replace(tzinfo=None)
    version = conn.execute(select(func.coalesce(func.max(mysql_db.schema_migrations.c.version), 0))).scalar() or 0
    if int(version) < 4:
        return {}
    pr = mysql_db.problem_reports
    screenshots = [
        row[0] for row in conn.execute(select(pr.c.screenshot_path).where(pr.c.created_at < cutoff)).all() if row[0]
    ]
    counts = {
        'scan_events': conn.execute(delete(mysql_db.scan_events).where(mysql_db.scan_events.c.created_at < cutoff)).rowcount or 0,
        'audit_log': conn.execute(delete(mysql_db.audit_log).where(mysql_db.audit_log.c.created_at < cutoff)).rowcount or 0,
        'email_outbox': conn.execute(delete(mysql_db.email_outbox).where(mysql_db.email_outbox.c.created_at < cutoff)).rowcount or 0,
        'problem_reports': conn.execute(delete(pr).where(pr.c.created_at < cutoff)).rowcount or 0,
        'curator_tasks': conn.execute(
            delete(mysql_db.curator_tasks).where(
                mysql_db.curator_tasks.c.created_at < cutoff,
                mysql_db.curator_tasks.c.status == 'done',
            )
        ).rowcount or 0,
        'expired_sessions': conn.execute(
            delete(mysql_db.user_sessions).where(
                mysql_db.user_sessions.c.expires_at < (now.replace(tzinfo=None) if now else datetime.now(timezone.utc).replace(tzinfo=None))
            )
        ).rowcount or 0,
    }
    folder = config.DATA / 'report_screenshots'
    for name in screenshots:
        if re.fullmatch(r'[0-9a-f]{32}\.jpg', name):
            (folder / name).unlink(missing_ok=True)
    return counts


def main() -> int:
    parser = argparse.ArgumentParser(description='Purge local Q&A logs past their retention period.')
    parser.add_argument('--days', type=int, default=None,
                        help='Retention period in days (defaults to MYSQL_LOG_RETENTION_DAYS in .env).')
    args = parser.parse_args()
    if args.days is not None and args.days < 1:
        parser.error('--days must be at least 1')
    try:
        days = args.days if args.days is not None else config.MYSQL_LOG_RETENTION_DAYS
        with mysql_db.rw_connection() as conn:
            removed = _purge_expired_core(conn, days)
            access_removed = _purge_access(conn, days)
        buffered = purge_buffer(ROOT / 'logs' / 'qa_buffer.jsonl', days)
        replayed = purge_buffer(ROOT / 'logs' / 'qa_buffer.replay.jsonl', days)
        print(f'Purged {removed["qa"]} Q&A rows, {removed["sources"]} sources, {removed["feedback"]} feedback rows, {removed["conversations"]} empty conversations, {sum(access_removed.values())} access/dashboard rows, and {buffered + replayed} buffered rows older than {days} days.')
        return 0
    except Exception as exc:
        print(f'Q&A retention purge failed ({type(exc).__name__}); no credential values were printed.')
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
