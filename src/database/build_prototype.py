#!/usr/bin/env python3
"""Build the provenance-preserving SQLite metadata prototype."""

from __future__ import annotations

import argparse
import csv
import hashlib
import os
import sqlite3
import tempfile
from datetime import date, datetime
from pathlib import Path
from typing import Any

from openpyxl import load_workbook


PROJECT_ROOT = Path(__file__).resolve().parents[2]
SCHEMA_PATH = Path(__file__).with_name("schema.sql")
DEFAULT_OUTPUT = PROJECT_ROOT / "database/distichus_prototype.sqlite"
DEFAULT_INVENTORY = PROJECT_ROOT / "data/derived/inventory/source_inventory.tsv"
DEFAULT_CHECKSUMS = PROJECT_ROOT / "data/derived/inventory/source_checksums.tsv"
DEFAULT_QC = PROJECT_ROOT / "data/derived/qc/library_master_qc.tsv"
DEFAULT_CONFLICTS = PROJECT_ROOT / "data/derived/qc/library_master_conflicts.tsv"
WORKBOOKS = (
    PROJECT_ROOT / "data/raw/Library_master.xlsx",
    PROJECT_ROOT / "data/raw/Library_master_for Lane 1.xlsx",
)
TABLE1_PATH = PROJECT_ROOT / "Table1.xlsx"
EXPECTED_HEADERS = [
    "Date", "Lizard ID", "Field ID", "Site", "Anolis Sp.", "Sex",
    "Perch Height", "Mass(g)", "SVL(mm)", "Dewlap Photo Numbers", "Spec'd?",
    "Tissued?", "Extracted?", "Taken live?", "Dewlap.area.fiji (mm2)",
    "Color.area.fiji (mm2)", "color.2.area.ratio", "white/yellow/orange/red",
    "photo.used", "dewlap.notes", "tag #s", "Notes", "Extraction Plate",
    "Extraction Plate Well", "RAD library", "library start date",
    "Flex P1 Adapter Well", "Flex P1-ID", "Flex P1-Unique seq",
    "PCR-2 Index ID", "PCR-2 Uniq Index Seq",
]
LIBRARY_FIELDS = {
    "RAD library", "library start date", "Flex P1 Adapter Well", "Flex P1-ID",
    "Flex P1-Unique seq", "PCR-2 Index ID", "PCR-2 Uniq Index Seq",
}


def text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return str(value)


def state(value: Any) -> str:
    if value is None or value == "":
        return "blank"
    if isinstance(value, str) and value.strip().upper() == "NA":
        return "literal_NA"
    return "observed"


def parse_sample_size(value: Any) -> tuple[int, int]:
    """Parse Table 1's documented photographs/spectra string."""

    parts = [part.strip() for part in text(value).split("/")]
    if len(parts) != 2 or not all(part.isdigit() for part in parts):
        raise ValueError(f"Invalid Table 1 sample-size value: {value!r}")
    return int(parts[0]), int(parts[1])


def signed_west_longitude(value: Any) -> float:
    """Derive signed west longitude without changing the source magnitude."""

    numeric = float(value)
    if not -180 <= numeric <= 180:
        raise ValueError(f"Longitude is outside the valid range: {value!r}")
    return -abs(numeric)


def table1_records() -> list[tuple[int, dict[str, Any]]]:
    """Read Table 1's 12 site rows with original source row numbers."""

    workbook = load_workbook(TABLE1_PATH, read_only=True, data_only=False)
    worksheet = workbook["Sheet1"]
    headers = [text(value) for value in next(worksheet.iter_rows(min_row=5, max_row=5, values_only=True))]
    records = []
    for row_number, row in enumerate(worksheet.iter_rows(min_row=6, values_only=True), start=6):
        if row[0] in (None, ""):
            continue
        record = {
            headers[index]: row[index] if index < len(row) else None
            for index in range(len(headers))
            if headers[index]
        }
        records.append((row_number, record))
    return records


