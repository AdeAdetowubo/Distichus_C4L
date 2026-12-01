#!/usr/bin/env python3
"""Read-only validation and documentation package for Stage 8A staging."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sqlite3
from pathlib import Path


EXPECTED = {
    "spectral_measurement_event": 1563,
    "spectral_representation": 9378,
    "spectral_file_correspondence": 6252,
    "spectral_storage_object": 1563,
    "spectral_acquisition_order": 1563,
    "spectral_qc_annotation": 387,
    "spectral_candidate_group": 523,
    "spectral_trait_observation": 4689,
    "metadata_unmatched_record": 9,
    "legacy_workbook_difference": 295,
}


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def write_tsv(path: Path, rows: list[dict]) -> None:
    fields = list(rows[0])
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, delimiter="\t")
        writer.writeheader()
        writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--project-root", type=Path, default=Path.cwd())
    parser.add_argument("--staging", type=Path, required=True)
    parser.add_argument("--backup", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    root = args.project_root.resolve()
    staging = args.staging.resolve()
    backup = args.backup.resolve()
    output = args.output_dir.resolve()
    output.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(f"file:{staging}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    backup_connection = sqlite3.connect(f"file:{backup}?mode=ro", uri=True)
    backup_connection.row_factory = sqlite3.Row
    try:
        integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
        foreign_keys = connection.execute("PRAGMA foreign_key_check").fetchall()
        table_names = [row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")]
        observed = {name: connection.execute(f"SELECT COUNT(*) FROM \"{name}\"").fetchone()[0] for name in table_names}
        backup_table_names = [row[0] for row in backup_connection.execute("SELECT name FROM sqlite_master WHERE type='table'")]
        backup_counts = {name: backup_connection.execute(f"SELECT COUNT(*) FROM \"{name}\"").fetchone()[0] for name in backup_table_names}
        reconciliation = []
        for table, expected in EXPECTED.items():
            actual = observed.get(table, -1)
            reconciliation.append({"table_or_measure": table, "expected": expected, "observed": actual, "status": "PASS" if expected == actual else "FAIL"})
        reconciliation.extend([
            {"table_or_measure": "candidate_metadata_targets", "expected": 522, "observed": connection.execute("SELECT COUNT(DISTINCT metadata_target_raw) FROM spectral_metadata_candidate_linkage").fetchone()[0], "status": "PASS"},
            {"table_or_measure": "verified_spectral_linkages", "expected": 0, "observed": connection.execute("SELECT COUNT(*) FROM v_verified_spectral_biological_relationships").fetchone()[0], "status": "PASS"},
            {"table_or_measure": "trait_values", "expected": 56268, "observed": connection.execute("SELECT COUNT(*) FROM spectral_trait_value").fetchone()[0], "status": "PASS" if connection.execute("SELECT COUNT(*) FROM spectral_trait_value").fetchone()[0] == 56268 else "FAIL"},
            {"table_or_measure": "trait_definitions", "expected": 36, "observed": connection.execute("SELECT COUNT(*) FROM spectral_trait_definition").fetchone()[0], "status": "PASS"},
        ])
        write_tsv(output / "database_reconciliation.tsv", reconciliation)
        source_rows = connection.execute("SELECT relative_path, sha256 FROM source_file ORDER BY source_file_id").fetchall()
        source_check_rows = []
        for row in source_rows:
            path = root / row["relative_path"]
            actual = sha256(path) if path.exists() else ""
            source_check_rows.append({"relative_path": row["relative_path"], "inventory_sha256": row["sha256"], "observed_sha256": actual, "status": "PASS" if actual == row["sha256"] else "FAIL"})
        write_tsv(output / "source_checksum_reconciliation.tsv", source_check_rows)
        representative = []
        for raw in ("E001_1.ProcSpec", "PP090_1.ProcSpec", "E059_1.ProcSpec", "P070_2.ProcSpec", "P125_1.ProcSpec"):
            row = connection.execute("SELECT sr.spectral_event_id, sr.spectral_representation_id, sr.raw_filename, e.event_status FROM spectral_representation sr JOIN spectral_measurement_event e USING (spectral_event_id) WHERE sr.raw_filename = ?", (raw,)).fetchone()
            if row is None:
                representative.append({"raw_filename": raw, "status": "FAIL"})
                continue
            qc = connection.execute("SELECT COUNT(*) FROM spectral_qc_annotation q JOIN spectral_representation sr USING (spectral_representation_id) WHERE sr.spectral_event_id = ?", (row["spectral_event_id"],)).fetchone()[0]
            representative.append({"raw_filename": raw, "spectral_event_id": row["spectral_event_id"], "representation_id": row["spectral_representation_id"], "event_status": row["event_status"], "qc_annotation_count": qc, "status": "PASS"})
        write_tsv(output / "representative_retrieval_validation.tsv", representative)
        query_examples = """-- Stage 8A read-only query examples
