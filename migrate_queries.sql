-- Run once on an existing database. Existing connections belong to the project owner.
ALTER TABLE db_connections RENAME COLUMN encrypted_password TO password;
ALTER TABLE db_connections ADD COLUMN created_by CHAR(36) NULL AFTER project_id;
UPDATE db_connections c JOIN projects p ON p.id = c.project_id
SET c.created_by = p.owner_id;
ALTER TABLE db_connections
  MODIFY COLUMN created_by CHAR(36) NOT NULL,
  ADD CONSTRAINT fk_db_connections_creator FOREIGN KEY (created_by)
    REFERENCES users (id) ON DELETE RESTRICT ON UPDATE CASCADE;