def validate_table1_records(records: list[tuple[int, dict[str, Any]]]) -> None:
    """Validate Table 1 site and coordinate constraints without resolving sites."""

    sites = [text(record.get("Site")) for _, record in records]
    if any(not site for site in sites):
        raise ValueError("Table 1 contains a blank site code")
    if len(sites) != len(set(sites)):
        raise ValueError("Table 1 contains duplicated site codes")
    for _, record in records:
        if record.get("North Latitude") in (None, "") or record.get("West Longitude") in (None, ""):
            raise ValueError("Table 1 contains a missing coordinate")
        latitude = float(record["North Latitude"])
        if not -90 <= latitude <= 90:
            raise ValueError(f"Latitude is outside the valid range: {latitude}")
        signed_west_longitude(record["West Longitude"])
        parse_sample_size(record["Sample Size"])


def site_code_mismatches(table_sites: set[str], master_sites: set[str]) -> tuple[set[str], set[str]]:
    """Return site codes unique to Table 1 and unique to the master records."""

    return table_sites - master_sites, master_sites - table_sites


def insert_geography(
    connection: sqlite3.Connection,
    source_file_ids: dict[str, int],
    source_record_ids: dict[tuple[str, int], int],
) -> None:
    """Import Table 1 as site-level observations and candidate associations."""

    records = table1_records()
    validate_table1_records(records)
    table1_relative = TABLE1_PATH.relative_to(PROJECT_ROOT).as_posix()
    table1_file_id = source_file_ids[table1_relative]
    site_observation_ids = {}
    for row_number, record in records:
        geographic_source_record_id = connection.execute(
            "INSERT INTO geographic_source_record (source_file_id, worksheet, source_row) VALUES (?, ?, ?)",
            (table1_file_id, "Sheet1", row_number),
        ).lastrowid
        for ordinal, column in enumerate(
            ["Site", "Sample Size", "Transect Position (km)", "North Latitude", "West Longitude"],
            start=1,
        ):
            value = record.get(column)
            connection.execute(
                """
                INSERT INTO geographic_source_field_value
                    (geographic_source_record_id, column_name, column_ordinal, raw_value, value_state)
                VALUES (?, ?, ?, ?, ?)
                """,
                (geographic_source_record_id, column, ordinal, text(value), state(value)),
            )
        photographs, spectra = parse_sample_size(record["Sample Size"])
        observation_id = connection.execute(
            """
            INSERT INTO geographic_site_observation
                (geographic_source_record_id, original_site_code, sample_size_original,
                 photographs_count_derived, spectra_count_derived, latitude_original,
                 west_longitude_original, signed_longitude_derived,
                 coordinate_reference_system, coordinate_level, spatial_uncertainty,
                 verification_status, transect_position_km, transect_reference_site,
                 transect_definition)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                geographic_source_record_id,
                text(record["Site"]),
                text(record["Sample Size"]),
                photographs,
                spectra,
                float(record["North Latitude"]),
                float(record["West Longitude"]),
                signed_west_longitude(record["West Longitude"]),
                "WGS-84",
                "site",
                None,
                "source_reported_unverified",
                float(record["Transect Position (km)"]),
                "Y12",
                "Distance from the northernmost site, Y12, as defined by Table 1; measurement method unresolved.",
            ),
        ).lastrowid
        site_observation_ids[text(record["Site"])] = observation_id

    for workbook_path in WORKBOOKS:
        relative = workbook_path.relative_to(PROJECT_ROOT).as_posix()
        for row_number, record in rows_as_records(workbook_path):
            site_code = text(record.get("Site"))
            observation_id = site_observation_ids.get(site_code)
            if observation_id is None:
                continue
            connection.execute(
                """
                INSERT INTO site_sample_association
                    (geographic_site_observation_id, source_record_id, source_site_code,
                     association_status, association_level, evidence_note)
                VALUES (?, ?, ?, 'source_code_candidate', 'site_code_only', ?)
                """,
                (
                    observation_id,
                    source_record_ids[(relative, row_number)],
                    site_code,
                    "Matching Site text only; this is not verified geographic identity and does not assign an individual coordinate.",
                ),
            )


def rows_as_records(path: Path) -> list[tuple[int, dict[str, Any]]]:
    workbook = load_workbook(path, read_only=True, data_only=False)
    worksheet = workbook["Library_info"]
    rows = list(worksheet.iter_rows(values_only=True))
    headers = [text(value) for value in rows[1]]
    records = []
    for row_number, row in enumerate(rows[2:], start=3):
        record = {
            headers[index]: row[index] if index < len(row) else None
            for index in range(len(headers))
            if headers[index]
        }
        if record.get("Lizard ID") not in (None, "") or record.get("Field ID") not in (None, ""):
            records.append((row_number, record))
    return records


def read_tsv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle, delimiter="\t"))


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def insert_source_files(connection: sqlite3.Connection, inventory_path: Path) -> dict[str, int]:
    rows = read_tsv(inventory_path)
    ids = {}
    for row in sorted(rows, key=lambda item: item["relative_path"]):
        cursor = connection.execute(
            """
            INSERT INTO source_file
                (relative_path, filename, file_type, size_bytes, sha256,
                 source_category, inventory_source)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                row["relative_path"], row["filename"], row["file_type"],
                int(row["size_bytes"]), row["sha256"], row["source_category"],
                inventory_path.relative_to(PROJECT_ROOT).as_posix(),
            ),
        )
        ids[row["relative_path"]] = cursor.lastrowid
    return ids


