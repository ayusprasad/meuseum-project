CREATE TABLE IF NOT EXISTS users (
 id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
 username VARCHAR(80) NOT NULL UNIQUE, display_name VARCHAR(160) NOT NULL,
 email VARCHAR(255) NULL, password_hash VARCHAR(255) NOT NULL,
 role ENUM('MANAGER','CURATOR','AUDIENCE') NOT NULL,
 is_active BOOLEAN NOT NULL DEFAULT TRUE, must_change_password BOOLEAN NOT NULL DEFAULT FALSE,
 created_at DATETIME(6) NOT NULL, last_login_at DATETIME(6) NULL,
 failed_logins SMALLINT UNSIGNED NOT NULL DEFAULT 0, locked_until DATETIME(6) NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
CREATE TABLE IF NOT EXISTS user_sessions (
 token_hash CHAR(64) NOT NULL PRIMARY KEY, user_id BIGINT UNSIGNED NOT NULL,
 csrf_hash CHAR(64) NOT NULL, created_at DATETIME(6) NOT NULL,
 expires_at DATETIME(6) NOT NULL, last_seen_at DATETIME(6) NOT NULL,
 KEY idx_sessions_user (user_id), KEY idx_sessions_expiry (expires_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
CREATE TABLE IF NOT EXISTS audit_log (
 id CHAR(32) NOT NULL PRIMARY KEY, created_at DATETIME(6) NOT NULL,
 user_id BIGINT UNSIGNED NULL, role VARCHAR(16) NULL, action VARCHAR(80) NOT NULL,
 target VARCHAR(200) NULL, result VARCHAR(32) NOT NULL, details_json JSON NULL,
 KEY idx_audit_created_at (created_at), KEY idx_audit_user (user_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
ALTER TABLE qa_log ADD COLUMN user_id BIGINT UNSIGNED NULL;
ALTER TABLE qa_log ADD COLUMN role VARCHAR(16) NULL;
ALTER TABLE upload_log ADD COLUMN user_id BIGINT UNSIGNED NULL;
ALTER TABLE upload_log ADD COLUMN role VARCHAR(16) NULL;
CREATE TABLE IF NOT EXISTS scan_events (
 id CHAR(32) NOT NULL PRIMARY KEY, artifact_id VARCHAR(100) NOT NULL,
 session_hash CHAR(64) NOT NULL, created_at DATETIME(6) NOT NULL,
 source ENUM('camera','upload','paste','link') NOT NULL,
 user_id BIGINT UNSIGNED NULL, role VARCHAR(16) NULL,
 KEY idx_scan_created_at (created_at), KEY idx_scan_artifact (artifact_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
CREATE TABLE IF NOT EXISTS problem_reports (
 id CHAR(32) NOT NULL PRIMARY KEY, created_at DATETIME(6) NOT NULL,
 user_id BIGINT UNSIGNED NULL, session_hash CHAR(64) NOT NULL,
 name VARCHAR(160) NULL, email VARCHAR(255) NULL, category VARCHAR(40) NOT NULL,
 message TEXT NOT NULL, page_url VARCHAR(500) NULL, screenshot_path VARCHAR(300) NULL,
 status ENUM('new','in_progress','resolved') NOT NULL DEFAULT 'new',
 assigned_to BIGINT UNSIGNED NULL, resolution_note TEXT NULL,
 KEY idx_reports_created_at (created_at), KEY idx_reports_status (status)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
CREATE TABLE IF NOT EXISTS settings (
 name VARCHAR(80) NOT NULL PRIMARY KEY, value_text VARCHAR(500) NOT NULL,
 updated_at DATETIME(6) NOT NULL, updated_by BIGINT UNSIGNED NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
CREATE TABLE IF NOT EXISTS curator_tasks (
 id CHAR(32) NOT NULL PRIMARY KEY, qa_id CHAR(32) NULL,
 artifact_id VARCHAR(100) NULL, note VARCHAR(1000) NOT NULL,
 created_at DATETIME(6) NOT NULL, created_by BIGINT UNSIGNED NOT NULL,
 status ENUM('open','done') NOT NULL DEFAULT 'open',
 KEY idx_tasks_created_at (created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
CREATE TABLE IF NOT EXISTS email_outbox (
 id CHAR(32) NOT NULL PRIMARY KEY, report_id CHAR(32) NULL,
 recipient VARCHAR(255) NOT NULL, subject VARCHAR(200) NOT NULL, body TEXT NOT NULL,
 created_at DATETIME(6) NOT NULL, attempts INT NOT NULL DEFAULT 0,
 next_attempt_at DATETIME(6) NOT NULL, delivered_at DATETIME(6) NULL,
 KEY idx_outbox_pending (delivered_at,next_attempt_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
ALTER TABLE qa_log ADD COLUMN reviewed_at DATETIME(6) NULL;
ALTER TABLE qa_log ADD COLUMN reviewed_by BIGINT UNSIGNED NULL;
