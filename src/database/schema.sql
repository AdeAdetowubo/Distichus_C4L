PRAGMA foreign_keys = ON;

CREATE TABLE source_file (
    source_file_id INTEGER PRIMARY KEY,
    relative_path TEXT NOT NULL UNIQUE,
    filename TEXT NOT NULL,
    file_type TEXT NOT NULL,
    size_bytes INTEGER NOT NULL CHECK (size_bytes >= 0),
    sha256 TEXT NOT NULL,
    source_category TEXT NOT NULL,
    inventory_source TEXT NOT NULL
);

CREATE TABLE source_record (
    source_record_id INTEGER PRIMARY KEY,
    source_file_id INTEGER NOT NULL REFERENCES source_file(source_file_id),
    worksheet TEXT NOT NULL,
    source_row INTEGER NOT NULL CHECK (source_row > 0),
    record_kind TEXT NOT NULL DEFAULT 'sample_record',
    UNIQUE (source_file_id, worksheet, source_row)
);

CREATE TABLE source_field_value (
    source_field_value_id INTEGER PRIMARY KEY,
    source_record_id INTEGER NOT NULL REFERENCES source_record(source_record_id),
    column_name TEXT NOT NULL,
    column_ordinal INTEGER NOT NULL CHECK (column_ordinal > 0),
    raw_value TEXT,
    value_state TEXT NOT NULL CHECK (value_state IN ('blank', 'literal_NA', 'observed')),
    UNIQUE (source_record_id, column_name)
);

CREATE TABLE biological_sample (
    biological_sample_id INTEGER PRIMARY KEY,
    identity_status TEXT NOT NULL CHECK (
        identity_status IN ('candidate_unverified', 'unresolved_phantom', 'verified')
    ),
    grouping_basis TEXT NOT NULL,
    review_status TEXT NOT NULL DEFAULT 'requires_review',
    notes TEXT
);

CREATE TABLE identifier_observation (
    identifier_observation_id INTEGER PRIMARY KEY,
    source_record_id INTEGER NOT NULL REFERENCES source_record(source_record_id),
    source_field_value_id INTEGER NOT NULL REFERENCES source_field_value(source_field_value_id),
    biological_sample_id INTEGER REFERENCES biological_sample(biological_sample_id),
    identifier_type TEXT NOT NULL CHECK (identifier_type IN ('Lizard ID', 'Field ID')),
    original_value TEXT,
    mapping_status TEXT NOT NULL CHECK (
        mapping_status IN ('candidate', 'unresolved', 'verified')
    ),
    evidence_note TEXT
);

CREATE TABLE identity_assertion (
    identity_assertion_id INTEGER PRIMARY KEY,
    source_record_a_id INTEGER NOT NULL REFERENCES source_record(source_record_id),
    source_record_b_id INTEGER NOT NULL REFERENCES source_record(source_record_id),
    biological_sample_id INTEGER REFERENCES biological_sample(biological_sample_id),
    assertion_type TEXT NOT NULL,
    assertion_status TEXT NOT NULL CHECK (
        assertion_status IN ('unresolved', 'supported', 'rejected')
    ),
    evidence_note TEXT NOT NULL,
    UNIQUE (source_record_a_id, source_record_b_id, assertion_type)
);

CREATE TABLE status_observation (
    status_observation_id INTEGER PRIMARY KEY,
    source_record_id INTEGER NOT NULL REFERENCES source_record(source_record_id),
    source_field_value_id INTEGER NOT NULL REFERENCES source_field_value(source_field_value_id),
    status_domain TEXT NOT NULL CHECK (status_domain IN ('tissue', 'extraction')),
    original_value TEXT,
    derived_status TEXT,
    classification_rule TEXT,
    review_status TEXT NOT NULL DEFAULT 'source_only'
);