def insert_workbook_records(
    connection: sqlite3.Connection,
    source_file_ids: dict[str, int],
) -> tuple[dict[tuple[str, int], int], dict[tuple[str, int, str], int]]:
    source_record_ids = {}
    field_value_ids = {}
    for workbook_path in WORKBOOKS:
        relative = workbook_path.relative_to(PROJECT_ROOT).as_posix()
        file_id = source_file_ids[relative]
        for row_number, record in rows_as_records(workbook_path):
            record_id = connection.execute(
                "INSERT INTO source_record (source_file_id, worksheet, source_row) VALUES (?, ?, ?)",
                (file_id, "Library_info", row_number),
            ).lastrowid
            source_record_ids[(relative, row_number)] = record_id
            for ordinal, column in enumerate(EXPECTED_HEADERS, start=1):
                value = record.get(column)
                value_id = connection.execute(
                    """
                    INSERT INTO source_field_value
                        (source_record_id, column_name, column_ordinal, raw_value, value_state)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (record_id, column, ordinal, text(value), state(value)),
                ).lastrowid
                field_value_ids[(relative, row_number, column)] = value_id
    return source_record_ids, field_value_ids


def insert_identity_and_status_data(
    connection: sqlite3.Connection,
    source_record_ids: dict[tuple[str, int], int],
    field_value_ids: dict[tuple[str, int, str], int],
) -> dict[tuple[str, int], int]:
    records_by_location = {}
    records_by_key: dict[tuple[str, str], list[tuple[str, int]]] = {}
    for workbook_path in WORKBOOKS:
        relative = workbook_path.relative_to(PROJECT_ROOT).as_posix()
        for row_number, record in rows_as_records(workbook_path):
            records_by_location[(relative, row_number)] = record
            key = (text(record.get("Lizard ID")), text(record.get("Field ID")))
            records_by_key.setdefault(key, []).append((relative, row_number))

    sample_ids = {}
    for key in sorted(records_by_key):
        lizard_id, field_id = key
        identity_status = "unresolved_phantom" if field_id == "P114 (phantom)" else "candidate_unverified"
        sample_id = connection.execute(
            "INSERT INTO biological_sample (identity_status, grouping_basis, notes) VALUES (?, ?, ?)",
            (
                identity_status,
                "exact source identifier pair across workbook versions; not biological verification",
                "P114 retained unresolved." if identity_status == "unresolved_phantom" else None,
            ),
        ).lastrowid
        sample_ids[key] = sample_id
        for relative, row_number in records_by_key[key]:
            record_id = source_record_ids[(relative, row_number)]
            record = records_by_location[(relative, row_number)]
            for identifier_type in ("Lizard ID", "Field ID"):
                original = record.get(identifier_type)
                connection.execute(
                    """
                    INSERT INTO identifier_observation
                        (source_record_id, source_field_value_id, biological_sample_id,
                         identifier_type, original_value, mapping_status, evidence_note)
                    VALUES (?, ?, ?, ?, ?, 'candidate', ?)
                    """,
                    (
                        record_id,
                        field_value_ids[(relative, row_number, identifier_type)],
                        sample_id,
                        identifier_type,
                        text(original),
                        "Candidate grouping only; source-row co-occurrence is not identity verification.",
                    ),
                )
            for domain, column in (("tissue", "Tissued?"), ("extraction", "Extracted?")):
                original = record.get(column)
                connection.execute(
                    """
                    INSERT INTO status_observation
                        (source_record_id, source_field_value_id, status_domain, original_value)
                    VALUES (?, ?, ?, ?)
                    """,
                    (record_id, field_value_ids[(relative, row_number, column)], domain, text(original)),
                )
            for column in sorted(LIBRARY_FIELDS):
                connection.execute(
                    """
                    INSERT INTO library_index_observation
                        (source_record_id, source_field_value_id, field_name, original_value)
                    VALUES (?, ?, ?, ?)
                    """,
                    (
                        record_id,
                        field_value_ids[(relative, row_number, column)],
                        column,
                        text(record.get(column)),
                    ),
                )

    for key, locations in sorted(records_by_key.items()):
        if len(locations) != 2:
            continue
        first = source_record_ids[locations[0]]
        second = source_record_ids[locations[1]]
        connection.execute(
            """
            INSERT INTO identity_assertion
                (source_record_a_id, source_record_b_id, biological_sample_id,
                 assertion_type, assertion_status, evidence_note)
            VALUES (?, ?, ?, 'workbook_record_alignment', 'unresolved', ?)
            """,
            (
                first,
                second,
                sample_ids[key],
                "Same source identifier pair and aligned source row; not independently verified biological identity.",
            ),
        )
    return sample_ids


def insert_qc_findings(
    connection: sqlite3.Connection,
    qc_path: Path,
    source_file_ids: dict[str, int],
    source_record_ids: dict[tuple[str, int], int],
) -> None:
    for row in read_tsv(qc_path):
        relative = row["source_file"]
        source_row = row["source_row"]
        record_id = None
        if source_row.isdigit():
            record_id = source_record_ids.get((relative, int(source_row)))
        connection.execute(
            """
            INSERT INTO qc_finding
                (source_file_id, source_record_id, worksheet, source_row,
                 finding_type, column_name, source_value, value_state,
                 related_column, related_value, count_value, severity, message)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                source_file_ids.get(relative), record_id, row["worksheet"], source_row,
                row["finding_type"], row["column"], row["source_value"],
                row["value_state"], row["related_column"], row["related_value"],
                row["count"], row["severity"], row["message"],
            ),
        )


