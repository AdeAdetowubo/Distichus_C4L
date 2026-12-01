"""Synthetic tests for legacy workbook evidence handling.

These fixtures use invented identifiers and values. They never open or copy
historical project workbooks.
"""

import csv
import tempfile
import unittest
from pathlib import Path

try:
    import xlrd
except ImportError:  # pragma: no cover - exercised only without test dependency
    xlrd = None


@unittest.skipIf(xlrd is None, "xlrd is not installed")
class LegacyParserSyntheticTests(unittest.TestCase):
    from src.qc.parse_legacy_xls import (  # noqa: E402
        MAIN_SHEET,
        compare_main_versions,
        headers,
        indexed,
        raw_value,
        row_record,
    )
    compare_main_versions = staticmethod(compare_main_versions)
    headers = staticmethod(headers)
    indexed = staticmethod(indexed)
    raw_value = staticmethod(raw_value)
    row_record = staticmethod(row_record)

    class Cell:
        def __init__(self, value, ctype):
            self.value = value
            self.ctype = ctype

    class Sheet:
        name = "DR distichus dewlaps"

        def __init__(self, rows):
            self.rows = rows
            self.nrows = len(rows)
            self.ncols = max(len(row) for row in rows)

        def cell(self, row, col):
            value = self.rows[row][col] if col < len(self.rows[row]) else ""
            ctype = xlrd.XL_CELL_EMPTY if value == "" else xlrd.XL_CELL_TEXT
            return LegacyParserSyntheticTests.Cell(value, ctype)

    @staticmethod
    def record(source_id, field_id, value):
        return {
            "source_file_id": source_id,
            "source_filename": f"synthetic_{source_id}.xls",
            "source_sha256": f"sha{source_id}",
            "worksheet": "DR distichus dewlaps",
            "source_row": 3,
            "field_id_raw": field_id,
            "lizard_id_raw": "SYNTH-LIZARD",
            "date_raw": "",
            "site_raw": "",
            "species_raw": "invented_species",
            "photo_numbers_raw": "invented-photo",
            "photo_used_raw": "",
            "dewlap_notes_raw": "",
            "notes_raw": "",
            "record": {"Field ID": field_id, "Invented value": value},
        }

    def test_headers_and_raw_whitespace_are_preserved(self):
        sheet = self.Sheet([["title", ""], ["Field ID", "Invented value"], ["SYN 001 ", "x"]])
        self.assertEqual(self.headers(sheet), ["Field ID", "Invented value"])
        self.assertEqual(self.row_record(sheet, 2)["Field ID"], "SYN 001 ")
        self.assertEqual(self.raw_value("SYN 001 "), "SYN 001 ")

    def test_version_comparison_retains_both_raw_values(self):
        records = {
            1: [self.record(1, "SYN-A", "old")],
            2: [self.record(2, "SYN-A", "new")],
        }
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "comparison.tsv"
            differences, _, _ = self.compare_main_versions(output, records)
            self.assertEqual(len(differences), 1)
            self.assertEqual(differences[0]["source1_value_raw"], "old")
            self.assertEqual(differences[0]["source2_value_raw"], "new")
            with output.open(newline="") as handle:
                rows = list(csv.DictReader(handle, delimiter="\t"))
            self.assertEqual(rows[0]["classification"], "unresolved_legacy_version_difference")

    def test_indexed_records_do_not_normalize_identifiers(self):
        records = [self.record(1, "SYN-A ", "one"), self.record(1, "SYN-A", "two")]
        grouped = self.indexed(records)
        self.assertEqual(set(grouped), {"SYN-A ", "SYN-A"})
        self.assertEqual(len(grouped["SYN-A "]), 1)
