-- Corrected MySQL 8.0.16+ / 8.4 schema
-- Exactly the 20 table types supplied by the user (with normalized names).
-- Fresh installation only; no existing user data is altered or migrated.
-- Application requirements:
--   * Generate UUID strings for CHAR(36) primary keys.
--   * Store DATETIME values in UTC, and set DB session time_zone = '+00:00'.
--   * Store password hashes, never reversible/plaintext account passwords.
--   * Encrypt database/LLM credentials using an external application key/KMS.
--   * Verify authorization, project membership, and credit transfers in code.
--   * Store access/invitation code digests in code_hash.
--   * Redeem codes are stored as readable values for admin-only management.

-- initdb.py creates and selects the database configured in .env.
-- Foreign keys on CHECK-constrained columns use ON UPDATE RESTRICT for MySQL compatibility.

CREATE TABLE users (
  id CHAR(36) NOT NULL,
  full_name VARCHAR(150) NOT NULL,
  email VARCHAR(254) NOT NULL,
  password_hash VARCHAR(255) NOT NULL,
  github_user_id BIGINT UNSIGNED NULL,
  is_admin BOOLEAN NOT NULL DEFAULT FALSE,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  UNIQUE KEY uq_users_email (email),
  UNIQUE KEY uq_users_github (github_user_id)
) ENGINE=InnoDB;

CREATE TABLE support (
  id CHAR(36) NOT NULL,
  user_id CHAR(36) NOT NULL,
  subject VARCHAR(255) NULL,
  status ENUM('open','in_progress','resolved','closed') NOT NULL DEFAULT 'open',
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  KEY idx_support_user_status (user_id, status, created_at),
  CONSTRAINT fk_support_user FOREIGN KEY (user_id)
    REFERENCES users (id) ON DELETE RESTRICT ON UPDATE CASCADE
) ENGINE=InnoDB;

CREATE TABLE support_messages (
  id CHAR(36) NOT NULL,
  support_id CHAR(36) NOT NULL,
  sender_id CHAR(36) NOT NULL,
  message LONGTEXT NOT NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  is_from_admin BOOLEAN NOT NULL DEFAULT FALSE,
  PRIMARY KEY (id),
  KEY idx_support_messages_ticket_date (support_id, created_at),
  KEY idx_support_messages_sender (sender_id),
  CONSTRAINT fk_support_messages_ticket FOREIGN KEY (support_id)
    REFERENCES support (id) ON DELETE RESTRICT ON UPDATE CASCADE,
  CONSTRAINT fk_support_messages_sender FOREIGN KEY (sender_id)
    REFERENCES users (id) ON DELETE RESTRICT ON UPDATE CASCADE
) ENGINE=InnoDB;

CREATE TABLE projects (
  id CHAR(36) NOT NULL,
  name VARCHAR(200) NOT NULL,
  description TEXT NULL,
  status ENUM('planned','active','on_hold','completed','archived') NOT NULL DEFAULT 'planned',
  start_date DATE NULL,
  deadline DATE NULL,
  owner_id CHAR(36) NOT NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  KEY idx_projects_owner (owner_id),
  CONSTRAINT fk_projects_owner FOREIGN KEY (owner_id)
    REFERENCES users (id) ON DELETE RESTRICT ON UPDATE CASCADE,
  CONSTRAINT chk_projects_dates CHECK (deadline IS NULL OR start_date IS NULL OR deadline >= start_date)
) ENGINE=InnoDB;

CREATE TABLE project_join_codes (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  project_id CHAR(36) NOT NULL,
  code_hash CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  status ENUM('active','inactive') NOT NULL DEFAULT 'active',
  created_by CHAR(36) NOT NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  expires_at DATETIME NULL,
  max_uses INT UNSIGNED NULL,
  times_used INT UNSIGNED NOT NULL DEFAULT 0,
  PRIMARY KEY (id),
  UNIQUE KEY uq_join_code_hash (code_hash),
  UNIQUE KEY uq_join_code_id_project (id, project_id),
  KEY idx_join_codes_project_status (project_id, status),
  KEY idx_join_codes_creator (created_by),
  CONSTRAINT fk_join_codes_project FOREIGN KEY (project_id)
    REFERENCES projects (id) ON DELETE RESTRICT ON UPDATE CASCADE,
  CONSTRAINT fk_join_codes_creator FOREIGN KEY (created_by)
    REFERENCES users (id) ON DELETE RESTRICT ON UPDATE CASCADE,
  CONSTRAINT chk_join_code_max CHECK (max_uses IS NULL OR max_uses >= 1),
  CONSTRAINT chk_join_code_usage CHECK (max_uses IS NULL OR times_used <= max_uses)
) ENGINE=InnoDB;

