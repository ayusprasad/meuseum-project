"""Verify the Playwright upload and feedback reached local MySQL without printing data."""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend.app.qa_logging import configured_connection


def main():
    ident = sys.argv[1]
    deadline = time.monotonic() + 10
    counts = (0, 0, 0, 0)
    while time.monotonic() < deadline:
        connection = configured_connection()
        try:
            with connection.cursor() as cur:
                cur.execute("SELECT COUNT(*) FROM upload_log WHERE artifact_id=%s AND status='UNIQUE'", (ident,))
                uploads = cur.fetchone()[0]
                cur.execute("SELECT COUNT(*) FROM qa_log WHERE artifact_id=%s AND answer_status='answered'", (ident,))
                answers = cur.fetchone()[0]
                cur.execute("SELECT COUNT(*) FROM qa_sources s JOIN qa_log q ON q.id=s.qa_id WHERE q.artifact_id=%s", (ident,))
                sources = cur.fetchone()[0]
                cur.execute("SELECT COUNT(*) FROM feedback f JOIN qa_log q ON q.id=f.qa_id WHERE q.artifact_id=%s AND f.rating=1", (ident,))
                feedback = cur.fetchone()[0]
                counts = (uploads, answers, sources, feedback)
        finally:
            connection.close()
        if all(counts):
            break
        time.sleep(.1)
    assert all(counts), f'Expected upload, answer, source and feedback rows; counts={counts}'
    print('MySQL rows verified: upload, Q&A, sources, thumbs-up')


if __name__ == '__main__':
    main()
