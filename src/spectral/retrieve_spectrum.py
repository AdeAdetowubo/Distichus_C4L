#!/usr/bin/env python3
"""Retrieve registered spectral provenance, values, and QC evidence.

Queries are exact. This module never normalizes names or infers biological
identity from filenames. It expects a disposable or otherwise approved
database containing the spectral registration and storage-object rows.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sqlite3
import sys
from pathlib import Path
from typing import Any

import numpy as np
from openpyxl import load_workbook

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT))

from src.spectral.extract_procspec_arrays import read_npz  # noqa: E402


class RetrievalError(Exception):
    """Base class for exact retrieval failures."""


class UnmatchedQueryError(RetrievalError):
    """The exact requested identifier has no registered representation."""


class AmbiguousQueryError(RetrievalError):
    """The exact query spans multiple provisional measurement events."""


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _row_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    return dict(row) if row is not None else None


def _source_file(connection: sqlite3.Connection, source_file_id: int) -> dict[str, Any]:
    row = connection.execute(
        "SELECT * FROM source_file WHERE source_file_id = ?", (source_file_id,)
    ).fetchone()
    if row is None:
        raise RetrievalError(f"Missing source_file {source_file_id}")
    return dict(row)


def _parse_internal_locator(locator: str) -> dict[str, str]:
    values = {}
    for part in locator.split(";"):
        if "=" in part:
            key, value = part.split("=", 1)
            values[key] = value
    return values


def _representation_rows(connection: sqlite3.Connection, event_id: int) -> list[sqlite3.Row]:
    return connection.execute(
        """
        SELECT sr.*, sf.relative_path AS source_relative_path,
               sf.filename AS source_filename, sf.file_type,
               sf.sha256 AS source_sha256
        FROM spectral_representation AS sr
        JOIN source_file AS sf USING (source_file_id)
        WHERE sr.spectral_event_id = ?
        ORDER BY sr.spectral_representation_id
        """,
        (event_id,),
    ).fetchall()


def _exact_representation_by_id(connection: sqlite3.Connection, representation_id: int) -> sqlite3.Row:
    row = connection.execute(
        """
        SELECT sr.*, sf.relative_path AS source_relative_path,
               sf.filename AS source_filename, sf.file_type,
               sf.sha256 AS source_sha256
        FROM spectral_representation AS sr
        JOIN source_file AS sf USING (source_file_id)
        WHERE sr.spectral_representation_id = ?
        """,
        (representation_id,),
    ).fetchone()
    if row is None:
        raise UnmatchedQueryError(f"No spectral representation ID: {representation_id}")
    return row


def _exact_representations_by_filename(connection: sqlite3.Connection, raw_filename: str) -> list[sqlite3.Row]:
    return connection.execute(
        """
        SELECT sr.*, sf.relative_path AS source_relative_path,
               sf.filename AS source_filename, sf.file_type,
               sf.sha256 AS source_sha256
        FROM spectral_representation AS sr
        JOIN source_file AS sf USING (source_file_id)
        WHERE sr.raw_filename = ?
        ORDER BY sr.spectral_representation_id
        """,
        (raw_filename,),
    ).fetchall()


def _load_storage(
    connection: sqlite3.Connection,
    project_root: Path,
    representation_id: int,
) -> dict[str, Any] | None:
    row = connection.execute(
        "SELECT * FROM spectral_storage_object WHERE spectral_representation_id = ?",
        (representation_id,),
    ).fetchone()
    if row is None:
        return None
    storage = dict(row)
    path = project_root / storage["relative_path"]
    if not path.exists():
        raise RetrievalError(f"Missing storage artifact: {path}")
    if path.stat().st_size <= 0:
        raise RetrievalError(f"Storage artifact is empty: {path}")
    if sha256(path) != storage["sha256"]:
        raise RetrievalError(f"Storage artifact checksum mismatch: {path}")
    wavelengths, reflection = read_npz(path)
    expected_shape = f"wavelength={wavelengths.shape};reflection={reflection.shape}"
    expected_dtype = f"wavelength={wavelengths.dtype};reflection={reflection.dtype}"
    if storage["shape_original"] != expected_shape or storage["dtype_original"] != expected_dtype:
        raise RetrievalError(f"Storage metadata mismatch: {path}")
    if storage["element_count"] != wavelengths.size + reflection.size:
        raise RetrievalError(f"Storage element-count mismatch: {path}")
    storage["absolute_path"] = str(path)
    storage["wavelength"] = wavelengths
    storage["reflection"] = reflection
    return storage


def _load_clr(
    connection: sqlite3.Connection,
    project_root: Path,
    representation: sqlite3.Row,
) -> dict[str, Any]:
    locator = _parse_internal_locator(representation["internal_locator"])
    raw_name = locator.get("raw_name")
    if not raw_name:
        raise RetrievalError("CLR representation lacks raw_name locator")
    source = _source_file(connection, representation["source_file_id"])
    path = project_root / source["relative_path"]
    if sha256(path) != source["sha256"]:
        raise RetrievalError(f"CLR source checksum mismatch: {path}")
    lines = path.read_text(encoding="utf-8").splitlines()
    names = lines[2].split("\t")[1:]
    try:
        column = names.index(raw_name)
    except ValueError as error:
        raise RetrievalError(f"CLR raw name not present: {raw_name}") from error
    rows = [line.split("\t") for line in lines[5:106]]
    bins = np.asarray([float(row[0]) for row in rows], dtype=np.float64)
    values = np.asarray([float(row[column + 1]) for row in rows], dtype=np.float64)
    qc = [
        dict(row)
        for row in connection.execute(
            """
            SELECT * FROM spectral_qc_annotation
            WHERE spectral_representation_id = ?
            ORDER BY clr_bin_index
            """,
            (representation["spectral_representation_id"],),
        )
    ]
    return {
        "representation_id": representation["spectral_representation_id"],
        "raw_name": raw_name,
        "source_file_id": source["source_file_id"],
        "source_relative_path": source["relative_path"],
        "source_sha256": source["sha256"],
        "bins": bins,
        "values": values,
        "qc_annotations": qc,
        "observed_values_preserved": True,
    }


def _load_workbook_observation(
    connection: sqlite3.Connection,
    project_root: Path,
    representation: sqlite3.Row,
) -> dict[str, Any]:
    locator = _parse_internal_locator(representation["internal_locator"])
    worksheet_name = locator.get("worksheet")
    row_number = int(locator["row"])
    source = _source_file(connection, representation["source_file_id"])
    path = project_root / source["relative_path"]
    if sha256(path) != source["sha256"]:
        raise RetrievalError(f"Workbook source checksum mismatch: {path}")
    workbook = load_workbook(path, read_only=True, data_only=False)
    worksheet = workbook[worksheet_name]
    values = next(
        worksheet.iter_rows(min_row=row_number, max_row=row_number, values_only=True)
    )
    header = next(worksheet.iter_rows(min_row=1, max_row=1, values_only=True))
    return {
        "representation_id": representation["spectral_representation_id"],
        "worksheet": worksheet_name,
        "row": row_number,
        "identifier_cell": f"A{row_number}",
        "original_identifier": values[0],
        "wavelength_headers": list(header[1:102]),
        "observed_values": list(values[1:102]),
        "source_file_id": source["source_file_id"],
        "source_relative_path": source["relative_path"],
        "source_sha256": source["sha256"],
    }


def retrieve_event(
    connection: sqlite3.Connection,
    project_root: Path,
    representation: sqlite3.Row,
) -> dict[str, Any]:
    event_id = representation["spectral_event_id"]
    if event_id is None:
        raise RetrievalError("Representation is not assigned to a measurement event")
    event = connection.execute(
        "SELECT * FROM spectral_measurement_event WHERE spectral_event_id = ?",
        (event_id,),
    ).fetchone()
    if event is None:
        raise RetrievalError(f"Missing event {event_id}")
    representations = _representation_rows(connection, event_id)
    storage_rep = next(
        (row for row in representations if row["representation_type"] == "procspec_reflection"),
        None,
    )
    if storage_rep is None:
        raise RetrievalError(f"Event {event_id} lacks ProcSpec reflection representation")
    storage = _load_storage(connection, project_root, storage_rep["spectral_representation_id"])
    clr_rep = next((row for row in representations if row["representation_type"] == "clr_binned"), None)
    if clr_rep is None:
        raise RetrievalError(f"Event {event_id} lacks CLR representation")
    workbook_reps = [row for row in representations if row["representation_type"] == "summary_workbook"]
    source_files = []
    seen_source_ids = set()
    for row in representations:
        if row["source_file_id"] not in seen_source_ids:
            source_files.append(_source_file(connection, row["source_file_id"]))
            seen_source_ids.add(row["source_file_id"])
    return {
        "event": dict(event),
        "requested_representation_id": representation["spectral_representation_id"],
        "representations": [dict(row) for row in representations],
        "source_files": source_files,
        "file_correspondences": [
            dict(row)
            for row in connection.execute(
                """
                SELECT * FROM spectral_file_correspondence
                WHERE left_representation_id IN (SELECT spectral_representation_id FROM spectral_representation WHERE spectral_event_id = ?)
                   OR right_representation_id IN (SELECT spectral_representation_id FROM spectral_representation WHERE spectral_event_id = ?)
                ORDER BY correspondence_id
                """,
                (event_id, event_id),
            )
        ],
        "processing_lineage": [
            dict(row)
            for row in connection.execute(
                """
                SELECT * FROM spectral_processing_step
                WHERE parent_representation_id IN (SELECT spectral_representation_id FROM spectral_representation WHERE spectral_event_id = ?)
                   OR child_representation_id IN (SELECT spectral_representation_id FROM spectral_representation WHERE spectral_event_id = ?)
                ORDER BY processing_step_id
                """,
                (event_id, event_id),
            )
        ],
        "storage": {
            key: value for key, value in storage.items()
            if key not in {"wavelength", "reflection"}
        },
        "wavelength": storage["wavelength"],
        "reflection": storage["reflection"],
        "clr": _load_clr(connection, project_root, clr_rep),
        "summary_workbook": [
            _load_workbook_observation(connection, project_root, row)
            for row in workbook_reps
        ],
        "biological_sample_linkages": [],
    }


def retrieve_by_representation_id(
    connection: sqlite3.Connection, project_root: Path, representation_id: int
) -> dict[str, Any]:
    return retrieve_event(connection, project_root, _exact_representation_by_id(connection, representation_id))


def retrieve_by_raw_filename(
    connection: sqlite3.Connection, project_root: Path, raw_filename: str
) -> dict[str, Any]:
    matches = _exact_representations_by_filename(connection, raw_filename)
    if not matches:
        raise UnmatchedQueryError(f"No exact raw filename match: {raw_filename}")
    event_ids = {row["spectral_event_id"] for row in matches}
    if len(event_ids) != 1:
        raise AmbiguousQueryError(
            f"Exact raw filename spans multiple events: {raw_filename}; events={sorted(event_ids)}"
        )
    return retrieve_event(connection, project_root, matches[0])


def p0702_metrics(
    connection: sqlite3.Connection, project_root: Path
) -> dict[str, Any]:
    result = retrieve_by_raw_filename(connection, project_root, "P070_2.ProcSpec")
    reflection = result["reflection"]
    negative_count = int(np.sum(reflection < 0))
    return {
        "minimum": float(reflection.min()),
        "minimum_wavelength": float(result["wavelength"][int(np.argmin(reflection))]),
        "negative_count": negative_count,
        "extreme_negative_count_le_minus_1000": int(np.sum(reflection <= -1000)),
    }


def open_connection(database_path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(database_path)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--project-root", type=Path, default=PROJECT_ROOT)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--representation-id", type=int)
    group.add_argument("--raw-filename")
    args = parser.parse_args()
    connection = open_connection(args.database.resolve())
    try:
        if args.representation_id is not None:
            result = retrieve_by_representation_id(connection, args.project_root.resolve(), args.representation_id)
        else:
            result = retrieve_by_raw_filename(connection, args.project_root.resolve(), args.raw_filename)
        output = {
            "event": result["event"],
            "requested_representation_id": result["requested_representation_id"],
            "representation_count": len(result["representations"]),
            "correspondence_count": len(result["file_correspondences"]),
            "processing_lineage_count": len(result["processing_lineage"]),
            "array_shape": list(result["reflection"].shape),
            "array_dtype": str(result["reflection"].dtype),
            "clr_bin_count": len(result["clr"]["values"]),
            "clr_qc_annotation_count": len(result["clr"]["qc_annotations"]),
            "workbook_observation_count": len(result["summary_workbook"]),
            "biological_sample_linkage_count": len(result["biological_sample_linkages"]),
        }
        print(json.dumps(output, indent=2, sort_keys=True))
    finally:
        connection.close()


if __name__ == "__main__":
    main()