CREATE TABLE project_members (
  id CHAR(36) NOT NULL,
  project_id CHAR(36) NOT NULL,
  user_id CHAR(36) NOT NULL,
  role ENUM('admin','member') NOT NULL DEFAULT 'member',
  joined_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  join_code_id BIGINT UNSIGNED NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uq_project_member (project_id, user_id),
  KEY idx_project_members_user (user_id),
  KEY idx_project_members_join_code (join_code_id, project_id),
  CONSTRAINT fk_members_project FOREIGN KEY (project_id)
    REFERENCES projects (id) ON DELETE RESTRICT ON UPDATE CASCADE,
  CONSTRAINT fk_members_user FOREIGN KEY (user_id)
    REFERENCES users (id) ON DELETE RESTRICT ON UPDATE CASCADE,
  CONSTRAINT fk_members_join_code FOREIGN KEY (join_code_id, project_id)
    REFERENCES project_join_codes (id, project_id) ON DELETE RESTRICT ON UPDATE CASCADE
) ENGINE=InnoDB;

CREATE TABLE repositories (
  id CHAR(36) NOT NULL,
  project_id CHAR(36) NOT NULL,
  owner_id CHAR(36) NOT NULL,
  name VARCHAR(255) NOT NULL,
  repo_url VARCHAR(2048) NOT NULL,
  default_branch VARCHAR(255) NOT NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  UNIQUE KEY uq_repository_project_name (project_id, name),
  UNIQUE KEY uq_repository_id_project (id, project_id),
  KEY idx_repositories_owner (owner_id),
  CONSTRAINT fk_repositories_project FOREIGN KEY (project_id)
    REFERENCES projects (id) ON DELETE RESTRICT ON UPDATE CASCADE,
  CONSTRAINT fk_repositories_owner FOREIGN KEY (owner_id)
    REFERENCES users (id) ON DELETE RESTRICT ON UPDATE CASCADE
) ENGINE=InnoDB;

CREATE TABLE llms (
  id CHAR(36) NOT NULL,
  owner_id CHAR(36) NOT NULL,
  model VARCHAR(191) NOT NULL,
  server_url VARCHAR(2048) NOT NULL,
  encrypted_api_key TEXT NOT NULL,
  is_active BOOLEAN NOT NULL DEFAULT TRUE,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  KEY idx_llms_owner (owner_id),
  CONSTRAINT fk_llms_owner FOREIGN KEY (owner_id)
    REFERENCES users (id) ON DELETE RESTRICT ON UPDATE CASCADE
) ENGINE=InnoDB;

CREATE TABLE prompts (
  id CHAR(36) NOT NULL,
  name VARCHAR(150) NOT NULL,
  description TEXT NULL,
  prompt LONGTEXT NOT NULL,
  created_by CHAR(36) NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  is_active BOOLEAN NOT NULL DEFAULT TRUE,
  use_for ENUM('PR','SQL') NOT NULL,
  PRIMARY KEY (id),
  KEY idx_prompts_use_active (use_for, is_active),
  KEY idx_prompts_creator (created_by),
  CONSTRAINT fk_prompts_creator FOREIGN KEY (created_by)
    REFERENCES users (id) ON DELETE SET NULL ON UPDATE CASCADE
) ENGINE=InnoDB;

