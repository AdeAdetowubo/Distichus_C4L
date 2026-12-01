#!/usr/bin/env python3
"""Synthetic tests for geographic parsing and site-association safeguards."""

from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT / "src/database"))

from build_prototype import (  # noqa: E402
    parse_sample_size,
    site_code_mismatches,
    signed_west_longitude,
    validate_table1_records,
)


def record(site="Y01", sample="2 / 3", latitude=18.5, longitude=68.7):
    return {
        "Site": site,
        "Sample Size": sample,
        "Transect Position (km)": 1.0,
        "North Latitude": latitude,
        "West Longitude": longitude,
    }


def expects_value_error(function, *args):
    try:
        function(*args)
    except ValueError:
        return
    raise AssertionError(f"Expected ValueError from {function.__name__}")


def main() -> None:
    assert parse_sample_size("24 / 69") == (24, 69)
    assert signed_west_longitude(68.71959) == -68.71959
    validate_table1_records([(6, record())])

    expects_value_error(
        validate_table1_records,
        [(6, record("Y01")), (7, record("Y01"))],
    )
    expects_value_error(
        validate_table1_records,
        [(6, record(latitude=91.0))],
    )
    expects_value_error(
        validate_table1_records,
        [(6, record(longitude=None))],
    )
    expects_value_error(
        validate_table1_records,
        [(6, record(site=None))],
    )
    expects_value_error(
        validate_table1_records,
        [(6, record(sample="not a count"))],
    )

    # A site-code mismatch is not silently converted into a match.
    table_only, master_only = site_code_mismatches({"Y01", "Y99"}, {"Y01", "Y02"})
    assert table_only == {"Y99"}
    assert master_only == {"Y02"}
    print("synthetic_geographic_tests: PASS")


if __name__ == "__main__":
    main()
