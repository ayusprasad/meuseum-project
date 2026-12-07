"""Local administrator actions; never operates on original collection records."""
import argparse
import time

from backend.app import config
from backend.app.db.sqlite_util import connect_db
from .runtime import folders, init_uploads, writer_lock


def manage_artifact(ident, action, data=None):
    data = data or config.DATA
    with writer_lock(folders(data)), connect_db(data / 'museum.db') as db:
        init_uploads(db, data)
        row = db.execute('SELECT source FROM artifacts WHERE id=?', (ident,)).fetchone()
        if not row or row[0] != 'uploaded':
            raise ValueError('Only an existing community-added artifact can be managed')
        if action in ('approve', 'restore'):
            db.execute("UPDATE artifacts SET publication='published',deleted_at=NULL WHERE id=?", (ident,))
        elif action in ('delete', 'unpublish'):
            db.execute("UPDATE artifacts SET publication='unpublished',deleted_at=? WHERE id=?", (time.time() if action == 'delete' else None, ident))
        else:
            raise ValueError('Unknown administrator action')
        db.commit()
    return {'artifact_id': ident, 'action': action}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Local administrator: publish or reversibly hide uploaded artifacts')
    parser.add_argument('action', choices=['approve', 'unpublish', 'delete', 'restore'])
    parser.add_argument('artifact_id')
    args = parser.parse_args()
    try:
        result = manage_artifact(args.artifact_id, args.action)
        print(result['artifact_id'], result['action'])
    except ValueError as exc:
        parser.exit(1, str(exc) + '\n')