CREATE TABLE library_index_observation (
    library_index_observation_id INTEGER PRIMARY KEY,
    source_record_id INTEGER NOT NULL REFERENCES source_record(source_record_id),
    source_field_value_id INTEGER NOT NULL REFERENCES source_field_value(source_field_value_id),
    field_name TEXT NOT NULL,
    original_value TEXT,
    conflict_status TEXT NOT NULL DEFAULT 'unresolved',
    UNIQUE (source_record_id, field_name)
);

CREATE TABLE field_conflict (
    field_conflict_id INTEGER PRIMARY KEY,
    worksheet TEXT NOT NULL,
    source_record_a_id INTEGER NOT NULL REFERENCES source_record(source_record_id),
    source_record_b_id INTEGER NOT NULL REFERENCES source_record(source_record_id),
    column_name TEXT NOT NULL,
    value_a TEXT,
    value_a_state TEXT NOT NULL,
    value_b TEXT,
    value_b_state TEXT NOT NULL,
    conflict_type TEXT NOT NULL,
    source_file_a TEXT NOT NULL,
    source_file_b TEXT NOT NULL,
    alignment_method TEXT NOT NULL,
    resolution_status TEXT NOT NULL DEFAULT 'unresolved',
    UNIQUE (source_record_a_id, source_record_b_id, column_name)
);

CREATE TABLE qc_finding (
    qc_finding_id INTEGER PRIMARY KEY,
    source_file_id INTEGER REFERENCES source_file(source_file_id),
    source_record_id INTEGER REFERENCES source_record(source_record_id),
    worksheet TEXT NOT NULL,
    source_row TEXT,
    finding_type TEXT NOT NULL,
    column_name TEXT,
    source_value TEXT,
    value_state TEXT,
    related_column TEXT,
    related_value TEXT,
    count_value TEXT,
    severity TEXT,
    message TEXT NOT NULL
);

CREATE TABLE cohort_definition (
    cohort_definition_id INTEGER PRIMARY KEY,
    cohort_name TEXT NOT NULL UNIQUE,
    selection_criteria TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'provisional'
);

CREATE TABLE cohort_membership (
    cohort_definition_id INTEGER NOT NULL REFERENCES cohort_definition(cohort_definition_id),
    source_record_id INTEGER NOT NULL REFERENCES source_record(source_record_id),
    membership_status TEXT NOT NULL CHECK (membership_status IN ('included', 'excluded')),
    reason TEXT NOT NULL,
    PRIMARY KEY (cohort_definition_id, source_record_id)
);

CREATE TABLE geographic_source_record (
    geographic_source_record_id INTEGER PRIMARY KEY,
    source_file_id INTEGER NOT NULL REFERENCES source_file(source_file_id),
    worksheet TEXT NOT NULL,
    source_row INTEGER NOT NULL CHECK (source_row > 0),
    record_kind TEXT NOT NULL DEFAULT 'site_record',
    UNIQUE (source_file_id, worksheet, source_row)
);

CREATE TABLE geographic_source_field_value (
    geographic_source_field_value_id INTEGER PRIMARY KEY,
    geographic_source_record_id INTEGER NOT NULL REFERENCES geographic_source_record(geographic_source_record_id),
    column_name TEXT NOT NULL,
    column_ordinal INTEGER NOT NULL CHECK (column_ordinal > 0),
    raw_value TEXT,
    value_state TEXT NOT NULL CHECK (value_state IN ('blank', 'literal_NA', 'observed')),
    UNIQUE (geographic_source_record_id, column_name)
);

CREATE TABLE geographic_site_observation (
    geographic_site_observation_id INTEGER PRIMARY KEY,
    geographic_source_record_id INTEGER NOT NULL UNIQUE REFERENCES geographic_source_record(geographic_source_record_id),
    original_site_code TEXT NOT NULL,
    sample_size_original TEXT NOT NULL,
    photographs_count_derived INTEGER,
    spectra_count_derived INTEGER,
    latitude_original REAL,
    west_longitude_original REAL,
    signed_longitude_derived REAL,
    coordinate_reference_system TEXT NOT NULL,
    coordinate_level TEXT NOT NULL CHECK (coordinate_level = 'site'),
    spatial_uncertainty TEXT,
    verification_status TEXT NOT NULL,
    transect_position_km REAL,
    transect_reference_site TEXT NOT NULL,
    transect_definition TEXT NOT NULL
);

