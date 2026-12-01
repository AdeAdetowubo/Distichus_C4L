-- Stage 9A read-only query documentation.
-- The export script uses these relationships with aggregation in Python to
-- avoid row multiplication and preserve source-specific values.

-- Schema and deployment safeguards
PRAGMA user_version;
PRAGMA integrity_check;
SELECT COUNT(*) AS verified_linkages
FROM spectral_sample_linkage
WHERE linkage_status = 'verified' AND review_status = 'approved';

-- Provisional biological-sample grain
SELECT biological_sample_id, identity_status, grouping_basis, review_status
FROM biological_sample
ORDER BY biological_sample_id;

SELECT biological_sample_id, source_record_a_id, source_record_b_id
FROM identity_assertion
WHERE biological_sample_id IS NOT NULL
ORDER BY biological_sample_id, identity_assertion_id;

-- Source values and unresolved conflicts
SELECT source_record_id, column_name, raw_value, value_state
FROM source_field_value
ORDER BY source_record_id, column_ordinal;

SELECT field_conflict_id, source_record_a_id, source_record_b_id,
       column_name, value_a, value_b, resolution_status
FROM field_conflict
ORDER BY field_conflict_id;

-- Spectral measurement-event grain
SELECT * FROM spectral_measurement_event ORDER BY spectral_event_id;
SELECT * FROM spectral_acquisition_order ORDER BY spectral_event_id;
SELECT * FROM spectral_measurement_qc_summary ORDER BY spectral_event_id;

-- Traits remain representation-specific
SELECT o.spectral_event_id, o.representation_name, d.trait_name,
       d.units_descriptor, d.window_start, d.window_end,
       v.value_numeric, v.missing_status, v.qc_note
FROM spectral_trait_observation o
JOIN spectral_trait_value v USING (trait_observation_id)
JOIN spectral_trait_definition d USING (trait_definition_id)
ORDER BY o.spectral_event_id, o.representation_name, d.trait_definition_id;

-- Candidate-group grain; these are not verified specimens
SELECT g.candidate_group_id, g.group_stem_raw, g.event_count,
       l.metadata_target_raw, l.evidence_tier, l.candidate_status,
       l.ambiguity_flag, l.match_rule
FROM spectral_candidate_group g
JOIN spectral_metadata_candidate_linkage l USING (candidate_group_id)
ORDER BY g.candidate_group_id;
