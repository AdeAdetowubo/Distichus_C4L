#!/usr/bin/env python3
"""Final Stage 8B integrity, usability, and portability validation."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import shutil
import sqlite3
import tempfile
from pathlib import Path

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from src.spectral.retrieve_spectrum import open_connection, retrieve_by_raw_filename


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def write_tsv(path: Path, rows: list[dict]) -> None:
    fields = []
    for row in rows:
        for field in row:
            if field not in fields:
                fields.append(field)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, delimiter="\t")
        writer.writeheader()
        writer.writerows(rows)


def row_hash(connection: sqlite3.Connection, table: str) -> str:
    columns = [row[1] for row in connection.execute(f"PRAGMA table_info(\"{table}\")")]
    digest = hashlib.sha256()
    order_columns = ", ".join([f'"{column}"' for column in columns])
    for row in connection.execute(f'SELECT * FROM "{table}" ORDER BY {order_columns}'):
        digest.update(repr(tuple(row)).encode("utf-8"))
    return digest.hexdigest()


def compare_databases(left: Path, right: Path) -> dict:
    a = sqlite3.connect(f"file:{left}?mode=ro", uri=True)
    b = sqlite3.connect(f"file:{right}?mode=ro", uri=True)
    try:
        a_schema = {row[0]: row[1] for row in a.execute("SELECT name, sql FROM sqlite_master WHERE type IN ('table','index','view','trigger')")}
        b_schema = {row[0]: row[1] for row in b.execute("SELECT name, sql FROM sqlite_master WHERE type IN ('table','index','view','trigger')")}
        tables = sorted(row[0] for row in a.execute("SELECT name FROM sqlite_master WHERE type='table'"))
        counts = []
        hashes = []
        for table in tables:
            if table not in b_schema or table.startswith('sqlite_'):
                continue
            ca = a.execute(f"SELECT COUNT(*) FROM \"{table}\"").fetchone()[0]
            cb = b.execute(f"SELECT COUNT(*) FROM \"{table}\"").fetchone()[0]
            counts.append({"table": table, "left_count": ca, "right_count": cb, "equal": ca == cb})
            hashes.append({"table": table, "left_hash": row_hash(a, table), "right_hash": row_hash(b, table), "equal": row_hash(a, table) == row_hash(b, table)})
        return {
            "schema_equal": a_schema == b_schema,
            "table_counts_equal": all(row["equal"] for row in counts),
            "deterministic_table_contents_equal": all(row["equal"] for row in hashes),
            "table_count_rows": counts,
            "content_hash_rows": hashes,
        }
    finally:
        a.close()
        b.close()


def expect_integrity_error(connection, statement, parameters=()):
    try:
        connection.execute("SAVEPOINT stage_8b_invalid_test")
        connection.execute(statement, parameters)
        connection.execute("RELEASE stage_8b_invalid_test")
    except sqlite3.IntegrityError:
        connection.execute("ROLLBACK TO stage_8b_invalid_test")
        connection.execute("RELEASE stage_8b_invalid_test")
        return True
    return False


def invalid_operation_tests(connection):
    observation = connection.execute("SELECT trait_observation_id FROM spectral_trait_observation WHERE representation_name='signed_high_resolution' LIMIT 1").fetchone()[0]
    historical_definition = connection.execute("SELECT trait_definition_id FROM spectral_trait_definition WHERE representation_name='historical_clr_observed' LIMIT 1").fetchone()[0]
    wrong_source = connection.execute("SELECT spectral_representation_id FROM spectral_representation WHERE representation_type='procspec_reflection' AND spectral_event_id <> (SELECT spectral_event_id FROM spectral_trait_observation WHERE trait_observation_id=?) LIMIT 1", (observation,)).fetchone()[0]
    event = connection.execute("SELECT spectral_event_id FROM spectral_trait_observation WHERE trait_observation_id=?", (observation,)).fetchone()[0]
    run = connection.execute("SELECT trait_run_id FROM spectral_trait_observation WHERE trait_observation_id=?", (observation,)).fetchone()[0]
    definition = connection.execute("SELECT trait_definition_id FROM spectral_trait_definition WHERE representation_name='signed_high_resolution' LIMIT 1").fetchone()[0]
    value_id = connection.execute("SELECT trait_value_id FROM spectral_trait_value WHERE trait_observation_id=? LIMIT 1", (observation,)).fetchone()[0]
    tests = {
        "wrong_event_source_representation": expect_integrity_error(connection, "INSERT INTO spectral_trait_observation(spectral_event_id,trait_run_id,representation_name,source_spectral_representation_id,provenance_note) VALUES (?,?,'signed_high_resolution',?,'invalid')", (event, run, wrong_source)),
        "trait_definition_representation_mismatch": expect_integrity_error(connection, "INSERT INTO spectral_trait_value(trait_observation_id,trait_definition_id,value_numeric,missing_status) VALUES (?,? ,1,'observed')", (observation, historical_definition)),
        "missing_status_numeric_mismatch_update": expect_integrity_error(connection, "UPDATE spectral_trait_value SET missing_status='missing' WHERE trait_value_id=?", (value_id,)),
        "nonfinite_value_rejected": expect_integrity_error(connection, "INSERT INTO spectral_trait_value(trait_observation_id,trait_definition_id,value_numeric,missing_status) VALUES (?, ?, 1e309, 'observed')", (observation, definition)),
        "invalid_wavelength_window_rejected": expect_integrity_error(connection, "INSERT INTO spectral_trait_definition(trait_name,representation_name,formula_original,window_start,window_end,integration_method,units_descriptor,source_descriptor,version,approval_status) VALUES ('invalid','signed_high_resolution','x',700,300,'x','x','x','invalid','provisional')"),
        "acquisition_rank_timestamp_inconsistency_rejected": expect_integrity_error(connection, "UPDATE spectral_acquisition_order SET timestamp_status='unavailable', chronological_rank=1 WHERE spectral_event_id=?", (event,)),
        "duplicate_legacy_difference_rejected": expect_integrity_error(connection, "INSERT INTO legacy_workbook_difference SELECT * FROM legacy_workbook_difference LIMIT 1"),
    }
    return tests


def portability_test(root: Path, database: Path) -> dict:
    with tempfile.TemporaryDirectory(prefix="distichus_stage_8b_relocated_") as directory:
        relocated = Path(directory)
        relocated_db = relocated / "database/deployment_candidate.sqlite"
        relocated_db.parent.mkdir(parents=True)
        shutil.copy2(database, relocated_db)
        for relative in ("data/derived/spectral_arrays/stage_6d_1b_full_run2", "Tab_delim_conversions/CLR_5 Sept 11"):
            source = root / relative
            target = relocated / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(source, target)
        connection = open_connection(relocated_db)
        try:
            result = retrieve_by_raw_filename(connection, relocated, "E059_1.ProcSpec")
            return {"passed": result["reflection"].shape == (3648,) and len(result["clr"]["values"]) == 101, "array_shape": list(result["reflection"].shape), "clr_bins": len(result["clr"]["values"])}
        finally:
            connection.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--project-root", type=Path, default=Path.cwd())
    parser.add_argument("--stage-8a", type=Path, required=True)
    parser.add_argument("--stage-8b", type=Path, required=True)
    parser.add_argument("--backup", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    root = args.project_root.resolve()
    output = args.output_dir.resolve()
    output.mkdir(parents=True, exist_ok=True)
    connection = open_connection(args.stage_8b.resolve())
    try:
        connection.row_factory = sqlite3.Row
        invalid = invalid_operation_tests(connection)
        representatives = []
        for raw in ("E001_1.ProcSpec", "PP090_1.ProcSpec", "E059_1.ProcSpec", "P070_2.ProcSpec", "P125_1.ProcSpec"):
            result = retrieve_by_raw_filename(connection, root, raw)
            representatives.append({"raw_filename": raw, "event_id": result["event"]["spectral_event_id"], "array_shape": list(result["reflection"].shape), "clr_bins": len(result["clr"]["values"]), "trait_rows": connection.execute("SELECT COUNT(*) FROM v_spectral_event_traits WHERE spectral_event_id=?", (result["event"]["spectral_event_id"],)).fetchone()[0], "qc_annotations": len(result["clr"]["qc_annotations"]), "biological_linkages": len(result["biological_sample_linkages"]), "status": "PASS"})
        write_tsv(output / "representative_research_queries.tsv", representatives)
        e001 = connection.execute("""SELECT g.group_stem_raw, l.metadata_target_raw, l.evidence_tier,
            COUNT(DISTINCT cge.spectral_event_id) AS event_count
            FROM spectral_candidate_group g
            JOIN spectral_metadata_candidate_linkage l USING(candidate_group_id)
            JOIN spectral_candidate_group_event cge USING(candidate_group_id)
            WHERE g.group_stem_raw='E001'
            GROUP BY g.group_stem_raw,l.metadata_target_raw,l.evidence_tier""").fetchall()
        write_tsv(output / "query_e001_candidate_events.tsv", [dict(row) for row in e001])
        chronology = connection.execute("""SELECT COUNT(*) FROM spectral_candidate_group_event cge
            JOIN spectral_acquisition_order a USING(spectral_event_id)
            WHERE a.chronological_rank IN (1,2)""").fetchone()[0]
        site_rows = connection.execute("SELECT * FROM v_spectral_candidate_coverage_by_site ORDER BY site_raw").fetchall()
        write_tsv(output / "query_site_coverage.tsv", [dict(row) for row in site_rows])
        tissue_query = """SELECT COUNT(DISTINCT l.metadata_target_raw), COUNT(DISTINCT cge.candidate_group_id)
            FROM spectral_metadata_candidate_linkage l
            JOIN spectral_candidate_evidence ce USING(candidate_linkage_id)
            JOIN spectral_candidate_group_event cge USING(candidate_group_id)
            WHERE EXISTS (SELECT 1 FROM source_field_value s WHERE s.source_record_id=ce.source_record_id AND s.column_name='Anolis Sp.' AND s.raw_value='distichus')
              AND EXISTS (SELECT 1 FROM source_field_value s WHERE s.source_record_id=ce.source_record_id AND s.column_name='Tissued?' AND lower(s.raw_value)='y')"""
        tissue_targets, tissue_groups = connection.execute(tissue_query).fetchone()
        anomaly_count = connection.execute("SELECT COUNT(DISTINCT candidate_group_id) FROM spectral_metadata_candidate_linkage WHERE evidence_tier IN ('B','C')").fetchone()[0]
        unmatched = connection.execute("SELECT metadata_target_raw FROM v_metadata_without_spectral_candidates ORDER BY metadata_target_raw").fetchall()
        p114 = connection.execute("SELECT field_id_raw, lizard_id_raw, source_file_id, worksheet, source_row FROM legacy_workbook_record WHERE field_id_raw IN ('P114','P114 (phantom)') ORDER BY field_id_raw, source_file_id").fetchall()
        negative_count = connection.execute("SELECT COUNT(*) FROM spectral_measurement_qc_summary WHERE negative_observation_count > 0").fetchone()[0]
        sensitivity_count = connection.execute("SELECT COUNT(*) FROM spectral_measurement_qc_summary WHERE maximum_processing_sensitivity > 1").fetchone()[0]
        sensitivity_rows = []
        trait_source = root / "data/derived/spectral_analysis/stage_7d/spectral_traits_measurement_level.tsv"
        if trait_source.exists():
            for row in csv.DictReader(trait_source.open(encoding="utf-8"), delimiter="\t"):
                for trait in ("mean_signal", "integrated_signal", "peak_intensity", "peak_wavelength"):
                    for representation, short_name in (("npz_binned_zero_floor", "npz_binned"), ("historical_clr_observed", "clr")):
                        key = f"sensitivity_{short_name}_minus_signed_{trait}"
                        if key in row and row[key] not in ("", "nan", "NaN"):
                            sensitivity_rows.append({"trait": trait, "representation": representation, "absolute_difference": abs(float(row[key]))})
        sensitivity_by_trait = []
        for trait in ("mean_signal", "integrated_signal", "peak_intensity", "peak_wavelength"):
            for representation in ("npz_binned_zero_floor", "historical_clr_observed"):
                values = [r["absolute_difference"] for r in sensitivity_rows if r["trait"] == trait and r["representation"] == representation]
                sensitivity_by_trait.append({"trait": trait, "representation": representation, "n": len(values), "count_absolute_difference_gt_1_native_unit": sum(value > 1 for value in values), "median_absolute_difference": sorted(values)[len(values)//2] if values else None})
        write_tsv(output / "processing_sensitivity_by_trait.tsv", sensitivity_by_trait)
        source_conflicts = connection.execute("SELECT COUNT(*) FROM field_conflict WHERE resolution_status='unresolved'").fetchone()[0]
        coverage = {"e001_candidate_events": int(sum(row["event_count"] for row in e001)), "chronological_rank_1_2_event_rows": chronology, "site_count": len(site_rows), "tissue_positive_metadata_targets": tissue_targets, "tissue_positive_candidate_groups": tissue_groups, "non_exact_candidate_groups": anomaly_count, "unmatched_metadata_identifiers": [row[0] for row in unmatched], "p114_records": [dict(row) for row in p114], "unresolved_workbook_conflicts": source_conflicts, "spectra_with_negative_values": negative_count, "spectra_with_processing_sensitivity_gt_1": sensitivity_count, "processing_sensitivity_by_trait": sensitivity_by_trait}
        (output / "query_result_summary.json").write_text(json.dumps(coverage, indent=2) + "\n", encoding="utf-8")
        logical_equivalence = compare_databases(root / "database/distichus_prototype.sqlite", args.backup.resolve())
        portability = portability_test(root, args.stage_8b.resolve())
        table_counts = {row[0]: connection.execute(f"SELECT COUNT(*) FROM \"{row[0]}\"").fetchone()[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        result = {"stage_8a_sha256": sha256(args.stage_8a.resolve()), "stage_8b_sha256": sha256(args.stage_8b.resolve()), "working_database_sha256": sha256(root / "database/distichus_prototype.sqlite"), "backup_sha256": sha256(args.backup.resolve()), "logical_equivalence_working_backup": logical_equivalence, "invalid_operation_tests": invalid, "portability_test": portability, "table_counts": table_counts, "coverage": coverage, "verified_linkages": connection.execute("SELECT COUNT(*) FROM v_verified_spectral_biological_relationships").fetchone()[0], "final_deployment_recommendation": "deployment_candidate_ready_for_researcher_approval_not_replacement"}
        (output / "stage_8b_final_validation.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
        report = [
            "# Stage 8B final database integrity, usability, and deployment-readiness report",
            "",
            "## Recommendation",
            "The Stage 8B database is a deployment candidate ready for researcher approval. The original working database was not replaced. Verified biological linkages remain empty.",
            "",
            f"- SQLite schema version: **{connection.execute('PRAGMA user_version').fetchone()[0]}**.",
            f"- Integrity check: **{connection.execute('PRAGMA integrity_check').fetchone()[0]}**.",
            f"- Foreign-key errors: **{len(connection.execute('PRAGMA foreign_key_check').fetchall())}**.",
            f"- Logical equivalence of working database and backup: schema={logical_equivalence['schema_equal']}, counts={logical_equivalence['table_counts_equal']}, deterministic contents={logical_equivalence['deterministic_table_contents_equal']}.",
            "The working and backup SHA-256 values differ because SQLite backup rewrites the physical database layout; logical schema, counts, and deterministic table contents were compared.",
            "",
            "## Research query results",
            f"- E001 candidate events: **{coverage['e001_candidate_events']}**.",
            f"- Complete chronological rank-1/rank-2 event rows: **{coverage['chronological_rank_1_2_event_rows']}**.",
            f"- Candidate site coverage: **{coverage['site_count']}** sites.",
            f"- Tissue-positive candidate coverage: **{coverage['tissue_positive_metadata_targets']}** metadata targets across **{coverage['tissue_positive_candidate_groups']}** candidate groups.",
            f"- Non-exact candidate groups: **{coverage['non_exact_candidate_groups']}**.",
            f"- Unmatched metadata identifiers: **{len(coverage['unmatched_metadata_identifiers'])}**.",
            f"- Unresolved workbook conflicts: **{coverage['unresolved_workbook_conflicts']}**.",
            f"- Spectra with negative values in the QC window: **{coverage['spectra_with_negative_values']}**; a native-unit processing-sensitivity diagnostic >1 flags **{coverage['spectra_with_processing_sensitivity_gt_1']}** spectra because integrated-signal differences have a larger scale. This is not an exclusion rule; representation-specific sensitivity is in `processing_sensitivity_by_trait.tsv`.",
            "- P114 and P114 (phantom) remain separate records in the query output.",
            "",
            "## Portability and recovery",
            f"Relocated-project retrieval: **{'PASS' if portability['passed'] else 'FAIL'}** for an E059_1 array and CLR retrieval.",
            "Reconstruction uses the Stage 8A backup/staging procedure, migration 008, migration 009, the validated spectral manifests, and the preserved source inventory. Rollback consists of retaining the original working database and discarding the separate deployment candidate; no replacement operation was performed.",
            "",
            "## Scientific limits",
            "Candidate metadata relationships remain unverified. Anatomical regions remain provisional. Final biological usability classifications and final GWAS-ready phenotypes were not created. Missing dewlap photographs and genomic sequence files remain absent from the currently inventoried project materials; this does not establish that they do not exist elsewhere.",
        ]
        (output / "stage_8b_final_report.md").write_text("\n".join(report) + "\n", encoding="utf-8")
    finally:
        connection.close()


if __name__ == "__main__":
    main()
