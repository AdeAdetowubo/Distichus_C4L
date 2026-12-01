#!/usr/bin/env python3
"""Build and validate the Stage 8A integrated staging database.

The script creates a SQLite backup and a separate staging copy, applies the
versioned Stage 8A migration, reuses the validated Stage 6 registration
workflows, and loads Stage 7D traits and unresolved metadata evidence. It
refuses to overwrite existing output databases.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import shutil
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT))

from src.database import register_spectral_sources
from src.spectral import register_storage_and_qc


EXPECTED = {
    "events": 1563,
    "representations": 9378,
    "correspondences": 6252,
    "storage_objects": 1563,
    "acquisition": 1563,
    "zero_annotations": 387,
    "groups": 523,
    "targets": 522,
    "trait_observations": 4689,
}


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def read_tsv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle, delimiter="\t"))


def backup_database(source: Path, destination: Path) -> None:
    if destination.exists():
        raise FileExistsError(f"Refusing to overwrite backup: {destination}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    source_connection = sqlite3.connect(f"file:{source}?mode=ro", uri=True)
    destination_connection = sqlite3.connect(destination)
    try:
        source_connection.backup(destination_connection)
        destination_connection.commit()
    finally:
        destination_connection.close()
        source_connection.close()


def table_counts(database: Path) -> dict[str, int]:
    connection = sqlite3.connect(f"file:{database}?mode=ro", uri=True)
    try:
        names = [row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")]
        return {
            name: connection.execute(f"SELECT COUNT(*) FROM \"{name}\"").fetchone()[0]
            for name in sorted(names)
        }
    finally:
        connection.close()


def apply_migration(connection: sqlite3.Connection, project_root: Path) -> None:
    migration_id = "008_stage_8a_integration"
    already = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_migration'"
    ).fetchone()
    if already and connection.execute("SELECT 1 FROM schema_migration WHERE migration_id = ?", (migration_id,)).fetchone():
        raise RuntimeError("Stage 8A migration is already applied; refusing rerun")
    sql = (project_root / "database/migrations/008_stage_8a_integration.sql").read_text(encoding="utf-8")
    connection.executescript(sql)
    connection.execute(
        "INSERT INTO schema_migration VALUES (?, ?, ?)",
        (migration_id, datetime.now(timezone.utc).isoformat(), "Integrated Stage 8A spectral, trait, chronology, and candidate-evidence tables."),
    )


def insert_acquisition(connection: sqlite3.Connection, project_root: Path, event_by_stem: dict[str, int]) -> None:
    rows = read_tsv(project_root / "data/derived/spectral_analysis/stage_7d/acquisition_event_inventory.tsv")
    order_rows = {row["group_stem_raw"]: row for row in read_tsv(project_root / "data/derived/spectral_analysis/stage_7d/acquisition_order_report.tsv")}
    for row in rows:
        event_id = event_by_stem[row["event_raw"]]
        order = order_rows[row["group_stem_raw"]]
        rank = None
        chronological_order = order.get("chronological_suffix_order", "")
        if chronological_order:
            suffixes = chronological_order.split(">")
            if row["suffix_raw"] in suffixes:
                rank = suffixes.index(row["suffix_raw"]) + 1
        connection.execute(
            """INSERT INTO spectral_acquisition_order
            (spectral_event_id, group_stem_raw, suffix_raw, timestamp_raw,
             timestamp_iso, timestamp_status, group_order_status,
             chronological_order_raw, chronological_rank, evidence_note)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (event_id, row["group_stem_raw"], row["suffix_raw"], row["timestamp_raw"],
             row["timestamp_iso"], row["timestamp_status"], order["acquisition_order_status"],
             chronological_order, rank,
             "Stage 7D timestamp comparison; acquisition chronology does not establish anatomy or biological identity."),
        )


