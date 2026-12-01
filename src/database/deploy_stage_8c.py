#!/usr/bin/env python3
"""Controlled Stage 8C deployment with automatic rollback on validation failure."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
from pathlib import Path

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from src.spectral.retrieve_spectrum import open_connection, retrieve_by_raw_filename


EXPECTED = {
    "spectral_measurement_event": 1563,
    "spectral_representation": 9378,
    "spectral_file_correspondence": 6252,
    "spectral_storage_object": 1563,
    "spectral_acquisition_order": 1563,
    "spectral_qc_annotation": 387,
    "spectral_candidate_group": 523,
    "spectral_trait_observation": 4689,
    "spectral_trait_value": 56268,
    "spectral_sample_linkage": 0,
}


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def check_database(path: Path, root: Path) -> dict:
    connection = open_connection(path)
    try:
        counts = {
            table: connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            for table in EXPECTED
        }
        integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
        foreign_keys = connection.execute("PRAGMA foreign_key_check").fetchall()
        retrievals = []
        for raw in ("E001_1.ProcSpec", "PP090_1.ProcSpec", "E059_1.ProcSpec", "P070_2.ProcSpec", "P125_1.ProcSpec"):
            result = retrieve_by_raw_filename(connection, root, raw)
            event_id = result["event"]["spectral_event_id"]
            retrievals.append({
                "raw_filename": raw,
                "event_id": event_id,
                "array_shape": list(result["reflection"].shape),
                "array_dtype": str(result["reflection"].dtype),
                "clr_bins": len(result["clr"]["values"]),
                "trait_rows": connection.execute("SELECT COUNT(*) FROM v_spectral_event_traits WHERE spectral_event_id=?", (event_id,)).fetchone()[0],
                "biological_linkages": len(result["biological_sample_linkages"]),
            })
        query_counts = {
            "candidate_site_count": connection.execute("SELECT COUNT(*) FROM v_spectral_candidate_coverage_by_site").fetchone()[0],
            "unmatched_metadata_count": connection.execute("SELECT COUNT(*) FROM v_metadata_without_spectral_candidates").fetchone()[0],
            "unresolved_workbook_conflict_count": connection.execute("SELECT COUNT(*) FROM field_conflict WHERE resolution_status='unresolved'").fetchone()[0],
            "verified_linkage_count": connection.execute("SELECT COUNT(*) FROM v_verified_spectral_biological_relationships").fetchone()[0],
        }
        return {
            "schema_user_version": connection.execute("PRAGMA user_version").fetchone()[0],
            "integrity_check": integrity,
            "foreign_key_error_count": len(foreign_keys),
            "counts": counts,
            "counts_match": counts == EXPECTED,
            "retrievals": retrievals,
            "query_counts": query_counts,
        }
    finally:
        connection.close()


def deploy(args):
    root = args.project_root.resolve()
    candidate = args.candidate.resolve()
    working = args.working.resolve()
    manifest_path = args.manifest.resolve()
    output = args.output_dir.resolve()
    output.mkdir(parents=True, exist_ok=True)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    candidate_hash = sha256(candidate)
    working_hash_before = sha256(working)
    if candidate_hash != manifest["stage_8b_sha256"]:
        raise RuntimeError("Candidate checksum does not match Stage 8B validation manifest")
    if working_hash_before != manifest["working_database_sha256"]:
        raise RuntimeError("Working database changed since Stage 8B validation")
    lock_files = [Path(str(working) + suffix) for suffix in ("-wal", "-journal")] + [Path(str(candidate) + suffix) for suffix in ("-wal", "-journal")]
    existing_lock_files = [str(path) for path in lock_files if path.exists()]
    if existing_lock_files:
        raise RuntimeError(f"SQLite WAL/journal files present; deployment stopped: {existing_lock_files}")
    preflight = check_database(candidate, root)
    if preflight["schema_user_version"] != 9 or preflight["integrity_check"] != "ok" or preflight["foreign_key_error_count"] or not preflight["counts_match"]:
        raise RuntimeError(f"Candidate preflight failed: {preflight}")
    recovery = output / "original_working_database.sqlite"
    if recovery.exists():
        raise FileExistsError(f"Refusing to overwrite recovery copy: {recovery}")
    shutil.copy2(working, recovery)
    recovery_hash = sha256(recovery)
    if recovery_hash != working_hash_before:
        raise RuntimeError("Exact recovery copy checksum mismatch")
    temp_working = working.with_name(working.name + ".stage8c.tmp")
    deployed = False
    try:
        if temp_working.exists():
            raise FileExistsError(f"Temporary deployment path already exists: {temp_working}")
        shutil.copy2(candidate, temp_working)
        with temp_working.open("rb") as handle:
            os.fsync(handle.fileno())
        os.replace(temp_working, working)
        deployed = True
        post = check_database(working, root)
        if post["schema_user_version"] != 9 or post["integrity_check"] != "ok" or post["foreign_key_error_count"] or not post["counts_match"]:
            raise RuntimeError(f"Post-deployment validation failed: {post}")
        working_hash_after = sha256(working)
        result = {
            "status": "deployed_and_validated",
            "working_database": str(working),
            "working_database_sha256": working_hash_after,
            "candidate_database": str(candidate),
            "candidate_sha256": candidate_hash,
            "stage_8a_database": str(args.stage_8a.resolve()),
            "stage_8a_sha256": sha256(args.stage_8a.resolve()),
            "original_working_recovery_copy": str(recovery),
            "original_working_recovery_sha256": recovery_hash,
            "verified_stage_8a_backup": str(args.backup.resolve()),
            "verified_stage_8a_backup_sha256": sha256(args.backup.resolve()),
            "preflight": preflight,
            "post_deployment": post,
            "rollback_procedure": "Restore original_working_database.sqlite over the working path atomically, then rerun Stage 8B validation.",
            "historical_sources_modified": False,
            "biological_linkages_promoted": False,
            "anatomical_regions_assigned": False,
            "biological_usability_classified": False,
        }
        (output / "stage_8c_deployment_manifest.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
        report = [
            "# Stage 8C controlled deployment report",
            "",
            "Deployment completed atomically after checksum, integrity, foreign-key, count, and retrieval preflight checks.",
            "",
            f"- Working database: `{working}`",
            f"- Working database SHA-256: `{working_hash_after}`",
            f"- Schema version: **{post['schema_user_version']}**",
            f"- Integrity check: **{post['integrity_check']}**",
            f"- Foreign-key errors: **{post['foreign_key_error_count']}**",
            f"- Reconciliation counts: **{'PASS' if post['counts_match'] else 'FAIL'}**",
            f"- Verified biological linkages: **{post['query_counts']['verified_linkage_count']}**",
            "",
            "Recovery artifacts were preserved at the Stage 8A staging database, verified Stage 8A backup, Stage 8B deployment candidate, and exact pre-deployment working-database copy paths recorded in the manifest.",
            "",
            "No historical sources, candidate statuses, anatomical assignments, or biological usability classifications were changed.",
        ]
        (output / "stage_8c_deployment_report.md").write_text("\n".join(report) + "\n", encoding="utf-8")
        return result
    except Exception as error:
        if deployed:
            rollback_temp = working.with_name(working.name + ".stage8c.rollback.tmp")
            shutil.copy2(recovery, rollback_temp)
            os.replace(rollback_temp, working)
        failure = {"status": "failed_and_rolled_back", "error": str(error), "working_database_sha256_after_recovery": sha256(working), "recovery_sha256": recovery_hash, "rollback_performed": deployed}
        (output / "stage_8c_deployment_failure.json").write_text(json.dumps(failure, indent=2) + "\n", encoding="utf-8")
        raise


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--project-root", type=Path, default=Path.cwd())
    parser.add_argument("--candidate", type=Path, default=Path("data/derived/database/stage_8b/deployment_candidate.sqlite"))
    parser.add_argument("--working", type=Path, default=Path("database/distichus_prototype.sqlite"))
    parser.add_argument("--manifest", type=Path, default=Path("data/derived/database/stage_8b/stage_8b_final_validation.json"))
    parser.add_argument("--stage-8a", type=Path, default=Path("data/derived/database/stage_8a/integrated_staging.sqlite"))
    parser.add_argument("--backup", type=Path, default=Path("data/derived/database/stage_8a/working_database_backup.sqlite"))
    parser.add_argument("--output-dir", type=Path, default=Path("data/derived/database/stage_8c"))
    args = parser.parse_args()
    print(json.dumps(deploy(args), indent=2))


if __name__ == "__main__":
    main()
