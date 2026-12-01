#!/usr/bin/env python3
"""Create the separate Stage 8B deployment candidate from Stage 8A."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]


def read_tsv(path: Path):
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle, delimiter="\t"))


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def copy_database(source: Path, destination: Path):
    if destination.exists():
        raise FileExistsError(f"Refusing to overwrite Stage 8B database: {destination}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    source_connection = sqlite3.connect(f"file:{source}?mode=ro", uri=True)
    destination_connection = sqlite3.connect(destination)
    try:
        source_connection.backup(destination_connection)
        destination_connection.commit()
    finally:
        destination_connection.close()
        source_connection.close()


def apply_migration(connection: sqlite3.Connection, root: Path):
    connection.executescript((root / "database/migrations/009_stage_8b_integrity.sql").read_text(encoding="utf-8"))
    connection.execute(
        "INSERT INTO schema_migration VALUES (?, ?, ?)",
        ("009_stage_8b_integrity", datetime.now(timezone.utc).isoformat(), "Integrity, provenance, QC-summary, and research-view safeguards."),
    )


def populate_group_membership(connection: sqlite3.Connection):
    groups = {row["group_stem_raw"]: row["candidate_group_id"] for row in connection.execute("SELECT * FROM spectral_candidate_group")}
    for row in connection.execute("SELECT spectral_event_id, group_stem_raw FROM spectral_acquisition_order"):
        group_id = groups.get(row["group_stem_raw"])
        if group_id is not None:
            connection.execute("INSERT INTO spectral_candidate_group_event VALUES (?, ?)", (group_id, row["spectral_event_id"]))


def populate_candidate_evidence(connection: sqlite3.Connection):
    for row in connection.execute("SELECT candidate_linkage_id, source_evidence_json FROM spectral_metadata_candidate_linkage"):
        records = json.loads(row["source_evidence_json"])
        for record in records:
            source_record_id = record.get("source_record_id")
            if source_record_id is None:
                raise ValueError(f"Candidate linkage lacks source record: {row['candidate_linkage_id']}")
            connection.execute("INSERT INTO spectral_candidate_evidence VALUES (?, ?, 'candidate_source_record')", (row["candidate_linkage_id"], source_record_id))


def populate_qc_summary(connection: sqlite3.Connection, root: Path):
    traits = read_tsv(root / "data/derived/spectral_analysis/stage_7d/spectral_traits_measurement_level.tsv")
    event_by_raw = {}
    for row in connection.execute("SELECT spectral_event_id, raw_filename FROM spectral_representation WHERE representation_type='procspec_archive'"):
        event_by_raw[row["raw_filename"][:-9]] = row["spectral_event_id"]
    manifest_path = "data/derived/spectral_arrays/stage_6d_1b_full_run2/manifest.json"
    for row in traits:
        event_id = event_by_raw[row["procspec_stem_raw"]]
        sensitivity = [abs(float(row[key])) for key in row if key.startswith("sensitivity_") and row[key] not in ("", "nan", "NaN")]
        connection.execute(
            """INSERT INTO spectral_measurement_qc_summary
            (spectral_event_id, window_start, window_end,
             negative_observation_count, negative_proportion, minimum_value,
             maximum_value, extreme_negative_count,
             maximum_processing_sensitivity, source_manifest_path, evidence_note)
            VALUES (?, 300, 700, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (event_id, int(row["signed_window_negative_count"]), float(row["signed_window_negative_proportion"]),
             float(row["signed_window_minimum"]), float(row["signed_window_maximum"]),
             int(row["signed_window_extreme_negative_count"]), max(sensitivity) if sensitivity else 0.0,
             manifest_path, "Stage 7D measurement-level QC summary; observations preserved without usability classification."),
        )


def build(root: Path, source: Path, destination: Path):
    copy_database(source, destination)
    connection = sqlite3.connect(destination)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    try:
        apply_migration(connection, root)
        populate_group_membership(connection)
        populate_candidate_evidence(connection)
        populate_qc_summary(connection, root)
        connection.commit()
        fk = connection.execute("PRAGMA foreign_key_check").fetchall()
        integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
        if fk or integrity != "ok":
            raise RuntimeError(f"Stage 8B integrity failure: fk={fk}, integrity={integrity}")
        return {
            "stage_8a_source_sha256": sha256(source),
            "stage_8b_sha256": sha256(destination),
            "schema_user_version": connection.execute("PRAGMA user_version").fetchone()[0],
            "group_event_memberships": connection.execute("SELECT COUNT(*) FROM spectral_candidate_group_event").fetchone()[0],
            "candidate_evidence_rows": connection.execute("SELECT COUNT(*) FROM spectral_candidate_evidence").fetchone()[0],
            "qc_summary_rows": connection.execute("SELECT COUNT(*) FROM spectral_measurement_qc_summary").fetchone()[0],
            "integrity_check": integrity,
            "foreign_key_error_count": len(fk),
        }
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--project-root", type=Path, default=ROOT)
    parser.add_argument("--source", type=Path, default=Path("data/derived/database/stage_8a/integrated_staging.sqlite"))
    parser.add_argument("--destination", type=Path, default=Path("data/derived/database/stage_8b/deployment_candidate.sqlite"))
    parser.add_argument("--report", type=Path, default=Path("data/derived/database/stage_8b/build_report.json"))
    args = parser.parse_args()
    result = build(args.project_root.resolve(), args.source.resolve(), args.destination.resolve())
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