def insert_legacy_records(connection: sqlite3.Connection, project_root: Path) -> None:
    inventory = read_tsv(project_root / "data/derived/crosswalk/stage_6e_2d_legacy_review/legacy_identifier_inventory.tsv")
    source_ids = {row["filename"]: row["source_file_id"] for row in connection.execute("SELECT source_file_id, filename FROM source_file WHERE file_type='xls'")}
    for row in inventory:
        source_id = source_ids[row["source_filename"]]
        kind = "repeatability" if row["worksheet"] == "Repeatability" else "main_dewlap"
        raw = json.dumps(row, ensure_ascii=False, sort_keys=True)
        connection.execute(
            """INSERT INTO legacy_workbook_record
            (source_file_id, worksheet, source_row, record_kind, field_id_raw,
             lizard_id_raw, raw_record_json)
            VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (source_id, row["worksheet"], int(row["source_row"]), kind,
             row["field_id_raw"], row["lizard_id_raw"], raw),
        )
    differences = read_tsv(project_root / "data/derived/crosswalk/stage_6e_2d_legacy_review/legacy_workbook_comparison.tsv")
    for row in differences:
        ids = list(source_ids.values())
        connection.execute(
            """INSERT INTO legacy_workbook_difference
            (source_file_a_id, source_file_b_id, field_id_raw, source_row_a,
             source_row_b, column_name, value_a_raw, value_b_raw,
             classification, evidence_note)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (ids[0], ids[1], row["field_id_raw"], int(row["source1_row"]),
             int(row["source2_row"]), row["column"], row["source1_value_raw"],
             row["source2_value_raw"], row["classification"],
             "Preserved from parsed legacy workbook comparison; no version selected as authoritative."),
        )


