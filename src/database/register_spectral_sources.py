#!/usr/bin/env python3
"""Register historical spectral representations in a disposable SQLite copy.

The workflow reuses the existing ``source_file`` inventory and stores only
relational provenance. It does not write source files, create numerical
arrays, or assign biological sample identities.
"""

from __future__ import annotations

import argparse
import hashlib
import re
import sqlite3
import zipfile
from pathlib import Path
from typing import Any

from openpyxl import load_workbook


PROJECT_ROOT = Path(__file__).resolve().parents[2]
SCHEMA_PATH = Path(__file__).with_name("schema.sql")
SPECTRAL_FILE_TYPES = {"procspec", "clr", "txt", "xlsx"}
TOLERANCE = 0.0005001


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--project-root", type=Path, default=PROJECT_ROOT)
    return parser.parse_args()


def source_rows(connection: sqlite3.Connection) -> dict[str, sqlite3.Row]:
    connection.row_factory = sqlite3.Row
    rows = connection.execute(
        "SELECT * FROM source_file ORDER BY source_file_id"
    ).fetchall()
    return {row["relative_path"]: row for row in rows}


def spectral_schema_statements() -> list[str]:
    """Select only spectral DDL so an existing base database is not rebuilt."""

    statements = []
    buffer: list[str] = []
    for line in SCHEMA_PATH.read_text(encoding="utf-8").splitlines():
        if line.lstrip().startswith("--"):
            continue
        buffer.append(line)
        candidate = "\n".join(buffer)
        if not sqlite3.complete_statement(candidate):
            continue
        normalized = candidate.strip()
        buffer = []
        if not normalized:
            continue
        if any(
            normalized.startswith(prefix)
            for prefix in (
                "CREATE TABLE spectral_",
                "CREATE UNIQUE INDEX uq_spectral_",
                "CREATE INDEX idx_spectral_",
                "CREATE TRIGGER prevent_cross_representation_spectral_",
                "CREATE TRIGGER prevent_unapproved_spectral_",
            )
        ):
            statements.append(normalized)
    return statements


def ensure_spectral_schema(connection: sqlite3.Connection) -> None:
    for statement in spectral_schema_statements():
        connection.execute(statement)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def verify_source_file(path: Path, row: sqlite3.Row) -> None:
    if path.stat().st_size != row["size_bytes"]:
        raise ValueError(f"Source size differs from inventory: {path}")
    if sha256(path) != row["sha256"]:
        raise ValueError(f"Source checksum differs from inventory: {path}")


def basename_without_suffix(path: str, suffix: str) -> str:
    name = Path(path).name
    if not name.endswith(suffix):
        raise ValueError(f"Unexpected suffix for {path}; expected {suffix}")
    return name[: -len(suffix)]


def anomaly_mapping() -> dict[str, str]:
    mapping = {f"{number}_{replicate}": f"E{number}_{replicate}"
               for number in range(118, 127)
               for replicate in range(1, 4)}
    mapping["PP090_1"] = "P090_1"
    return mapping


def parse_txt_metadata(path: Path) -> dict[str, Any]:
    values: dict[str, Any] = {}
    for line in path.read_text(encoding="utf-8").splitlines()[:17]:
        if ":" not in line:
            continue
        key, raw_value = line.split(":", 1)
        value = raw_value.strip()
        values[key] = value
    def integer_after_label(label: str) -> int | None:
        value = values.get(label)
        match = re.search(r"-?\d+", value or "")
        return int(match.group()) if match else None
    def float_after_label(label: str) -> float | None:
        value = values.get(label)
        match = re.search(r"-?[0-9.]+", value or "")
        return float(match.group()) if match else None
    return {
        "user_original": values.get("User"),
        "acquisition_timestamp_original": values.get("Date"),
        "spectrometer_original": values.get("Spectrometers"),
        "integration_time_usec": float_after_label("Integration Time (usec)"),
        "spectra_averaged": integer_after_label("Spectra Averaged"),
        "boxcar_smoothing": integer_after_label("Boxcar Smoothing"),
        "dark_spectrum_present_original": values.get("Dark Spectrum Present"),
        "reference_spectrum_present_original": values.get("Reference Spectrum Present"),
        "correction_metadata_original": "\n".join(
            line for line in path.read_text(encoding="utf-8").splitlines()[:17]
            if line.startswith(("Correct ", "Strobe/"))
        ) or None,
    }