CREATE TABLE ai_reviews (
  id CHAR(36) NOT NULL,
  repo_id CHAR(36) NOT NULL,
  llm_id CHAR(36) NOT NULL,
  quality_score DECIMAL(5,2) NOT NULL,
  risk_level ENUM('low','medium','high','critical') NOT NULL,
  summary TEXT NOT NULL,
  findings JSON NULL,
  improvements JSON NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  KEY idx_ai_reviews_repo_date (repo_id, created_at),
  KEY idx_ai_reviews_llm (llm_id),
  CONSTRAINT fk_ai_reviews_repo FOREIGN KEY (repo_id)
    REFERENCES repositories (id) ON DELETE RESTRICT ON UPDATE CASCADE,
  CONSTRAINT fk_ai_reviews_llm FOREIGN KEY (llm_id)
    REFERENCES llms (id) ON DELETE RESTRICT ON UPDATE CASCADE,
  CONSTRAINT chk_ai_reviews_score CHECK (quality_score BETWEEN 0 AND 100)
) ENGINE=InnoDB;

CREATE TABLE messages (
  id CHAR(36) NOT NULL,
  sender_id CHAR(36) NOT NULL,
  receiver_id CHAR(36) NULL,
  project_id CHAR(36) NULL,
  body LONGTEXT NOT NULL,
  is_personal BOOLEAN NOT NULL DEFAULT FALSE,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  edited_at DATETIME NULL,
  deleted_at DATETIME NULL,
  PRIMARY KEY (id),
  KEY idx_messages_project_date (project_id, created_at),
  KEY idx_messages_sender_date (sender_id, created_at),
  KEY idx_messages_receiver_date (receiver_id, created_at),
  CONSTRAINT fk_messages_sender FOREIGN KEY (sender_id)
    REFERENCES users (id) ON DELETE RESTRICT ON UPDATE CASCADE,
  CONSTRAINT fk_messages_receiver FOREIGN KEY (receiver_id)
    REFERENCES users (id) ON DELETE RESTRICT ON UPDATE RESTRICT,
  CONSTRAINT fk_messages_project FOREIGN KEY (project_id)
    REFERENCES projects (id) ON DELETE RESTRICT ON UPDATE RESTRICT,
  CONSTRAINT chk_messages_destination CHECK (
    (is_personal = TRUE AND receiver_id IS NOT NULL AND project_id IS NULL)
    OR
    (is_personal = FALSE AND project_id IS NOT NULL AND receiver_id IS NULL)
  )
) ENGINE=InnoDB;

CREATE TABLE db_connections (
  id CHAR(36) NOT NULL,
  project_id CHAR(36) NOT NULL,
  name VARCHAR(150) NOT NULL,
  database_type VARCHAR(32) NOT NULL,
  host VARCHAR(255) NOT NULL,
  port SMALLINT UNSIGNED NOT NULL,
  database_name VARCHAR(128) NOT NULL,
  user_name VARCHAR(128) NOT NULL,
  encrypted_password TEXT NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  UNIQUE KEY uq_db_connection_project_name (project_id, name),
  CONSTRAINT fk_db_connections_project FOREIGN KEY (project_id)
    REFERENCES projects (id) ON DELETE RESTRICT ON UPDATE CASCADE,
  CONSTRAINT chk_db_connections_port CHECK (port BETWEEN 1 AND 65535)
) ENGINE=InnoDB;

CREATE TABLE saved_queries (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  db_connection_id CHAR(36) NOT NULL,
  name VARCHAR(200) NOT NULL,
  description TEXT NULL,
  sql_code LONGTEXT NOT NULL,
  created_by CHAR(36) NOT NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  UNIQUE KEY uq_saved_queries_id_connection (id, db_connection_id),
  UNIQUE KEY uq_saved_queries_author_name (db_connection_id, created_by, name),
  KEY idx_saved_queries_creator (created_by),
  CONSTRAINT fk_saved_queries_connection FOREIGN KEY (db_connection_id)
    REFERENCES db_connections (id) ON DELETE RESTRICT ON UPDATE CASCADE,
  CONSTRAINT fk_saved_queries_creator FOREIGN KEY (created_by)
    REFERENCES users (id) ON DELETE RESTRICT ON UPDATE CASCADE
) ENGINE=InnoDB;