def insert_candidate_crosswalk(connection: sqlite3.Connection, project_root: Path, event_by_stem: dict[str, int]) -> None:
    crosswalk = read_tsv(project_root / "data/derived/crosswalk/stage_6e_2/spectral_metadata_candidate_crosswalk.tsv")
    groups = {}
    for row in crosswalk:
        event_names = json.loads(row["spectral_event_names_raw_json"])
        complete = all(any(name.endswith(f"_{suffix}") for name in event_names) for suffix in ("1", "2", "3"))
        group_id = connection.execute(
            "INSERT INTO spectral_candidate_group (group_stem_raw, event_count, complete_three_suffix_group, evidence_note) VALUES (?, ?, ?, ?)",
            (row["spectral_stem_raw"], int(row["spectral_event_count"]), int(complete), "Stage 6E.2 provisional filename group; not a verified biological individual."),
        ).lastrowid
        groups[row["spectral_stem_raw"]] = group_id
        target = row["metadata_field_id_raw"] or None
        connection.execute(
            """INSERT INTO spectral_metadata_candidate_linkage
            (candidate_group_id, metadata_target_raw, evidence_tier,
             candidate_status, ambiguity_flag, match_rule, source_evidence_json,
             evidence_note)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (group_id, target, row["evidence_tier"], row["candidate_status"],
             row["ambiguity_flags_json"], row["match_rule"],
             row["metadata_source_records_json"],
             "Candidate relationship only; source versions and biological identity remain unresolved."),
        )
    unmatched = read_tsv(project_root / "data/derived/crosswalk/stage_6e_2/metadata_identifiers_without_spectral_candidates.tsv")
    for row in unmatched:
        connection.execute(
            """INSERT INTO metadata_unmatched_record
            (metadata_target_raw, source_evidence_json, reason, evidence_note)
            VALUES (?, ?, ?, ?)""",
            (row["metadata_field_id_raw"], row["source_records_json"], row["reason"], "No spectral candidate; no inference made."),
        )


def insert_traits(connection: sqlite3.Connection, project_root: Path, event_by_stem: dict[str, int], representation_by_event: dict[tuple[int, str], int]) -> dict[str, int]:
    traits = read_tsv(project_root / "data/derived/spectral_analysis/stage_7d/spectral_traits_measurement_level.tsv")
    code_path = project_root / "src/spectral/analyze_stage_7d.py"
    run_id = connection.execute(
        """INSERT INTO spectral_trait_run
        (run_name, input_manifest_path, input_manifest_sha256, code_path,
         code_sha256, parameter_json, approval_status, created_at)
        VALUES (?, ?, ?, ?, ?, ?, 'derived_unreviewed', ?)""",
        ("stage_7d_provisional_traits", "data/derived/spectral_arrays/stage_6d_1b_full_run2/manifest.json",
         sha256(project_root / "data/derived/spectral_arrays/stage_6d_1b_full_run2/manifest.json"),
         "src/spectral/analyze_stage_7d.py", sha256(code_path),
         json.dumps({"window": [300, 700], "representations": ["signed_high_resolution", "npz_binned_zero_floor", "historical_clr_observed"]}, sort_keys=True),
         datetime.now(timezone.utc).isoformat()),
    ).lastrowid
    metric_names = ["mean_signal", "integrated_signal", "peak_intensity", "peak_wavelength"]
    for lower, upper in ((300, 400), (400, 500), (500, 600), (600, 700)):
        metric_names.extend([f"band_{lower}_{upper}_mean", f"band_{lower}_{upper}_integrated_signal"])
    definitions = {}
    for representation in ("signed_high_resolution", "npz_binned_zero_floor", "historical_clr_observed"):
        for metric in metric_names:
            definitions[(representation, metric)] = connection.execute(
                """INSERT INTO spectral_trait_definition
                (trait_name, representation_name, formula_original, window_start,
                 window_end, integration_method, units_descriptor, source_descriptor,
                 version, approval_status)
                VALUES (?, ?, ?, 300, 700, ?, ?, ?, 'stage_7d_v1', 'provisional')""",
                (metric, representation,
                 "Stage 7D documented candidate metric; representation-specific calculation preserved.",
                 "trapezoidal original grid" if representation == "signed_high_resolution" else "overlap-weighted piecewise 4 nm bins",
                 "Original reflection/wavelength descriptor; formal percent reflectance not established.",
                 representation),
            ).lastrowid
    for row in traits:
        event_id = event_by_stem[row["event_raw"]]
        for representation in ("signed_high_resolution", "npz_binned_zero_floor", "historical_clr_observed"):
            source_representation_id = representation_by_event[(event_id, "clr_binned" if representation == "historical_clr_observed" else "procspec_reflection")]
            observation_id = connection.execute(
                """INSERT INTO spectral_trait_observation
                (spectral_event_id, trait_run_id, representation_name,
                 source_spectral_representation_id, provenance_note)
                VALUES (?, ?, ?, ?, ?)""",
                (event_id, run_id, representation, source_representation_id,
                 "Stage 7D measurement-level trait; source values and processing representation retained separately."),
            ).lastrowid
            prefix = representation + "_"
            for metric in metric_names:
                raw = row.get(prefix + metric, "")
                missing = raw in ("", "nan", "NaN")
                value = None if missing else float(raw)
                connection.execute(
                    "INSERT INTO spectral_trait_value (trait_observation_id, trait_definition_id, value_numeric, missing_status, qc_note) VALUES (?, ?, ?, ?, ?)",
                    (observation_id, definitions[(representation, metric)], value, "missing" if missing else "observed", "No biological usability classification assigned."),
                )
    return {"trait_run_id": run_id, "trait_definitions": len(definitions), "trait_observations": len(traits) * 3, "trait_values": len(traits) * 3 * len(metric_names)}


def build(args: argparse.Namespace) -> dict:
    root = args.project_root.resolve()
    working = args.working_database.resolve()
    backup = args.backup.resolve()
    staging = args.staging.resolve()
    if backup.exists() or staging.exists():
        raise FileExistsError("Backup or staging database already exists; refusing overwrite/rerun")
    backup_database(working, backup)
    backup_database(working, staging)
    connection = sqlite3.connect(staging)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    try:
        apply_migration(connection, root)
        register_spectral_sources.ensure_spectral_schema(connection)
        registration = register_spectral_sources.register(root, connection)
        connection.commit()
        storage = register_storage_and_qc._register_storage(connection, root, json.loads((root / "data/derived/spectral_arrays/stage_6d_1b_full_run2/manifest.json").read_text()))
        findings = register_storage_and_qc._zero_bin_findings(root, connection, register_storage_and_qc._source_rows(connection))
        connection.commit()
        # Registration order is keyed by the preserved raw TXT stem in representation rows.
        event_by_stem = {}
        representation_by_event = {}
        for row in connection.execute("SELECT spectral_event_id, raw_filename, representation_type, spectral_representation_id FROM spectral_representation"):
            stem = row["raw_filename"][:-9] if row["raw_filename"].endswith(".ProcSpec") else row["raw_filename"][:-4] if row["raw_filename"].endswith(".txt") else None
            if stem:
                event_by_stem[stem] = row["spectral_event_id"]
            representation_by_event[(row["spectral_event_id"], row["representation_type"])] = row["spectral_representation_id"]
        # Numeric anomaly rows are mapped by TXT raw names; all events have a TXT representation.
        event_by_stem = {}
        for row in connection.execute("SELECT spectral_event_id, raw_filename, representation_type FROM spectral_representation WHERE representation_type IN ('txt_processed', 'procspec_archive')"):
            if row["representation_type"] == "txt_processed" and row["raw_filename"].endswith(".txt"):
                event_by_stem[row["raw_filename"][:-4]] = row["spectral_event_id"]
            elif row["representation_type"] == "procspec_archive" and row["raw_filename"].endswith(".ProcSpec"):
                event_by_stem[row["raw_filename"][:-9]] = row["spectral_event_id"]
        insert_acquisition(connection, root, event_by_stem)
        insert_legacy_records(connection, root)
        insert_candidate_crosswalk(connection, root, event_by_stem)
        trait_result = insert_traits(connection, root, event_by_stem, representation_by_event)
        connection.commit()
        fk = connection.execute("PRAGMA foreign_key_check").fetchall()
        integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
        if fk or integrity != "ok":
            raise RuntimeError(f"Integrity validation failed: foreign_keys={fk}, integrity={integrity}")
        counts = {
            "events": connection.execute("SELECT COUNT(*) FROM spectral_measurement_event").fetchone()[0],
            "representations": connection.execute("SELECT COUNT(*) FROM spectral_representation").fetchone()[0],
            "correspondences": connection.execute("SELECT COUNT(*) FROM spectral_file_correspondence").fetchone()[0],
            "storage_objects": connection.execute("SELECT COUNT(*) FROM spectral_storage_object").fetchone()[0],
            "acquisition": connection.execute("SELECT COUNT(*) FROM spectral_acquisition_order").fetchone()[0],
            "zero_annotations": connection.execute("SELECT COUNT(*) FROM spectral_qc_annotation").fetchone()[0],
            "groups": connection.execute("SELECT COUNT(*) FROM spectral_candidate_group WHERE group_stem_raw NOT LIKE '__unmatched__:%'").fetchone()[0],
            "targets": connection.execute("SELECT COUNT(DISTINCT metadata_target_raw) FROM spectral_metadata_candidate_linkage WHERE evidence_tier <> 'unmatched'").fetchone()[0],
            "trait_observations": connection.execute("SELECT COUNT(*) FROM spectral_trait_observation").fetchone()[0],
        }
        if counts != EXPECTED:
            raise RuntimeError(f"Count reconciliation failed: {counts} != {EXPECTED}")
        return {"working_database": str(working), "backup": str(backup), "staging": str(staging), "working_sha256": sha256(working), "backup_sha256": sha256(backup), "staging_sha256": sha256(staging), "counts": counts, "trait_result": trait_result, "foreign_key_check": len(fk), "integrity_check": integrity, "verified_linkages": connection.execute("SELECT COUNT(*) FROM v_verified_spectral_biological_relationships").fetchone()[0]}
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--project-root", type=Path, default=PROJECT_ROOT)
    parser.add_argument("--working-database", type=Path, default=Path("database/distichus_prototype.sqlite"))
    parser.add_argument("--backup", type=Path, default=Path("data/derived/database/stage_8a/working_database_backup.sqlite"))
    parser.add_argument("--staging", type=Path, default=Path("data/derived/database/stage_8a/integrated_staging.sqlite"))
    parser.add_argument("--report", type=Path, default=Path("data/derived/database/stage_8a/integration_validation_report.json"))
    args = parser.parse_args()
    result = build(args)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
