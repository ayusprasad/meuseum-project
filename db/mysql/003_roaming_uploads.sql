ALTER TABLE qa_log ADD COLUMN roamed BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE qa_log ADD COLUMN answer_status_detail VARCHAR(64) NULL;

CREATE TABLE IF NOT EXISTS upload_log (
  id CHAR(32) NOT NULL PRIMARY KEY,
  created_at DATETIME(6) NOT NULL,
  filename VARCHAR(255) NOT NULL,
  sha256 CHAR(64) NULL,
  artifact_id VARCHAR(100) NULL,
  status VARCHAR(32) NOT NULL,
  reason VARCHAR(1000) NULL,
  similarity DOUBLE NULL,
  duration_ms DOUBLE NULL,
  KEY idx_upload_created_at (created_at),
  KEY idx_upload_artifact_id (artifact_id),
  KEY idx_upload_status (status)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE OR REPLACE VIEW v_upload_outcomes AS
SELECT status, COUNT(*) AS file_count, AVG(duration_ms) AS avg_duration_ms
FROM upload_log GROUP BY status;

CREATE OR REPLACE VIEW v_roaming_rate AS
SELECT DATE(created_at) AS day, COUNT(*) AS total_questions,
       SUM(roamed) AS roamed_questions,
       ROUND(100 * SUM(roamed) / COUNT(*), 2) AS roamed_percent
FROM qa_log GROUP BY DATE(created_at);

CREATE OR REPLACE VIEW v_questions_per_uploaded_artifact AS
SELECT q.artifact_id, COUNT(*) AS question_count,
       SUM(q.answer_status = 'answered') AS answered_count
FROM qa_log q WHERE q.artifact_source = 'uploaded' GROUP BY q.artifact_id;

CREATE OR REPLACE VIEW v_unanswered_after_roaming AS
SELECT id, created_at, artifact_id, question, crag_band, answer_status_detail
FROM qa_log WHERE roamed = TRUE AND answer_status <> 'answered';
