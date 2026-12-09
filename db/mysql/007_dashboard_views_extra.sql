CREATE OR REPLACE VIEW v_dashboard_questions AS
SELECT q.id, q.created_at, q.artifact_id, q.question, q.answer_status, q.faithfulness,
       q.crag_band, q.roamed, q.total_ms, q.cache_hit, q.input_mode,
       COALESCE(fb.thumbs_up, 0) AS thumbs_up,
       COALESCE(fb.thumbs_down, 0) AS thumbs_down
FROM qa_log q
LEFT JOIN (
  SELECT qa_id,
         SUM(CASE WHEN rating = 1 THEN 1 ELSE 0 END) AS thumbs_up,
         SUM(CASE WHEN rating = -1 THEN 1 ELSE 0 END) AS thumbs_down
  FROM feedback
  GROUP BY qa_id
) fb ON fb.qa_id = q.id;

CREATE OR REPLACE VIEW v_dashboard_failed AS
SELECT q.id, q.created_at, q.artifact_id, q.question, q.answer_status,
       q.faithfulness, q.crag_band, q.roamed,
       COALESCE(fb.thumbs_down, 0) AS thumbs_down
FROM qa_log q
LEFT JOIN (
  SELECT qa_id,
         SUM(CASE WHEN rating = -1 THEN 1 ELSE 0 END) AS thumbs_down
  FROM feedback
  GROUP BY qa_id
) fb ON fb.qa_id = q.id
WHERE q.answer_status <> 'answered'
   OR q.faithfulness < 72
   OR COALESCE(fb.thumbs_down, 0) > 0;

CREATE OR REPLACE VIEW v_dashboard_reports AS
SELECT id, created_at, category, status, page_url
FROM problem_reports;

CREATE OR REPLACE VIEW v_dashboard_uploads AS
SELECT l.id, l.created_at, l.filename, l.artifact_id, l.status, l.reason, l.duration_ms,
       u.username AS uploader_username, u.display_name AS uploader_name
FROM upload_log l
LEFT JOIN users u ON u.id = l.user_id;
