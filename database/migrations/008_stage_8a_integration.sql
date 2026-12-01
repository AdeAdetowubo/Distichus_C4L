PRAGMA user_version = 8;

CREATE TABLE IF NOT EXISTS schema_migration (
    migration_id TEXT PRIMARY KEY,
    applied_at TEXT NOT NULL,
    description TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS spectral_acquisition_order (
    spectral_event_id INTEGER PRIMARY KEY REFERENCES spectral_measurement_event(spectral_event_id),
    group_stem_raw TEXT NOT NULL,
    suffix_raw TEXT NOT NULL,
    timestamp_raw TEXT,
    timestamp_iso TEXT,
    timestamp_status TEXT NOT NULL CHECK (timestamp_status IN ('available', 'unavailable')),
    group_order_status TEXT NOT NULL CHECK (group_order_status IN ('consistent', 'inconsistent', 'tied', 'unavailable_incomplete_group', 'unavailable_timestamp')),
    chronological_order_raw TEXT,
    chronological_rank INTEGER CHECK (chronological_rank IS NULL OR chronological_rank > 0),
    evidence_note TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS spectral_trait_run (
    trait_run_id INTEGER PRIMARY KEY,
    run_name TEXT NOT NULL UNIQUE,
    input_manifest_path TEXT NOT NULL,
    input_manifest_sha256 TEXT NOT NULL,
    code_path TEXT NOT NULL,
    code_sha256 TEXT NOT NULL,
    parameter_json TEXT NOT NULL,
    approval_status TEXT NOT NULL CHECK (approval_status IN ('derived_unreviewed', 'reviewed', 'approved')),
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS spectral_trait_definition (
    trait_definition_id INTEGER PRIMARY KEY,
    trait_name TEXT NOT NULL,
    representation_name TEXT NOT NULL CHECK (representation_name IN ('signed_high_resolution', 'npz_binned_zero_floor', 'historical_clr_observed')),
    formula_original TEXT NOT NULL,
    window_start REAL NOT NULL,
    window_end REAL NOT NULL,
    integration_method TEXT NOT NULL,
    units_descriptor TEXT NOT NULL,
    source_descriptor TEXT NOT NULL,
    version TEXT NOT NULL,
    approval_status TEXT NOT NULL CHECK (approval_status IN ('provisional', 'approved')),
    UNIQUE (trait_name, representation_name, version)
);

CREATE TABLE IF NOT EXISTS spectral_trait_observation (
    trait_observation_id INTEGER PRIMARY KEY,
    spectral_event_id INTEGER NOT NULL REFERENCES spectral_measurement_event(spectral_event_id),
    trait_run_id INTEGER NOT NULL REFERENCES spectral_trait_run(trait_run_id),
    representation_name TEXT NOT NULL CHECK (representation_name IN ('signed_high_resolution', 'npz_binned_zero_floor', 'historical_clr_observed')),
    source_spectral_representation_id INTEGER NOT NULL REFERENCES spectral_representation(spectral_representation_id),
    provenance_note TEXT NOT NULL,
    UNIQUE (spectral_event_id, representation_name, trait_run_id)
);

CREATE TABLE IF NOT EXISTS spectral_trait_value (
    trait_value_id INTEGER PRIMARY KEY,
    trait_observation_id INTEGER NOT NULL REFERENCES spectral_trait_observation(trait_observation_id),
    trait_definition_id INTEGER NOT NULL REFERENCES spectral_trait_definition(trait_definition_id),
    value_numeric REAL,
    missing_status TEXT NOT NULL CHECK (missing_status IN ('observed', 'missing', 'not_applicable')),
    qc_note TEXT,
    UNIQUE (trait_observation_id, trait_definition_id)
);

CREATE TABLE IF NOT EXISTS spectral_candidate_group (
    candidate_group_id INTEGER PRIMARY KEY,
    group_stem_raw TEXT NOT NULL UNIQUE,
    event_count INTEGER NOT NULL CHECK (event_count > 0),
    complete_three_suffix_group INTEGER NOT NULL CHECK (complete_three_suffix_group IN (0, 1)),
    evidence_note TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS spectral_metadata_candidate_linkage (
    candidate_linkage_id INTEGER PRIMARY KEY,
    candidate_group_id INTEGER NOT NULL REFERENCES spectral_candidate_group(candidate_group_id),
    metadata_target_raw TEXT,
    evidence_tier TEXT NOT NULL CHECK (evidence_tier IN ('A', 'B', 'C', 'unmatched')),
    candidate_status TEXT NOT NULL CHECK (candidate_status IN ('candidate_unverified', 'unmatched_metadata', 'ambiguous')),
    ambiguity_flag TEXT NOT NULL,
    match_rule TEXT NOT NULL,
    source_evidence_json TEXT NOT NULL,
    evidence_note TEXT NOT NULL,
    UNIQUE (candidate_group_id, metadata_target_raw, match_rule)
);

CREATE TABLE IF NOT EXISTS metadata_unmatched_record (
    unmatched_record_id INTEGER PRIMARY KEY,
    metadata_target_raw TEXT NOT NULL UNIQUE,
    source_evidence_json TEXT NOT NULL,
    reason TEXT NOT NULL,
    evidence_note TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS legacy_workbook_record (
    legacy_record_id INTEGER PRIMARY KEY,
    source_file_id INTEGER NOT NULL REFERENCES source_file(source_file_id),
    worksheet TEXT NOT NULL,
    source_row INTEGER NOT NULL,
    record_kind TEXT NOT NULL CHECK (record_kind IN ('main_dewlap', 'repeatability')),
    field_id_raw TEXT,
    lizard_id_raw TEXT,
    raw_record_json TEXT NOT NULL,
    UNIQUE (source_file_id, worksheet, source_row)
);

CREATE TABLE IF NOT EXISTS legacy_workbook_difference (
    legacy_difference_id INTEGER PRIMARY KEY,
    source_file_a_id INTEGER NOT NULL REFERENCES source_file(source_file_id),
    source_file_b_id INTEGER NOT NULL REFERENCES source_file(source_file_id),
    field_id_raw TEXT NOT NULL,
    source_row_a INTEGER,
    source_row_b INTEGER,
    column_name TEXT NOT NULL,
    value_a_raw TEXT,
    value_b_raw TEXT,
    classification TEXT NOT NULL,
    evidence_note TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_trait_value_definition ON spectral_trait_value(trait_definition_id);
CREATE INDEX IF NOT EXISTS idx_trait_observation_event ON spectral_trait_observation(spectral_event_id);
CREATE INDEX IF NOT EXISTS idx_candidate_linkage_target ON spectral_metadata_candidate_linkage(metadata_target_raw);
CREATE INDEX IF NOT EXISTS idx_legacy_record_field ON legacy_workbook_record(field_id_raw);

CREATE VIEW IF NOT EXISTS v_spectral_event_traits AS
SELECT e.spectral_event_id, e.event_status, e.grouping_basis,
       o.representation_name, d.trait_name, v.value_numeric,
       d.units_descriptor, d.version, o.trait_run_id
FROM spectral_measurement_event e
JOIN spectral_trait_observation o USING (spectral_event_id)
JOIN spectral_trait_value v USING (trait_observation_id)
JOIN spectral_trait_definition d USING (trait_definition_id);

CREATE VIEW IF NOT EXISTS v_spectral_acquisition_order AS
SELECT e.spectral_event_id, a.group_stem_raw, a.suffix_raw,
       a.timestamp_raw, a.timestamp_iso, a.group_order_status,
       a.chronological_order_raw, a.chronological_rank
FROM spectral_measurement_event e
JOIN spectral_acquisition_order a USING (spectral_event_id);

CREATE VIEW IF NOT EXISTS v_candidate_spectral_metadata AS
SELECT g.group_stem_raw, l.metadata_target_raw, l.evidence_tier,
       l.candidate_status, l.ambiguity_flag, l.match_rule,
       l.source_evidence_json
FROM spectral_candidate_group g
JOIN spectral_metadata_candidate_linkage l USING (candidate_group_id);

CREATE VIEW IF NOT EXISTS v_negative_spectral_qc_summary AS
SELECT sr.spectral_event_id, sr.spectral_representation_id,
       COUNT(q.spectral_qc_annotation_id) AS flagged_qc_annotations
FROM spectral_representation sr
LEFT JOIN spectral_qc_annotation q USING (spectral_representation_id)
WHERE q.qc_category LIKE '%negative%' OR q.qc_category LIKE '%zero%'
GROUP BY sr.spectral_event_id, sr.spectral_representation_id;

CREATE VIEW IF NOT EXISTS v_metadata_without_spectral_candidates AS
SELECT metadata_target_raw, 'unmatched_metadata' AS candidate_status, evidence_note
FROM metadata_unmatched_record;

CREATE VIEW IF NOT EXISTS v_verified_spectral_biological_relationships AS
SELECT * FROM spectral_sample_linkage
WHERE linkage_status = 'verified' AND review_status = 'approved';
