#!/usr/bin/env python3
"""Compare Library_master workbook records without selecting an authority."""

from __future__ import annotations

import argparse
import csv
from pathlib import Path
from typing import Any

from openpyxl import load_workbook

from qc_library_master import (
    DEFAULT_WORKBOOKS,
    EXPECTED_HEADERS,
    OUTPUT_DIR,
    is_blank,
    record_rows,
    value_text,
    value_state,
    write_tsv,
)


def read_records(path: Path) -> tuple[list[str], dict[int, dict[str, Any]]]:
    workbook = load_workbook(path, read_only=True, data_only=False)
    worksheet = workbook["Library_info"]
    rows = list(worksheet.iter_rows(values_only=True))
    headers = [value_text(value) for value in rows[1]]
    records = dict(record_rows(worksheet))
    return headers, records


def record_key(record: dict[str, Any]) -> tuple[str, str]:
    return value_text(record.get("Lizard ID")), value_text(record.get("Field ID"))


def align_records(
    first: dict[int, dict[str, Any]], second: dict[int, dict[str, Any]]
) -> tuple[list[tuple[int, int, str]], list[dict[str, Any]]]:
    """Align source rows, falling back only for explicitly detected reordering."""

    alignments = []
    alignment_findings = []
    second_by_key: dict[tuple[str, str], list[int]] = {}
    for row_number, record in second.items():
        second_by_key.setdefault(record_key(record), []).append(row_number)

    used_second: set[int] = set()
    for first_row in sorted(first):
        first_record = first[first_row]
        same_row = second.get(first_row)
        if same_row is not None and record_key(first_record) == record_key(same_row):
            second_row = first_row
            method = "same_worksheet_source_row_anchor_validated"
        else:
            candidates = [
                row
                for row in second_by_key.get(record_key(first_record), [])
                if row not in used_second
            ]
            if len(candidates) != 1:
                alignment_findings.append(
                    {
                        "source_row_a": first_row,
                        "source_row_b": "",
                        "finding_type": "unresolved_record_alignment",
                        "message": "No unique source-row or identifier-key alignment was available.",
                    }
                )
                continue
            second_row = candidates[0]
            method = "unique_identifier_key_fallback_reorder_detected"
            alignment_findings.append(
                {
                    "source_row_a": first_row,
                    "source_row_b": second_row,
                    "finding_type": "record_reordered",
                    "message": "Source rows differ; identifiers were used only as record anchors, not as biological identity proof.",
                }
            )
        used_second.add(second_row)
        alignments.append((first_row, second_row, method))
    return alignments, alignment_findings


def compare_workbooks(first_path: Path, second_path: Path) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    first_headers, first_records = read_records(first_path)
    second_headers, second_records = read_records(second_path)
    alignments, alignment_findings = align_records(first_records, second_records)
    conflicts = []
    source_a = first_path.name
    source_b = second_path.name
    for first_row, second_row, method in alignments:
        first_record = first_records[first_row]
        second_record = second_records[second_row]
        for column in EXPECTED_HEADERS:
            first_value = first_record.get(column)
            second_value = second_record.get(column)
            if first_value == second_value:
                continue
            biological_columns = {
                "Date", "Lizard ID", "Field ID", "Site", "Anolis Sp.", "Sex",
                "Perch Height", "Mass(g)", "SVL(mm)", "Dewlap Photo Numbers",
                "Spec'd?", "Tissued?", "Extracted?", "Taken live?",
                "Dewlap.area.fiji (mm2)", "Color.area.fiji (mm2)",
                "color.2.area.ratio", "white/yellow/orange/red", "photo.used",
                "dewlap.notes", "tag #s", "Notes",
            }
            conflict_type = (
                "sequencing_library_index_difference"
                if column in {"RAD library", "library start date", "Flex P1 Adapter Well", "Flex P1-ID", "Flex P1-Unique seq", "PCR-2 Index ID", "PCR-2 Uniq Index Seq"}
                else "biological_or_metadata_difference"
                if column in biological_columns
                else "other_field_difference"
            )
            conflicts.append(
                {
                    "worksheet": "Library_info",
                    "source_row_a": first_row,
                    "source_row_b": second_row,
                    "alignment_method": method,
                    "lizard_id_a": value_text(first_record.get("Lizard ID")),
                    "field_id_a": value_text(first_record.get("Field ID")),
                    "lizard_id_b": value_text(second_record.get("Lizard ID")),
                    "field_id_b": value_text(second_record.get("Field ID")),
                    "column": column,
                    "value_a": value_text(first_value),
                    "value_a_state": value_state(first_value),
                    "value_b": value_text(second_value),
                    "value_b_state": value_state(second_value),
                    "conflict_type": conflict_type,
                    "source_file_a": source_a,
                    "source_file_b": source_b,
                    "resolution_status": "unresolved",
                }
            )
    summary = {
        "first_headers": first_headers,
        "second_headers": second_headers,
        "first_record_count": len(first_records),
        "second_record_count": len(second_records),
        "aligned_record_count": len(alignments),
        "alignment_findings": alignment_findings,
        "conflict_count": len(conflicts),
    }
    return conflicts, summary


