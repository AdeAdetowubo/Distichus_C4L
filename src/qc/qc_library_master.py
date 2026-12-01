#!/usr/bin/env python3
"""Run read-only structural and metadata QC on Library_master workbooks."""

from __future__ import annotations

import argparse
import csv
from collections import Counter
from datetime import date, datetime
from pathlib import Path
from typing import Any, Iterable

from openpyxl import load_workbook


PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_WORKBOOKS = (
    PROJECT_ROOT / "data/raw/Library_master.xlsx",
    PROJECT_ROOT / "data/raw/Library_master_for Lane 1.xlsx",
)
OUTPUT_DIR = PROJECT_ROOT / "data/derived/qc"
EXPECTED_HEADERS = [
    "Date",
    "Lizard ID",
    "Field ID",
    "Site",
    "Anolis Sp.",
    "Sex",
    "Perch Height",
    "Mass(g)",
    "SVL(mm)",
    "Dewlap Photo Numbers",
    "Spec'd?",
    "Tissued?",
    "Extracted?",
    "Taken live?",
    "Dewlap.area.fiji (mm2)",
    "Color.area.fiji (mm2)",
    "color.2.area.ratio",
    "white/yellow/orange/red",
    "photo.used",
    "dewlap.notes",
    "tag #s",
    "Notes",
    "Extraction Plate",
    "Extraction Plate Well",
    "RAD library",
    "library start date",
    "Flex P1 Adapter Well",
    "Flex P1-ID",
    "Flex P1-Unique seq",
    "PCR-2 Index ID",
    "PCR-2 Uniq Index Seq",
]
PHENOTYPE_COLUMNS = (
    "Dewlap.area.fiji (mm2)",
    "Color.area.fiji (mm2)",
    "color.2.area.ratio",
    "white/yellow/orange/red",
    "photo.used",
)
IDENTIFIER_COLUMNS = ("Lizard ID", "Field ID")
STATUS_COLUMNS = ("Tissued?", "Extracted?")


def value_text(value: Any) -> str:
    """Represent a source value without normalizing its scientific meaning."""

    if value is None:
        return ""
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return str(value)


def value_state(value: Any) -> str:
    """Label blank and literal missing values while retaining their raw text."""

    if value is None or value == "":
        return "blank"
    if isinstance(value, str) and value.strip().upper() == "NA":
        return "literal_NA"
    return "observed"


def is_blank(value: Any) -> bool:
    return value is None or value == ""


def is_literal_na(value: Any) -> bool:
    return isinstance(value, str) and value.strip().upper() == "NA"


def record_rows(worksheet: Any) -> list[tuple[int, dict[str, Any]]]:
    """Return rows with a source identifier, excluding summaries and blank rows."""

    rows = list(worksheet.iter_rows(values_only=True))
    headers = [value_text(value) for value in rows[1]]
    records = []
    for row_number, row in enumerate(rows[2:], start=3):
        record = {
            headers[index]: row[index] if index < len(row) else None
            for index in range(len(headers))
            if headers[index]
        }
        if not is_blank(record.get("Lizard ID")) or not is_blank(
            record.get("Field ID")
        ):
            records.append((row_number, record))
    return records


def nonempty_headers(row: tuple[Any, ...] | list[Any]) -> list[str]:
    """Return headers through the last named column, preserving column order."""

    headers = [value_text(value) for value in row]
    while headers and headers[-1] == "":
        headers.pop()
    return headers


def finding(
    source_file: str,
    worksheet: str,
    finding_type: str,
    message: str,
    *,
    source_row: int | str = "",
    column: str = "",
    source_value: Any = "",
    related_column: str = "",
    related_value: Any = "",
    count: int | str = "",
    severity: str = "review",
) -> dict[str, Any]:
    return {
        "source_file": source_file,
        "worksheet": worksheet,
        "source_row": source_row,
        "finding_type": finding_type,
        "column": column,
        "source_value": value_text(source_value),
        "value_state": value_state(source_value)
        if source_value != ""
        else "",
        "related_column": related_column,
        "related_value": value_text(related_value),
        "count": count,
        "severity": severity,
        "message": message,
    }


