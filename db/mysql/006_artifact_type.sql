ALTER TABLE artifact_catalog ADD COLUMN object_type VARCHAR(160) NULL;
CREATE OR REPLACE VIEW v_dashboard_artifacts AS
SELECT id,title,source,object_type FROM artifact_catalog;