CREATE TABLE site_sample_association (
    site_sample_association_id INTEGER PRIMARY KEY,
    geographic_site_observation_id INTEGER NOT NULL REFERENCES geographic_site_observation(geographic_site_observation_id),
    source_record_id INTEGER NOT NULL REFERENCES source_record(source_record_id),
    source_site_code TEXT NOT NULL,
    association_status TEXT NOT NULL CHECK (
        association_status IN ('source_code_candidate', 'verified', 'unresolved')
    ),
    association_level TEXT NOT NULL CHECK (association_level = 'site_code_only'),
    evidence_note TEXT NOT NULL,
    UNIQUE (geographic_site_observation_id, source_record_id)
);

CREATE INDEX idx_source_record_file ON source_record(source_file_id);
CREATE INDEX idx_source_field_column ON source_field_value(column_name);
CREATE INDEX idx_identifier_value ON identifier_observation(identifier_type, original_value);
CREATE INDEX idx_status_domain ON status_observation(status_domain, original_value);
CREATE INDEX idx_conflict_type ON field_conflict(conflict_type, resolution_status);
CREATE INDEX idx_qc_finding_type ON qc_finding(finding_type);
CREATE INDEX idx_cohort_membership_record ON cohort_membership(source_record_id);
CREATE INDEX idx_geographic_source_file ON geographic_source_record(source_file_id);
CREATE INDEX idx_geographic_site_code ON geographic_site_observation(original_site_code);
CREATE INDEX idx_site_sample_record ON site_sample_association(source_record_id);

-- Analysis safeguard: provisional and unresolved identity groups are excluded.
CREATE VIEW verified_biological_samples AS
SELECT
    biological_sample_id,
    identity_status,
    grouping_basis,
    review_status,
    notes
FROM biological_sample
WHERE identity_status = 'verified'
  AND review_status = 'approved';

-- Spectral extension. These tables preserve file correspondence and
-- processing provenance separately from biological sample identity.
CREATE TABLE spectral_measurement_event (
    spectral_event_id INTEGER PRIMARY KEY,
    event_status TEXT NOT NULL CHECK (
        event_status IN ('candidate', 'unresolved', 'reviewed')
    ),
    grouping_basis TEXT NOT NULL,
    acquisition_timestamp_original TEXT,
    instrument_original TEXT,
    evidence_note TEXT NOT NULL,
    review_status TEXT NOT NULL DEFAULT 'requires_review' CHECK (
        review_status IN ('requires_review', 'approved', 'rejected')
    )
);

CREATE TABLE spectral_representation (
    spectral_representation_id INTEGER PRIMARY KEY,
    source_file_id INTEGER NOT NULL REFERENCES source_file(source_file_id),
    spectral_event_id INTEGER REFERENCES spectral_measurement_event(spectral_event_id),
    representation_type TEXT NOT NULL CHECK (
        representation_type IN (
            'procspec_archive', 'procspec_reflection', 'txt_processed',
            'clr_binned', 'summary_workbook'
        )
    ),
    internal_locator TEXT,
    raw_filename TEXT NOT NULL,
    value_origin TEXT NOT NULL CHECK (
        value_origin IN ('source_observed', 'derived')
    ),
    verification_status TEXT NOT NULL DEFAULT 'unverified' CHECK (
        verification_status IN ('unverified', 'numerically_supported', 'reviewed')
    ),
    representation_notes TEXT
);

-- SQLite treats NULLs as distinct in UNIQUE constraints. These two partial
-- indexes make representations with no internal locator unique as well as
-- representations with a specific locator.
CREATE UNIQUE INDEX uq_spectral_representation_locator
    ON spectral_representation(source_file_id, representation_type, internal_locator)
    WHERE internal_locator IS NOT NULL;

