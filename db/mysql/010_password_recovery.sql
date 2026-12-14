CREATE TABLE IF NOT EXISTS password_recovery_codes (
  token_hash CHAR(64) NOT NULL PRIMARY KEY,
  user_id BIGINT NOT NULL,
  created_at DATETIME(6) NOT NULL,
  expires_at DATETIME(6) NOT NULL,
  created_by BIGINT NULL,
  KEY idx_password_recovery_user (user_id),
  KEY idx_password_recovery_expires (expires_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
