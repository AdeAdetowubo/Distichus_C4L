#!/usr/bin/env python3
"""Synthetic SQLite tests for identity, provenance, and unresolved statuses."""

from __future__ import annotations

import sqlite3
import sys
import tempfile
import hashlib
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT / "src/database"))

from build_prototype import build_database  # noqa: E402


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="distichus_db_test_") as directory:
        directory_path = Path(directory)
        path = Path(directory) / "synthetic.sqlite"
        connection = sqlite3.connect(path)
        connection.executescript((PROJECT_ROOT / "src/database/schema.sql").read_text())
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute(
            "INSERT INTO source_file (relative_path, filename, file_type, size_bytes, sha256, source_category, inventory_source) VALUES (?, ?, ?, ?, ?, ?, ?)",
            ("synthetic/a.xlsx", "a.xlsx", "xlsx", 1, "a" * 64, "synthetic", "test"),
        )
        source_file_id = connection.execute("SELECT source_file_id FROM source_file").fetchone()[0]
        record_id = connection.execute(
            "INSERT INTO source_record (source_file_id, worksheet, source_row) VALUES (?, ?, ?)",
            (source_file_id, "Library_info", 3),
        ).lastrowid
        second_record_id = connection.execute(
            "INSERT INTO source_record (source_file_id, worksheet, source_row) VALUES (?, ?, ?)",
            (source_file_id, "Library_info", 4),
        ).lastrowid
        field_id = connection.execute(
            "INSERT INTO source_field_value (source_record_id, column_name, column_ordinal, raw_value, value_state) VALUES (?, ?, ?, ?, ?)",
            (record_id, "Tissued?", 12, "NA", "literal_NA"),
        ).lastrowid
        identifier_field_id = connection.execute(
            "INSERT INTO source_field_value (source_record_id, column_name, column_ordinal, raw_value, value_state) VALUES (?, ?, ?, ?, ?)",
            (record_id, "Lizard ID", 2, "NA", "literal_NA"),
        ).lastrowid
        second_field_id = connection.execute(
            "INSERT INTO source_field_value (source_record_id, column_name, column_ordinal, raw_value, value_state) VALUES (?, ?, ?, ?, ?)",
            (second_record_id, "Lizard ID", 2, "SYN001", "observed"),
        ).lastrowid
        connection.execute(
            "INSERT INTO status_observation (source_record_id, source_field_value_id, status_domain, original_value) VALUES (?, ?, ?, ?)",
            (record_id, field_id, "tissue", "NA"),
        )
        candidate_id = connection.execute(
            "INSERT INTO biological_sample (identity_status, grouping_basis) VALUES (?, ?)",
            ("unresolved_phantom", "synthetic unresolved identity"),
        ).lastrowid
        connection.execute(
            "INSERT INTO identifier_observation (source_record_id, source_field_value_id, biological_sample_id, identifier_type, original_value, mapping_status, evidence_note) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (record_id, identifier_field_id, candidate_id, "Lizard ID", "NA", "unresolved", "synthetic literal NA"),
        )
        # The same source identifier can appear in more than one source record;
        # the schema preserves both observations rather than merging them.
        connection.execute(
            "INSERT INTO identifier_observation (source_record_id, source_field_value_id, biological_sample_id, identifier_type, original_value, mapping_status, evidence_note) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (second_record_id, second_field_id, candidate_id, "Lizard ID", "NA", "unresolved", "synthetic duplicate identifier"),
        )
        connection.execute(
            "INSERT INTO identity_assertion (source_record_a_id, source_record_b_id, biological_sample_id, assertion_type, assertion_status, evidence_note) VALUES (?, ?, ?, ?, ?, ?)",
            (record_id, second_record_id, candidate_id, "synthetic_match", "unresolved", "synthetic evidence is insufficient"),
        )
        connection.execute(
            "INSERT INTO field_conflict (worksheet, source_record_a_id, source_record_b_id, column_name, value_a, value_a_state, value_b, value_b_state, conflict_type, source_file_a, source_file_b, alignment_method) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("Library_info", record_id, second_record_id, "PCR-2 Index ID", "A", "observed", "B", "observed", "sequencing_library_index_difference", "synthetic/a.xlsx", "synthetic/a.xlsx", "synthetic_test"),
        )
        verified_id = connection.execute(
            "INSERT INTO biological_sample (identity_status, grouping_basis, review_status) VALUES (?, ?, ?)",
            ("verified", "synthetic independent evidence", "approved"),
        ).lastrowid
        connection.commit()
        assert connection.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert connection.execute("SELECT COUNT(*) FROM status_observation WHERE original_value='NA'").fetchone()[0] == 1
        assert connection.execute("SELECT COUNT(*) FROM identifier_observation WHERE original_value='NA'").fetchone()[0] == 2
        assert connection.execute("SELECT COUNT(*) FROM identity_assertion WHERE assertion_status='unresolved'").fetchone()[0] == 1
        assert connection.execute("SELECT COUNT(*) FROM field_conflict WHERE resolution_status='unresolved'").fetchone()[0] == 1
        assert connection.execute(
            "SELECT biological_sample_id FROM verified_biological_samples"
        ).fetchall() == [(verified_id,)]
        assert candidate_id not in {
            row[0] for row in connection.execute(
                "SELECT biological_sample_id FROM verified_biological_samples"
            )
        }
        try:
            connection.execute(
                "INSERT INTO status_observation (source_record_id, source_field_value_id, status_domain) VALUES (?, ?, ?)",
                (999, 999, "tissue"),
            )
        except sqlite3.IntegrityError:
            pass
        else:
            raise AssertionError("Foreign-key violation was not rejected")
        connection.close()

        # A failed rebuild must leave an existing generated database unchanged.
        existing = directory_path / "existing.sqlite"
        existing.write_bytes(b"existing-generated-database")
        before = hashlib.sha256(existing.read_bytes()).hexdigest()
        try:
            build_database(
                existing,
                directory_path / "missing_inventory.tsv",
                directory_path / "missing_checksums.tsv",
                directory_path / "missing_qc.tsv",
                directory_path / "missing_conflicts.tsv",
            )
        except (FileNotFoundError, sqlite3.Error, ValueError):
            pass
        else:
            raise AssertionError("Simulated failed rebuild unexpectedly succeeded")
        assert hashlib.sha256(existing.read_bytes()).hexdigest() == before
        assert not list(directory_path.glob(".existing.sqlite.*.tmp"))
    print("synthetic_database_tests: PASS")


if __name__ == "__main__":
    main()
