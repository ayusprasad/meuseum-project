CREATE OR REPLACE VIEW v_top_questions AS
SELECT LOWER(TRIM(question)) AS normalized_question, MIN(question) AS question,
       COUNT(*) AS asked_count, MAX(created_at) AS last_asked_at
FROM qa_log
GROUP BY LOWER(TRIM(question));

CREATE OR REPLACE VIEW v_unanswered AS
SELECT id, created_at, artifact_id, question, answer_status, crag_band, integrity_passed
FROM qa_log
WHERE answer_status IN ('refused', 'error');

CREATE OR REPLACE VIEW v_artifact_popularity AS
SELECT artifact_id, COUNT(*) AS question_count,
       SUM(answer_status = 'answered') AS answered_count,
       SUM(answer_status = 'refused') AS refused_count,
       MAX(created_at) AS last_asked_at
FROM qa_log
GROUP BY artifact_id;

CREATE OR REPLACE VIEW v_daily_volume AS
SELECT DATE(created_at) AS day, COUNT(*) AS total_questions,
       SUM(answer_status = 'answered') AS answered,
       SUM(answer_status = 'refused') AS refused,
       SUM(answer_status = 'error') AS errors
FROM qa_log
GROUP BY DATE(created_at);

CREATE OR REPLACE VIEW v_band_distribution AS
SELECT COALESCE(crag_band, 'UNSET') AS crag_band, COUNT(*) AS question_count
FROM qa_log
GROUP BY COALESCE(crag_band, 'UNSET');

CREATE OR REPLACE VIEW v_latency_p50_p95 AS
SELECT sample_day,
       MAX(CASE WHEN rn = FLOOR((sample_count + 1) / 2) THEN total_ms END) AS p50_ms,
       MAX(CASE WHEN rn = CEIL(sample_count * 0.95) THEN total_ms END) AS p95_ms,
       MAX(sample_count) AS sample_count
FROM (
  SELECT DATE(created_at) AS sample_day, total_ms,
         ROW_NUMBER() OVER (PARTITION BY DATE(created_at) ORDER BY total_ms) AS rn,
         COUNT(*) OVER (PARTITION BY DATE(created_at)) AS sample_count
  FROM qa_log
  WHERE total_ms IS NOT NULL
) AS ranked
GROUP BY sample_day;

CREATE OR REPLACE VIEW v_hallucination_rate AS
SELECT DATE(created_at) AS day,
       SUM(answer_status = 'answered') AS answered_count,
       SUM(answer_status = 'answered' AND hallucination_flag IN ('Likely unsupported', 'Review needed')) AS flagged_count,
       CASE WHEN SUM(answer_status = 'answered') = 0 THEN NULL
            ELSE ROUND(100 * SUM(answer_status = 'answered' AND hallucination_flag IN ('Likely unsupported', 'Review needed')) / SUM(answer_status = 'answered'), 2)
       END AS flagged_percent
FROM qa_log
GROUP BY DATE(created_at);
