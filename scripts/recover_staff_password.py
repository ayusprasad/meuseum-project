"""Local-only recovery for the sole manager; prints a one-time code, never a password."""
from __future__ import annotations

import argparse
import sys

from sqlalchemy import select

from backend.app import access
from backend.app.db import mysql as db


def main() -> int:
    parser = argparse.ArgumentParser(description='Issue a 15-minute code for a manager account.')
    parser.add_argument('username', help='Existing manager username')
    args = parser.parse_args()
    with db.rw_connection() as conn:
        row = conn.execute(select(db.users.c.id).where(
            db.users.c.username == args.username.strip().casefold(),
            db.users.c.role == 'MANAGER', db.users.c.is_active.is_(True),
        )).first()
    if not row:
        print('Active manager account not found.', file=sys.stderr)
        return 1
    code = access.issue_recovery_code(row.id)
    print('One-time recovery code (valid 15 minutes; use at /login > Forgot password):')
    print(code)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
