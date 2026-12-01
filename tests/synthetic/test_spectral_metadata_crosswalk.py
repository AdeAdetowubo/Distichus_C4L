#!/usr/bin/env python3
"""Synthetic tests for evidence-ranked spectral metadata matching."""

from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT))

from src.qc.build_spectral_metadata_crosswalk import (  # noqa: E402
    build_rows,
    candidate_match,
)


def record(record_id: int, field_id: str, lizard_id: str) -> dict:
    return {
        "source_record_id": record_id,
        "source_file_id": record_id,
        "source_relative_path": f"synthetic/workbook_{record_id}.xlsx",
        "source_filename": f"workbook_{record_id}.xlsx",
        "source_sha256": f"sha-{record_id}",
        "worksheet": "Synthetic",
        "source_row": record_id,
        "field_id_raw": field_id,
        "lizard_id_raw": lizard_id,
        "fields": {
            "Anolis Sp.": {"raw_value": "distichus", "value_state": "observed"},
            "Site": {"raw_value": "Y01", "value_state": "observed"},
            "Tissued?": {"raw_value": "y", "value_state": "observed"},
            "Extracted?": {"raw_value": "y", "value_state": "observed"},
            "Dewlap Photo Numbers": {"raw_value": "SYN-1", "value_state": "observed"},
        },
    }


def main() -> None:
    metadata = {
        "E001": [record(1, "E001", "DR001"), record(2, "E001", "DR001")],
        "E118": [record(3, "E118", "DR118"), record(4, "E118", "DR118")],
        "P090": [record(5, "P090", "DR090"), record(6, "P090", "DR090")],
        "E015 ": [record(7, "E015 ", "DR015"), record(8, "E015 ", "DR015")],
        "UNMATCHED": [record(9, "UNMATCHED", "DR999")],
    }
    assert candidate_match("E001", set(metadata)) == (
        "E001", "A", "exact_raw_spectral_stem_equals_raw_field_id"
    )
    assert candidate_match("118", set(metadata)) == (
        "E118", "B", "numeric_spectral_stem_to_E_prefix_candidate"
    )
    assert candidate_match("PP090", set(metadata)) == (
        "P090", "B", "PP090_to_P090_candidate"
    )
    assert candidate_match("E015", set(metadata)) == (
        "E015 ", "C", "trailing_whitespace_field_id_candidate"
    )
    assert candidate_match("NO_MATCH", set(metadata)) == (None, None, None)

    rows = build_rows(
        {"E001": ["E001_1", "E001_2"], "118": ["118_1"], "PP090": ["PP090_1"], "E015": ["E015_1"]},
        metadata,
        {
            "E001": [
                {
                    "field_conflict_id": 1,
                    "source_record_a_id": 1,
                    "source_record_b_id": 2,
                    "column_name": "Synthetic library",
                    "value_a": "A",
                    "value_b": "B",
                }
            ]
        },
    )
    assert len(rows) == 4
    exact = next(row for row in rows if row["spectral_stem_raw"] == "E001")
    assert exact["evidence_tier"] == "A"
    assert exact["workbook_conflict_count"] == 1
    assert len(__import__("json").loads(exact["metadata_source_records_json"])) == 2
    assert next(row for row in rows if row["spectral_stem_raw"] == "118")["evidence_tier"] == "B"
    assert next(row for row in rows if row["spectral_stem_raw"] == "E015")["evidence_tier"] == "C"
    assert next(row for row in rows if row["spectral_stem_raw"] == "PP090")["metadata_field_id_raw"] == "P090"

    print("synthetic_spectral_metadata_crosswalk_tests: PASS")


if __name__ == "__main__":
    main()