def clr_columns(path: Path) -> list[dict[str, Any]]:
    lines = path.read_text(encoding="utf-8").splitlines()
    if len(lines) < 106 or not lines[2].startswith("File Name:\t"):
        raise ValueError(f"Unexpected CLR header structure: {path}")
    names = lines[2].split("\t")[1:]
    file_numbers = lines[4].split("\t")[1:]
    wavelengths = [line.split("\t", 1)[0] for line in lines[5:106]]
    if len(names) != len(file_numbers) or len(wavelengths) != 101:
        raise ValueError(f"Unexpected CLR dimensions: {path}")
    return [
        {
            "raw_name": name,
            "file_no": file_numbers[index],
            "first_bin": wavelengths[0],
            "last_bin": wavelengths[-1],
            "column_ordinal": index + 2,
        }
        for index, name in enumerate(names)
        if name != ""
    ]


def workbook_rows(path: Path) -> list[dict[str, Any]]:
    workbook = load_workbook(path, read_only=True, data_only=False)
    rows: list[dict[str, Any]] = []
    for worksheet in workbook.worksheets:
        header = next(worksheet.iter_rows(min_row=1, max_row=1, values_only=True))
        if not header or header[0] != "ID" or len([value for value in header[1:] if value is not None]) != 101:
            raise ValueError(f"Unexpected summary workbook header: {worksheet.title}")
        for row_number, row in enumerate(worksheet.iter_rows(min_row=2, values_only=True), start=2):
            identifier = row[0] if row else None
            if identifier in (None, ""):
                continue
            rows.append(
                {
                    "worksheet": worksheet.title,
                    "row_number": row_number,
                    "raw_name": str(identifier),
                }
            )
    return rows


def insert_name_observation(connection: sqlite3.Connection, representation_id: int, raw_name: str) -> None:
    stem = raw_name
    extension = None
    if raw_name.endswith(".txt"):
        stem, extension = raw_name[:-4], ".txt"
    prefix, separator, suffix = stem.rpartition("_")
    connection.execute(
        """
        INSERT INTO spectral_name_observation
            (spectral_representation_id, raw_name, raw_extension,
             observed_prefix, observed_suffix, naming_pattern)
        VALUES (?, ?, ?, ?, ?, 'historical_name_observation')
        """,
        (representation_id, raw_name, extension, prefix if separator else None,
         suffix if separator else None),
    )


def insert_representation(
    connection: sqlite3.Connection,
    source_file_id: int,
    event_id: int | None,
    representation_type: str,
    locator: str,
    raw_filename: str,
    verification_status: str,
    notes: str,
) -> int:
    representation_id = connection.execute(
        """
        INSERT INTO spectral_representation
            (source_file_id, spectral_event_id, representation_type,
             internal_locator, raw_filename, value_origin, verification_status,
             representation_notes)
        VALUES (?, ?, ?, ?, ?, 'source_observed', ?, ?)
        """,
        (source_file_id, event_id, representation_type, locator, raw_filename,
         verification_status, notes),
    ).lastrowid
    assert representation_id is not None
    insert_name_observation(connection, representation_id, raw_filename if representation_type != "summary_workbook" else notes.split("raw_name=", 1)[1])
    return representation_id


