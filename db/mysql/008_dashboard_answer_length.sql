CREATE OR REPLACE VIEW v_dashboard_questions AS
SELECT q.id, q.created_at, q.artifact_id, q.question, q.answer_status, q.faithfulness,
       q.crag_band, q.roamed, q.total_ms, q.cache_hit, q.input_mode,
       CHAR_LENGTH(q.answer) AS answer_chars,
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
