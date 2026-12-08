"""Export the local MySQL insight views as CSV files."""
from __future__ import annotations

import csv
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from backend.app.qa_logging import configured_connection

VIEWS = ('v_top_questions', 'v_unanswered', 'v_artifact_popularity', 'v_daily_volume',
         'v_band_distribution', 'v_latency_p50_p95', 'v_hallucination_rate',
         'v_upload_outcomes', 'v_roaming_rate', 'v_questions_per_uploaded_artifact',
         'v_unanswered_after_roaming')


def main() -> int:
    output = ROOT / 'reports'
    output.mkdir(parents=True, exist_ok=True)
    connection = None
    counts = {}
    try:
        connection = configured_connection()
        for view in VIEWS:
            with connection.cursor() as cur:
                cur.execute(f'SELECT * FROM {view}')
                rows = cur.fetchall()
                headers = [column[0] for column in cur.description]
            with (output / f'{view}.csv').open('w', newline='', encoding='utf-8-sig') as handle:
                writer = csv.writer(handle)
                writer.writerow(headers)
                writer.writerows(rows)
            counts[view] = len(rows)
        with connection.cursor() as cur:
            cur.execute("SELECT COUNT(*), SUM(answer_status='answered'), SUM(answer_status='refused'), SUM(answer_status='error') FROM qa_log")
            total, answered, refused, errors = cur.fetchone()
        print(f'Q&A rows: {total}; answered: {answered or 0}; refused: {refused or 0}; errors: {errors or 0}')
        print('CSV exports: ' + ', '.join(f'{name}={count}' for name, count in counts.items()))
        print('Output directory: reports/')
        return 0
    except Exception as exc:
        print(f'Insight export failed ({type(exc).__name__}); check MySQL setup and scripts/doctor.ps1.')
        return 1
    finally:
        if connection is not None:
            connection.close()


if __name__ == '__main__':
    raise SystemExit(main())
