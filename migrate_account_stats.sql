-- Apply once to an existing database. Existing rows and balances are preserved.
ALTER TABLE users ADD COLUMN pr_analysis_count BIGINT UNSIGNED NOT NULL DEFAULT 0 AFTER is_admin;
