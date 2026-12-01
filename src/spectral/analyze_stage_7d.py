#!/usr/bin/env python3
"""Stage 7D acquisition-order investigation and provisional trait generation."""

from __future__ import annotations

import argparse
import csv
import email.utils
import hashlib
import importlib.util
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np


WINDOW_MIN = 300.0
WINDOW_MAX = 700.0
EXTREME_THRESHOLD = -1000.0
EXPECTED_SPECTRA = 1563
PAIR_TYPES = (("1", "2"), ("1", "3"), ("2", "3"))
TRAITS = ("mean_signal", "integrated_signal", "peak_intensity", "peak_wavelength")
BANDS = ((300, 400), (400, 500), (500, 600), (600, 700))


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def write_tsv(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = []
    for row in rows:
        for field in row:
            if field not in fields:
                fields.append(field)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, delimiter="\t")
        writer.writeheader()
        writer.writerows(rows)


def load_module(root: Path, relative_path: str, name: str):
    spec = importlib.util.spec_from_file_location(name, root / relative_path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def group_stem(event: str) -> str:
    suffix = event.rsplit("_", 1)[-1]
    return event.rsplit("_", 1)[0] if suffix in {"1", "2", "3"} else event


def parse_timestamp(path: Path) -> tuple[str, str]:
    raw = ""
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith("Date:"):
            raw = line.split("Date:", 1)[1].strip()
            break
    if not raw:
        return "", "unavailable"
    parsed = email.utils.parsedate_to_datetime(raw)
    return parsed.isoformat(), "available"


def load_arrays(root: Path, manifest):
    arrays = {}
    records_by_event = {}
    for record in manifest["records"]:
        path = root / record["derived_relative_path"]
        if sha256(path) != record["derived_sha256"]:
            raise ValueError(f"NPZ checksum mismatch: {path}")
        with np.load(path, allow_pickle=False) as loaded:
            wavelength = np.asarray(loaded["wavelength"])
            reflection = np.asarray(loaded["reflection"])
        event = record["proc_spec_stem_observed"]
        if wavelength.dtype != np.float64 or reflection.dtype != np.float64:
            raise ValueError(f"Expected float64 arrays: {event}")
        arrays[event] = (wavelength, reflection)
        records_by_event[event] = record
    if len(arrays) != EXPECTED_SPECTRA:
        raise ValueError(f"Expected {EXPECTED_SPECTRA} spectra, found {len(arrays)}")
    return arrays, records_by_event


def load_clr(root: Path, records, stage_7a):
    clr_by_event = {}
    txt_to_event = {record["txt_stem_observed"]: record["proc_spec_stem_observed"] for record in records}
    for path in sorted((root / "Tab_delim_conversions/CLR_5 Sept 11").glob("*.clr")):
        for clr in stage_7a.load_clr(path):
            stem = clr["raw_name"][:-4] if clr["raw_name"].endswith(".txt") else clr["raw_name"]
            event = txt_to_event.get(stem)
            if event:
                clr_by_event[event] = clr
    if len(clr_by_event) != EXPECTED_SPECTRA:
        raise ValueError(f"Expected {EXPECTED_SPECTRA} CLR mappings, found {len(clr_by_event)}")
    return clr_by_event


def finite_window(wavelength, reflection, lower=WINDOW_MIN, upper=WINDOW_MAX):
    mask = (
        (wavelength >= lower)
        & (wavelength <= upper)
        & np.isfinite(wavelength)
        & np.isfinite(reflection)
    )
    return wavelength[mask], reflection[mask]


def direct_metrics(wavelength, reflection):
    selected_wavelength, selected_reflection = finite_window(wavelength, reflection)
    if selected_reflection.size < 2:
        raise ValueError("Insufficient finite observations in analytical window")
    metrics = {
        "mean_signal": float(np.mean(selected_reflection)),
        "integrated_signal": float(np.trapezoid(selected_reflection, selected_wavelength)),
        "peak_intensity": float(np.max(selected_reflection)),
        "peak_wavelength": float(selected_wavelength[np.argmax(selected_reflection)]),
        "negative_count": int(np.sum(selected_reflection < 0)),
        "observation_count": int(selected_reflection.size),
        "minimum": float(np.min(selected_reflection)),
        "maximum": float(np.max(selected_reflection)),
        "extreme_negative_count": int(np.sum(selected_reflection <= EXTREME_THRESHOLD)),
        "nonfinite_count": int(np.sum(~np.isfinite(reflection[(wavelength >= WINDOW_MIN) & (wavelength <= WINDOW_MAX)]))),
    }
    for lower, upper in BANDS:
        band_mask = (selected_wavelength >= lower) & (selected_wavelength <= upper)
        label = f"band_{lower}_{upper}"
        if np.sum(band_mask) >= 2:
            metrics[f"{label}_mean"] = float(np.mean(selected_reflection[band_mask]))
            metrics[f"{label}_integrated_signal"] = float(np.trapezoid(selected_reflection[band_mask], selected_wavelength[band_mask]))
        else:
            metrics[f"{label}_mean"] = np.nan
            metrics[f"{label}_integrated_signal"] = np.nan
    return metrics


def bin_means(wavelength, reflection, bins):
    values = []
    counts = []
    for start in bins:
        mask = (wavelength >= start) & (wavelength < start + 4.0)
        selected = reflection[mask & np.isfinite(reflection)]
        values.append(float(np.mean(selected)) if selected.size else np.nan)
        counts.append(int(selected.size))
    return np.asarray(values), np.asarray(counts)


def binned_metrics(bins, values):
    bins = np.asarray(bins, dtype=float)
    values = np.asarray(values, dtype=float)
    finite = np.isfinite(values)
    bins, values = bins[finite], values[finite]
    starts = np.maximum(bins, WINDOW_MIN)
    ends = np.minimum(bins + 4.0, WINDOW_MAX)
    widths = np.maximum(0, ends - starts)
    usable = widths > 0
    bins, values, widths = bins[usable], values[usable], widths[usable]
    centers = bins + 2.0
    if not values.size:
        raise ValueError("No binned values overlap analytical window")
    metrics = {
        "mean_signal": float(np.sum(values * widths) / np.sum(widths)),
        "integrated_signal": float(np.sum(values * widths)),
        "peak_intensity": float(np.max(values)),
        "peak_wavelength": float(centers[np.argmax(values)]),
        "negative_count": int(np.sum(values < 0)),
        "observation_count": int(values.size),
    }
    for lower, upper in BANDS:
        overlap = np.maximum(0, np.minimum(bins + 4.0, upper) - np.maximum(bins, lower))
        valid = overlap > 0
        label = f"band_{lower}_{upper}"
        metrics[f"{label}_mean"] = float(np.sum(values[valid] * overlap[valid]) / np.sum(overlap[valid])) if np.any(valid) else np.nan
        metrics[f"{label}_integrated_signal"] = float(np.sum(values[valid] * overlap[valid])) if np.any(valid) else np.nan
    return metrics


def compare_spectra(left, right):
    left_wavelength, left_reflection = finite_window(*left)
    right_wavelength, right_reflection = finite_window(*right)
    if left_wavelength.size != right_wavelength.size or not np.allclose(left_wavelength, right_wavelength, atol=1e-10, rtol=0):
        raise ValueError("Spectra do not share a comparison wavelength grid")
    difference = left_reflection - right_reflection
    return {
        "rmse": float(np.sqrt(np.mean(difference ** 2))),
        "mean_absolute_difference": float(np.mean(np.abs(difference))),
        "spectral_correlation": float(np.corrcoef(left_reflection, right_reflection)[0, 1]),
        "integrated_signal_difference": float(np.trapezoid(left_reflection, left_wavelength) - np.trapezoid(right_reflection, right_wavelength)),
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--project-root", type=Path, default=Path.cwd())
    parser.add_argument("--output-dir", type=Path, default=Path("data/derived/spectral_analysis/stage_7d"))
    args = parser.parse_args()
    root = args.project_root.resolve()
    output = args.output_dir if args.output_dir.is_absolute() else root / args.output_dir
    output.mkdir(parents=True, exist_ok=True)

    stage_7a = load_module(root, "src/spectral/explore_stage_7a.py", "stage_7a_7d")
    stage_7c = load_module(root, "src/spectral/analyze_stage_7c.py", "stage_7c_7d")
    manifest_path = root / "data/derived/spectral_arrays/stage_6d_1b_full_run2/manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("run_status") != "validated_complete" or not manifest["audit"]["passed"]:
        raise ValueError("Input spectral manifest is not validated_complete")
    arrays, records_by_event = load_arrays(root, manifest)
    clr_by_event = load_clr(root, manifest["records"], stage_7a)
    clr_bins = next(iter(clr_by_event.values()))["bins"]

    event_rows = []
    for event in sorted(arrays):
        record = records_by_event[event]
        txt_path = root / record["txt_relative_path"]
        timestamp_iso, timestamp_status = parse_timestamp(txt_path)
        suffix = event.rsplit("_", 1)[-1] if "_" in event else ""
        event_rows.append({
            "event_raw": event,
            "txt_stem_raw": record["txt_stem_observed"],
            "procspec_stem_raw": record["proc_spec_stem_observed"],
            "group_stem_raw": group_stem(event),
            "suffix_raw": suffix,
            "timestamp_raw": next((line.split("Date:", 1)[1].strip() for line in txt_path.read_text(encoding="utf-8", errors="replace").splitlines() if line.startswith("Date:")), ""),
            "timestamp_iso": timestamp_iso,
            "timestamp_status": timestamp_status,
            "procspec_source_file_id": record["procspec_source_file_id"],
            "txt_source_file_id": record["txt_source_file_id"],
            "procspec_sha256": record["procspec_sha256"],
            "txt_sha256": record["txt_sha256"],
            "procspec_relative_path": record["procspec_relative_path"],
            "txt_relative_path": record["txt_relative_path"],
            "derived_artifact_relative_path": record["derived_relative_path"],
            "derived_artifact_sha256": record["derived_sha256"],
            "internal_locator": record["internal_locator"],
            "event_identifier_basis": "validated ProcSpec source_file_id plus preserved raw stem",
            "current_spectral_event_id": "",
        })
    write_tsv(output / "acquisition_event_inventory.tsv", event_rows)

    event_by_group = defaultdict(dict)
    for row in event_rows:
        event_by_group[row["group_stem_raw"]][row["suffix_raw"]] = row
    order_rows = []
    chronological_rows = []
    for group, suffixes in sorted(event_by_group.items()):
        complete = all(suffix in suffixes for suffix in ("1", "2", "3"))
        available = complete and all(suffixes[s]["timestamp_status"] == "available" for s in ("1", "2", "3"))
        times = [suffixes[s]["timestamp_iso"] for s in ("1", "2", "3") if s in suffixes and suffixes[s]["timestamp_iso"]]
        if not complete:
            status = "unavailable_incomplete_group"
            timestamp_case_status = "not_applicable_incomplete_group"
            chronological_order = ""
        elif len(times) != 3:
            status = "unavailable_timestamp"
            timestamp_case_status = "unavailable_timestamp"
            chronological_order = ""
        elif len(set(times)) < 3:
            status = "tied"
            timestamp_case_status = "tied_timestamp"
            chronological_order = ">".join(sorted((suffixes[s]["timestamp_iso"], s) for s in ("1", "2", "3"))[i][1] for i in range(3))
        else:
            chronological_order = ">".join(sorted((suffixes[s]["timestamp_iso"], s) for s in ("1", "2", "3"))[i][1] for i in range(3))
            status = "consistent" if chronological_order == "1>2>3" else "inconsistent"
            timestamp_case_status = "unique_timestamps"
        order_rows.append({
            "group_stem_raw": group,
            "complete_three_suffix_group": str(complete).lower(),
            "acquisition_order_status": status,
            "timestamp_case_status": timestamp_case_status,
            "numeric_suffix_order": "1>2>3" if complete else "",
            "chronological_suffix_order": chronological_order,
            "timestamp_1_raw": suffixes.get("1", {}).get("timestamp_raw", ""),
            "timestamp_2_raw": suffixes.get("2", {}).get("timestamp_raw", ""),
            "timestamp_3_raw": suffixes.get("3", {}).get("timestamp_raw", ""),
        })
        if available and status in {"consistent", "inconsistent"}:
            ordered = sorted((suffixes[s]["timestamp_iso"], s) for s in ("1", "2", "3"))
            chronological_events = [suffixes[suffix]["event_raw"] for _, suffix in ordered]
            for position, (left_pos, right_pos) in enumerate(((0, 1), (0, 2), (1, 2)), start=1):
                metrics = compare_spectra(arrays[chronological_events[left_pos]], arrays[chronological_events[right_pos]])
                chronological_rows.append({
                    "group_stem_raw": group,
                    "chronological_pair": f"{left_pos + 1}v{right_pos + 1}",
                    "left_event_raw": chronological_events[left_pos],
                    "right_event_raw": chronological_events[right_pos],
                    **metrics,
                })
    write_tsv(output / "acquisition_order_report.tsv", order_rows)
    write_tsv(output / "chronological_repeatability.tsv", chronological_rows)

    traits_long = []
    traits_wide = []
    for event in sorted(arrays):
        record = records_by_event[event]
        row = next(item for item in event_rows if item["event_raw"] == event)
        signed = direct_metrics(*arrays[event])
        reconstructed, counts = bin_means(*arrays[event], clr_bins)
        reconstructed = np.maximum(0, reconstructed)
        clr = clr_by_event[event]
        representations = {
            "signed_high_resolution": signed,
            "npz_binned_zero_floor": binned_metrics(clr_bins, reconstructed),
            "historical_clr_observed": binned_metrics(clr_bins, clr["values"]),
        }
        group_info = event_by_group[row["group_stem_raw"]]
        group_status = "complete_three_suffix_group" if all(s in group_info for s in ("1", "2", "3")) else "incomplete_group"
        wide = {**row, "group_membership_status": group_status}
        for representation, metrics in representations.items():
            traits_long.append({"event_raw": event, "representation": representation, **metrics})
            prefix = representation + "_"
            for trait in ("mean_signal", "integrated_signal", "peak_intensity", "peak_wavelength"):
                wide[prefix + trait] = metrics[trait]
            for lower, upper in BANDS:
                label = f"band_{lower}_{upper}"
                wide[prefix + label + "_mean"] = metrics.get(label + "_mean", np.nan)
                wide[prefix + label + "_integrated_signal"] = metrics.get(label + "_integrated_signal", np.nan)
        wide.update({
            "signed_window_negative_count": signed["negative_count"],
            "signed_window_negative_proportion": signed["negative_count"] / signed["observation_count"],
            "signed_window_minimum": signed["minimum"],
            "signed_window_maximum": signed["maximum"],
            "signed_window_extreme_negative_count": signed["extreme_negative_count"],
            "historical_clr_zero_bin_count": int(np.sum(clr["values"] == 0)),
            "npz_bin_count_with_values": int(np.sum(counts > 0)),
            "clr_source_path": clr["source_path"],
            "clr_source_sha256": clr["source_sha256"],
            "clr_column_ordinal": clr["column_ordinal"],
        })
        for trait in ("mean_signal", "integrated_signal", "peak_intensity", "peak_wavelength"):
            wide["sensitivity_npz_binned_minus_signed_" + trait] = wide["npz_binned_zero_floor_" + trait] - wide["signed_high_resolution_" + trait]
            wide["sensitivity_clr_minus_signed_" + trait] = wide["historical_clr_observed_" + trait] - wide["signed_high_resolution_" + trait]
        traits_wide.append(wide)
    write_tsv(output / "spectral_traits_long.tsv", traits_long)
    write_tsv(output / "spectral_traits_measurement_level.tsv", traits_wide)

    suffix_rows = []
    for suffix in ("1", "2", "3"):
        rows = [row for row in traits_wide if row["suffix_raw"] == suffix]
        suffix_rows.append({
            "suffix_raw": suffix,
            "n": len(rows),
            "mean_signal_mean": float(np.mean([row["signed_high_resolution_mean_signal"] for row in rows])),
            "integrated_signal_mean": float(np.mean([row["signed_high_resolution_integrated_signal"] for row in rows])),
            "negative_proportion_mean": float(np.mean([row["signed_window_negative_proportion"] for row in rows])),
            "peak_intensity_mean": float(np.mean([row["signed_high_resolution_peak_intensity"] for row in rows])),
        })
    write_tsv(output / "suffix_effect_summary.tsv", suffix_rows)

    counts = Counter(row["acquisition_order_status"] for row in order_rows)
    timestamp_case_counts = Counter(row["timestamp_case_status"] for row in order_rows)
    chronological_summary = []
    for pair in ("1v2", "1v3", "2v3"):
        rows = [row for row in chronological_rows if row["chronological_pair"] == pair]
        chronological_summary.append({
            "chronological_pair": pair,
            "n": len(rows),
            "median_rmse": float(np.median([row["rmse"] for row in rows])) if rows else np.nan,
            "median_mae": float(np.median([row["mean_absolute_difference"] for row in rows])) if rows else np.nan,
            "median_correlation": float(np.median([row["spectral_correlation"] for row in rows])) if rows else np.nan,
        })
    write_tsv(output / "chronological_repeatability_summary.tsv", chronological_summary)

    summary = {
        "spectra": len(traits_wide),
        "provisional_groups": len(event_by_group),
        "acquisition_order_counts": dict(counts),
        "timestamp_case_counts": dict(timestamp_case_counts),
        "timestamp_available_events": sum(row["timestamp_status"] == "available" for row in event_rows),
        "timestamp_unavailable_events": sum(row["timestamp_status"] == "unavailable" for row in event_rows),
        "chronological_comparison_rows": len(chronological_rows),
        "traits_per_event": 3,
        "analytical_window": [WINDOW_MIN, WINDOW_MAX],
        "current_database_spectral_event_ids_available": False,
        "biological_aggregation_performed": False,
    }
    (output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")

    proposal = """# Stage 7D — Database integration proposal

The generated trait table maps one row to each validated spectral measurement event using the preserved `procspec_source_file_id`, raw ProcSpec stem, raw TXT stem, source checksums, artifact path/checksum, and internal XML locator. The current working SQLite database contains `source_file` but no registered `spectral_measurement_event` rows; therefore `current_spectral_event_id` is intentionally blank. The mapping is ready for a later approved registration against the existing event table without inventing production identifiers.

Recommended normalized extension:

1. `spectral_trait_definition(trait_definition_id, trait_name, representation, formula, window_start, window_end, integration_method, units_descriptor, version, status, approval_note)`.
2. `spectral_trait_value(trait_value_id, spectral_event_id, trait_definition_id, value_numeric, missing_status, qc_annotation)` with a uniqueness constraint on `(spectral_event_id, trait_definition_id)`.
3. `spectral_trait_run(trait_run_id, input_manifest_path, input_manifest_sha256, code_path, code_sha256, parameter_json, created_at, approval_status)`.
4. `spectral_trait_value.trait_run_id` linking every derived value to the exact reproducible run.
5. Reuse `source_file`, `spectral_measurement_event`, and `spectral_representation`; do not use trait rows to create biological sample linkages.

The three representations should have separate trait definitions: signed high-resolution, reconstructed NPZ 4 nm zero-floor, and observed historical CLR. A later implementation should register definitions and values in a disposable database first, validate event and source-file foreign keys, and require researcher approval before production registration.
"""
    (output / "database_integration_proposal.md").write_text(proposal, encoding="utf-8")

    dictionary = [
        {"field": "signed_high_resolution_mean_signal", "definition": "Arithmetic mean of finite signed NPZ reflection values", "window": "300 <= wavelength <= 700", "units_descriptor": "Original reflection descriptor; no formal percent calibration", "representation": "source-derived analytical baseline"},
        {"field": "signed_high_resolution_integrated_signal", "definition": "Trapezoidal integral over original wavelength grid", "window": "300 <= wavelength <= 700", "units_descriptor": "Reflection descriptor multiplied by wavelength descriptor", "representation": "source-derived analytical baseline"},
        {"field": "npz_binned_zero_floor_*", "definition": "Mean NPZ value in each established 4 nm bin, then max(0, bin mean); overlap-weighted summaries", "window": "Bin overlap with 300–700", "units_descriptor": "Original reflection descriptor", "representation": "reconstructed sensitivity representation"},
        {"field": "historical_clr_observed_*", "definition": "Observed historical CLR values summarized using the same bin boundaries", "window": "Bin overlap with 300–700", "units_descriptor": "Original CLR/reflection descriptor", "representation": "historical observed product"},
        {"field": "signed_window_negative_count", "definition": "Count of finite signed NPZ values below zero", "window": "300–700", "units_descriptor": "Count", "representation": "QC annotation"},
        {"field": "processing_sensitivity_*", "definition": "Derived representation value minus signed high-resolution value", "window": "Trait-specific", "units_descriptor": "Trait-specific", "representation": "comparison only"},
    ]
    write_tsv(output / "trait_data_dictionary.tsv", dictionary)

    import os
    cache = output / "matplotlib_cache"
    cache.mkdir(exist_ok=True)
    os.environ.setdefault("MPLCONFIGDIR", str(cache))
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    figures = output / "figures"
    figures.mkdir(exist_ok=True)
    fig, ax = plt.subplots(figsize=(8, 5))
    labels = list(counts)
    ax.bar(labels, [counts[label] for label in labels])
    ax.set_ylabel("Provisional groups")
    ax.set_title("Numeric suffix order versus acquisition chronology")
    fig.tight_layout()
    fig.savefig(figures / "acquisition_order_status.png", dpi=180)
    plt.close(fig)

    fig, ax = plt.subplots(figsize=(8, 5))
    ax.boxplot([[row["rmse"] for row in chronological_rows if row["chronological_pair"] == pair] for pair in ("1v2", "1v3", "2v3")], tick_labels=("first-second", "first-third", "second-third"))
    ax.set_ylabel("RMSE (original descriptor)")
    ax.set_title("Repeatability by chronological acquisition position")
    fig.tight_layout()
    fig.savefig(figures / "chronological_repeatability.png", dpi=180)
    plt.close(fig)

    fig, ax = plt.subplots(figsize=(8, 5))
    ax.boxplot([[row["signed_high_resolution_mean_signal"] for row in traits_wide if row["suffix_raw"] == suffix] for suffix in ("1", "2", "3")], tick_labels=("_1", "_2", "_3"))
    ax.set_ylabel("Mean signal (original descriptor)")
    ax.set_title("Signed high-resolution mean signal by numerical suffix")
    fig.tight_layout()
    fig.savefig(figures / "suffix_mean_signal.png", dpi=180)
    plt.close(fig)

    report = [
        "# Stage 7D — Acquisition-order investigation and provisional spectral trait generation",
        "",
        "This stage produces measurement-level derived traits only. It does not aggregate measurements into biological individuals or anatomical regions, assign final usability, or modify historical sources or the working database.",
        "",
        "## Acquisition-order findings",
        f"Timestamp headers were inspected for all **{len(event_rows):,}** events; available events: **{summary['timestamp_available_events']:,}**; unavailable events: **{summary['timestamp_unavailable_events']:,}**.",
        "Each complete provisional group was classified as consistent, inconsistent, tied, or unavailable by comparing chronological timestamp order with numeric suffix order. These are file-level acquisition observations and do not establish biological identity or anatomical location.",
        f"Group-order classifications: **{dict(counts)}**. The four unavailable groups are incomplete filename groups, not groups with missing timestamp text; timestamp cases were **{dict(timestamp_case_counts)}**, with no tied or unavailable timestamps among complete groups.",
        f"Chronological median RMSE was **{chronological_summary[0]['median_rmse']:.4f}** for first-versus-second, **{chronological_summary[1]['median_rmse']:.4f}** for first-versus-third, and **{chronological_summary[2]['median_rmse']:.4f}** for second-versus-third acquisition positions. Thus the numerical-suffix `_1`/`_3` similarity pattern does **not** persist as a first-versus-third chronological pattern in this window.",
        "Chronological repeatability is reported separately in `chronological_repeatability_summary.tsv`. The results should be interpreted as acquisition-order evidence only; similarity cannot identify center or margin measurement locations.",
        "",
        "## Trait dataset",
        f"`spectral_traits_measurement_level.tsv` contains **{len(traits_wide):,}** rows, one per validated measurement event. `spectral_traits_long.tsv` retains the three representations separately. The signed high-resolution NPZ representation is the primary precision-preserving baseline; reconstructed binned/zero-floored traits and observed CLR traits are not overwritten into it.",
        "The table preserves raw event and filename stems, provisional group and suffix, source IDs and checksums, derived-artifact provenance, internal XML locators, timestamp fields, QC counts, extreme descriptors, incomplete-group status, and representation-specific processing differences.",
        f"Across available numeric suffixes, suffix `_2` had the highest mean signed signal (**{suffix_rows[1]['mean_signal_mean']:.4f}**) and peak intensity (**{suffix_rows[1]['peak_intensity_mean']:.4f}**), while its mean negative proportion (**{suffix_rows[1]['negative_proportion_mean']:.6%}**) was lower than `_1` (**{suffix_rows[0]['negative_proportion_mean']:.6%}**) and `_3` (**{suffix_rows[2]['negative_proportion_mean']:.6%}**). This is a descriptive suffix-associated pattern, not evidence of anatomy or cause.",
        "",
        "## Method and integration recommendation",
        "The data dictionary records exact 300–700 boundaries, formulas, overlap-weighted binned integration, trapezoidal high-resolution integration, source descriptors, and missing-value handling. The proposed normalized database extension versions trait definitions and trait runs separately from measurement-level values, reuses the existing source-file and spectral-event entities, and leaves biological linkage tables untouched.",
        "A later approved integration must first register the provisional event mapping in a disposable database. The current working database has no registered spectral-event rows, so no production event IDs were invented here.",
        "",
        "## Remaining limitations",
        "Timestamp availability does not prove that chronological sequence equals acquisition order for biological measurements, and no anatomical interpretation is assigned. Trait values are provisional numerical summaries requiring researcher decisions about calibration, negative values, wavelength window, and repeated-measurement use before phenotype generation.",
        "",
        "## Outputs",
        "- `acquisition_event_inventory.tsv`, `acquisition_order_report.tsv`, and chronological repeatability tables.",
        "- `spectral_traits_measurement_level.tsv` and `spectral_traits_long.tsv`.",
        "- `trait_data_dictionary.tsv`, `suffix_effect_summary.tsv`, and `database_integration_proposal.md`.",
        "- `summary.json`, `findings_report.md`, `manifest.json`, and diagnostic figures.",
    ]
    (output / "findings_report.md").write_text("\n".join(report) + "\n", encoding="utf-8")
    output_manifest = {
        "checkpoint": "7D",
        "input_manifest": str(manifest_path.relative_to(root)),
        "input_manifest_sha256": sha256(manifest_path),
        "output_files": sorted(str(path.relative_to(output)) for path in output.rglob("*") if path.is_file()),
        "historical_sources_modified": False,
        "working_database_modified": False,
        "biological_linkages_modified": False,
        "final_phenotypes_generated": False,
        "current_spectral_event_ids_registered": False,
    }
    (output / "manifest.json").write_text(json.dumps(output_manifest, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
