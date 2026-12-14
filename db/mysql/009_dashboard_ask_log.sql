CREATE TABLE IF NOT EXISTS dashboard_ask_log (
  id CHAR(32) NOT NULL PRIMARY KEY,
  created_at DATETIME(6) NOT NULL,
  user_id BIGINT UNSIGNED NULL,
  role VARCHAR(16) NULL,
  request_id CHAR(32) NOT NULL,
  question_redacted TEXT NOT NULL,
  status VARCHAR(32) NOT NULL,
  intent VARCHAR(80) NULL,
  details_json JSON NULL,
  KEY idx_dashboard_ask_created_at (created_at),
  KEY idx_dashboard_ask_user (user_id),
  KEY idx_dashboard_ask_status (status)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