def inspect_workbook(path: Path, project_root: Path = PROJECT_ROOT) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Inspect one workbook and return finding rows plus summary metrics."""

    workbook = load_workbook(path, read_only=True, data_only=False)
    findings: list[dict[str, Any]] = []
    summary: dict[str, Any] = {"source_file": path.relative_to(project_root).as_posix()}
    summary["worksheets"] = list(workbook.sheetnames)

    for worksheet in workbook.worksheets:
        rows = list(worksheet.iter_rows(values_only=True))
        headers = nonempty_headers(rows[1]) if len(rows) >= 2 else []
        records = record_rows(worksheet) if len(rows) >= 2 else []
        source_file = summary["source_file"]
        findings.append(
            finding(
                source_file,
                worksheet.title,
                "worksheet_structure",
                "Observed worksheet dimensions and header row.",
                source_value=f"{worksheet.max_row}x{worksheet.max_column}",
                related_value="|".join(headers),
                severity="observation",
            )
        )
        if headers != EXPECTED_HEADERS and worksheet.title == "Library_info":
            findings.append(
                finding(
                    source_file,
                    worksheet.title,
                    "header_mismatch",
                    "Library_info headers differ from the expected source schema.",
                    related_value="|".join(EXPECTED_HEADERS),
                )
            )
        if worksheet.title != "Library_info":
            continue

        summary["record_count"] = len(records)
        findings.append(
            finding(
                source_file,
                worksheet.title,
                "record_count",
                "Rows with a nonblank Lizard ID or Field ID are treated as sample records; summaries and blank rows are excluded.",
                count=len(records),
                severity="observation",
            )
        )
        header_set = set(headers)
        for row_number, record in records:
            for column in EXPECTED_HEADERS:
                if column not in header_set:
                    continue
                value = record.get(column)
                if is_blank(value) or is_literal_na(value):
                    findings.append(
                        finding(
                            source_file,
                            worksheet.title,
                            "missing_value",
                            "Source value is blank or literal NA; no replacement was applied.",
                            source_row=row_number,
                            column=column,
                            source_value=value,
                        )
                    )

        for column in EXPECTED_HEADERS:
            values = [record.get(column) for _, record in records]
            blank_count = sum(is_blank(value) for value in values)
            na_count = sum(is_literal_na(value) for value in values)
            if blank_count or na_count:
                findings.append(
                    finding(
                        source_file,
                        worksheet.title,
                        "missingness_summary",
                        "Counts preserve blank and literal-NA states separately.",
                        column=column,
                        related_column="blank_count",
                        related_value=blank_count,
                        count=na_count,
                        severity="observation",
                    )
                )

        for column in ("Anolis Sp.", "Sex") + STATUS_COLUMNS:
            counts = Counter(value_text(record.get(column)) for _, record in records)
            for value, count in sorted(counts.items()):
                findings.append(
                    finding(
                        source_file,
                        worksheet.title,
                        "value_distribution",
                        "Exact source-value distribution; capitalization and narrative text are preserved.",
                        column=column,
                        source_value=value,
                        count=count,
                        severity="observation",
                    )
                )

        for column in IDENTIFIER_COLUMNS:
            values = [record.get(column) for _, record in records]
            counts = Counter(value_text(value) for value in values if not is_blank(value))
            for value, count in sorted(counts.items()):
                if count > 1:
                    rows_with_value = [
                        row_number
                        for row_number, record in records
                        if value_text(record.get(column)) == value
                    ]
                    findings.append(
                        finding(
                            source_file,
                            worksheet.title,
                            "duplicate_identifier",
                            "Repeated source identifier; no merge or correction was applied.",
                            source_row=",".join(map(str, rows_with_value)),
                            column=column,
                            source_value=value,
                            count=count,
                        )
                    )

        for row_number, record in records:
            lizard_id = record.get("Lizard ID")
            field_id = record.get("Field ID")
            if is_blank(lizard_id) or is_literal_na(lizard_id):
                findings.append(
                    finding(
                        source_file,
                        worksheet.title,
                        "unusual_identifier",
                        "Lizard ID is blank or literal NA and requires identity review.",
                        source_row=row_number,
                        column="Lizard ID",
                        source_value=lizard_id,
                    )
                )
            if is_blank(field_id) or is_literal_na(field_id):
                findings.append(
                    finding(
                        source_file,
                        worksheet.title,
                        "unusual_identifier",
                        "Field ID is blank or literal NA and requires identity review.",
                        source_row=row_number,
                        column="Field ID",
                        source_value=field_id,
                    )
                )
            if value_text(field_id) == "P114 (phantom)":
                findings.append(
                    finding(
                        source_file,
                        worksheet.title,
                        "unresolved_identity",
                        "Historical phantom record retained without assigning biological identity.",
                        source_row=row_number,
                        column="Field ID",
                        source_value=field_id,
                    )
                )
            tissue = value_text(record.get("Tissued?"))
            if ";" in tissue or ("yes" in tissue.lower() and tissue.lower() not in {"yes", "y"}):
                findings.append(
                    finding(
                        source_file,
                        worksheet.title,
                        "narrative_status",
                        "Narrative tissue status retained; no positive/negative recoding was applied.",
                        source_row=row_number,
                        column="Tissued?",
                        source_value=record.get("Tissued?"),
                    )
                )
            species = value_text(record.get("Anolis Sp."))
            sex = value_text(record.get("Sex"))
            if species not in {"distichus", "porcatus", "cybotes"}:
                findings.append(
                    finding(
                        source_file,
                        worksheet.title,
                        "unusual_species_value",
                        "Species value is outside the observed expected set and requires review.",
                        source_row=row_number,
                        column="Anolis Sp.",
                        source_value=record.get("Anolis Sp."),
                    )
                )
            if sex not in {"M", "F"}:
                findings.append(
                    finding(
                        source_file,
                        worksheet.title,
                        "unusual_sex_value",
                        "Sex value is outside the observed M/F set and requires review.",
                        source_row=row_number,
                        column="Sex",
                        source_value=record.get("Sex"),
                    )
                )

        for column in PHENOTYPE_COLUMNS:
            missing = sum(is_blank(record.get(column)) for _, record in records)
            if missing:
                findings.append(
                    finding(
                        source_file,
                        worksheet.title,
                        "missing_phenotype_measurement",
                        "Phenotype or selected-photo field is missing in source records.",
                        column=column,
                        count=missing,
                    )
                )

    distichus = sum(
        1
        for row_number, record in record_rows(workbook["Library_info"])
        if record.get("Anolis Sp.") == "distichus"
    )
    summary["distichus_count"] = distichus
    summary["exact_tissued_y_distichus_count"] = sum(
        1
        for _, record in record_rows(workbook["Library_info"])
        if record.get("Anolis Sp.") == "distichus" and record.get("Tissued?") == "y"
    )
    findings.append(
        finding(
            summary["source_file"],
            "Library_info",
            "subset_count",
            "Exact lowercase tissue-marked count within source-reported distichus records.",
            column="Tissued?",
            source_value="y",
            related_column="Anolis Sp.",
            related_value="distichus",
            count=summary["exact_tissued_y_distichus_count"],
            severity="observation",
        )
    )
    return findings, summary


def write_tsv(path: Path, rows: Iterable[dict[str, Any]], fieldnames: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, delimiter="\t")
        writer.writeheader()
        writer.writerows(rows)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workbooks", nargs="*", type=Path, default=list(DEFAULT_WORKBOOKS))
    parser.add_argument("--output-dir", type=Path, default=OUTPUT_DIR)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    all_findings = []
    summaries = []
    for workbook_path in args.workbooks:
        findings, summary = inspect_workbook(workbook_path.resolve())
        all_findings.extend(findings)
        summaries.append(summary)

    fieldnames = [
        "source_file",
        "worksheet",
        "source_row",
        "finding_type",
        "column",
        "source_value",
        "value_state",
        "related_column",
        "related_value",
        "count",
        "severity",
        "message",
    ]
    all_findings.sort(
        key=lambda row: (
            row["source_file"],
            row["worksheet"],
            str(row["source_row"]),
            row["finding_type"],
            row["column"],
            row["source_value"],
        )
    )
    write_tsv(args.output_dir / "library_master_qc.tsv", all_findings, fieldnames)
    print("QC findings:", len(all_findings))
    for summary in summaries:
        print(
            summary["source_file"],
            "records=",
            summary.get("record_count"),
            "distichus=",
            summary.get("distichus_count"),
            "exact_tissued_y_distichus=",
            summary.get("exact_tissued_y_distichus_count"),
        )


if __name__ == "__main__":
    main()
