CREATE TABLE IF NOT EXISTS conversations (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  session_id_hash CHAR(64) NOT NULL,
  started_at DATETIME(6) NOT NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uq_conversations_session_hash (session_id_hash)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS qa_log (
  id CHAR(32) NOT NULL,
  created_at DATETIME(6) NOT NULL,
  conversation_id BIGINT UNSIGNED NOT NULL,
  artifact_id VARCHAR(100) NOT NULL,
  artifact_source VARCHAR(30) NULL,
  question TEXT NOT NULL,
  answer MEDIUMTEXT NOT NULL,
  answer_status ENUM('answered','refused','error') NOT NULL,
  crag_band VARCHAR(24) NULL,
  top_rerank_score DOUBLE NULL,
  retrieval_ms DOUBLE NULL,
  ttft_ms DOUBLE NULL,
  total_ms DOUBLE NULL,
  cache_hit BOOLEAN NOT NULL DEFAULT FALSE,
  model VARCHAR(160) NULL,
  faithfulness DOUBLE NULL,
  est_accuracy DOUBLE NULL,
  supported_sentences SMALLINT UNSIGNED NOT NULL DEFAULT 0,
  unsupported_sentences SMALLINT UNSIGNED NOT NULL DEFAULT 0,
  hallucination_flag VARCHAR(40) NULL,
  integrity_passed BOOLEAN NULL,
  language VARCHAR(16) NULL,
  input_mode ENUM('text','voice') NOT NULL DEFAULT 'text',
  PRIMARY KEY (id),
  KEY idx_qa_created_at (created_at),
  KEY idx_qa_artifact_id (artifact_id),
  KEY idx_qa_answer_status (answer_status),
  KEY idx_qa_crag_band (crag_band)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS qa_sources (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  qa_id CHAR(32) NOT NULL,
  artifact_id VARCHAR(100) NOT NULL,
  chunk_id VARCHAR(160) NOT NULL,
  score DOUBLE NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uq_qa_source_chunk (qa_id, artifact_id, chunk_id),
  KEY idx_qa_sources_qa (qa_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS feedback (
  id CHAR(32) NOT NULL,
  qa_id CHAR(32) NOT NULL,
  rating TINYINT NOT NULL,
  comment VARCHAR(1000) NULL,
  created_at DATETIME(6) NOT NULL,
  PRIMARY KEY (id),
  KEY idx_feedback_qa (qa_id),
  CONSTRAINT chk_feedback_rating CHECK (rating IN (-1, 1))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