def insert_conflicts(
    connection: sqlite3.Connection,
    conflict_path: Path,
    source_record_ids: dict[tuple[str, int], int],
) -> None:
    for row in read_tsv(conflict_path):
        relative_a = f"data/raw/{row['source_file_a']}"
        relative_b = f"data/raw/{row['source_file_b']}"
        record_a = source_record_ids[(relative_a, int(row["source_row_a"]))]
        record_b = source_record_ids[(relative_b, int(row["source_row_b"]))]
        connection.execute(
            """
            INSERT INTO field_conflict
                (worksheet, source_record_a_id, source_record_b_id, column_name,
                 value_a, value_a_state, value_b, value_b_state, conflict_type,
                 source_file_a, source_file_b, alignment_method, resolution_status)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                row["worksheet"], record_a, record_b, row["column"], row["value_a"],
                row["value_a_state"], row["value_b"], row["value_b_state"],
                row["conflict_type"], relative_a, relative_b,
                row["alignment_method"], row["resolution_status"],
            ),
        )


def insert_cohorts(connection: sqlite3.Connection, source_record_ids: dict[tuple[str, int], int]) -> None:
    definitions = [
        (
            "master_531",
            "All source-record rows identified by a nonblank Lizard ID or Field ID.",
        ),
        ("distichus_source_label", "Source Anolis Sp. value equals exact text distichus."),
        (
            "distichus_exact_tissued_y",
            "Source Anolis Sp. equals distichus and source Tissued? equals exact lowercase y.",
        ),
    ]
    definition_ids = {}
    for name, criteria in definitions:
        definition_ids[name] = connection.execute(
            "INSERT INTO cohort_definition (cohort_name, selection_criteria) VALUES (?, ?)",
            (name, criteria),
        ).lastrowid
    for workbook_path in WORKBOOKS:
        relative = workbook_path.relative_to(PROJECT_ROOT).as_posix()
        for row_number, record in rows_as_records(workbook_path):
            record_id = source_record_ids[(relative, row_number)]
            memberships = {
                "master_531": True,
                "distichus_source_label": record.get("Anolis Sp.") == "distichus",
                "distichus_exact_tissued_y": record.get("Anolis Sp.") == "distichus" and record.get("Tissued?") == "y",
            }
            for name, included in memberships.items():
                connection.execute(
                    "INSERT INTO cohort_membership VALUES (?, ?, ?, ?)",
                    (
                        definition_ids[name], record_id,
                        "included" if included else "excluded",
                        "Explicit source-value rule; no source record deleted.",
                    ),
                )


def verify_inventory_checksums(inventory: Path, checksums: Path) -> None:
    inventory_rows = {
        row["relative_path"]: row["sha256"] for row in read_tsv(inventory)
    }
    checksum_rows = {
        row["relative_path"]: row["sha256"] for row in read_tsv(checksums)
    }
    if inventory_rows != checksum_rows:
        raise ValueError("Inventory and checksum reports do not contain identical path/checksum mappings.")
    for workbook_path in WORKBOOKS:
        relative = workbook_path.relative_to(PROJECT_ROOT).as_posix()
        if sha256(workbook_path) != inventory_rows.get(relative):
            raise ValueError(f"Current checksum differs from inventory for {relative}")


def expected_counts(inventory: Path, qc: Path, conflicts: Path) -> dict[str, int]:
    """Calculate rebuild invariants from the approved inputs."""

    locations = []
    for workbook_path in WORKBOOKS:
        relative = workbook_path.relative_to(PROJECT_ROOT).as_posix()
        locations.extend(
            (relative, row_number, record)
            for row_number, record in rows_as_records(workbook_path)
        )
    source_records = len(locations)
    identity_keys = {
        (text(record.get("Lizard ID")), text(record.get("Field ID")))
        for _, _, record in locations
    }
    paired_keys = {
        key
        for key in identity_keys
        if sum(
            1
            for _, _, record in locations
            if (text(record.get("Lizard ID")), text(record.get("Field ID"))) == key
        ) == 2
    }
    return {
        "source_file": len(read_tsv(inventory)),
        "source_record": source_records,
        "source_field_value": source_records * len(EXPECTED_HEADERS),
        "biological_sample": len(identity_keys),
        "identity_assertion": len(paired_keys),
        "identifier_observation": source_records * 2,
        "status_observation": source_records * 2,
        "library_index_observation": source_records * len(LIBRARY_FIELDS),
        "field_conflict": len(read_tsv(conflicts)),
        "qc_finding": len(read_tsv(qc)),
        "cohort_definition": 3,
        "cohort_membership": source_records * 3,
        "geographic_source_record": len(table1_records()),
        "geographic_source_field_value": len(table1_records()) * 5,
        "geographic_site_observation": len(table1_records()),
        "site_sample_association": source_records,
    }


def validate_database(
    connection: sqlite3.Connection,
    inventory: Path,
    qc: Path,
    conflicts: Path,
) -> None:
    """Validate integrity, foreign keys, counts, and provenance links."""

    integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
    if integrity != "ok":
        raise ValueError(f"SQLite integrity check failed: {integrity}")
    foreign_key_errors = connection.execute("PRAGMA foreign_key_check").fetchall()
    if foreign_key_errors:
        raise ValueError(f"SQLite foreign-key check failed: {foreign_key_errors}")

    expected = expected_counts(inventory, qc, conflicts)
    for table, expected_count in expected.items():
        observed = connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        if observed != expected_count:
            raise ValueError(
                f"Unexpected row count for {table}: {observed}; expected {expected_count}"
            )

    if connection.execute(
        "SELECT COUNT(*) FROM source_record WHERE source_file_id IS NULL"
    ).fetchone()[0]:
        raise ValueError("Source records without source-file provenance detected")
    if connection.execute(
        "SELECT COUNT(*) FROM source_field_value WHERE source_record_id IS NULL"
    ).fetchone()[0]:
        raise ValueError("Source values without source-record provenance detected")
    conflict_sources = connection.execute(
        """
        SELECT COUNT(*) FROM field_conflict
        WHERE source_file_a <> 'data/raw/Library_master.xlsx'
           OR source_file_b <> 'data/raw/Library_master_for Lane 1.xlsx'
        """
    ).fetchone()[0]
    if conflict_sources:
        raise ValueError("Conflict provenance does not reference both Library_master workbooks")


def build_database(
    output: Path,
    inventory: Path,
    checksums: Path,
    qc: Path,
    conflicts: Path,
    force: bool = False,
) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary_handle = tempfile.NamedTemporaryFile(
        prefix=f".{output.name}.",
        suffix=".tmp",
        dir=output.parent,
        delete=False,
    )
    temporary_path = Path(temporary_handle.name)
    temporary_handle.close()
    connection = None
    try:
        connection = sqlite3.connect(temporary_path)
        connection.execute("PRAGMA foreign_keys = ON")
        connection.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
        verify_inventory_checksums(inventory, checksums)
        source_file_ids = insert_source_files(connection, inventory)
        source_record_ids, field_value_ids = insert_workbook_records(connection, source_file_ids)
        insert_identity_and_status_data(connection, source_record_ids, field_value_ids)
        insert_qc_findings(connection, qc, source_file_ids, source_record_ids)
        insert_conflicts(connection, conflicts, source_record_ids)
        insert_cohorts(connection, source_record_ids)
        insert_geography(connection, source_file_ids, source_record_ids)
        connection.commit()
        validate_database(connection, inventory, qc, conflicts)
        connection.close()
        connection = None
        os.replace(temporary_path, output)
    finally:
        if connection is not None:
            connection.close()
        if temporary_path.exists():
            temporary_path.unlink()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--inventory", type=Path, default=DEFAULT_INVENTORY)
    parser.add_argument("--checksums", type=Path, default=DEFAULT_CHECKSUMS)
    parser.add_argument("--qc", type=Path, default=DEFAULT_QC)
    parser.add_argument("--conflicts", type=Path, default=DEFAULT_CONFLICTS)
    parser.add_argument(
        "--force",
        action="store_true",
        help="Retained for compatibility; replacement is always validated and atomic.",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    build_database(
        args.output.resolve(),
        args.inventory.resolve(),
        args.checksums.resolve(),
        args.qc.resolve(),
        args.conflicts.resolve(),
        args.force,
    )
    print(f"Built {args.output.resolve()}")


if __name__ == "__main__":
    main()
