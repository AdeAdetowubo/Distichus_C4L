#!/usr/bin/env python3
"""Build read-only Stage 9A analytical exports from the deployed SQLite database."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import sqlite3
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path
from typing import Any, Iterable


SPECIMEN_FIELDS = [
    ("Field ID", "field_id"),
    ("Lizard ID", "lizard_id"),
    ("Anolis Sp.", "species"),
    ("Sex", "sex"),
    ("Date", "collection_date"),
    ("Site", "site"),
    ("Mass(g)", "mass_g"),
    ("SVL(mm)", "svl_mm"),
    ("Perch Height", "perch_height"),
    ("Dewlap.area.fiji (mm2)", "dewlap_area_fiji_mm2"),
    ("Color.area.fiji (mm2)", "color_area_fiji_mm2"),
    ("color.2.area.ratio", "color_2_area_ratio"),
    ("white/yellow/orange/red", "dewlap_color_category"),
    ("Dewlap Photo Numbers", "dewlap_photo_numbers"),
    ("photo.used", "dewlap_photo_used"),
    ("Tissued?", "tissue_status"),
    ("Extracted?", "extraction_status"),
    ("RAD library", "rad_library"),
    ("library start date", "library_start_date"),
    ("Flex P1 Adapter Well", "flex_p1_adapter_well"),
    ("Flex P1-ID", "flex_p1_id"),
    ("Flex P1-Unique seq", "flex_p1_unique_seq"),
    ("PCR-2 Index ID", "pcr2_index_id"),
    ("PCR-2 Uniq Index Seq", "pcr2_unique_index_seq"),
    ("Extraction Plate", "extraction_plate"),
    ("Extraction Plate Well", "extraction_plate_well"),
]


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def json_value(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def raw_values(rows: Iterable[sqlite3.Row], key: str = "raw_value") -> list[Any]:
    values = []
    for row in rows:
        value = row[key]
        if value is not None and str(value) != "":
            values.append(value)
    return values


def value_bundle(values: list[Any]) -> tuple[str, str, str, int]:
    """Return scalar, source-state, and complete source-value JSON."""
    distinct = []
    for value in values:
        if value not in distinct:
            distinct.append(value)
    if not distinct:
        return "", "missing_observed", json_value([]), 0
    if len(distinct) == 1:
        state = "single_source_observation" if len(values) == 1 else "agreeing_sources"
        return str(distinct[0]), state, json_value(distinct), len(values)
    return "", "conflicting_sources", json_value(distinct), len(values)


def connect_read_only(database: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(f"file:{database.resolve()}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA query_only=ON")
    return connection


def rows_by(rows: Iterable[sqlite3.Row], key: str) -> dict[Any, list[sqlite3.Row]]:
    result: dict[Any, list[sqlite3.Row]] = defaultdict(list)
    for row in rows:
        result[row[key]].append(row)
    return result


def source_file_bundle(connection: sqlite3.Connection, source_ids: list[int]) -> list[dict[str, Any]]:
    if not source_ids:
        return []
    placeholders = ",".join("?" for _ in source_ids)
    rows = connection.execute(
        f"SELECT source_file_id, relative_path, filename, file_type, sha256 "
        f"FROM source_file WHERE source_file_id IN ({placeholders}) ORDER BY source_file_id",
        source_ids,
    ).fetchall()
    return [dict(row) for row in rows]


def source_record_bundle(
    connection: sqlite3.Connection,
    record_ids: list[int],
) -> dict[str, Any]:
    """Collect source values without selecting an authoritative version."""
    if not record_ids:
        return {
            "record_ids": [],
            "source_files": [],
            "field_values": {},
            "field_values_by_record": {},
            "site_associations": [],
            "conflicts": [],
            "qc_findings": [],
        }
    placeholders = ",".join("?" for _ in record_ids)
    records = connection.execute(
        f"SELECT source_record_id, source_file_id, worksheet, source_row "
        f"FROM source_record WHERE source_record_id IN ({placeholders}) ORDER BY source_record_id",
        record_ids,
    ).fetchall()
    fields = connection.execute(
        f"SELECT source_record_id, column_name, raw_value, value_state "
        f"FROM source_field_value WHERE source_record_id IN ({placeholders}) "
        f"ORDER BY source_record_id, column_ordinal",
        record_ids,
    ).fetchall()
    fields_by_name = rows_by(fields, "column_name")
    fields_by_record: dict[str, dict[str, Any]] = defaultdict(dict)
    for row in fields:
        fields_by_record[str(row["source_record_id"])][row["column_name"]] = {
            "raw_value": row["raw_value"],
            "value_state": row["value_state"],
        }
    site_rows = connection.execute(
        f"SELECT s.source_record_id, s.source_site_code, s.association_status, "
        f"s.association_level, g.original_site_code, g.latitude_original, "
        f"g.west_longitude_original, g.signed_longitude_derived, "
        f"g.coordinate_level, g.verification_status "
        f"FROM site_sample_association s "
        f"LEFT JOIN geographic_site_observation g USING (geographic_site_observation_id) "
        f"WHERE s.source_record_id IN ({placeholders}) ORDER BY s.source_record_id",
        record_ids,
    ).fetchall()
    conflict_rows = connection.execute(
        f"SELECT field_conflict_id, source_record_a_id, source_record_b_id, column_name, "
        f"value_a, value_b, value_a_state, value_b_state, conflict_type, "
        f"source_file_a, source_file_b, alignment_method, resolution_status "
        f"FROM field_conflict WHERE source_record_a_id IN ({placeholders}) "
        f"OR source_record_b_id IN ({placeholders}) ORDER BY field_conflict_id",
        record_ids + record_ids,
    ).fetchall()
    qc_rows = connection.execute(
        f"SELECT qc_finding_id, source_file_id, source_record_id, worksheet, source_row, "
        f"finding_type, column_name, source_value, value_state, severity, message "
        f"FROM qc_finding WHERE source_record_id IN ({placeholders}) "
        f"ORDER BY qc_finding_id",
        record_ids,
    ).fetchall()
    source_ids = sorted({row["source_file_id"] for row in records})
    return {
        "record_ids": record_ids,
        "source_files": source_file_bundle(connection, source_ids),
        "record_locations": [dict(row) for row in records],
        "field_values": {
            name: [dict(row) for row in rows]
            for name, rows in fields_by_name.items()
        },
        "field_values_by_record": dict(fields_by_record),
        "site_associations": [dict(row) for row in site_rows],
        "conflicts": [dict(row) for row in conflict_rows],
        "qc_findings": [dict(row) for row in qc_rows],
    }


def specimen_rows(connection: sqlite3.Connection) -> list[dict[str, Any]]:
    assertions = connection.execute(
        "SELECT biological_sample_id, source_record_a_id, source_record_b_id "
        "FROM identity_assertion WHERE biological_sample_id IS NOT NULL "
        "ORDER BY biological_sample_id, identity_assertion_id"
    ).fetchall()
    records_by_sample: dict[int, list[int]] = defaultdict(list)
    for row in assertions:
        for record_id in (row["source_record_a_id"], row["source_record_b_id"]):
            if record_id not in records_by_sample[row["biological_sample_id"]]:
                records_by_sample[row["biological_sample_id"]].append(record_id)
    samples = connection.execute(
        "SELECT biological_sample_id, identity_status, grouping_basis, review_status, notes "
        "FROM biological_sample ORDER BY biological_sample_id"
    ).fetchall()
    output = []
    for sample in samples:
        sample_id = sample["biological_sample_id"]
        bundle = source_record_bundle(connection, records_by_sample.get(sample_id, []))
        row = {
            "biological_sample_id": sample_id,
            "identity_status": sample["identity_status"],
            "grouping_basis": sample["grouping_basis"],
            "review_status": sample["review_status"],
            "source_record_ids_json": json_value(bundle["record_ids"]),
            "source_record_locations_json": json_value(bundle["record_locations"]),
            "source_file_versions_json": json_value(bundle["source_files"]),
            "site_observations_json": json_value(bundle["site_associations"]),
            "conflict_count": len(bundle["conflicts"]),
            "conflicts_json": json_value(bundle["conflicts"]),
            "qc_finding_count": len(bundle["qc_findings"]),
            "qc_findings_json": json_value(bundle["qc_findings"]),
            "notes_original": sample["notes"] or "",
        }
        for source_name, export_name in SPECIMEN_FIELDS:
            values = raw_values(bundle["field_values"].get(source_name, []))
            scalar, state, values_json, observation_count = value_bundle(values)
            row[export_name] = scalar
            row[f"{export_name}_source_status"] = state
            row[f"{export_name}_values_json"] = values_json
            row[f"{export_name}_source_observation_count"] = observation_count
        output.append(row)
    return output


def event_context(connection: sqlite3.Connection) -> dict[int, dict[str, Any]]:
    events = connection.execute(
        "SELECT * FROM spectral_measurement_event ORDER BY spectral_event_id"
    ).fetchall()
    representations = rows_by(
        connection.execute(
            "SELECT r.*, f.relative_path, f.filename AS source_filename, f.sha256 AS source_sha256 "
            "FROM spectral_representation r JOIN source_file f USING (source_file_id) "
            "ORDER BY r.spectral_representation_id"
        ).fetchall(),
        "spectral_event_id",
    )
    storage = {
        row["spectral_representation_id"]: dict(row)
        for row in connection.execute("SELECT * FROM spectral_storage_object")
    }
    acquisition = {
        row["spectral_event_id"]: dict(row)
        for row in connection.execute("SELECT * FROM spectral_acquisition_order")
    }
    acquisition_meta = rows_by(
        connection.execute("SELECT * FROM spectral_acquisition_metadata").fetchall(),
        "spectral_representation_id",
    )
    processing = connection.execute("SELECT * FROM spectral_processing_step").fetchall()
    processing_by_child = rows_by(processing, "child_representation_id")
    qc_summary = {
        row["spectral_event_id"]: dict(row)
        for row in connection.execute("SELECT * FROM spectral_measurement_qc_summary")
    }
    clr_qc = rows_by(
        connection.execute("SELECT * FROM spectral_qc_annotation").fetchall(),
        "spectral_representation_id",
    )
    trait_rows = connection.execute(
        "SELECT o.spectral_event_id, o.representation_name, d.trait_name, "
        "d.units_descriptor, d.window_start, d.window_end, d.formula_original, "
        "d.integration_method, d.source_descriptor, v.value_numeric, "
        "v.missing_status, v.qc_note "
        "FROM spectral_trait_observation o "
        "JOIN spectral_trait_value v USING (trait_observation_id) "
        "JOIN spectral_trait_definition d USING (trait_definition_id) "
        "ORDER BY o.spectral_event_id, o.representation_name, d.trait_definition_id"
    ).fetchall()
    traits_by_event: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for row in trait_rows:
        traits_by_event[row["spectral_event_id"]].append(dict(row))
    candidate_groups = {
        row["spectral_event_id"]: dict(row)
        for row in connection.execute(
            "SELECT cge.spectral_event_id, g.candidate_group_id, g.group_stem_raw, "
            "g.event_count, g.complete_three_suffix_group "
            "FROM spectral_candidate_group_event cge "
            "JOIN spectral_candidate_group g USING (candidate_group_id)"
        )
    }
    candidates = {
        row["candidate_group_id"]: dict(row)
        for row in connection.execute("SELECT * FROM spectral_metadata_candidate_linkage")
    }
    evidence = rows_by(
        connection.execute("SELECT * FROM spectral_candidate_evidence").fetchall(),
        "candidate_linkage_id",
    )
    link_counts = {
        row["spectral_representation_id"]: row["n"]
        for row in connection.execute(
            "SELECT spectral_representation_id, COUNT(*) AS n "
            "FROM spectral_sample_linkage GROUP BY spectral_representation_id"
        )
    }
    contexts = {}
    for event in events:
        event_id = event["spectral_event_id"]
        reps = [dict(row) for row in representations.get(event_id, [])]
        rep_ids = [row["spectral_representation_id"] for row in reps]
        candidate_group = candidate_groups.get(event_id, {})
        candidate = candidates.get(candidate_group.get("candidate_group_id"), {})
        candidate_evidence = evidence.get(candidate.get("candidate_linkage_id"), [])
        candidate_source_ids = sorted({row["source_record_id"] for row in candidate_evidence})
        contexts[event_id] = {
            "event": dict(event),
            "representations": reps,
            "storage": [storage[rid] for rid in rep_ids if rid in storage],
            "acquisition": acquisition.get(event_id),
            "acquisition_metadata": [dict(item) for rid in rep_ids for item in acquisition_meta.get(rid, [])],
            "processing": [dict(item) for rep_id in rep_ids for item in processing_by_child.get(rep_id, [])],
            "qc_summary": qc_summary.get(event_id),
            "clr_qc": [item for rep_id in rep_ids for item in clr_qc.get(rep_id, [])],
            "traits": traits_by_event.get(event_id, []),
            "candidate_group": candidate_group,
            "candidate": candidate,
            "candidate_evidence": [dict(item) for item in candidate_evidence],
            "candidate_source_record_ids": candidate_source_ids,
            "biological_linkage_count": sum(link_counts.get(rid, 0) for rid in rep_ids),
        }
    return contexts


def spectral_rows(connection: sqlite3.Connection, contexts: dict[int, dict[str, Any]]) -> list[dict[str, Any]]:
    output = []
    for event_id, context in contexts.items():
        event = context["event"]
        order = context["acquisition"] or {}
        group = context["candidate_group"]
        candidate = context["candidate"]
        traits = context["traits"]
        row = {
            "spectral_event_id": event_id,
            "event_status": event["event_status"],
            "review_status": event["review_status"],
            "grouping_basis": event["grouping_basis"],
            "event_evidence_note": event["evidence_note"],
            "raw_filename_stems_json": json_value(sorted({r["raw_filename"] for r in context["representations"]})),
            "group_stem_raw": group.get("group_stem_raw", ""),
            "suffix_raw": order.get("suffix_raw", ""),
            "acquisition_timestamp_original": event["acquisition_timestamp_original"] or "",
            "timestamp_status": order.get("timestamp_status", ""),
            "group_order_status": order.get("group_order_status", ""),
            "chronological_order_raw": order.get("chronological_order_raw", ""),
            "chronological_rank": order.get("chronological_rank", ""),
            "representation_ids_json": json_value([r["spectral_representation_id"] for r in context["representations"]]),
            "representations_json": json_value(context["representations"]),
            "source_files_json": json_value(context["representations"]),
            "storage_objects_json": json_value(context["storage"]),
            "acquisition_metadata_json": json_value(context["acquisition_metadata"]),
            "processing_lineage_json": json_value(context["processing"]),
            "clr_qc_annotations_json": json_value(context["clr_qc"]),
            "candidate_group_id": group.get("candidate_group_id", ""),
            "candidate_metadata_target_raw": candidate.get("metadata_target_raw", ""),
            "candidate_evidence_tier": candidate.get("evidence_tier", ""),
            "candidate_status": candidate.get("candidate_status", ""),
            "candidate_match_rule": candidate.get("match_rule", ""),
            "candidate_ambiguity_flag": candidate.get("ambiguity_flag", ""),
            "candidate_source_record_ids_json": json_value(context["candidate_source_record_ids"]),
            "candidate_evidence_json": json_value(context["candidate_evidence"]),
            "biological_linkage_count": context["biological_linkage_count"],
            "traits_provenance_json": json_value(traits),
        }
        for name in ("negative_observation_count", "negative_proportion", "minimum_value", "maximum_value", "extreme_negative_count", "maximum_processing_sensitivity"):
            row[name] = (context["qc_summary"] or {}).get(name, "")
        for trait in traits:
            prefix = f"{trait['representation_name']}_{trait['trait_name']}"
            row[prefix] = trait["value_numeric"] if trait["value_numeric"] is not None else ""
        output.append(row)
    return output


def candidate_group_rows(connection: sqlite3.Connection, contexts: dict[int, dict[str, Any]]) -> list[dict[str, Any]]:
    groups = connection.execute("SELECT * FROM spectral_candidate_group ORDER BY candidate_group_id").fetchall()
    output = []
    for group in groups:
        group_id = group["candidate_group_id"]
        event_ids = [event_id for event_id, ctx in contexts.items() if ctx["candidate_group"].get("candidate_group_id") == group_id]
        context = contexts[event_ids[0]] if event_ids else {}
        candidate = context.get("candidate", {})
        source_ids = sorted({rid for event_id in event_ids for rid in contexts[event_id]["candidate_source_record_ids"]})
        metadata = source_record_bundle(connection, source_ids)
        row = {
            "candidate_group_id": group_id,
            "group_stem_raw": group["group_stem_raw"],
            "event_count": group["event_count"],
            "complete_three_suffix_group": group["complete_three_suffix_group"],
            "candidate_metadata_target_raw": candidate.get("metadata_target_raw", ""),
            "candidate_status": candidate.get("candidate_status", ""),
            "evidence_tier": candidate.get("evidence_tier", ""),
            "match_rule": candidate.get("match_rule", ""),
            "ambiguity_flags_json": candidate.get("ambiguity_flag", ""),
            "candidate_source_record_ids_json": json_value(source_ids),
            "candidate_source_files_json": json_value(metadata["source_files"]),
            "candidate_record_locations_json": json_value(metadata["record_locations"]),
            "metadata_conflicts_json": json_value(metadata["conflicts"]),
            "metadata_qc_findings_json": json_value(metadata["qc_findings"]),
            "site_observations_json": json_value(metadata["site_associations"]),
            "spectral_event_ids_json": json_value(event_ids),
            "spectral_events_json": json_value([contexts[event_id] for event_id in event_ids]),
            "biological_linkage_count": sum(contexts[event_id]["biological_linkage_count"] for event_id in event_ids),
            "interpretation_note": "Candidate group only; no biological specimen identity, anatomy, or group phenotype is asserted.",
        }
        for source_name, export_name in SPECIMEN_FIELDS:
            values = raw_values(metadata["field_values"].get(source_name, []))
            scalar, state, values_json, observation_count = value_bundle(values)
            row[export_name] = scalar
            row[f"{export_name}_source_status"] = state
            row[f"{export_name}_values_json"] = values_json
            row[f"{export_name}_source_observation_count"] = observation_count
        output.append(row)
    return output


def write_tsv(path: Path, rows: list[dict[str, Any]]) -> list[str]:
    if not rows:
        raise ValueError(f"No rows to write: {path}")
    fields = list(rows[0])
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, delimiter="\t", extrasaction="raise")
        writer.writeheader()
        for row in rows:
            writer.writerow({field: "" if value is None else value for field, value in row.items()})
    return fields


def write_excel(path: Path, datasets: dict[str, tuple[list[dict[str, Any]], list[str]]], data_dictionary: list[dict[str, str]]) -> None:
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter

    workbook = Workbook()
    workbook.remove(workbook.active)
    long_text = []
    for sheet_name, (rows, fields) in datasets.items():
        sheet = workbook.create_sheet(sheet_name)
        sheet.append(fields)
        for cell in sheet[1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="12304A")
        sheet.freeze_panes = "A2"
        sheet.auto_filter.ref = f"A1:{get_column_letter(len(fields))}{max(1, len(rows)+1)}"
        for row_number, row in enumerate(rows, 2):
            values = []
            for field in fields:
                value = row.get(field, "")
                if isinstance(value, (dict, list)):
                    value = json_value(value)
                value = "" if value is None else value
                if len(str(value)) > 32767:
                    ref = f"LONGTEXT-{len(long_text)+1}"
                    value_text = str(value)
                    long_text.append({
                        "reference": ref,
                        "dataset": sheet_name,
                        "row": row_number,
                        "column": field,
                        "character_count": len(value_text),
                        "value_sha256": hashlib.sha256(value_text.encode("utf-8")).hexdigest(),
                        "note": "Complete value retained in the corresponding TSV export; not duplicated into an Excel cell.",
                    })
                    value = ref
                values.append(value)
            sheet.append(values)
            # Preserve raw source strings beginning with '=' as literal text;
            # otherwise Excel treats them as formulas and can lose the source value.
            for cell in sheet[sheet.max_row]:
                if isinstance(cell.value, str) and cell.value.startswith("="):
                    cell.data_type = "s"
        for index, field in enumerate(fields, 1):
            max_len = min(42, max(len(str(field)), *(len(str(sheet.cell(r, index).value or "")) for r in range(1, min(sheet.max_row, 200)+1))))
            sheet.column_dimensions[get_column_letter(index)].width = max(12, max_len + 2)
    dictionary_sheet = workbook.create_sheet("Data_Dictionary")
    dictionary_sheet.append(["dataset", "column", "description", "source_or_rule", "observation_level", "uncertainty_note"])
    for row in data_dictionary:
        dictionary_sheet.append([row.get(k, "") for k in ("dataset", "column", "description", "source_or_rule", "observation_level", "uncertainty_note")])
    dictionary_sheet.freeze_panes = "A2"
    dictionary_sheet.auto_filter.ref = f"A1:F{dictionary_sheet.max_row}"
    provenance_sheet = workbook.create_sheet("Export_Provenance")
    provenance_sheet.append(["item", "value"])
    provenance_sheet.append(["Generated by", "src/exports/export_stage_9a.py"])
    provenance_sheet.append(["Database access", "SQLite URI mode=ro; PRAGMA query_only=ON"])
    provenance_sheet.append(["JSON handling", "Long JSON values are referenced in Long_Text_Provenance if needed."])
    if long_text:
        extra = workbook.create_sheet("Long_Text_Provenance")
        extra.append(["reference", "dataset", "row", "column", "character_count", "value_sha256", "note"])
        for row in long_text:
            extra.append([row[k] for k in ("reference", "dataset", "row", "column", "character_count", "value_sha256", "note")])
    workbook.save(path)


def make_dictionary(specimen_fields: list[str], spectral_fields: list[str], group_fields: list[str]) -> list[dict[str, str]]:
    rows = []
    for dataset, fields, level in [
        ("consolidated_specimen_metadata", specimen_fields, "provisional biological-sample record"),
        ("consolidated_spectral_measurements", spectral_fields, "spectral measurement event"),
        ("integrated_candidate_group_dataset", group_fields, "provisional spectral identifier group"),
    ]:
        for field in fields:
            if field.endswith("_json") or field in {"conflicts_json", "qc_findings_json", "spectral_events_json"}:
                description = "Source-preserving JSON evidence or provenance collection."
            elif field.endswith("_source_status"):
                description = "Agreement, single-source, missing, or conflict classification; not source authority."
            else:
                description = "Exported scalar value or key for the stated observation level."
            rows.append({"dataset": dataset, "column": field, "description": description, "source_or_rule": "SQLite Stage 9A read-only export query", "observation_level": level, "uncertainty_note": "Candidate, conflicting, missing, or source-only states are preserved."})
    return rows


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--database", type=Path, default=Path("database/distichus_prototype.sqlite"))
    parser.add_argument("--output-dir", type=Path, default=Path("data/derived/exports/stage_9a"))
    args = parser.parse_args()
    database = args.database.resolve()
    output_dir = args.output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    connection = connect_read_only(database)
    try:
        if connection.execute("PRAGMA user_version").fetchone()[0] != 9:
            raise RuntimeError("Expected deployed schema version 9")
        if connection.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise RuntimeError("SQLite integrity check failed")
        if connection.execute("SELECT COUNT(*) FROM spectral_sample_linkage").fetchone()[0] != 0:
            raise RuntimeError("Verified spectral_sample_linkage is not empty")
        specimen = specimen_rows(connection)
        contexts = event_context(connection)
        spectral = spectral_rows(connection, contexts)
        groups = candidate_group_rows(connection, contexts)
        conflict_rows = [dict(row) for row in connection.execute("SELECT * FROM field_conflict ORDER BY field_conflict_id").fetchall()]
    finally:
        connection.close()
    paths = {
        "specimen": output_dir / "consolidated_specimen_metadata.tsv",
        "spectral": output_dir / "consolidated_spectral_measurements.tsv",
        "groups": output_dir / "integrated_candidate_group_dataset.tsv",
    }
    fields = {
        name: write_tsv(path, rows)
        for name, path, rows in [
            ("specimen", paths["specimen"], specimen),
            ("spectral", paths["spectral"], spectral),
            ("groups", paths["groups"], groups),
        ]
    }
    dictionary = make_dictionary(fields["specimen"], fields["spectral"], fields["groups"])
    write_excel(
        output_dir / "Distichus_Consolidated_Datasets.xlsx",
        {
            "Specimen_Metadata": (specimen, fields["specimen"]),
            "Spectral_Measurements": (spectral, fields["spectral"]),
            "Integrated_Candidate_Groups": (groups, fields["groups"]),
            "Metadata_Conflicts": (conflict_rows, list(conflict_rows[0]) if conflict_rows else []),
        },
        dictionary,
    )
    (output_dir / "stage_9a_data_dictionary.json").write_text(json.dumps(dictionary, indent=2) + "\n", encoding="utf-8")
    database_hash = sha256(database)
    manifest = {
        "stage": "9A",
        "database": str(database),
        "database_sha256": database_hash,
        "schema_version": 9,
        "database_access": "read_only_uri_and_query_only",
        "code_checksums": {
            str(path): sha256(Path(path))
            for path in (
                "src/exports/export_stage_9a.py",
                "src/exports/validate_stage_9a.py",
                "src/exports/stage_9a_queries.sql",
            )
        },
        "verified_spectral_sample_linkage_count": 0,
        "outputs": {},
        "limitations": [
            "Candidate relationships remain unverified.",
            "Historical source conflicts are retained without authority selection.",
            "No anatomical locations or final biological phenotypes are inferred.",
            "JSON provenance fields preserve one-to-many evidence; Excel long-text references are supplementary if required.",
        ],
    }
    for name, path in {**paths, "excel": output_dir / "Distichus_Consolidated_Datasets.xlsx", "data_dictionary": output_dir / "stage_9a_data_dictionary.json"}.items():
        manifest["outputs"][name] = {"path": str(path), "rows": len(specimen if name == "specimen" else spectral if name == "spectral" else groups if name == "groups" else []), "columns": len(fields.get(name, [])), "sha256": sha256(path), "size_bytes": path.stat().st_size}
    (output_dir / "stage_9a_export_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()
