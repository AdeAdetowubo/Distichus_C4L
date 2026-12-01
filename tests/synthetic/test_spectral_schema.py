#!/usr/bin/env python3
"""Synthetic tests for the provenance-preserving spectral schema extension.

All records, names, values, and external arrays in this test are invented.
The test creates a temporary SQLite database and never opens the project
database.
"""

from __future__ import annotations

import hashlib
import sqlite3
import tempfile
from pathlib import Path

import numpy as np


PROJECT_ROOT = Path(__file__).resolve().parents[2]
SCHEMA = PROJECT_ROOT / "src/database/schema.sql"


def expect_integrity_error(function, message: str) -> None:
    try:
        function()
    except sqlite3.IntegrityError:
        return
    raise AssertionError(message)


def insert_source_file(connection: sqlite3.Connection, relative_path: str) -> int:
    return connection.execute(
        """
        INSERT INTO source_file
            (relative_path, filename, file_type, size_bytes, sha256,
             source_category, inventory_source)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            relative_path,
            Path(relative_path).name,
            Path(relative_path).suffix.lstrip(".") or "unknown",
            123,
            hashlib.sha256(relative_path.encode()).hexdigest(),
            "synthetic",
            "synthetic_fixture",
        ),
    ).lastrowid


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="distichus_spectral_schema_") as directory:
        directory_path = Path(directory)
        array_path = directory_path / "synthetic_spectrum.npz"
        np.savez(
            array_path,
            wavelength=np.array([300.0, 304.0], dtype=np.float64),
            reflection=np.array([-2.5, 0.0], dtype=np.float64),
        )
        array_hash = hashlib.sha256(array_path.read_bytes()).hexdigest()

        connection = sqlite3.connect(directory_path / "synthetic.sqlite")
        connection.execute("PRAGMA foreign_keys = ON")
        connection.executescript(SCHEMA.read_text(encoding="utf-8"))

        procspec_file = insert_source_file(connection, "synthetic/E118_1.ProcSpec")
        txt_file = insert_source_file(connection, "synthetic/E118_1.txt")
        shared_file = insert_source_file(connection, "synthetic/synthetic_summary.xlsx")

        event_id = connection.execute(
            """
            INSERT INTO spectral_measurement_event
                (event_status, grouping_basis, evidence_note)
            VALUES ('candidate', ?, ?)
            """,
            (
                "Synthetic validated numerical correspondence only; no sample identity.",
                "Invented arrays match within a documented export tolerance.",
            ),
        ).lastrowid

        procspec_rep = connection.execute(
            """
            INSERT INTO spectral_representation
                (source_file_id, spectral_event_id, representation_type,
                 internal_locator, raw_filename, value_origin, verification_status)
            VALUES (?, ?, 'procspec_reflection', ?, ?, 'source_observed', 'numerically_supported')
            """,
            (procspec_file, event_id, "ps_0.xml#reflection", "E118_1.ProcSpec"),
        ).lastrowid
        txt_rep = connection.execute(
            """
            INSERT INTO spectral_representation
                (source_file_id, spectral_event_id, representation_type,
                 internal_locator, raw_filename, value_origin, verification_status)
            VALUES (?, ?, 'txt_processed', NULL, ?, 'source_observed', 'numerically_supported')
            """,
            (txt_file, event_id, "E118_1.txt"),
        ).lastrowid

        # A shared CLR/workbook file can contain multiple independently located
        # spectra. Internal locators distinguish them without changing the file.
        clr_rep = connection.execute(
            """
            INSERT INTO spectral_representation
                (source_file_id, representation_type, internal_locator,
                 raw_filename, value_origin, verification_status)
            VALUES (?, 'clr_binned', ?, ?, 'source_observed', 'unverified')
            """,
            (shared_file, "clrFiles1.clr#E118_1", "synthetic_summary.xlsx"),
        ).lastrowid
        second_shared_rep = connection.execute(
            """
            INSERT INTO spectral_representation
                (source_file_id, representation_type, internal_locator,
                 raw_filename, value_origin, verification_status)
            VALUES (?, 'clr_binned', ?, ?, 'source_observed', 'unverified')
            """,
            (shared_file, "clrFiles1.clr#E118_2", "synthetic_summary.xlsx"),
        ).lastrowid

        # NULL internal locators are also unique per file and representation.
        null_file = insert_source_file(connection, "synthetic/null_locator.dat")
        connection.execute(
            """
            INSERT INTO spectral_representation
                (source_file_id, representation_type, raw_filename,
                 value_origin, verification_status)
            VALUES (?, 'txt_processed', ?, 'source_observed', 'unverified')
            """,
            (null_file, "null_locator.dat"),
        )
        expect_integrity_error(
            lambda: connection.execute(
                """
                INSERT INTO spectral_representation
                    (source_file_id, representation_type, raw_filename,
                     value_origin, verification_status)
                VALUES (?, 'txt_processed', ?, 'source_observed', 'unverified')
                """,
                (null_file, "null_locator.dat"),
            ),
            "NULL internal locator duplicate was accepted",
        )
        expect_integrity_error(
            lambda: connection.execute(
                """
                INSERT INTO spectral_representation
                    (source_file_id, representation_type, internal_locator,
                     raw_filename, value_origin, verification_status)
                VALUES (?, 'clr_binned', ?, ?, 'source_observed', 'unverified')
                """,
                (shared_file, "clrFiles1.clr#E118_1", "duplicate"),
            ),
            "Duplicate non-NULL internal locator was accepted",
        )

        connection.execute(
            """
            INSERT INTO spectral_file_correspondence
                (left_representation_id, right_representation_id,
                 relationship_type, comparison_method, tolerance,
                 matching_cell_count, nonmatching_cell_count,
                 correspondence_status, evidence_note)
            VALUES (?, ?, 'rounded_export_candidate', 'synthetic_array_compare',
                    0.0005001, 2, 0, 'numerically_supported', ?)
            """,
            (
                min(procspec_rep, txt_rep),
                max(procspec_rep, txt_rep),
                "Synthetic numerical correspondence; not biological identity.",
            ),
        )

        # Processing lineage is separate from file correspondence.
        connection.execute(
            """
            INSERT INTO spectral_processing_step
                (parent_representation_id, child_representation_id,
                 processing_method, formula_original, interpretation_status,
                 evidence_note)
            VALUES (?, ?, 'max_zero_bin_reconstruction',
                    'max(0, mean(parent values in 4-unit bin))',
                    'reconstructed', ?)
            """,
            (txt_rep, clr_rep, "Synthetic reconstruction; historical method unresolved."),
        )
        expect_integrity_error(
            lambda: connection.execute(
                """
                INSERT INTO spectral_processing_step
                    (parent_representation_id, child_representation_id,
                     processing_method, interpretation_status, evidence_note)
                VALUES (?, ?, 'max_zero_bin_reconstruction', 'reconstructed', ?)
                """,
                (txt_rep, clr_rep, "duplicate lineage"),
            ),
            "Duplicate processing lineage was accepted",
        )

        storage_id = connection.execute(
            """
            INSERT INTO spectral_storage_object
                (spectral_representation_id, storage_backend, relative_path,
                 sha256, format_original, dtype_original, shape_original,
                 element_count, compression_original)
            VALUES (?, 'external_npz', ?, ?, 'npz', 'float64', '[2]', 2, 'zip')
            """,
            (procspec_rep, "synthetic_spectrum.npz", array_hash),
        ).lastrowid
        assert storage_id is not None

        measurement_id = connection.execute(
            """
            INSERT INTO spectral_measurement
                (spectral_representation_id, wavelength_index,
                 wavelength_value, wavelength_unit_descriptor,
                 measurement_value, measurement_unit_descriptor,
                 value_origin, source_locator)
            VALUES (?, 0, 300.0, 'WavelengthDescriptor', -2.5,
                    'ReflectionIntensityDescriptor', 'source_observed', ?)
            """,
            (procspec_rep, "synthetic_spectrum.npz#reflection[0]"),
        ).lastrowid
        clr_measurement_id = connection.execute(
            """
            INSERT INTO spectral_measurement
                (spectral_representation_id, wavelength_index,
                 wavelength_value, wavelength_unit_descriptor,
                 measurement_value, measurement_unit_descriptor,
                 value_origin, source_locator)
            VALUES (?, 0, 300.0, 'WavelengthDescriptor', 0.0,
                    'ReflectionIntensityDescriptor', 'source_observed', ?)
            """,
            (clr_rep, "synthetic_summary.xlsx#clrFiles1.clr#E118_1[300]"),
        ).lastrowid
        connection.execute(
            """
            INSERT INTO spectral_qc_annotation
                (spectral_representation_id, spectral_measurement_id,
                 clr_bin_index, clr_bin_start_value, clr_bin_end_value,
                 clr_wavelength_unit_descriptor,
                 qc_category, observed_value, reconstructed_value, tolerance,
                 severity, qc_status, evidence_note)
            VALUES (?, ?, 0, 300.0, 304.0, 'nm',
                    'negative_to_zero_reconstruction', -2.5, 0.0,
                    0.0005001, 'warning', 'flagged', ?)
            """,
            (
                clr_rep,
                clr_measurement_id,
                "Synthetic QC annotation; source negative value retained.",
            ),
        )
        expect_integrity_error(
            lambda: connection.execute(
                """
                INSERT INTO spectral_qc_annotation
                    (spectral_representation_id, clr_bin_index,
                     clr_bin_start_value, clr_bin_end_value,
                     clr_wavelength_unit_descriptor, qc_category,
                     severity, qc_status, evidence_note)
                VALUES (?, 0, 300.0, 304.0, 'nm',
                        'duplicate_bin', 'warning', 'flagged', ?)
                """,
                (clr_rep, "Duplicate CLR bin locator must fail"),
            ),
            "Duplicate CLR bin locator was accepted",
        )
        expect_integrity_error(
            lambda: connection.execute(
                """
                INSERT INTO spectral_qc_annotation
                    (spectral_representation_id, spectral_measurement_id,
                     qc_category, severity, qc_status, evidence_note)
                VALUES (?, ?, 'wrong_representation', 'warning', 'flagged', ?)
                """,
                (clr_rep, measurement_id, "Should fail representation guard"),
            ),
            "Cross-representation QC annotation was accepted",
        )

        # QC status and biological usability are intentionally independent.
        connection.execute(
            """
            INSERT INTO spectral_analysis_usability
                (spectral_representation_id, analysis_name,
                 usability_status, rationale)
            VALUES (?, 'synthetic_reflectance_analysis', 'requires_review', ?)
            """,
            (clr_rep, "Numerical QC exists; biological usability not approved."),
        )

        for raw_name in ("118_1", "E118_1", "P090_1", "PP090_1"):
            connection.execute(
                """
                INSERT INTO spectral_name_observation
                    (spectral_representation_id, raw_name, raw_extension,
                     observed_prefix, observed_suffix, naming_pattern)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    txt_rep,
                    raw_name,
                    ".txt",
                    raw_name.rstrip("_123")[:-1] if raw_name.endswith(("_1", "_2", "_3")) else raw_name,
                    raw_name[-1] if raw_name[-2:-1] == "_" else None,
                    "synthetic_unresolved_name_observation",
                ),
            )
        observed_names = {
            row[0]
            for row in connection.execute(
                "SELECT raw_name FROM spectral_name_observation WHERE spectral_representation_id = ?",
                (txt_rep,),
            )
        }
        assert observed_names == {"118_1", "E118_1", "P090_1", "PP090_1"}

        candidate_a = connection.execute(
            "INSERT INTO biological_sample (identity_status, grouping_basis) VALUES ('candidate_unverified', 'synthetic candidate A')"
        ).lastrowid
        candidate_b = connection.execute(
            "INSERT INTO biological_sample (identity_status, grouping_basis) VALUES ('candidate_unverified', 'synthetic candidate B')"
        ).lastrowid
        for sample_id, raw_identifier in ((candidate_a, "SYN_A"), (candidate_b, "SYN_B")):
            connection.execute(
                """
                INSERT INTO spectral_sample_linkage
                    (spectral_representation_id, biological_sample_id,
                     raw_identifier, linkage_basis, linkage_status,
                     evidence_note)
                VALUES (?, ?, ?, 'reviewed_crosswalk_candidate', 'ambiguous', ?)
                """,
                (txt_rep, sample_id, raw_identifier, "Synthetic ambiguity; approval required."),
            )
        expect_integrity_error(
            lambda: connection.execute(
                """
                INSERT INTO spectral_sample_linkage
                    (spectral_representation_id, biological_sample_id,
                     raw_identifier, linkage_basis, linkage_status,
                     review_status, evidence_note)
                VALUES (?, ?, 'SYN_A', 'filename_only', 'verified', 'approved', ?)
                """,
                (txt_rep, candidate_a, "Filename-only verification must fail"),
            ),
            "Filename-only biological verification was accepted",
        )
        expect_integrity_error(
            lambda: connection.execute(
                """
                INSERT INTO spectral_sample_linkage
                    (spectral_representation_id, biological_sample_id,
                     raw_identifier, linkage_basis, linkage_status,
                     review_status, evidence_note)
                VALUES (?, ?, 'SYN_A', 'independent_evidence', 'verified', 'approved', ?)
                """,
                (txt_rep, candidate_a, "Candidate sample is not verified"),
            ),
            "Candidate biological sample was verified",
        )

        verified = connection.execute(
            """
            INSERT INTO biological_sample
                (identity_status, grouping_basis, review_status)
            VALUES ('verified', 'synthetic independent evidence', 'approved')
            """
        ).lastrowid
        connection.execute(
            """
            INSERT INTO spectral_sample_linkage
                (spectral_representation_id, biological_sample_id,
                 raw_identifier, linkage_basis, linkage_status,
                 review_status, evidence_note)
            VALUES (?, ?, 'SYN_VERIFIED', 'independent_evidence',
                    'verified', 'approved', ?)
            """,
            (txt_rep, verified, "Synthetic approved independent evidence."),
        )

        expect_integrity_error(
            lambda: connection.execute(
                "INSERT INTO spectral_representation (source_file_id, representation_type, raw_filename, value_origin, verification_status) VALUES (99999, 'txt_processed', 'bad', 'source_observed', 'unverified')"
            ),
            "Foreign-key integrity failure was not rejected",
        )
        expect_integrity_error(
            lambda: connection.execute(
                "INSERT INTO spectral_representation (source_file_id, representation_type, raw_filename, value_origin, verification_status) VALUES (?, 'invalid_type', 'bad', 'source_observed', 'unverified')",
                (txt_file,),
            ),
            "Invalid representation status was accepted",
        )
        expect_integrity_error(
            lambda: connection.execute(
                "INSERT INTO spectral_analysis_usability (spectral_representation_id, analysis_name, usability_status, rationale) VALUES (?, 'bad', 'invalid_status', 'bad')",
                (txt_rep,),
            ),
            "Invalid usability status was accepted",
        )

        connection.commit()
        assert connection.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        assert connection.execute(
            "SELECT COUNT(*) FROM spectral_sample_linkage WHERE linkage_status = 'ambiguous'"
        ).fetchone()[0] == 2
        assert connection.execute(
            "SELECT COUNT(*) FROM spectral_analysis_usability WHERE usability_status = 'requires_review'"
        ).fetchone()[0] == 1
        connection.close()

    print("synthetic_spectral_schema_tests: PASS")


if __name__ == "__main__":
    main()