CREATE UNIQUE INDEX uq_spectral_representation_no_locator
    ON spectral_representation(source_file_id, representation_type)
    WHERE internal_locator IS NULL;

CREATE TABLE spectral_acquisition_metadata (
    spectral_representation_id INTEGER PRIMARY KEY
        REFERENCES spectral_representation(spectral_representation_id),
    user_original TEXT,
    acquisition_timestamp_original TEXT,
    spectrometer_original TEXT,
    firmware_original TEXT,
    integration_time_usec REAL,
    spectra_averaged INTEGER,
    boxcar_smoothing INTEGER,
    dark_spectrum_present_original TEXT,
    reference_spectrum_present_original TEXT,
    correction_metadata_original TEXT
);

CREATE TABLE spectral_processing_step (
    processing_step_id INTEGER PRIMARY KEY,
    parent_representation_id INTEGER NOT NULL
        REFERENCES spectral_representation(spectral_representation_id),
    child_representation_id INTEGER NOT NULL
        REFERENCES spectral_representation(spectral_representation_id),
    processing_method TEXT NOT NULL,
    processor_original TEXT,
    software_original TEXT,
    parameters_original TEXT,
    formula_original TEXT,
    interpretation_status TEXT NOT NULL CHECK (
        interpretation_status IN ('documented', 'reconstructed', 'unresolved')
    ),
    evidence_note TEXT NOT NULL,
    CHECK (parent_representation_id <> child_representation_id),
    UNIQUE (parent_representation_id, child_representation_id, processing_method)
);

CREATE TABLE spectral_storage_object (
    storage_object_id INTEGER PRIMARY KEY,
    spectral_representation_id INTEGER NOT NULL
        REFERENCES spectral_representation(spectral_representation_id),
    storage_backend TEXT NOT NULL CHECK (
        storage_backend IN ('external_npz', 'sqlite_blob', 'normalized_rows')
    ),
    relative_path TEXT,
    sha256 TEXT,
    format_original TEXT,
    dtype_original TEXT,
    shape_original TEXT,
    element_count INTEGER NOT NULL CHECK (element_count > 0),
    compression_original TEXT,
    UNIQUE (spectral_representation_id, storage_backend, relative_path, sha256),
    CHECK (
        storage_backend <> 'external_npz'
        OR (relative_path IS NOT NULL AND sha256 IS NOT NULL)
    )
);

CREATE TABLE spectral_measurement (
    spectral_measurement_id INTEGER PRIMARY KEY,
    spectral_representation_id INTEGER NOT NULL
        REFERENCES spectral_representation(spectral_representation_id),
    wavelength_index INTEGER NOT NULL CHECK (wavelength_index >= 0),
    wavelength_value REAL NOT NULL,
    wavelength_unit_descriptor TEXT NOT NULL,
    measurement_value REAL NOT NULL,
    measurement_unit_descriptor TEXT NOT NULL,
    bin_start_value REAL,
    bin_end_value REAL,
    value_origin TEXT NOT NULL CHECK (
        value_origin IN ('source_observed', 'derived')
    ),
    source_locator TEXT,
    UNIQUE (spectral_representation_id, wavelength_index),
    CHECK (bin_end_value IS NULL OR bin_start_value IS NOT NULL),
    CHECK (bin_end_value IS NULL OR bin_end_value > bin_start_value)
);