def insert_correspondence(
    connection: sqlite3.Connection,
    left_id: int,
    right_id: int,
    relationship_type: str,
    method: str,
    matching: int,
    nonmatching: int,
    status: str,
    note: str,
) -> None:
    connection.execute(
        """
        INSERT INTO spectral_file_correspondence
            (left_representation_id, right_representation_id,
             relationship_type, comparison_method, tolerance,
             matching_cell_count, nonmatching_cell_count,
             correspondence_status, evidence_note)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (min(left_id, right_id), max(left_id, right_id), relationship_type,
         method, TOLERANCE, matching, nonmatching, status, note),
    )


def register(project_root: Path, connection: sqlite3.Connection) -> dict[str, int]:
    rows = source_rows(connection)
    procspec = {
        basename_without_suffix(path, ".ProcSpec"): row
        for path, row in rows.items()
        if row["file_type"] == "procspec"
    }
    txt = {
        basename_without_suffix(path, ".txt"): row
        for path, row in rows.items()
        if row["file_type"] == "txt"
        and path.startswith("Tab_delim_conversions/")
        and "/" not in path[len("Tab_delim_conversions/"):]
    }
    clr = [row for path, row in rows.items() if row["file_type"] == "clr"]
    workbook_path = "Tab_delim_conversions/CLR_5 Sept 11/Distichus spec summary.xlsx"
    summary = rows.get(workbook_path)
    if summary is None:
        raise ValueError("Summary workbook is absent from source_file inventory")
    if len(procspec) != 1563 or len(txt) != 1563 or len(clr) != 7:
        raise ValueError(f"Unexpected source counts: procspec={len(procspec)}, txt={len(txt)}, clr={len(clr)}")

    for path, row in rows.items():
        if row["file_type"] in SPECTRAL_FILE_TYPES and (
            row["source_category"] == "historical_processed_product"
        ):
            verify_source_file(project_root / path, row)

    anomaly = anomaly_mapping()
    proc_for_txt: dict[str, tuple[str, sqlite3.Row, str]] = {}
    for proc_stem, proc_row in procspec.items():
        if proc_stem in txt:
            proc_for_txt[proc_stem] = (proc_stem, proc_row, "exact_stem")
        elif proc_stem in anomaly and anomaly[proc_stem] in txt:
            proc_for_txt[anomaly[proc_stem]] = (proc_stem, proc_row, "name_anomaly")
        else:
            raise ValueError(f"No supported text correspondence for {proc_stem}")
    if len(proc_for_txt) != 1563:
        raise ValueError("ProcSpec-to-text mapping is not one-to-one")

    event_by_stem: dict[str, int] = {}
    representation_by_stem: dict[str, dict[str, int]] = {}
    counts = {"events": 0, "representations": 0, "correspondences": 0, "processing_steps": 0, "acquisition": 0, "names": 0}
    for stem in sorted(txt):
        proc_stem, proc_row, mapping_kind = proc_for_txt[stem]
        txt_row = txt[stem]
        event_status = "candidate" if mapping_kind == "name_anomaly" else "reviewed"
        event_id = connection.execute(
            """
            INSERT INTO spectral_measurement_event
                (event_status, grouping_basis, evidence_note)
            VALUES (?, ?, ?)
            """,
            (
                event_status,
                "Validated file-level numerical correspondence; biological identity not asserted.",
                f"{mapping_kind} ProcSpec/text mapping: {proc_stem} -> {stem}; historical name retained.",
            ),
        ).lastrowid
        assert event_id is not None
        event_by_stem[stem] = event_id
        counts["events"] += 1

        archive_path = project_root / proc_row["relative_path"]
        with zipfile.ZipFile(archive_path) as archive:
            xml_members = [name for name in archive.namelist() if name.endswith(".xml") and name.startswith("ps_")]
        if len(xml_members) != 1:
            raise ValueError(f"Expected one ps_ XML member: {archive_path}")
        archive_id = insert_representation(
            connection, proc_row["source_file_id"], event_id, "procspec_archive",
            "archive_container", proc_row["filename"], "reviewed",
            "Historical archive container; no biological identity asserted.",
        )
        reflection_id = insert_representation(
            connection, proc_row["source_file_id"], event_id, "procspec_reflection",
            f"member={xml_members[0]}#processedPixels[reflection];length=3648",
            proc_row["filename"], "numerically_supported",
            "Direct processed reflection-array locator; wavelength and unit descriptors remain source-defined.",
        )
        txt_path = project_root / txt_row["relative_path"]
        txt_id = insert_representation(
            connection, txt_row["source_file_id"], event_id, "txt_processed",
            "body#processed_data_start_line=18;numeric_row_count=3648",
            txt_row["filename"], "numerically_supported",
            "Tab-delimited array corresponds to the ProcSpec reflection array within export rounding.",
        )
        metadata = parse_txt_metadata(txt_path)
        connection.execute(
            """
            INSERT INTO spectral_acquisition_metadata
                (spectral_representation_id, user_original,
                 acquisition_timestamp_original, spectrometer_original,
                 integration_time_usec, spectra_averaged, boxcar_smoothing,
                 dark_spectrum_present_original,
                 reference_spectrum_present_original, correction_metadata_original)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (txt_id, metadata["user_original"], metadata["acquisition_timestamp_original"],
             metadata["spectrometer_original"], metadata["integration_time_usec"],
             metadata["spectra_averaged"], metadata["boxcar_smoothing"],
             metadata["dark_spectrum_present_original"],
             metadata["reference_spectrum_present_original"], metadata["correction_metadata_original"]),
        )
        counts["acquisition"] += 1
        representation_by_stem[stem] = {"archive": archive_id, "reflection": reflection_id, "txt": txt_id}
        counts["representations"] += 3
        counts["names"] += 3
        status = "candidate" if mapping_kind == "name_anomaly" else "numerically_supported"
        relationship = "name_anomaly_candidate" if mapping_kind == "name_anomaly" else "rounded_export_candidate"
        insert_correspondence(
            connection, reflection_id, txt_id, relationship,
            "full_array_comparison_established_checkpoint_5C",
            3648, 0, status,
            f"ProcSpec reflection -> txt; {mapping_kind}; numerical correspondence only; raw names preserved.",
        )
        counts["correspondences"] += 1

    clr_by_stem: dict[str, int] = {}
    for clr_row in sorted(clr, key=lambda row: row["relative_path"]):
        clr_path = project_root / clr_row["relative_path"]
        for column in clr_columns(clr_path):
            raw_name = column["raw_name"]
            stem = raw_name[:-4] if raw_name.endswith(".txt") else raw_name
            if stem not in event_by_stem:
                raise ValueError(f"CLR column has no registered text event: {raw_name}")
            if stem in clr_by_stem:
                raise ValueError(f"Duplicate CLR event column: {raw_name}")
            clr_id = insert_representation(
                connection, clr_row["source_file_id"], event_by_stem[stem], "clr_binned",
                f"{clr_row['filename']}#header_line=3;column_ordinal={column['column_ordinal']};raw_name={raw_name};file_no={column['file_no']};data_lines=6-106",
                clr_row["filename"], "numerically_supported",
                f"Historical CLR column; raw_name={raw_name}; no identifier normalization.",
            )
            clr_by_stem[stem] = clr_id
            counts["representations"] += 1
            counts["names"] += 1
            txt_id = representation_by_stem[stem]["txt"]
            insert_correspondence(
                connection, txt_id, clr_id, "binned_derivation",
                "max_zero_mean_4nm_reconstruction_established_checkpoint_5D",
                101, 0, "numerically_supported",
                "txt -> CLR numerical reconstruction; historical processing implementation not proven.",
            )
            connection.execute(
                """
                INSERT INTO spectral_processing_step
                    (parent_representation_id, child_representation_id,
                     processing_method, formula_original, interpretation_status,
                     evidence_note)
                VALUES (?, ?, 'max_zero_mean_4nm_reconstruction',
                        'max(0, mean(parent values within each 4 nm bin))',
                        'reconstructed', ?)
                """,
                (txt_id, clr_id, "Numerically reconstructed from Checkpoints 5C-5D; historical method unresolved."),
            )
            counts["correspondences"] += 1
            counts["processing_steps"] += 1
    if len(clr_by_stem) != 1563:
        raise ValueError(f"Expected 1563 CLR columns, found {len(clr_by_stem)}")

    workbook_path_obj = project_root / workbook_path
    summary_rows = workbook_rows(workbook_path_obj)
    if len(summary_rows) != 3126:
        raise ValueError(f"Expected 3126 workbook rows, found {len(summary_rows)}")
    workbook_occurrences: dict[str, int] = {}
    for item in summary_rows:
        stem = item["raw_name"]
        if stem not in event_by_stem or stem not in clr_by_stem:
            raise ValueError(f"Workbook row has no registered CLR event: {stem}")
        workbook_occurrences[stem] = workbook_occurrences.get(stem, 0) + 1
        workbook_id = insert_representation(
            connection, summary["source_file_id"], event_by_stem[stem], "summary_workbook",
            f"worksheet={item['worksheet']};row={item['row_number']};id_cell=A{item['row_number']};measurement_columns=B:CX",
            summary["filename"], "numerically_supported",
            f"summary_workbook_row;raw_name={stem}",
        )
        counts["representations"] += 1
        counts["names"] += 1
        insert_correspondence(
            connection, clr_by_stem[stem], workbook_id, "summary_reproduction",
            "101_cell_comparison_established_checkpoint_5C",
            101, 0, "numerically_supported",
            f"CLR -> summary workbook row; worksheet={item['worksheet']}; row={item['row_number']}; raw name preserved.",
        )
        counts["correspondences"] += 1
    if set(workbook_occurrences.values()) != {2} or len(workbook_occurrences) != 1563:
        raise ValueError("Workbook occurrences are not exactly two per registered event")

    return counts


def main() -> None:
    args = parse_args()
    project_root = args.project_root.resolve()
    connection = sqlite3.connect(args.database)
    connection.execute("PRAGMA foreign_keys = ON")
    ensure_spectral_schema(connection)
    counts = register(project_root, connection)
    connection.commit()
    if connection.execute("PRAGMA foreign_key_check").fetchall():
        raise RuntimeError("Foreign-key validation failed")
    if connection.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
        raise RuntimeError("SQLite integrity check failed")
    for key, value in counts.items():
        print(f"{key}={value}")
    print("spectral_source_registration: PASS")
    connection.close()


if __name__ == "__main__":
    main()
