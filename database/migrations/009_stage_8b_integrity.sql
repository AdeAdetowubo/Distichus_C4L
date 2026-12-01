PRAGMA user_version = 9;

CREATE TABLE IF NOT EXISTS spectral_candidate_group_event (
    candidate_group_id INTEGER NOT NULL REFERENCES spectral_candidate_group(candidate_group_id),
    spectral_event_id INTEGER NOT NULL REFERENCES spectral_measurement_event(spectral_event_id),
    PRIMARY KEY (candidate_group_id, spectral_event_id)
);

CREATE TABLE IF NOT EXISTS spectral_candidate_evidence (
    candidate_linkage_id INTEGER NOT NULL REFERENCES spectral_metadata_candidate_linkage(candidate_linkage_id),
    source_record_id INTEGER NOT NULL REFERENCES source_record(source_record_id),
    evidence_role TEXT NOT NULL CHECK (evidence_role IN ('candidate_source_record', 'workbook_version_record')),
    PRIMARY KEY (candidate_linkage_id, source_record_id)
);

CREATE TABLE IF NOT EXISTS spectral_measurement_qc_summary (
    spectral_event_id INTEGER PRIMARY KEY REFERENCES spectral_measurement_event(spectral_event_id),
    window_start REAL NOT NULL,
    window_end REAL NOT NULL,
    negative_observation_count INTEGER NOT NULL CHECK (negative_observation_count >= 0),
    negative_proportion REAL NOT NULL CHECK (negative_proportion >= 0 AND negative_proportion <= 1),
    minimum_value REAL,
    maximum_value REAL,
    extreme_negative_count INTEGER NOT NULL CHECK (extreme_negative_count >= 0),
    maximum_processing_sensitivity REAL,
    source_manifest_path TEXT NOT NULL,
    evidence_note TEXT NOT NULL,
    CHECK (window_start >= 0 AND window_end > window_start)
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_candidate_linkage_null_target
ON spectral_metadata_candidate_linkage(candidate_group_id, match_rule)
WHERE metadata_target_raw IS NULL;

CREATE UNIQUE INDEX IF NOT EXISTS uq_legacy_difference_identity
ON legacy_workbook_difference(
    source_file_a_id, source_file_b_id, field_id_raw, source_row_a,
    source_row_b, column_name, value_a_raw, value_b_raw
);

CREATE TRIGGER IF NOT EXISTS validate_trait_observation_source_event
BEFORE INSERT ON spectral_trait_observation
WHEN NOT EXISTS (
    SELECT 1 FROM spectral_representation
    WHERE spectral_representation_id = NEW.source_spectral_representation_id
      AND spectral_event_id = NEW.spectral_event_id
)
BEGIN
    SELECT RAISE(ABORT, 'trait source representation belongs to a different event');
END;

CREATE TRIGGER IF NOT EXISTS validate_trait_observation_source_event_update
BEFORE UPDATE OF spectral_event_id, source_spectral_representation_id ON spectral_trait_observation
WHEN NOT EXISTS (
    SELECT 1 FROM spectral_representation
    WHERE spectral_representation_id = NEW.source_spectral_representation_id
      AND spectral_event_id = NEW.spectral_event_id
)
BEGIN
    SELECT RAISE(ABORT, 'trait source representation belongs to a different event');
END;

CREATE TRIGGER IF NOT EXISTS validate_trait_observation_representation_type
BEFORE INSERT ON spectral_trait_observation
WHEN NOT EXISTS (
    SELECT 1 FROM spectral_representation sr
    WHERE sr.spectral_representation_id = NEW.source_spectral_representation_id
      AND ((NEW.representation_name IN ('signed_high_resolution', 'npz_binned_zero_floor') AND sr.representation_type = 'procspec_reflection')
        OR (NEW.representation_name = 'historical_clr_observed' AND sr.representation_type = 'clr_binned'))
)
BEGIN
    SELECT RAISE(ABORT, 'trait representation does not match source representation type');
END;

CREATE TRIGGER IF NOT EXISTS validate_trait_observation_representation_type_update
BEFORE UPDATE OF representation_name, source_spectral_representation_id ON spectral_trait_observation
WHEN NOT EXISTS (
    SELECT 1 FROM spectral_representation sr
    WHERE sr.spectral_representation_id = NEW.source_spectral_representation_id
      AND ((NEW.representation_name IN ('signed_high_resolution', 'npz_binned_zero_floor') AND sr.representation_type = 'procspec_reflection')
        OR (NEW.representation_name = 'historical_clr_observed' AND sr.representation_type = 'clr_binned'))
)
BEGIN
    SELECT RAISE(ABORT, 'trait representation does not match source representation type');
END;

CREATE TRIGGER IF NOT EXISTS validate_npz_trait_storage_provenance
BEFORE INSERT ON spectral_trait_observation
WHEN NEW.representation_name = 'npz_binned_zero_floor'
 AND NOT EXISTS (
    SELECT 1 FROM spectral_storage_object so
    WHERE so.spectral_representation_id = NEW.source_spectral_representation_id
      AND so.storage_backend = 'external_npz'
      AND so.relative_path IS NOT NULL
      AND so.sha256 IS NOT NULL
)
BEGIN
    SELECT RAISE(ABORT, 'NPZ-derived trait lacks validated external storage provenance');
END;

CREATE TRIGGER IF NOT EXISTS validate_npz_trait_storage_provenance_update
BEFORE UPDATE OF representation_name, source_spectral_representation_id ON spectral_trait_observation
WHEN NEW.representation_name = 'npz_binned_zero_floor'
 AND NOT EXISTS (
    SELECT 1 FROM spectral_storage_object so
    WHERE so.spectral_representation_id = NEW.source_spectral_representation_id
      AND so.storage_backend = 'external_npz'
      AND so.relative_path IS NOT NULL
      AND so.sha256 IS NOT NULL
)
BEGIN
    SELECT RAISE(ABORT, 'NPZ-derived trait lacks validated external storage provenance');
END;

CREATE TRIGGER IF NOT EXISTS validate_trait_value_representation
BEFORE INSERT ON spectral_trait_value
WHEN NOT EXISTS (
    SELECT 1 FROM spectral_trait_observation o
    JOIN spectral_trait_definition d
      ON d.trait_definition_id = NEW.trait_definition_id
     AND d.representation_name = o.representation_name
    WHERE o.trait_observation_id = NEW.trait_observation_id
)
BEGIN
    SELECT RAISE(ABORT, 'trait definition representation does not match observation representation');
END;

CREATE TRIGGER IF NOT EXISTS validate_trait_value_representation_update
BEFORE UPDATE OF trait_observation_id, trait_definition_id ON spectral_trait_value
WHEN NOT EXISTS (
    SELECT 1 FROM spectral_trait_observation o
    JOIN spectral_trait_definition d
      ON d.trait_definition_id = NEW.trait_definition_id
     AND d.representation_name = o.representation_name
    WHERE o.trait_observation_id = NEW.trait_observation_id
)
BEGIN
    SELECT RAISE(ABORT, 'trait definition representation does not match observation representation');
END;

CREATE TRIGGER IF NOT EXISTS validate_trait_value_status_and_finite
BEFORE INSERT ON spectral_trait_value
WHEN (NEW.missing_status = 'observed' AND (NEW.value_numeric IS NULL OR NEW.value_numeric <= -1.0e308 OR NEW.value_numeric >= 1.0e308))
  OR (NEW.missing_status IN ('missing', 'not_applicable') AND NEW.value_numeric IS NOT NULL)
BEGIN
    SELECT RAISE(ABORT, 'invalid trait value, missing status, or nonfinite numerical value');
END;

CREATE TRIGGER IF NOT EXISTS validate_trait_value_status_and_finite_update
BEFORE UPDATE OF value_numeric, missing_status ON spectral_trait_value
WHEN (NEW.missing_status = 'observed' AND (NEW.value_numeric IS NULL OR NEW.value_numeric <= -1.0e308 OR NEW.value_numeric >= 1.0e308))
  OR (NEW.missing_status IN ('missing', 'not_applicable') AND NEW.value_numeric IS NOT NULL)
BEGIN
    SELECT RAISE(ABORT, 'invalid trait value, missing status, or nonfinite numerical value');
END;

CREATE TRIGGER IF NOT EXISTS validate_trait_definition_window
BEFORE INSERT ON spectral_trait_definition
WHEN NEW.window_start < 0 OR NEW.window_end <= NEW.window_start OR NEW.window_end > 10000
BEGIN
    SELECT RAISE(ABORT, 'invalid wavelength window boundaries');
END;

CREATE TRIGGER IF NOT EXISTS validate_trait_definition_window_update
BEFORE UPDATE OF window_start, window_end ON spectral_trait_definition
WHEN NEW.window_start < 0 OR NEW.window_end <= NEW.window_start OR NEW.window_end > 10000
BEGIN
    SELECT RAISE(ABORT, 'invalid wavelength window boundaries');
END;

CREATE TRIGGER IF NOT EXISTS validate_acquisition_metadata
BEFORE INSERT ON spectral_acquisition_order
WHEN (NEW.timestamp_status = 'available' AND (NEW.timestamp_iso IS NULL OR NEW.timestamp_iso = ''))
  OR (NEW.chronological_rank IS NOT NULL AND NEW.timestamp_status <> 'available')
  OR (NEW.group_order_status = 'unavailable_timestamp' AND NEW.timestamp_status = 'available')
BEGIN
    SELECT RAISE(ABORT, 'inconsistent acquisition timestamp or chronological rank');
END;

CREATE TRIGGER IF NOT EXISTS validate_acquisition_metadata_update
BEFORE UPDATE OF timestamp_iso, timestamp_status, chronological_rank, group_order_status ON spectral_acquisition_order
WHEN (NEW.timestamp_status = 'available' AND (NEW.timestamp_iso IS NULL OR NEW.timestamp_iso = ''))
  OR (NEW.chronological_rank IS NOT NULL AND NEW.timestamp_status <> 'available')
  OR (NEW.group_order_status = 'unavailable_timestamp' AND NEW.timestamp_status = 'available')
BEGIN
    SELECT RAISE(ABORT, 'inconsistent acquisition timestamp or chronological rank');
END;

DROP VIEW IF EXISTS v_spectral_event_traits;
CREATE VIEW v_spectral_event_traits AS
SELECT e.spectral_event_id, e.event_status, e.grouping_basis,
       o.trait_observation_id, o.representation_name, o.trait_run_id,
       d.trait_definition_id, d.trait_name, d.version,
       d.approval_status AS definition_approval_status,
       v.value_numeric, v.missing_status, v.qc_note,
       r.approval_status AS run_approval_status
FROM spectral_measurement_event e
JOIN spectral_trait_observation o USING (spectral_event_id)
JOIN spectral_trait_value v USING (trait_observation_id)
JOIN spectral_trait_definition d USING (trait_definition_id)
JOIN spectral_trait_run r USING (trait_run_id);

DROP VIEW IF EXISTS v_negative_spectral_qc_summary;
CREATE VIEW v_negative_spectral_qc_summary AS
SELECT e.spectral_event_id,
       q.negative_observation_count,
       q.negative_proportion,
       q.minimum_value,
       q.maximum_value,
       q.extreme_negative_count,
       q.maximum_processing_sensitivity,
       COUNT(a.spectral_qc_annotation_id) AS annotation_count
FROM spectral_measurement_event e
JOIN spectral_measurement_qc_summary q USING (spectral_event_id)
LEFT JOIN spectral_representation sr USING (spectral_event_id)
LEFT JOIN spectral_qc_annotation a ON a.spectral_representation_id = sr.spectral_representation_id
GROUP BY e.spectral_event_id;

CREATE VIEW IF NOT EXISTS v_spectral_candidate_coverage_by_site AS
SELECT sfv.raw_value AS site_raw,
       COUNT(DISTINCT cge.spectral_event_id) AS spectral_event_count,
       COUNT(DISTINCT cge.candidate_group_id) AS candidate_group_count
FROM spectral_candidate_evidence ce
JOIN spectral_metadata_candidate_linkage l USING (candidate_linkage_id)
JOIN spectral_candidate_group_event cge USING (candidate_group_id)
JOIN source_field_value sfv ON sfv.source_record_id = ce.source_record_id
WHERE sfv.column_name = 'Site'
GROUP BY sfv.raw_value;