CREATE TABLE spectral_file_correspondence (
    correspondence_id INTEGER PRIMARY KEY,
    left_representation_id INTEGER NOT NULL
        REFERENCES spectral_representation(spectral_representation_id),
    right_representation_id INTEGER NOT NULL
        REFERENCES spectral_representation(spectral_representation_id),
    relationship_type TEXT NOT NULL CHECK (
        relationship_type IN (
            'rounded_export_candidate', 'name_anomaly_candidate',
            'binned_derivation', 'summary_reproduction', 'other'
        )
    ),
    comparison_method TEXT NOT NULL,
    tolerance REAL CHECK (tolerance IS NULL OR tolerance >= 0),
    matching_cell_count INTEGER CHECK (matching_cell_count IS NULL OR matching_cell_count >= 0),
    nonmatching_cell_count INTEGER CHECK (nonmatching_cell_count IS NULL OR nonmatching_cell_count >= 0),
    correspondence_status TEXT NOT NULL CHECK (
        correspondence_status IN (
            'candidate', 'numerically_supported', 'reviewed', 'rejected', 'unresolved'
        )
    ),
    evidence_note TEXT NOT NULL,
    CHECK (left_representation_id < right_representation_id),
    UNIQUE (left_representation_id, right_representation_id, relationship_type)
);

CREATE TABLE spectral_name_observation (
    spectral_name_observation_id INTEGER PRIMARY KEY,
    spectral_representation_id INTEGER NOT NULL
        REFERENCES spectral_representation(spectral_representation_id),
    raw_name TEXT NOT NULL,
    raw_extension TEXT,
    observed_prefix TEXT,
    observed_suffix TEXT,
    naming_pattern TEXT,
    interpretation_status TEXT NOT NULL DEFAULT 'unresolved' CHECK (
        interpretation_status IN ('unresolved', 'candidate', 'reviewed')
    ),
    UNIQUE (spectral_representation_id, raw_name)
);

CREATE TABLE spectral_qc_annotation (
    spectral_qc_annotation_id INTEGER PRIMARY KEY,
    spectral_representation_id INTEGER NOT NULL
        REFERENCES spectral_representation(spectral_representation_id),
    spectral_measurement_id INTEGER REFERENCES spectral_measurement(spectral_measurement_id),
    clr_bin_index INTEGER CHECK (clr_bin_index IS NULL OR clr_bin_index >= 0),
    clr_bin_start_value REAL,
    clr_bin_end_value REAL,
    clr_wavelength_unit_descriptor TEXT,
    qc_category TEXT NOT NULL,
    observed_value REAL,
    reconstructed_value REAL,
    tolerance REAL CHECK (tolerance IS NULL OR tolerance >= 0),
    severity TEXT NOT NULL CHECK (severity IN ('info', 'warning', 'error')),
    qc_status TEXT NOT NULL CHECK (
        qc_status IN ('not_assessed', 'pass', 'flagged', 'unresolved', 'reviewed')
    ),
    evidence_note TEXT NOT NULL,
    CHECK (clr_bin_end_value IS NULL OR clr_bin_start_value IS NOT NULL),
    CHECK (clr_bin_end_value IS NULL OR clr_bin_end_value > clr_bin_start_value)
);

CREATE UNIQUE INDEX uq_spectral_qc_clr_bin
    ON spectral_qc_annotation(spectral_representation_id, clr_bin_index)
    WHERE clr_bin_index IS NOT NULL;

CREATE TRIGGER prevent_cross_representation_spectral_qc
BEFORE INSERT ON spectral_qc_annotation
WHEN NEW.spectral_measurement_id IS NOT NULL
BEGIN
    SELECT CASE WHEN NOT EXISTS (
        SELECT 1 FROM spectral_measurement
        WHERE spectral_measurement_id = NEW.spectral_measurement_id
          AND spectral_representation_id = NEW.spectral_representation_id
    ) THEN RAISE(ABORT, 'QC measurement belongs to a different spectral representation') END;
END;

CREATE TRIGGER prevent_cross_representation_spectral_qc_update
BEFORE UPDATE OF spectral_measurement_id, spectral_representation_id
ON spectral_qc_annotation
WHEN NEW.spectral_measurement_id IS NOT NULL
BEGIN
    SELECT CASE WHEN NOT EXISTS (
        SELECT 1 FROM spectral_measurement
        WHERE spectral_measurement_id = NEW.spectral_measurement_id
          AND spectral_representation_id = NEW.spectral_representation_id
    ) THEN RAISE(ABORT, 'QC measurement belongs to a different spectral representation') END;