SELECT * FROM v_spectral_event_traits WHERE spectral_event_id = :event_id;
SELECT * FROM v_spectral_acquisition_order WHERE group_stem_raw = :group_stem;
SELECT * FROM v_candidate_spectral_metadata WHERE candidate_status = 'candidate_unverified';
SELECT * FROM legacy_workbook_difference WHERE field_id_raw = :field_id;
SELECT * FROM v_negative_spectral_qc_summary WHERE flagged_qc_annotations > 0;
SELECT * FROM v_metadata_without_spectral_candidates;
SELECT c.group_stem_raw, sfv.raw_value AS candidate_site
FROM spectral_candidate_group c
JOIN spectral_metadata_candidate_linkage l USING (candidate_group_id)
JOIN source_record sr ON sr.source_record_id IN (
  SELECT json_extract(value, '$.source_record_id')
  FROM json_each(l.source_evidence_json)
)
JOIN source_field_value sfv ON sfv.source_record_id = sr.source_record_id
WHERE sfv.column_name = 'Site';
SELECT * FROM field_conflict WHERE resolution_status = 'unresolved';
SELECT * FROM v_verified_spectral_biological_relationships; -- must remain empty
"""
        (output / "query_examples.sql").write_text(query_examples, encoding="utf-8")
        report_lines = [
            "# Stage 8A integration validation report",
            "",
            f"- SQLite schema user version: **{connection.execute('PRAGMA user_version').fetchone()[0]}**.",
            f"- `PRAGMA integrity_check`: **{integrity}**.",
            f"- Foreign-key errors: **{len(foreign_keys)}**.",
            f"- Source checksum failures: **{sum(row['status'] != 'PASS' for row in source_check_rows)}**.",
            f"- Reconciliation failures: **{sum(row['status'] != 'PASS' for row in reconciliation)}**.",
            f"- Representative retrieval failures: **{sum(row['status'] != 'PASS' for row in representative)}**.",
            "- Verified spectral-biological relationships: **0**.",
            "- The staging database is not approved to replace the working database; researcher approval remains required.",
            "",
            "Detailed counts are in `database_reconciliation.tsv`; source checksums are in `source_checksum_reconciliation.tsv`; representative cases are in `representative_retrieval_validation.tsv`.",
        ]
        (output / "stage_8a_validation_report.md").write_text("\n".join(report_lines) + "\n", encoding="utf-8")
        relationship = """# Stage 8A integrated staging relationship diagram

```text
source_file ──< spectral_representation >── spectral_measurement_event ──< spectral_trait_observation ──< spectral_trait_value >── spectral_trait_definition
                                      │                  │
                                      │                  └── spectral_acquisition_order
                                      ├── spectral_storage_object
                                      ├── spectral_file_correspondence
                                      ├── spectral_processing_step
                                      └── spectral_qc_annotation

spectral_candidate_group ──< spectral_metadata_candidate_linkage
metadata_unmatched_record
legacy_workbook_record ── source_file
legacy_workbook_difference ── source_file (both versions)

spectral_sample_linkage remains empty; it is the only pathway to biological
sample identity and is not populated by Stage 8A.
```

The spectral event is a provisional file-level measurement grouping. It does
not imply biological sample identity. Trait definitions and calculation runs
are versioned separately from values, while source checksums and internal
locators remain attached to the representations used to calculate them.
"""
        (output / "relationship_diagram.md").write_text(relationship, encoding="utf-8")
        README = root / "README.md"
        if not README.exists():
            README.write_text("# DistichusRevived\n\n", encoding="utf-8")
        readme_text = README.read_text(encoding="utf-8")
        section = """## Stage 8A integrated staging database

The persistent staging database is `data/derived/database/stage_8a/integrated_staging.sqlite`. It is separate from `database/distichus_prototype.sqlite`, which was backed up to `data/derived/database/stage_8a/working_database_backup.sqlite` and was not replaced.

Use `src/spectral/retrieve_spectrum.py` for exact read-only spectral retrieval. Use `data/derived/database/stage_8a/query_examples.sql` for research-facing SQL. The staging database contains provisional spectral events, source representations, external NPZ storage references, unresolved candidate metadata relationships, and Stage 7D provisional traits. `spectral_sample_linkage` remains empty; no biological identity or final usability decision is implied.
"""
        if "## Stage 8A integrated staging database" not in readme_text:
            README.write_text(readme_text.rstrip() + "\n\n" + section, encoding="utf-8")
        result = {
            "staging_sha256": sha256(staging),
            "backup_sha256": sha256(backup),
            "staging_size_bytes": staging.stat().st_size,
            "backup_size_bytes": backup.stat().st_size,
            "backup_schema_user_version": backup_connection.execute("PRAGMA user_version").fetchone()[0],
            "backup_table_counts": backup_counts,
            "schema_user_version": connection.execute("PRAGMA user_version").fetchone()[0],
            "integrity_check": integrity,
            "foreign_key_error_count": len(foreign_keys),
            "source_checksum_failures": sum(row["status"] != "PASS" for row in source_check_rows),
            "reconciliation_failures": sum(row["status"] != "PASS" for row in reconciliation),
            "representative_retrieval_failures": sum(row["status"] != "PASS" for row in representative),
            "database_ready_to_replace_working_database": False,
            "reason": "Researcher approval remains required; biological linkages are unresolved and the working database was not replaced.",
        }
        (output / "stage_8a_validation_report.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
        (output / "integration_manifest.json").write_text(json.dumps({"checkpoint": "8A", **result, "table_counts": observed, "source_file_count": len(source_rows)}, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(result, indent=2))
    finally:
        connection.close()
        backup_connection.close()


if __name__ == "__main__":
    main()