def write_summary(output_dir: Path, conflicts: list[dict[str, Any]], summary: dict[str, Any]) -> None:
    qc_path = output_dir / "library_master_qc.tsv"
    qc_rows = []
    if qc_path.exists():
        with qc_path.open(encoding="utf-8", newline="") as handle:
            qc_rows = list(csv.DictReader(handle, delimiter="\t"))
    record_counts = {}
    for row in qc_rows:
        if row["finding_type"] == "record_count":
            record_counts[row["source_file"]] = row["count"]
    lines = [
        "# Library_master metadata QC summary",
        "",
        "This report preserves both workbook versions. It does not designate an authoritative workbook or alter source values.",
        "",
        "## Structural observations",
        "",
        f"- Compared sample-record rows: {summary['first_record_count']} and {summary['second_record_count']}",
        f"- Aligned records: {summary['aligned_record_count']}",
        f"- Field-level differing cells: {summary['conflict_count']}",
        "- Alignment method: same worksheet and source-row anchors were validated where possible; unique identifier pairs were used only as a fallback when synthetic or future records are reordered.",
        "- Identifier-based fallback is a record-alignment operation, not proof that identifiers represent the same biological individual.",
        "",
        "## Conflict categories",
        "",
    ]
    category_counts = {}
    for row in conflicts:
        category_counts[row["conflict_type"]] = category_counts.get(row["conflict_type"], 0) + 1
    for category in sorted(category_counts):
        lines.append(f"- {category}: {category_counts[category]}")
    lines.extend(
        [
            "",
            "## Scientific interpretation safeguards",
            "",
            "- Original tissue and extraction values remain exact, including capitalization, literal NA, blanks, and narrative descriptions.",
            "- The 493 exact lowercase `Tissued? = y` records are not interpreted as extraction or genomic-data availability.",
            "- `P114 (phantom)` remains unresolved. A filename such as `P114_1.ProcSpec` is source-file correspondence evidence only and does not establish biological identity.",
            "- Sequencing-library/index conflicts are separated from biological or phenotype metadata differences.",
            "- Remaining findings require researcher review before any derived classification or reconciliation.",
            "",
            "## Limitations",
            "",
            "- This checkpoint does not parse legacy `.xls` files, create SQLite tables, or integrate spectral files.",
        ]
    )
    (output_dir / "library_master_qc_summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workbooks", nargs="*", type=Path, default=list(DEFAULT_WORKBOOKS))
    parser.add_argument("--output-dir", type=Path, default=OUTPUT_DIR)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    first, second = [path.resolve() for path in args.workbooks]
    conflicts, summary = compare_workbooks(first, second)
    fieldnames = [
        "worksheet", "source_row_a", "source_row_b", "alignment_method",
        "lizard_id_a", "field_id_a", "lizard_id_b", "field_id_b", "column",
        "value_a", "value_a_state", "value_b", "value_b_state",
        "conflict_type", "source_file_a", "source_file_b", "resolution_status",
    ]
    conflicts.sort(key=lambda row: (row["source_row_a"], row["column"]))
    write_tsv(args.output_dir / "library_master_conflicts.tsv", conflicts, fieldnames)
    write_summary(args.output_dir, conflicts, summary)
    print("Differing cells:", summary["conflict_count"])
    print("Aligned records:", summary["aligned_record_count"])
    print("Alignment findings:", len(summary["alignment_findings"]))


if __name__ == "__main__":
    main()
