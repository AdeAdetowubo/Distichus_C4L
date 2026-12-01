#!/usr/bin/env python3
"""Register validated array artifacts and historical CLR zero-bin QC.

This workflow requires a database copy that already contains the Stage 6C.2
spectral representations. It never writes the working database or historical
source files, and it does not create biological sample linkages.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import sys
from pathlib import Path
from typing import Any

import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT))

from src.spectral.extract_procspec_arrays import (
    REFLECTION_TOLERANCE,
    compare_txt_arrays,
    read_npz,
    read_txt_spectrum,
    sha256,
)


EXPECTED_RECORD_COUNT = 1563
EXPECTED_ZERO_BIN_COUNT = 387
BIN_WIDTH = 4.0
EXTREME_NEGATIVE_THRESHOLD = -1000.0
BOUNDARY_POINTS = 100


def _source_rows(connection: sqlite3.Connection) -> dict[str, sqlite3.Row]:
    connection.row_factory = sqlite3.Row
    rows = connection.execute("SELECT * FROM source_file").fetchall()
    return {row["relative_path"]: row for row in rows}


def _stem(raw_name: str) -> str:
    return raw_name[:-4] if raw_name.endswith(".txt") else raw_name


def _parse_clr(path: Path) -> list[dict[str, Any]]:
    lines = path.read_text(encoding="utf-8").splitlines()
    if len(lines) < 106 or not lines[2].startswith("File Name:\t"):
        raise ValueError(f"Unexpected CLR structure: {path}")
    names = lines[2].split("\t")[1:]
    values_by_row = [line.split("\t") for line in lines[5:106]]
    if len(values_by_row) != 101:
        raise ValueError(f"Expected 101 CLR bins: {path}")
    records = []
    for column_index, raw_name in enumerate(names):
        if raw_name == "":
            continue
        values = np.asarray(
            [float(row[column_index + 1]) for row in values_by_row], dtype=np.float64
        )
        bins = np.asarray([float(row[0]) for row in values_by_row], dtype=np.float64)
        records.append(
            {
                "raw_name": raw_name,
                "stem": _stem(raw_name),
                "column_ordinal": column_index + 2,
                "bins": bins,
                "values": values,
                "source_path": path,
            }
        )
    return records


def _clr_records(project_root: Path, rows: dict[str, sqlite3.Row]) -> list[dict[str, Any]]:
    clr_rows = [row for row in rows.values() if row["file_type"] == "clr"]
    records = []
    for row in sorted(clr_rows, key=lambda item: item["relative_path"]):
        path = project_root / row["relative_path"]
        if sha256(path) != row["sha256"]:
            raise ValueError(f"CLR checksum mismatch: {path}")
        parsed = _parse_clr(path)
        for record in parsed:
            record["source_file_id"] = row["source_file_id"]
            record["source_relative_path"] = row["relative_path"]
        records.extend(parsed)
    if len(records) != EXPECTED_RECORD_COUNT:
        raise ValueError(f"Expected {EXPECTED_RECORD_COUNT} CLR spectra, found {len(records)}")
    return records


def _find_clr_representation(
    connection: sqlite3.Connection, raw_name: str
) -> sqlite3.Row:
    rows = connection.execute(
        """
        SELECT sr.*, sf.relative_path AS source_relative_path
        FROM spectral_representation AS sr
        JOIN source_file AS sf USING (source_file_id)
        WHERE sr.representation_type = 'clr_binned'
        """
    ).fetchall()
    matches = [row for row in rows if f"raw_name={raw_name};" in row["internal_locator"]]
    if len(matches) != 1:
        raise ValueError(f"Expected one CLR representation for {raw_name}, found {len(matches)}")
    return matches[0]


def _register_storage(
    connection: sqlite3.Connection,
    project_root: Path,
    manifest: dict[str, Any],
) -> dict[str, Any]:
    if manifest.get("run_status") != "validated_complete":
        raise ValueError("Array manifest is not validated_complete")
    records = manifest.get("records", [])
    if len(records) != EXPECTED_RECORD_COUNT:
        raise ValueError(f"Expected {EXPECTED_RECORD_COUNT} manifest records, found {len(records)}")
    existing = connection.execute("SELECT COUNT(*) FROM spectral_storage_object").fetchone()[0]
    if existing:
        raise ValueError("Disposable database already contains storage objects")
    rows = _source_rows(connection)
    reflection_reps = {
        row["source_file_id"]: row
        for row in connection.execute(
            "SELECT * FROM spectral_representation WHERE representation_type='procspec_reflection'"
        )
    }
    if len(reflection_reps) != EXPECTED_RECORD_COUNT:
        raise ValueError("Expected one reflection representation per ProcSpec source")
    registered = []
    for record in records:
        artifact_path = project_root / record["derived_relative_path"]
        if not artifact_path.exists():
            raise ValueError(f"Missing derived artifact: {artifact_path}")
        if artifact_path.stat().st_size != record["derived_size_bytes"]:
            raise ValueError(f"Derived artifact size mismatch: {artifact_path}")
        if sha256(artifact_path) != record["derived_sha256"]:
            raise ValueError(f"Derived artifact checksum mismatch: {artifact_path}")
        wavelengths, reflection = read_npz(artifact_path)
        if list(wavelengths.shape) != record["array_shape"] or list(reflection.shape) != record["array_shape"]:
            raise ValueError(f"Derived artifact shape mismatch: {artifact_path}")
        source_row = rows[record["procspec_relative_path"]]
        if source_row["sha256"] != record["procspec_sha256"]:
            raise ValueError(f"Manifest/source checksum disagreement: {record['proc_spec_stem_observed']}")
        representation = reflection_reps.get(record["procspec_source_file_id"])
        if representation is None:
            raise ValueError(f"Missing reflection representation: {record['proc_spec_stem_observed']}")
        storage_id = connection.execute(
            """
            INSERT INTO spectral_storage_object
                (spectral_representation_id, storage_backend, relative_path,
                 sha256, format_original, dtype_original, shape_original,
                 element_count, compression_original)
            VALUES (?, 'external_npz', ?, ?, 'npz', ?, ?, ?, 'zip')
            """,
            (
                representation["spectral_representation_id"],
                record["derived_relative_path"],
                record["derived_sha256"],
                "wavelength=float64;reflection=float64",
                "wavelength=(3648,);reflection=(3648,)",
                int(wavelengths.size + reflection.size),
            ),
        ).lastrowid
        registered.append(
            {
                "storage_object_id": storage_id,
                "spectral_representation_id": representation["spectral_representation_id"],
                "source_file_id": record["procspec_source_file_id"],
                "artifact_path": record["derived_relative_path"],
            }
        )
    return {
        "registered_count": len(registered),
        "storage_objects": registered,
    }


def _zero_bin_findings(
    project_root: Path,
    connection: sqlite3.Connection,
    rows: dict[str, sqlite3.Row],
) -> list[dict[str, Any]]:
    findings = []
    txt_cache: dict[str, tuple[np.ndarray, np.ndarray]] = {}
    for clr in _clr_records(project_root, rows):
        txt_relative = f"Tab_delim_conversions/{clr['stem']}.txt"
        if txt_relative not in rows:
            raise ValueError(f"No TXT source for CLR name {clr['raw_name']}")
        txt_row = rows[txt_relative]
        txt_path = project_root / txt_relative
        if sha256(txt_path) != txt_row["sha256"]:
            raise ValueError(f"TXT checksum mismatch during CLR QC: {txt_relative}")
        txt_cache.setdefault(txt_relative, read_txt_spectrum(txt_path))
        wavelengths, reflection = txt_cache[txt_relative]
        clr_rep = _find_clr_representation(connection, clr["raw_name"])
        for bin_index, (bin_start, observed) in enumerate(zip(clr["bins"], clr["values"])):
            if observed != 0.0:
                continue
            bin_end = bin_start + BIN_WIDTH
            mask = (wavelengths >= bin_start) & (wavelengths < bin_end)
            if not np.any(mask):
                raise ValueError(f"Empty source bin for {clr['raw_name']} at {bin_start}")
            source_mean = float(np.mean(reflection[mask]))
            if source_mean >= 0:
                raise ValueError(f"Historical zero lacks negative source mean: {clr['raw_name']} {bin_start}")
            findings.append(
                {
                    "representation_id": clr_rep["spectral_representation_id"],
                    "raw_name": clr["raw_name"],
                    "stem": clr["stem"],
                    "bin_index": bin_index,
                    "bin_start": float(bin_start),
                    "bin_end": float(bin_end),
                    "observed_value": float(observed),
                    "source_mean": source_mean,
                    "source_relative_path": txt_relative,
                }
            )
    if len(findings) != EXPECTED_ZERO_BIN_COUNT:
        raise ValueError(f"Expected {EXPECTED_ZERO_BIN_COUNT} zero-bin findings, found {len(findings)}")
    for finding in findings:
        connection.execute(
            """
            INSERT INTO spectral_qc_annotation
                (spectral_representation_id, clr_bin_index,
                 clr_bin_start_value, clr_bin_end_value,
                 clr_wavelength_unit_descriptor, qc_category,
                 observed_value, reconstructed_value, tolerance,
                 severity, qc_status, evidence_note)
            VALUES (?, ?, ?, ?, 'nm',
                    'historical_clr_zero_negative_source_bin_mean',
                    ?, ?, ?, 'warning', 'flagged', ?)
            """,
            (
                finding["representation_id"], finding["bin_index"],
                finding["bin_start"], finding["bin_end"],
                finding["observed_value"], max(0.0, finding["source_mean"]),
                REFLECTION_TOLERANCE,
                (
                    "Observed historical CLR value is zero; source TXT bin mean "
                    f"is {finding['source_mean']:.17g}. max(0, mean(...)) is a "
                    "reconstructed numerical relationship, not confirmation of the historical algorithm. "
                    f"Source={finding['source_relative_path']}; raw_name={finding['raw_name']}"
                ),
            ),
        )
    return findings


def _numerical_report(
    project_root: Path,
    manifest: dict[str, Any],
    findings: list[dict[str, Any]],
) -> str:
    arrays = []
    per_spectrum = []
    for record in manifest["records"]:
        wavelengths, reflection = read_npz(project_root / record["derived_relative_path"])
        extreme_mask = reflection <= EXTREME_NEGATIVE_THRESHOLD
        boundary_mask = np.zeros(reflection.shape, dtype=bool)
        boundary_mask[:BOUNDARY_POINTS] = True
        boundary_mask[-BOUNDARY_POINTS:] = True
        per_spectrum.append(
            {
                "name": record["proc_spec_stem_observed"],
                "minimum": float(reflection.min()),
                "minimum_wavelength": float(wavelengths[int(np.argmin(reflection))]),
                "maximum": float(reflection.max()),
                "negative_count": int(np.sum(reflection < 0)),
                "extreme_negative_count": int(np.sum(extreme_mask)),
                "boundary_extreme_negative_count": int(np.sum(extreme_mask & boundary_mask)),
            }
        )
        arrays.append(reflection)
    all_values = np.concatenate(arrays)
    negative_count = int(np.sum(all_values < 0))
    extreme_count = int(np.sum(all_values <= EXTREME_NEGATIVE_THRESHOLD))
    boundary_extreme = sum(item["boundary_extreme_negative_count"] for item in per_spectrum)
    zero_extreme = [item for item in findings if item["source_mean"] <= EXTREME_NEGATIVE_THRESHOLD]
    zero_by_spectrum: dict[str, int] = {}
    for item in findings:
        zero_by_spectrum[item["stem"]] = zero_by_spectrum.get(item["stem"], 0) + 1
    top_negative = sorted(per_spectrum, key=lambda item: item["minimum"])[:10]
    top_zero = sorted(zero_by_spectrum.items(), key=lambda item: (-item[1], item[0]))[:10]
    lines = [
        "# Stage 6D.2 — Spectral storage and numerical QC",
        "",
        "This report describes numerical observations only. It does not assign biological identity, biological usability, or source authority.",
        "",
        "## Validation scope",
        "",
        f"- Validated array manifest records: {len(manifest['records'])}",
        f"- High-resolution observations: {all_values.size:,}",
        f"- NPZ dtype: {manifest['records'][0]['reflection_dtype']}",
        f"- Descriptive extreme-negative threshold: values <= {EXTREME_NEGATIVE_THRESHOLD:g}",
        f"- Boundary definition: first and last {BOUNDARY_POINTS} wavelength observations",
        f"- Historical CLR zero-bin findings: {len(findings)}",
        "",
        "## High-resolution numerical observations",
        "",
        f"- Global minimum: {all_values.min():.17g}",
        f"- Global maximum: {all_values.max():.17g}",
        f"- Negative values: {negative_count:,} ({negative_count / all_values.size:.6%})",
        f"- Extreme negative values: {extreme_count:,} ({extreme_count / all_values.size:.6%})",
        f"- Extreme negatives in boundary windows: {boundary_extreme:,} ({boundary_extreme / max(extreme_count, 1):.6%} of extreme negatives)",
        f"- Quantiles (0.1%, 1%, 50%, 99%, 99.9%): {', '.join(f'{value:.6g}' for value in np.quantile(all_values, [0.001, 0.01, 0.5, 0.99, 0.999]))}",
        "",
        "### Spectra with the most extreme negative values",
        "",
        "| Spectrum | Minimum | Wavelength at minimum | Negative count | Extreme-negative count | Boundary extreme count |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    lines.extend(
        f"| {item['name']} | {item['minimum']:.6g} | {item['minimum_wavelength']:.6g} | {item['negative_count']:,} | {item['extreme_negative_count']:,} | {item['boundary_extreme_negative_count']:,} |"
        for item in top_negative
    )
    lines.extend(
        [
            "",
            "## CLR zero-floor relationship",
            "",
            f"- All {len(findings)} registered findings have observed CLR value 0 and a negative corresponding TXT bin mean.",
            f"- Findings with source-bin mean <= {EXTREME_NEGATIVE_THRESHOLD:g}: {len(zero_extreme)}.",
            "- The QC annotation preserves the observed CLR zero and the negative source-bin mean separately.",
            "- The numerical relationship `max(0, mean(...))` is recorded as reconstructed evidence; it does not confirm the historical CLR implementation.",
            "",
            "### Spectra with the most CLR zero bins",
            "",
            "| Spectrum | Zero-bin count |",
            "|---|---:|",
        ]
    )
    lines.extend(f"| {name} | {count} |" for name, count in top_zero)
    lines.extend(
        [
            "",
            "## Interpretation limits and unresolved questions",
            "",
            "- Negative and extreme values are preserved numerical observations, not confirmed measurement errors.",
            "- Boundary concentration was assessed descriptively using the stated 100-point windows; no instrument or biological cause was inferred.",
            "- The relationship between extreme high-resolution values and CLR zero bins is numerical correspondence only.",
            "- Unit descriptors remain the original instrument/software descriptors; percent-reflectance interpretation is not finalized.",
            "- No biological sample linkage, exclusion, clipping, normalization, or usability decision was made.",
        ]
    )
    return "\n".join(lines) + "\n"


def run(
    project_root: Path,
    database_path: Path,
    manifest_path: Path,
    report_path: Path,
) -> dict[str, Any]:
    if report_path.exists():
        raise FileExistsError(f"Refusing to overwrite QC report: {report_path}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    connection = sqlite3.connect(database_path)
    connection.execute("PRAGMA foreign_keys = ON")
    try:
        storage = _register_storage(connection, project_root, manifest)
        rows = _source_rows(connection)
        findings = _zero_bin_findings(project_root, connection, rows)
        connection.commit()
        if connection.execute("PRAGMA foreign_key_check").fetchall():
            raise RuntimeError("Foreign-key validation failed")
        if connection.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise RuntimeError("SQLite integrity check failed")
        report = _numerical_report(project_root, manifest, findings)
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(report, encoding="utf-8")
        result = {
            "storage_objects": storage["registered_count"],
            "zero_bin_annotations": len(findings),
            "sample_linkages": connection.execute("SELECT COUNT(*) FROM spectral_sample_linkage").fetchone()[0],
            "report_path": str(report_path),
        }
        return result
    finally:
        connection.close()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--project-root", type=Path, default=PROJECT_ROOT)
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    result = run(
        args.project_root.resolve(), args.database.resolve(),
        args.manifest.resolve(), args.report.resolve(),
    )
    for key, value in result.items():
        print(f"{key}={value}")
    print("spectral_storage_and_qc: PASS")


if __name__ == "__main__":
    main()