CREATE TABLE query_runs (
  id CHAR(36) NOT NULL,
  db_connection_id CHAR(36) NOT NULL,
  executed_by CHAR(36) NOT NULL,
  saved_query_id BIGINT UNSIGNED NULL,
  sql_code LONGTEXT NOT NULL,
  status ENUM('queued','running','succeeded','failed','cancelled') NOT NULL DEFAULT 'queued',
  result_json JSON NULL,
  error_message TEXT NULL,
  llm_id CHAR(36) NULL,
  executed_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  KEY idx_query_runs_connection_date (db_connection_id, executed_at),
  KEY idx_query_runs_executor_date (executed_by, executed_at),
  KEY idx_query_runs_saved_connection (saved_query_id, db_connection_id),
  KEY idx_query_runs_llm (llm_id),
  CONSTRAINT fk_query_runs_connection FOREIGN KEY (db_connection_id)
    REFERENCES db_connections (id) ON DELETE RESTRICT ON UPDATE CASCADE,
  CONSTRAINT fk_query_runs_executor FOREIGN KEY (executed_by)
    REFERENCES users (id) ON DELETE RESTRICT ON UPDATE CASCADE,
  CONSTRAINT fk_query_runs_saved FOREIGN KEY (saved_query_id, db_connection_id)
    REFERENCES saved_queries (id, db_connection_id) ON DELETE RESTRICT ON UPDATE CASCADE,
  CONSTRAINT fk_query_runs_llm FOREIGN KEY (llm_id)
    REFERENCES llms (id) ON DELETE RESTRICT ON UPDATE CASCADE
) ENGINE=InnoDB;

CREATE TABLE tasks (
  id CHAR(36) NOT NULL,
  title VARCHAR(255) NOT NULL,
  description TEXT NULL,
  status ENUM('todo','in_progress','blocked','done','cancelled') NOT NULL DEFAULT 'todo',
  priority ENUM('low','medium','high','urgent') NOT NULL DEFAULT 'medium',
  created_by CHAR(36) NOT NULL,
  is_personal BOOLEAN NOT NULL DEFAULT FALSE,
  completed_at DATETIME NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  repo_id CHAR(36) NULL,
  project_id CHAR(36) NULL,
  assignee_id CHAR(36) NULL,
  PRIMARY KEY (id),
  KEY idx_tasks_creator (created_by),
  KEY idx_tasks_project_status (project_id, status),
  KEY idx_tasks_repo_project (repo_id, project_id),
  KEY idx_tasks_project_assignee (project_id, assignee_id),
  KEY idx_tasks_assignee (assignee_id),
  CONSTRAINT fk_tasks_creator FOREIGN KEY (created_by)
    REFERENCES users (id) ON DELETE RESTRICT ON UPDATE CASCADE,
  CONSTRAINT fk_tasks_assignee FOREIGN KEY (assignee_id)
    REFERENCES users (id) ON DELETE RESTRICT ON UPDATE RESTRICT,
  CONSTRAINT fk_tasks_project FOREIGN KEY (project_id)
    REFERENCES projects (id) ON DELETE RESTRICT ON UPDATE RESTRICT,
  CONSTRAINT fk_tasks_repo_project FOREIGN KEY (repo_id, project_id)
    REFERENCES repositories (id, project_id) ON DELETE RESTRICT ON UPDATE RESTRICT,
  CONSTRAINT fk_tasks_project_member FOREIGN KEY (project_id, assignee_id)
    REFERENCES project_members (project_id, user_id) ON DELETE RESTRICT ON UPDATE RESTRICT,
  CONSTRAINT chk_tasks_scope CHECK (
    (is_personal = TRUE AND project_id IS NULL AND repo_id IS NULL AND assignee_id IS NOT NULL)
    OR
    (is_personal = FALSE AND project_id IS NOT NULL)
  )
) ENGINE=InnoDB;

CREATE TABLE ai_use_limits (
  id CHAR(36) NOT NULL,
  user_id CHAR(36) NOT NULL,
  usage_limit BIGINT UNSIGNED NOT NULL DEFAULT 0,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  UNIQUE KEY uq_ai_use_limits_user (user_id),
  CONSTRAINT fk_ai_use_limits_user FOREIGN KEY (user_id)
    REFERENCES users (id) ON DELETE RESTRICT ON UPDATE CASCADE
) ENGINE=InnoDB;

