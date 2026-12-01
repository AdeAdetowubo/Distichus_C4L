#!/usr/bin/env python3
"""Extract precise reflection arrays from selected historical ProcSpec archives.

The source archives are treated as read-only. This module intentionally parses
only the inline reflection certificate and wavelength arrays needed for the
approved derived artifact; it does not normalize names, floor values, or infer
biological identity.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sqlite3
import tempfile
import zipfile
from datetime import datetime, timezone
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np


PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_NAMES = ("E001_1", "PP090_1", "E059_1")
WAVELENGTH_TOLERANCE = 0.0050001
REFLECTION_TOLERANCE = 0.0005001
REFLECTION_DESCRIPTOR = (
    "com.oceanoptics.spectrasuite.unitdescriptors.ReflectionIntensityDescriptor"
)
WAVELENGTH_DESCRIPTOR = (
    "com.oceanoptics.spectrasuite.unitdescriptors.WavelengthDescriptor"
)


@dataclass(frozen=True)
class ExtractedArrays:
    wavelengths: np.ndarray
    reflection: np.ndarray
    archive_member: str
    certificate_ordinal: int
    wavelength_unit_descriptor: str
    measurement_unit_descriptor: str
    parser_note: str


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _double_values(fragment: str) -> np.ndarray:
    values = re.findall(r"<double>(.*?)</double>", fragment, flags=re.DOTALL)
    if not values:
        raise ValueError("No serialized double values found")
    return np.asarray([float(value.strip()) for value in values], dtype=np.float64)


def _certificate_blocks(xml_text: str) -> list[str]:
    return re.findall(
        r"<com\.oceanoptics\.spectrasuite\.processors\.ProcessedSpectrumCertificate>"
        r"(.*?)"
        r"</com\.oceanoptics\.spectrasuite\.processors\.ProcessedSpectrumCertificate>",
        xml_text,
        flags=re.DOTALL,
    )


def extract_proc_spec(path: Path) -> ExtractedArrays:
    """Extract the inline reflection certificate without rewriting the archive."""

    with zipfile.ZipFile(path) as archive:
        members = [name for name in archive.namelist() if name.startswith("ps_") and name.endswith(".xml")]
        if len(members) != 1:
            raise ValueError(f"Expected one ps_ XML member in {path}")
        member = members[0]
        xml_text = archive.read(member).decode("utf-8", errors="replace")

    blocks = _certificate_blocks(xml_text)
    candidates: list[tuple[int, str, np.ndarray]] = []
    for ordinal, block in enumerate(blocks, start=1):
        descriptor_match = re.search(
            r'<yUnits\s+class="([^"]*ReflectionIntensityDescriptor[^"]*)"',
            block,
        )
        pixels_match = re.search(
            r"<processedPixels>\s*(.*?)\s*</processedPixels>",
            block,
            flags=re.DOTALL,
        )
        if descriptor_match and pixels_match:
            candidates.append((ordinal, descriptor_match.group(1), _double_values(pixels_match.group(1))))
    if len(candidates) != 1:
        raise ValueError(f"Expected one inline reflection certificate in {path}; found {len(candidates)}")
    certificate_ordinal, measurement_descriptor, reflection = candidates[0]

    wavelength_blocks = re.findall(
        r"<channelWavelengths>\s*(.*?)\s*</channelWavelengths>",
        xml_text,
        flags=re.DOTALL,
    )
    wavelength_candidates = [_double_values(block) for block in wavelength_blocks]
    wavelength_candidates = [array for array in wavelength_candidates if array.size == reflection.size]
    if len(wavelength_candidates) != 1:
        raise ValueError(
            f"Expected one wavelength array matching reflection length in {path}; "
            f"found {len(wavelength_candidates)}"
        )
    return ExtractedArrays(
        wavelengths=wavelength_candidates[0],
        reflection=reflection,
        archive_member=member,
        certificate_ordinal=certificate_ordinal,
        wavelength_unit_descriptor=WAVELENGTH_DESCRIPTOR,
        measurement_unit_descriptor=measurement_descriptor,
        parser_note=(
            "Historical ProcSpec XML was decoded with replacement for an invalid "
            "serialized locale byte; numeric reflection and wavelength arrays were "
            "extracted from the targeted certificate blocks only."
        ),
    )


def read_txt_spectrum(path: Path) -> tuple[np.ndarray, np.ndarray]:
    lines = path.read_text(encoding="utf-8").splitlines()
    try:
        start = lines.index(">>>>>Begin Processed Spectral Data<<<<<") + 1
    except ValueError as error:
        raise ValueError(f"Processed-data marker missing from {path}") from error
    wavelengths: list[float] = []
    reflection: list[float] = []
    for line in lines[start:]:
        if line.startswith(">>>>>End"):
            break
        fields = line.split("\t")
        if len(fields) != 2:
            raise ValueError(f"Unexpected processed-data row in {path}: {line!r}")
        wavelengths.append(float(fields[0]))
        reflection.append(float(fields[1]))
    if not reflection:
        raise ValueError(f"No processed data in {path}")
    return np.asarray(wavelengths, dtype=np.float64), np.asarray(reflection, dtype=np.float64)


def compare_txt_arrays(extracted: ExtractedArrays, txt_path: Path) -> dict[str, Any]:
    txt_wavelengths, txt_reflection = read_txt_spectrum(txt_path)
    if extracted.wavelengths.shape != txt_wavelengths.shape:
        raise ValueError(f"Wavelength shape mismatch for {txt_path}")
    if extracted.reflection.shape != txt_reflection.shape:
        raise ValueError(f"Reflection shape mismatch for {txt_path}")
    wavelength_difference = float(np.max(np.abs(extracted.wavelengths - txt_wavelengths)))
    reflection_difference = float(np.max(np.abs(extracted.reflection - txt_reflection)))
    return {
        "txt_shape": list(txt_reflection.shape),
        "wavelength_max_abs_difference": wavelength_difference,
        "reflection_max_abs_difference": reflection_difference,
        "wavelength_tolerance": WAVELENGTH_TOLERANCE,
        "reflection_tolerance": REFLECTION_TOLERANCE,
        "within_tolerance": (
            wavelength_difference <= WAVELENGTH_TOLERANCE
            and reflection_difference <= REFLECTION_TOLERANCE
        ),
    }


def read_npz(path: Path) -> tuple[np.ndarray, np.ndarray]:
    """Read a derived artifact and reject missing or silently downcast arrays."""

    with np.load(path, allow_pickle=False) as artifact:
        required = {"wavelength", "reflection"}
        if set(artifact.files) != required:
            raise ValueError(f"Unexpected NPZ keys in {path}: {artifact.files}")
        wavelengths = np.asarray(artifact["wavelength"])
        reflection = np.asarray(artifact["reflection"])
    if wavelengths.dtype != np.float64 or reflection.dtype != np.float64:
        raise ValueError(f"Derived artifact is not float64 precision: {path}")
    if wavelengths.shape != reflection.shape:
        raise ValueError(f"Derived arrays have different shapes: {path}")
    return wavelengths, reflection


def _source_rows(connection: sqlite3.Connection) -> dict[str, sqlite3.Row]:
    connection.row_factory = sqlite3.Row
    rows = connection.execute("SELECT * FROM source_file").fetchall()
    return {row["relative_path"]: row for row in rows}


def _txt_stem(proc_stem: str) -> str:
    numeric_prefix_mapping = {
        f"{number}_{replicate}": f"E{number}_{replicate}"
        for number in range(118, 127)
        for replicate in range(1, 4)
    }
    numeric_prefix_mapping["PP090_1"] = "P090_1"
    return numeric_prefix_mapping.get(proc_stem, proc_stem)


def _write_manifest(path: Path, manifest: dict[str, Any]) -> None:
    path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _preflight_jobs(
    project_root: Path,
    rows: dict[str, sqlite3.Row],
    names: tuple[str, ...],
) -> list[dict[str, Any]]:
    if len(names) != len(set(names)):
        raise ValueError("Duplicate requested ProcSpec identifiers")
    jobs = []
    for proc_stem in names:
        proc_relative = f"all.DR.specs/{proc_stem}.ProcSpec"
        txt_stem = _txt_stem(proc_stem)
        txt_relative = f"Tab_delim_conversions/{txt_stem}.txt"
        if proc_relative not in rows or txt_relative not in rows:
            raise ValueError(f"Missing source_file inventory record for {proc_stem}")
        proc_row = rows[proc_relative]
        txt_row = rows[txt_relative]
        proc_path = project_root / proc_relative
        txt_path = project_root / txt_relative
        if sha256(proc_path) != proc_row["sha256"]:
            raise ValueError(f"ProcSpec checksum mismatch: {proc_relative}")
        if sha256(txt_path) != txt_row["sha256"]:
            raise ValueError(f"TXT checksum mismatch: {txt_relative}")
        jobs.append(
            {
                "proc_stem": proc_stem,
                "txt_stem": txt_stem,
                "proc_relative": proc_relative,
                "txt_relative": txt_relative,
                "proc_row": proc_row,
                "txt_row": txt_row,
                "proc_path": proc_path,
                "txt_path": txt_path,
            }
        )
    return jobs


def _save_npz_exact(path: Path, wavelengths: np.ndarray, reflection: np.ndarray) -> None:
    """Write atomically within the run directory, leaving no valid partial NPZ."""

    partial_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=path.parent, prefix=f".{path.name}.", suffix=".partial", delete=False
        ) as handle:
            partial_path = Path(handle.name)
            np.savez_compressed(handle, wavelength=wavelengths, reflection=reflection)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(partial_path, path)
    finally:
        if partial_path is not None and partial_path.exists():
            partial_path.unlink()


def _audit_manifest(
    project_root: Path,
    output_dir: Path,
    manifest: dict[str, Any],
    expected_count: int,
) -> dict[str, Any]:
    records = manifest["records"]
    artifact_paths = [record["derived_relative_path"] for record in records]
    proc_stems = [record["proc_spec_stem_observed"] for record in records]
    source_ids = [record["procspec_source_file_id"] for record in records]
    missing = []
    checksum_failures = []
    roundtrip_failures = []
    tolerance_failures = []
    for record in records:
        artifact_path = project_root / record["derived_relative_path"]
        if not artifact_path.exists():
            missing.append(record["derived_relative_path"])
            continue
        if artifact_path.stat().st_size != record["derived_size_bytes"] or sha256(artifact_path) != record["derived_sha256"]:
            checksum_failures.append(record["derived_relative_path"])
        try:
            read_npz(artifact_path)
        except ValueError:
            roundtrip_failures.append(record["derived_relative_path"])
        if not record["roundtrip_exact"] or not record["txt_comparison"]["within_tolerance"]:
            tolerance_failures.append(record["proc_spec_stem_observed"])
    expected_artifacts = {Path(path).name for path in artifact_paths}
    actual_artifacts = {path.name for path in output_dir.glob("*.npz")}
    audit = {
        "expected_record_count": expected_count,
        "manifest_record_count": len(records),
        "unique_proc_spec_stem_count": len(set(proc_stems)),
        "unique_procspec_source_file_id_count": len(set(source_ids)),
        "missing_artifacts": missing,
        "duplicate_proc_spec_stems": sorted({stem for stem in proc_stems if proc_stems.count(stem) > 1}),
        "duplicate_artifact_paths": sorted({path for path in artifact_paths if artifact_paths.count(path) > 1}),
        "unexpected_artifacts": sorted(actual_artifacts - expected_artifacts),
        "checksum_failures": checksum_failures,
        "roundtrip_failures": roundtrip_failures,
        "tolerance_failures": tolerance_failures,
    }
    audit["passed"] = all(
        [
            audit["expected_record_count"] == audit["manifest_record_count"],
            audit["unique_proc_spec_stem_count"] == expected_count,
            audit["unique_procspec_source_file_id_count"] == expected_count,
            not any(audit[key] for key in ("missing_artifacts", "duplicate_proc_spec_stems", "duplicate_artifact_paths", "unexpected_artifacts", "checksum_failures", "roundtrip_failures", "tolerance_failures")),
        ]
    )
    return audit


def extract_representatives(
    project_root: Path,
    database_path: Path,
    output_dir: Path,
    names: tuple[str, ...] = DEFAULT_NAMES,
) -> dict[str, Any]:
    if output_dir.exists() and any(output_dir.iterdir()):
        raise FileExistsError(f"Refusing to mix with existing output files: {output_dir}")
    output_dir.mkdir(parents=True, exist_ok=False)
    manifest_path = output_dir / "manifest.json"
    started_at = datetime.now(timezone.utc).isoformat()
    manifest: dict[str, Any] = {
        "stage": "6D.1B",
        "permission_mode": "approved complete derived-artifact extraction",
        "run_status": "in_progress",
        "started_at_utc": started_at,
        "completed_at_utc": None,
        "source_files_modified": False,
        "working_database_modified": False,
        "biological_identity_assigned": False,
        "biological_usability_decided": False,
        "zero_flooring_applied": False,
        "float32_conversion_applied": False,
        "requested_record_count": len(names),
        "records": [],
    }
    _write_manifest(manifest_path, manifest)
    connection = sqlite3.connect(database_path)
    rows = _source_rows(connection)
    try:
        jobs = _preflight_jobs(project_root, rows, names)
        for job in jobs:
            proc_stem = job["proc_stem"]
            txt_stem = job["txt_stem"]
            proc_relative = job["proc_relative"]
            txt_relative = job["txt_relative"]
            proc_row = job["proc_row"]
            txt_row = job["txt_row"]
            proc_path = job["proc_path"]
            txt_path = job["txt_path"]
            extracted = extract_proc_spec(proc_path)
            comparison = compare_txt_arrays(extracted, txt_path)
            if not comparison["within_tolerance"]:
                raise ValueError(f"TXT correspondence failed for {proc_stem}: {comparison}")

            artifact_name = f"{proc_stem}__reflection.npz"
            artifact_path = output_dir / artifact_name
            _save_npz_exact(artifact_path, extracted.wavelengths, extracted.reflection)
            roundtrip_wavelength, roundtrip_reflection = read_npz(artifact_path)
            if not np.array_equal(roundtrip_wavelength, extracted.wavelengths) or not np.array_equal(roundtrip_reflection, extracted.reflection):
                raise ValueError(f"NPZ round-trip mismatch for {proc_stem}")
            try:
                artifact_reference = str(artifact_path.relative_to(project_root))
            except ValueError:
                artifact_reference = str(artifact_path)
            manifest["records"].append(
                {
                    "proc_spec_stem_observed": proc_stem,
                    "txt_stem_observed": txt_stem,
                    "file_correspondence_status": "candidate_name_anomaly" if proc_stem != txt_stem else "exact_stem",
                    "procspec_source_file_id": proc_row["source_file_id"],
                    "procspec_relative_path": proc_relative,
                    "procspec_sha256": proc_row["sha256"],
                    "txt_source_file_id": txt_row["source_file_id"],
                    "txt_relative_path": txt_relative,
                    "txt_sha256": txt_row["sha256"],
                    "archive_member": extracted.archive_member,
                    "internal_locator": (
                        f"member={extracted.archive_member};"
                        f"certificate_ordinal={extracted.certificate_ordinal};"
                        "processedPixels=inline;processedWavelengths=sourceSpectra/channelWavelengths"
                    ),
                    "array_shape": list(extracted.reflection.shape),
                    "wavelength_dtype": str(extracted.wavelengths.dtype),
                    "reflection_dtype": str(extracted.reflection.dtype),
                    "wavelength_unit_descriptor": extracted.wavelength_unit_descriptor,
                    "measurement_unit_descriptor": extracted.measurement_unit_descriptor,
                    "extraction_method": "regex_targeted_inline_reflection_certificate",
                    "parser_note": extracted.parser_note,
                    "txt_comparison": comparison,
                    "derived_relative_path": artifact_reference,
                    "derived_size_bytes": artifact_path.stat().st_size,
                    "derived_sha256": sha256(artifact_path),
                    "roundtrip_exact": True,
                }
            )
            _write_manifest(manifest_path, manifest)
        manifest["audit"] = _audit_manifest(project_root, output_dir, manifest, len(names))
        if not manifest["audit"]["passed"]:
            raise ValueError(f"Manifest audit failed: {manifest['audit']}")
        manifest["run_status"] = "validated_complete"
        manifest["completed_at_utc"] = datetime.now(timezone.utc).isoformat()
        _write_manifest(manifest_path, manifest)
    except Exception as error:
        manifest["run_status"] = "failed"
        manifest["failure"] = {"type": type(error).__name__, "message": str(error)}
        manifest["completed_at_utc"] = datetime.now(timezone.utc).isoformat()
        _write_manifest(manifest_path, manifest)
        raise
    finally:
        connection.close()
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--project-root", type=Path, default=PROJECT_ROOT)
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--names", nargs="+", default=list(DEFAULT_NAMES))
    parser.add_argument("--all", action="store_true", help="Use all inventoried ProcSpec records")
    args = parser.parse_args()
    names = tuple(args.names)
    if args.all:
        connection = sqlite3.connect(args.database)
        names = tuple(
            Path(row[0]).name.removesuffix(".ProcSpec")
            for row in connection.execute(
                "SELECT relative_path FROM source_file WHERE file_type = 'procspec' ORDER BY relative_path"
            )
        )
        connection.close()
    manifest = extract_representatives(
        args.project_root.resolve(), args.database.resolve(), args.output_dir.resolve(), names
    )
    print(f"records={len(manifest['records'])}")
    print(f"run_status={manifest['run_status']}")
    print(f"audit_passed={manifest['audit']['passed']}")
    print(f"output_dir={args.output_dir.resolve()}")
    print("spectral_array_extraction: PASS")


if __name__ == "__main__":
    main()
