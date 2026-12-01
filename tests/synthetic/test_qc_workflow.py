#!/usr/bin/env python3
"""Synthetic tests for the Library_master QC and comparison functions."""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

from openpyxl import Workbook

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT / "src/qc"))

from compare_library_workbooks import compare_workbooks  # noqa: E402
from qc_library_master import EXPECTED_HEADERS, inspect_workbook  # noqa: E402


def write_synthetic(path: Path, rows: list[list[object]]) -> None:
    workbook = Workbook()
    worksheet = workbook.active
    worksheet.title = "Library_info"
    worksheet.append(["Synthetic test workbook"] + [None] * (len(EXPECTED_HEADERS) - 1))
    worksheet.append(EXPECTED_HEADERS)
    for row in rows:
        worksheet.append(row)
    workbook.save(path)


def row(lizard: object, field: object, tissue: object = "y") -> list[object]:
    values = [None] * len(EXPECTED_HEADERS)
    values[1] = lizard
    values[2] = field
    values[4] = "distichus"
    values[5] = "M"
    values[11] = tissue
    values[12] = "y"
    return values


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="distichus_qc_test_") as directory:
        directory_path = Path(directory)
        first = directory_path / "synthetic_a.xlsx"
        second = directory_path / "synthetic_b.xlsx"
        rows_a = [
            row("S001", "F001", "y"),
            row("S001", "F002", "Y"),
            row("NA", "P114 (phantom)", "no; yes after freezing"),
        ]
        rows_b = [
            row("NA", "P114 (phantom)", "no; yes after freezing"),
            row("S001", "F001", "y"),
            row("S001", "F002", "no"),
        ]
        rows_b[1][7] = 3.5
        rows_a[1][7] = 3.4
        write_synthetic(first, rows_a)
        write_synthetic(second, rows_b)

        findings, summary = inspect_workbook(first, project_root=directory_path)
        types = {finding["finding_type"] for finding in findings}
        assert summary["record_count"] == 3
        assert "duplicate_identifier" in types
        assert "unusual_identifier" in types
        assert "unresolved_identity" in types
        assert "narrative_status" in types
        assert "missing_value" in types

        conflicts, comparison = compare_workbooks(first, second)
        assert comparison["conflict_count"] == 3
        assert any(item["conflict_type"] == "biological_or_metadata_difference" for item in conflicts)
        assert any(item["finding_type"] == "record_reordered" for item in comparison["alignment_findings"])
        assert all(item["resolution_status"] == "unresolved" for item in conflicts)

    print("synthetic_qc_tests: PASS")


if __name__ == "__main__":
    main()