CREATE TABLE plans (
  id CHAR(36) NOT NULL,
  name VARCHAR(100) NOT NULL,
  added_limits INT UNSIGNED NOT NULL,
  status ENUM('active','inactive') NOT NULL DEFAULT 'active',
  cost DECIMAL(12,2) NOT NULL,
  currency CHAR(3) NOT NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  UNIQUE KEY uq_plan_name (name),
  CONSTRAINT chk_plans_limits CHECK (added_limits > 0),
  CONSTRAINT chk_plans_cost CHECK (cost >= 0)
) ENGINE=InnoDB;

CREATE TABLE purchases (
  id CHAR(36) NOT NULL,
  plan_id CHAR(36) NULL,
  user_id CHAR(36) NOT NULL,
  purchased_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  amount_paid DECIMAL(12,2) NOT NULL,
  currency CHAR(3) NOT NULL,
  status ENUM('pending','paid','failed','refunded') NOT NULL DEFAULT 'pending',
  PRIMARY KEY (id),
  KEY idx_purchases_plan (plan_id),
  KEY idx_purchases_user_date (user_id, purchased_at),
  CONSTRAINT fk_purchases_plan FOREIGN KEY (plan_id)
    REFERENCES plans (id) ON DELETE SET NULL ON UPDATE CASCADE,
  CONSTRAINT fk_purchases_user FOREIGN KEY (user_id)
    REFERENCES users (id) ON DELETE RESTRICT ON UPDATE CASCADE,
  CONSTRAINT chk_purchases_amount CHECK (amount_paid >= 0)
) ENGINE=InnoDB;

CREATE TABLE redeem_codes (
  id CHAR(36) NOT NULL,
  purpose VARCHAR(100) NULL,
  added_limits INT UNSIGNED NOT NULL,
  code VARCHAR(100) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL,
  status ENUM('active','inactive') NOT NULL DEFAULT 'active',
  max_redemptions INT UNSIGNED NOT NULL DEFAULT 1,
  redemption_count INT UNSIGNED NOT NULL DEFAULT 0,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  UNIQUE KEY uq_redeem_code (code),
  CONSTRAINT chk_redeem_codes_limits CHECK (added_limits > 0),
  CONSTRAINT chk_redeem_codes_max CHECK (max_redemptions IS NULL OR max_redemptions >= 1),
  CONSTRAINT chk_redeem_codes_count CHECK (
    max_redemptions IS NULL OR redemption_count <= max_redemptions
  )
) ENGINE=InnoDB;

CREATE TABLE redeem_code_usages (
  id CHAR(36) NOT NULL,
  redeem_code_id CHAR(36) NOT NULL,
  user_id CHAR(36) NOT NULL,
  added_limits INT UNSIGNED NOT NULL,
  redeemed_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  UNIQUE KEY uq_redeem_usage_user_code (user_id, redeem_code_id),
  KEY idx_redeem_usage_code (redeem_code_id), -- ! create index on redeem_code_id for faster lookups
  CONSTRAINT fk_redeem_usage_code FOREIGN KEY (redeem_code_id)
    REFERENCES redeem_codes (id) ON DELETE RESTRICT ON UPDATE CASCADE,
  CONSTRAINT fk_redeem_usage_user FOREIGN KEY (user_id)
    REFERENCES users (id) ON DELETE RESTRICT ON UPDATE CASCADE,
  CONSTRAINT chk_redeem_usage_limits CHECK (added_limits > 0)
) ENGINE=InnoDB;

-- IMPORTANT BUSINESS RULES NOT EXPRESSIBLE BY THESE FOREIGN KEYS ALONE:
-- 1. When creating a project, insert its owner into project_members in the same transaction.
-- 2. Verify a user is authorized to read/post a project's messages or run its database queries.
-- 3. For joining with a code, lock/update its counter atomically and enforce expiry/status.
-- 4. For redeeming a code, do an atomic bounded counter update, insert usage, and increase user limit
--    in a single transaction; max_redemptions = 1 replaces is_one_time = true.
-- 5. Apply paid-purchase limits exactly once, verify payment, and record refund reversals.
-- 6. Never execute arbitrary user/LLM-generated SQL against privileged DB credentials;
--    use least-privilege connections, timeouts, row/result limits, and an approval policy.
-- 7. For production accounting, consider an immutable AI usage/limit transaction ledger.
-- 8. Allow only the ticket owner or authorized support staff to post support messages;
--    validate is_from_admin when each message is created, not just in the client.
