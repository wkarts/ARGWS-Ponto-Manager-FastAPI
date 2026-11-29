ALTER TABLE afd ALTER COLUMN original DROP NOT NULL;
ALTER TABLE afd ADD COLUMN object_key TEXT, ADD COLUMN object_size BIGINT;
ALTER TABLE afd ADD CONSTRAINT afd_blob_source CHECK (
    (original IS NOT NULL AND object_key IS NULL AND object_size IS NULL)
    OR (original IS NULL AND object_key IS NOT NULL AND object_size IS NOT NULL AND object_size > 0)
);

ALTER TABLE allowance_evidence ALTER COLUMN content DROP NOT NULL;
ALTER TABLE allowance_evidence ADD COLUMN object_key TEXT, ADD COLUMN object_size BIGINT;
ALTER TABLE allowance_evidence ADD CONSTRAINT allowance_blob_source CHECK (
    (content IS NOT NULL AND object_key IS NULL AND object_size IS NULL)
    OR (content IS NULL AND object_key IS NOT NULL AND object_size IS NOT NULL AND object_size BETWEEN 1 AND 2097152)
);

ALTER TABLE generated_report ALTER COLUMN content DROP NOT NULL;
ALTER TABLE generated_report ADD COLUMN object_key TEXT;
ALTER TABLE generated_report ADD CONSTRAINT generated_report_blob_source CHECK (
    (content IS NOT NULL AND object_key IS NULL)
    OR (content IS NULL AND object_key IS NOT NULL)
);
