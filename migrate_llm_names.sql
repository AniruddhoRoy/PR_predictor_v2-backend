-- Run once on an existing database. Keep model IDs, keys, and references unchanged.
ALTER TABLE llms ADD COLUMN name VARCHAR(191) NULL AFTER owner_id;
UPDATE llms SET name = model, updated_at = updated_at WHERE name IS NULL;
ALTER TABLE llms MODIFY COLUMN name VARCHAR(191) NOT NULL;
