#!/usr/bin/env python3
"""Synthetic retrieval tests using invented spectral records and values."""

from __future__ import annotations

import hashlib
import sys
import tempfile
from pathlib import Path

import numpy as np
from openpyxl import Workbook

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT))

from src.spectral.retrieve_spectrum import (  # noqa: E402
    AmbiguousQueryError,
    UnmatchedQueryError,
    open_connection,
    retrieve_by_raw_filename,
    retrieve_by_representation_id,
)


SCHEMA = PROJECT_ROOT / "src/database/schema.sql"


def source_file(connection, root: Path, relative: str, file_type: str) -> int:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        path.write_bytes(relative.encode())
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    return connection.execute(
        """
        INSERT INTO source_file
            (relative_path, filename, file_type, size_bytes, sha256,
             source_category, inventory_source)
        VALUES (?, ?, ?, ?, ?, 'synthetic', 'synthetic_fixture')
        """,
        (relative, path.name, file_type, path.stat().st_size, digest),
    ).lastrowid


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="distichus_retrieval_") as directory:
        root = Path(directory)
        database = root / "synthetic.sqlite"
        connection = open_connection(database)
        connection.executescript(SCHEMA.read_text(encoding="utf-8"))

        npz_path = root / "derived/SYNTH_01.npz"
        npz_path.parent.mkdir(parents=True)
        wavelength = np.asarray([300.0, 304.0], dtype=np.float64)
        reflection = np.asarray([-12.5, 8.25], dtype=np.float64)
        np.savez_compressed(npz_path, wavelength=wavelength, reflection=reflection)
        clr_path = root / "source/synthetic.clr"
        clr_path.parent.mkdir(parents=True)
        header = ["Date:", "Time:", "File Name:\tSYNTH_01", "Folder:", "File No.:\tsynthetic"]
        bins = [f"{300 + index * 4}\t{0.0 if index == 0 else float(index)}" for index in range(101)]
        clr_path.write_text("\n".join(header + bins) + "\n", encoding="utf-8")
        workbook_path = root / "source/summary.xlsx"
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "Synthetic sheet"
        sheet.append(["ID"] + [300 + index * 4 for index in range(101)])
        sheet.append(["SYNTH_01"] + [0.0] * 101)
        workbook.save(workbook_path)

        npz_source = source_file(connection, root, "derived/SYNTH_01.npz", "npz")
        clr_source = source_file(connection, root, "source/synthetic.clr", "clr")
        workbook_source = source_file(connection, root, "source/summary.xlsx", "xlsx")
        event = connection.execute(
            "INSERT INTO spectral_measurement_event (event_status, grouping_basis, evidence_note) VALUES ('candidate', 'synthetic exact file correspondence', 'No biological identity')"
        ).lastrowid
        reflection_rep = connection.execute(
            """
            INSERT INTO spectral_representation
                (source_file_id, spectral_event_id, representation_type,
                 internal_locator, raw_filename, value_origin, verification_status)
            VALUES (?, ?, 'procspec_reflection', 'member=ps_synthetic.xml;certificate_ordinal=2',
                    'SYNTH_01.ProcSpec', 'source_observed', 'numerically_supported')
            """,
            (npz_source, event),
        ).lastrowid
        clr_rep = connection.execute(
            """
            INSERT INTO spectral_representation
                (source_file_id, spectral_event_id, representation_type,
                 internal_locator, raw_filename, value_origin, verification_status)
            VALUES (?, ?, 'clr_binned', 'synthetic.clr#header_line=3;raw_name=SYNTH_01;column_ordinal=2',
                    'synthetic.clr', 'source_observed', 'numerically_supported')
            """,
                (clr_source, event),
        ).lastrowid
        workbook_rep = connection.execute(
            """
            INSERT INTO spectral_representation
                (source_file_id, spectral_event_id, representation_type,
                 internal_locator, raw_filename, value_origin, verification_status)
            VALUES (?, ?, 'summary_workbook',
                    'worksheet=Synthetic sheet;row=2;id_cell=A2;measurement_columns=B:CX',
                    'summary.xlsx', 'source_observed', 'numerically_supported')
            """,
            (workbook_source, event),
        ).lastrowid
        connection.execute(
            """
            INSERT INTO spectral_storage_object
                (spectral_representation_id, storage_backend, relative_path,
                 sha256, format_original, dtype_original, shape_original,
                 element_count, compression_original)
            VALUES (?, 'external_npz', 'derived/SYNTH_01.npz', ?, 'npz',
                    'wavelength=float64;reflection=float64',
                    'wavelength=(2,);reflection=(2,)', 4, 'zip')
            """,
            (reflection_rep, hashlib.sha256(npz_path.read_bytes()).hexdigest()),
        )
        connection.execute(
            """
            INSERT INTO spectral_qc_annotation
                (spectral_representation_id, clr_bin_index,
                 clr_bin_start_value, clr_bin_end_value,
                 clr_wavelength_unit_descriptor, qc_category,
                 observed_value, reconstructed_value, tolerance,
                 severity, qc_status, evidence_note)
            VALUES (?, 0, 300, 304, 'nm', 'synthetic_zero_bin', 0, 0,
                    0.0005001, 'warning', 'flagged', 'Synthetic observed/reconstructed separation')
            """,
            (clr_rep,),
        )
        # A second event deliberately makes the exact shared CLR filename ambiguous.
        event2 = connection.execute(
            "INSERT INTO spectral_measurement_event (event_status, grouping_basis, evidence_note) VALUES ('candidate', 'synthetic ambiguity', 'No biological identity')"
        ).lastrowid
        connection.execute(
            """
            INSERT INTO spectral_representation
                (source_file_id, spectral_event_id, representation_type,
                 internal_locator, raw_filename, value_origin, verification_status)
            VALUES (?, ?, 'clr_binned', 'synthetic.clr#header_line=3;raw_name=SYNTH_02;column_ordinal=3',
                    'synthetic.clr', 'source_observed', 'unverified')
            """,
            (clr_source, event2),
        )
        connection.commit()

        result = retrieve_by_representation_id(connection, root, reflection_rep)
        assert result["event"]["spectral_event_id"] == event
        assert np.array_equal(result["reflection"], reflection)
        assert result["clr"]["values"].shape == (101,)
        assert len(result["clr"]["qc_annotations"]) == 1
        assert result["summary_workbook"][0]["worksheet"] == "Synthetic sheet"
        assert result["summary_workbook"][0]["row"] == 2
        assert result["summary_workbook"][0]["original_identifier"] == "SYNTH_01"
        assert result["source_files"][0]["source_file_id"] in {npz_source, clr_source, workbook_source}

        by_name = retrieve_by_raw_filename(connection, root, "SYNTH_01.ProcSpec")
        assert by_name["requested_representation_id"] == reflection_rep
        try:
            retrieve_by_raw_filename(connection, root, "synthetic.clr")
        except AmbiguousQueryError:
            pass
        else:
            raise AssertionError("Ambiguous exact filename was accepted")
        try:
            retrieve_by_raw_filename(connection, root, "SYNTH_01")
        except UnmatchedQueryError:
            pass
        else:
            raise AssertionError("Unmatched unnormalized identifier was accepted")
        try:
            retrieve_by_representation_id(connection, root, 999999)
        except UnmatchedQueryError:
            pass
        else:
            raise AssertionError("Invalid representation ID was accepted")

        with npz_path.open("ab") as handle:
            handle.write(b"corruption")
        try:
            retrieve_by_representation_id(connection, root, reflection_rep)
        except Exception as error:
            assert "checksum" in str(error).lower()
        else:
            raise AssertionError("Corrupted storage artifact was accepted")
        connection.close()

    print("synthetic_spectral_retrieval_tests: PASS")


if __name__ == "__main__":
    main()