END;

CREATE TABLE spectral_analysis_usability (
    usability_id INTEGER PRIMARY KEY,
    spectral_representation_id INTEGER NOT NULL
        REFERENCES spectral_representation(spectral_representation_id),
    analysis_name TEXT NOT NULL,
    usability_status TEXT NOT NULL CHECK (
        usability_status IN (
            'not_assessed', 'eligible', 'conditionally_eligible',
            'excluded', 'requires_review'
        )
    ),
    rationale TEXT NOT NULL,
    reviewer TEXT,
    approval_date TEXT,
    UNIQUE (spectral_representation_id, analysis_name)
);

CREATE TABLE spectral_sample_linkage (
    spectral_sample_linkage_id INTEGER PRIMARY KEY,
    spectral_representation_id INTEGER NOT NULL
        REFERENCES spectral_representation(spectral_representation_id),
    biological_sample_id INTEGER REFERENCES biological_sample(biological_sample_id),
    raw_identifier TEXT,
    linkage_basis TEXT NOT NULL,
    linkage_status TEXT NOT NULL CHECK (
        linkage_status IN ('unmatched', 'candidate', 'ambiguous', 'reviewed', 'verified')
    ),
    review_status TEXT NOT NULL DEFAULT 'requires_review' CHECK (
        review_status IN ('requires_review', 'approved', 'rejected')
    ),
    evidence_note TEXT NOT NULL,
    reviewer TEXT,
    approval_date TEXT,
    CHECK (linkage_status <> 'verified' OR review_status = 'approved'),
    UNIQUE (spectral_representation_id, biological_sample_id, linkage_basis)
);

CREATE TRIGGER prevent_unapproved_spectral_verification
BEFORE INSERT ON spectral_sample_linkage
WHEN NEW.linkage_status = 'verified'
BEGIN
    SELECT CASE WHEN NEW.biological_sample_id IS NULL
        OR NEW.review_status <> 'approved'
        OR NOT EXISTS (
            SELECT 1 FROM biological_sample
            WHERE biological_sample_id = NEW.biological_sample_id
              AND identity_status = 'verified'
              AND review_status = 'approved'
        )
    THEN RAISE(ABORT, 'verified spectral linkage requires approved verified biological sample') END;
    SELECT CASE WHEN NEW.linkage_basis = 'filename_only'
        THEN RAISE(ABORT, 'filename-only evidence cannot verify biological linkage') END;
END;

CREATE TRIGGER prevent_unapproved_spectral_verification_update
BEFORE UPDATE OF linkage_status, biological_sample_id, review_status, linkage_basis
ON spectral_sample_linkage
WHEN NEW.linkage_status = 'verified'
BEGIN
    SELECT CASE WHEN NEW.biological_sample_id IS NULL
        OR NEW.review_status <> 'approved'
        OR NOT EXISTS (
            SELECT 1 FROM biological_sample
            WHERE biological_sample_id = NEW.biological_sample_id
              AND identity_status = 'verified'
              AND review_status = 'approved'
        )
    THEN RAISE(ABORT, 'verified spectral linkage requires approved verified biological sample') END;
    SELECT CASE WHEN NEW.linkage_basis = 'filename_only'
        THEN RAISE(ABORT, 'filename-only evidence cannot verify biological linkage') END;
END;

CREATE INDEX idx_spectral_representation_source
    ON spectral_representation(source_file_id);
CREATE INDEX idx_spectral_representation_event
    ON spectral_representation(spectral_event_id);
CREATE INDEX idx_spectral_processing_child
    ON spectral_processing_step(child_representation_id);
CREATE INDEX idx_spectral_correspondence_right
    ON spectral_file_correspondence(right_representation_id);
CREATE INDEX idx_spectral_qc_category
    ON spectral_qc_annotation(qc_category, qc_status);
CREATE INDEX idx_spectral_linkage_status
    ON spectral_sample_linkage(linkage_status, review_status);
