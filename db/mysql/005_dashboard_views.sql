CREATE TABLE IF NOT EXISTS artifact_catalog (
 id VARCHAR(100) NOT NULL PRIMARY KEY, title VARCHAR(255) NOT NULL,
 source VARCHAR(30) NOT NULL, updated_at DATETIME(6) NOT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
CREATE OR REPLACE VIEW v_dashboard_artifacts AS
SELECT id,title,source FROM artifact_catalog;
CREATE OR REPLACE VIEW v_dashboard_visitors AS
SELECT DATE(created_at) AS day, COUNT(DISTINCT session_hash) AS visitors
FROM scan_events GROUP BY DATE(created_at);
CREATE OR REPLACE VIEW v_dashboard_scans AS
SELECT id, artifact_id, session_hash, created_at, source FROM scan_events;
CREATE OR REPLACE VIEW v_dashboard_questions AS
SELECT q.id, q.created_at, q.artifact_id, q.question, q.answer_status, q.faithfulness,
       q.crag_band, q.roamed FROM qa_log q;
CREATE OR REPLACE VIEW v_dashboard_failed AS
SELECT q.id, q.created_at, q.artifact_id, q.question, q.answer_status,
       q.faithfulness, q.crag_band, q.roamed
FROM qa_log q WHERE q.answer_status <> 'answered' OR q.faithfulness < 72;
