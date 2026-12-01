#!/usr/bin/env python3
"""Stage 7B bounded spectral-quality and phenotype-methodology pilot.

All calculations are descriptive. The 300--700 interval is an explicit
analytical window derived from the historical CLR products, not a biological
validity rule. Raw NPZ values, historical CLR values, and reconstructed
quantities are retained as separate evidence streams.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import importlib.util
import json
from collections import defaultdict
from itertools import combinations
from pathlib import Path

import numpy as np


WINDOW_MIN = 300.0
WINDOW_MAX = 700.0
KNOWN_EXTREMES = ("E059_1", "P070_2", "P125_1")
EXPECTED_SPECTRA = 1563


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def write_tsv(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = list(rows[0]) if rows else []
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, delimiter="\t")
        writer.writeheader()
        writer.writerows(rows)


def load_stage_7a_module(root: Path):
    path = root / "src/spectral/explore_stage_7a.py"
    spec = importlib.util.spec_from_file_location("stage_7a_helpers", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def select_window(wavelength, reflection, minimum=WINDOW_MIN, maximum=WINDOW_MAX):
    mask = (
        (wavelength >= minimum)
        & (wavelength <= maximum)
        & np.isfinite(wavelength)
        & np.isfinite(reflection)
    )
    return wavelength[mask], reflection[mask]


def calculate_metrics(wavelength, reflection):
    """Calculate descriptive, non-clipped metrics for one selected window."""
    raw_window = (wavelength >= WINDOW_MIN) & (wavelength <= WINDOW_MAX)
    raw_count = int(np.sum(raw_window))
    nonfinite_count = int(np.sum(raw_window & ~np.isfinite(reflection)))
    wavelength, reflection = select_window(wavelength, reflection)
    if wavelength.size < 2:
        raise ValueError("At least two finite observations are required")
    differences = np.diff(reflection)
    wavelength_differences = np.diff(wavelength)
    slopes = np.abs(differences / wavelength_differences)
    second_differences = np.diff(reflection, n=2)
    area = float(np.trapezoid(reflection, wavelength))
    metrics = {
        "window_raw_observation_count": raw_count,
        "window_nonfinite_count": nonfinite_count,
        "window_observation_count": int(reflection.size),
        "window_negative_count": int(np.sum(reflection < 0)),
        "window_negative_proportion": float(np.mean(reflection < 0)),
        "window_minimum": float(np.min(reflection)),
        "window_maximum": float(np.max(reflection)),
        "window_mean": float(np.mean(reflection)),
        "window_median": float(np.median(reflection)),
        "window_integrated_signal": area,
        "window_peak_reflection": float(np.max(reflection)),
        "window_peak_wavelength": float(wavelength[np.argmax(reflection)]),
        "maximum_absolute_slope": float(np.max(slopes)),
        "slope_99_9_percentile": float(np.quantile(slopes, 0.999)),
        "median_absolute_slope": float(np.median(slopes)),
        "mean_absolute_second_difference": float(np.mean(np.abs(second_differences)))
        if second_differences.size
        else np.nan,
    }
    for lower, upper in ((300, 400), (400, 500), (500, 600), (600, 700)):
        band_wavelength, band_reflection = select_window(
            wavelength, reflection, lower, upper
        )
        label = f"band_{lower}_{upper}"
        if band_reflection.size:
            metrics[f"{label}_mean"] = float(np.mean(band_reflection))
            metrics[f"{label}_negative_count"] = int(np.sum(band_reflection < 0))
            metrics[f"{label}_integrated_signal"] = float(
                np.trapezoid(band_reflection, band_wavelength)
            )
        else:
            metrics[f"{label}_mean"] = np.nan
            metrics[f"{label}_negative_count"] = 0
            metrics[f"{label}_integrated_signal"] = np.nan
    return metrics


def load_arrays(root: Path, manifest: dict):
    arrays = {}
    for record in manifest["records"]:
        path = root / record["derived_relative_path"]
        if sha256(path) != record["derived_sha256"]:
            raise ValueError(f"NPZ checksum mismatch: {path}")
        with np.load(path, allow_pickle=False) as loaded:
            wavelength = np.asarray(loaded["wavelength"])
            reflection = np.asarray(loaded["reflection"])
        event = record["proc_spec_stem_observed"]
        if wavelength.dtype != np.float64 or reflection.dtype != np.float64:
            raise ValueError(f"Non-float64 artifact: {event}")
        arrays[event] = (wavelength, reflection)
    if len(arrays) != EXPECTED_SPECTRA:
        raise ValueError(f"Expected {EXPECTED_SPECTRA} arrays, found {len(arrays)}")
    return arrays


def load_clr_and_txt(root: Path, records, stage_7a):
    clr_records = []
    clr_root = root / "Tab_delim_conversions/CLR_5 Sept 11"
    for path in sorted(clr_root.glob("*.clr")):
        clr_records.extend(stage_7a.load_clr(path))
    txt_to_event = {
        record["txt_stem_observed"]: record["proc_spec_stem_observed"]
        for record in records
    }
    clr_by_event = {}
    txt_by_event = {}
    for clr in clr_records:
        raw_name = clr["raw_name"]
        txt_stem = raw_name[:-4] if raw_name.endswith(".txt") else raw_name
        event = txt_to_event.get(txt_stem)
        if event is None:
            continue
        clr_by_event[event] = clr
        txt_by_event[event] = stage_7a.load_txt_spectrum(
            root / "Tab_delim_conversions" / f"{txt_stem}.txt"
        )
    if len(clr_by_event) != EXPECTED_SPECTRA:
        raise ValueError(f"Expected {EXPECTED_SPECTRA} CLR mappings, found {len(clr_by_event)}")
    return clr_by_event, txt_by_event


def suffix_group(event: str) -> str:
    return event.rsplit("_", 1)[0] if event.rsplit("_", 1)[-1] in {"1", "2", "3"} else event


def suffix_comparisons(arrays, metrics_by_event):
    groups = defaultdict(list)
    for event in arrays:
        groups[suffix_group(event)].append(event)
    rows = []
    for group, events in sorted(groups.items()):
        by_suffix = {event.rsplit("_", 1)[-1]: event for event in events}
        for left_suffix, right_suffix in (("1", "2"), ("1", "3"), ("2", "3")):
            left = by_suffix.get(left_suffix)
            right = by_suffix.get(right_suffix)
            row = {
                "group_stem_raw": group,
                "left_suffix": left_suffix,
                "right_suffix": right_suffix,
                "left_event_raw": left or "",
                "right_event_raw": right or "",
                "comparison_status": "comparable" if left and right else "incomplete_group",
            }
            if left and right:
                for metric in ("window_mean", "window_integrated_signal", "window_peak_reflection", "window_peak_wavelength"):
                    row[f"difference_{metric}"] = float(
                        metrics_by_event[left][metric] - metrics_by_event[right][metric]
                    )
            else:
                for metric in ("window_mean", "window_integrated_signal", "window_peak_reflection", "window_peak_wavelength"):
                    row[f"difference_{metric}"] = np.nan
            rows.append(row)
    return rows


def choose_pilot(metrics_by_event):
    known = [event for event in KNOWN_EXTREMES if event in metrics_by_event]
    events = sorted(metrics_by_event)
    negative_candidates = [
        event for event in events
        if event not in known and metrics_by_event[event]["window_negative_count"] > 0
    ]
    ordinary_candidates = [
        event for event in events
        if event not in known and metrics_by_event[event]["window_negative_count"] == 0
    ]
    if not negative_candidates or not ordinary_candidates:
        raise ValueError("Could not identify all requested pilot categories")
    negative = min(
        negative_candidates,
        key=lambda event: (
            abs(metrics_by_event[event]["window_negative_proportion"] - 0.01), event
        ),
    )
    medians = {
        metric: float(np.median([metrics_by_event[event][metric] for event in events]))
        for metric in ("window_mean", "window_integrated_signal", "window_peak_reflection")
    }
    ordinary = min(
        ordinary_candidates,
        key=lambda event: sum(
            abs(metrics_by_event[event][metric] - medians[metric])
            / max(abs(medians[metric]), 1.0)
            for metric in medians
        ),
    )
    return [
        {"event_raw": ordinary, "selection_reason": "ordinary_window_summary"},
        {"event_raw": negative, "selection_reason": "negative_values_within_300_700"},
        *[
            {"event_raw": event, "selection_reason": "known_full_range_extreme"}
            for event in known
        ],
    ]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--project-root", type=Path, default=Path.cwd())
    parser.add_argument("--output-dir", type=Path, default=Path("data/derived/spectral_analysis/stage_7b"))
    args = parser.parse_args()
    root = args.project_root.resolve()
    output = args.output_dir if args.output_dir.is_absolute() else root / args.output_dir
    output.mkdir(parents=True, exist_ok=True)

    stage_7a = load_stage_7a_module(root)
    input_manifest_path = root / "data/derived/spectral_arrays/stage_6d_1b_full_run2/manifest.json"
    input_manifest = json.loads(input_manifest_path.read_text(encoding="utf-8"))
    if input_manifest.get("run_status") != "validated_complete" or not input_manifest["audit"]["passed"]:
        raise ValueError("Input spectral manifest is not validated_complete")
    records = input_manifest["records"]
    arrays = load_arrays(root, input_manifest)
    clr_by_event, txt_by_event = load_clr_and_txt(root, records, stage_7a)

    metric_rows = []
    metrics_by_event = {}
    for event in sorted(arrays):
        metrics = calculate_metrics(*arrays[event])
        metrics_by_event[event] = metrics
        metric_rows.append({"event_raw": event, "group_stem_raw": suffix_group(event), **metrics})
    write_tsv(output / "candidate_metrics_300_700.tsv", metric_rows)

    pair_rows = suffix_comparisons(arrays, metrics_by_event)
    write_tsv(output / "within_group_suffix_comparisons.tsv", pair_rows)

    pilot = choose_pilot(metrics_by_event)
    pilot_events = {row["event_raw"] for row in pilot}
    pilot_rows = [
        {**row, **metrics_by_event[row["event_raw"]]}
        for row in pilot
    ]
    write_tsv(output / "pilot_selection.tsv", pilot_rows)

    clr_rows = []
    for event in sorted(pilot_events):
        clr = clr_by_event[event]
        npz_wavelength, npz_reflection = arrays[event]
        txt_wavelength, txt_reflection = txt_by_event[event]
        npz_mean, npz_counts = stage_7a.interpolate_bin_means(npz_wavelength, npz_reflection, clr["bins"])
        txt_mean, txt_counts = stage_7a.interpolate_bin_means(txt_wavelength, txt_reflection, clr["bins"])
        txt_floor = np.maximum(0, txt_mean)
        clr_rows.append({
            "event_raw": event,
            "clr_source_path": clr["source_path"],
            "clr_source_sha256": clr["source_sha256"],
            "clr_column_ordinal": clr["column_ordinal"],
            "historical_zero_bin_count": int(np.sum(clr["values"] == 0)),
            "txt_bins_with_values": int(np.sum(txt_counts > 0)),
            "npz_bins_with_values": int(np.sum(npz_counts > 0)),
            "max_abs_diff_historical_vs_txt_floor": float(np.max(np.abs(clr["values"] - txt_floor))),
            "max_abs_diff_historical_vs_npz_floor": float(np.max(np.abs(clr["values"] - np.maximum(0, npz_mean)))),
            "comparison_note": "Historical CLR is observed; TXT and NPZ floors are separate numerical reconstructions.",
        })
    write_tsv(output / "pilot_clr_comparison.tsv", clr_rows)

    statistics = {
        "spectra": len(arrays),
        "window_min": WINDOW_MIN,
        "window_max": WINDOW_MAX,
        "window_is_analytical_choice": True,
        "window_nonfinite_observations": int(sum(row["window_nonfinite_count"] for row in metric_rows)),
        "window_negative_observations": int(sum(row["window_negative_count"] for row in metric_rows)),
        "window_observations": int(sum(row["window_observation_count"] for row in metric_rows)),
        "window_negative_proportion": float(
            sum(row["window_negative_count"] for row in metric_rows)
            / sum(row["window_observation_count"] for row in metric_rows)
        ),
        "pilot_event_count": len(pilot_events),
        "pilot_events": sorted(pilot_events),
        "incomplete_suffix_pair_rows": sum(row["comparison_status"] == "incomplete_group" for row in pair_rows),
        "comparable_suffix_pair_rows": sum(row["comparison_status"] == "comparable" for row in pair_rows),
    }
    (output / "summary.json").write_text(json.dumps(statistics, indent=2) + "\n", encoding="utf-8")

    os_env = output / "matplotlib_cache"
    os_env.mkdir(exist_ok=True)
    import os
    os.environ.setdefault("MPLCONFIGDIR", str(os_env))
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    figures = output / "figures"
    figures.mkdir(exist_ok=True)
    fig, ax = plt.subplots(figsize=(11, 6))
    for event in sorted(pilot_events):
        wavelength, reflection = select_window(*arrays[event])
        ax.plot(wavelength, reflection, linewidth=0.8, label=event)
    ax.set_xlabel("Wavelength (source descriptor; nominal spectral coordinate)")
    ax.set_ylabel("Reflection intensity (original descriptor)")
    ax.set_title("Stage 7B pilot spectra within analytical 300–700 window")
    ax.legend(fontsize=8)
    fig.tight_layout()
    fig.savefig(figures / "pilot_spectra_300_700.png", dpi=160)
    plt.close(fig)

    fig, ax = plt.subplots(figsize=(9, 6))
    ax.scatter(
        [row["window_negative_proportion"] for row in metric_rows],
        [row["window_mean"] for row in metric_rows],
        s=5,
        alpha=0.4,
    )
    ax.set_xlabel("Proportion of negative values in 300–700")
    ax.set_ylabel("Mean signal (original descriptor)")
    ax.set_title("Candidate metric sensitivity to negative values")
    fig.tight_layout()
    fig.savefig(figures / "negative_proportion_vs_mean.png", dpi=160)
    plt.close(fig)

    fig, ax = plt.subplots(figsize=(10, 6))
    for event in sorted(pilot_events):
        clr = clr_by_event[event]
        txt_wavelength, txt_reflection = txt_by_event[event]
        txt_mean, _ = stage_7a.interpolate_bin_means(txt_wavelength, txt_reflection, clr["bins"])
        ax.plot(clr["bins"] + 2, clr["values"], "o-", markersize=2, linewidth=0.7, label=f"{event} observed CLR")
        ax.plot(clr["bins"] + 2, np.maximum(0, txt_mean), "--", linewidth=0.7, label=f"{event} TXT reconstruction")
    ax.set_xlabel("Wavelength (source descriptor)")
    ax.set_ylabel("Reflection intensity (original descriptor)")
    ax.set_title("Pilot observed CLR values versus TXT reconstruction")
    ax.legend(fontsize=7, ncol=2)
    fig.tight_layout()
    fig.savefig(figures / "pilot_clr_comparison.png", dpi=160)
    plt.close(fig)

    report = [
        "# Stage 7B — Spectral quality assessment and phenotype methodology pilot",
        "",
        "This bounded pilot is descriptive. It does not generate final biological color phenotypes, apply exclusion thresholds, clip or normalize measurements, average suffixes, or assign biological identities or anatomical regions.",
        "",
        "## Analytical window and provenance",
        "The primary calculations use 300–700 because that interval is represented in the historical CLR products. This is an analytical choice for comparability, not a claim that values outside the interval are biologically invalid. Complete float64 NPZ arrays remain preserved and were used as the high-resolution source.",
        f"- Spectra evaluated: **{len(arrays):,}**.",
        f"- Window observations: **{statistics['window_observations']:,}**.",
        f"- Window negative observations: **{statistics['window_negative_observations']:,}** ({statistics['window_negative_proportion']:.6%}).",
        f"- Window nonfinite observations after finite-value selection: **{statistics['window_nonfinite_observations']}**.",
        "- Historical CLR values are observed products. TXT-bin and NPZ-bin values are separate reconstructions and are not treated as proof of historical processing intent.",
        "",
        "## Quality observations",
        "The numerical QC table records spectrum-level negative counts, extrema, integrated and mean signal, peak position, adjacent-point slope behavior, and second-difference roughness. Abrupt-change metrics are descriptive shape measures; no value is classified as an error solely because it is large.",
        "",
        "## Pilot selection",
        f"The deterministic pilot contains **{len(pilot_events)}** spectra: an ordinary window-summary spectrum, a spectrum with negative values within 300–700, and the known full-range examples E059_1, P070_2, and P125_1. Exact selection reasons are recorded in `pilot_selection.tsv`.",
        "",
        "## Candidate summaries",
        "Candidate metrics include mean signal, trapezoidal integrated signal, peak reflection and wavelength, four broad wavelength-band means/integrals, negative-value counts, and slope/roughness descriptors. Mean and integrated signal preserve negative values and therefore depend on the treatment of any later-confirmed measurement artifacts. Peak metrics are sensitive to isolated positive values and do not by themselves establish color meaning. Band summaries depend on the selected wavelength boundaries. None is recommended as a final phenotype without researcher-approved calibration, biological interpretation, and validation.",
        "",
        "## Suffix groups",
        "Suffix comparisons are calculated for available `_1`–`_2`, `_1`–`_3`, and `_2`–`_3` pairs. Incomplete groups are explicitly retained. The historical statement about two center readings and one margin reading is treated as a provisional measurement-design hypothesis; no anatomical region is assigned in these outputs.",
        "",
        "## Recommendation for later validation",
        "Retain the original high-resolution arrays and observed CLR products as separate provenance layers. Before any final phenotype generation, obtain researcher approval for the analytical window, calibration/unit interpretation, handling of negative and boundary values, treatment of repeated measurements, and validation against documented biological measurement goals. Sensitivity analyses should compare candidate summaries with and without any scientifically justified handling of negative values, without silently changing source data.",
        "",
        "## Outputs",
        "- `candidate_metrics_300_700.tsv`: spectrum-level exploratory metrics.",
        "- `within_group_suffix_comparisons.tsv`: descriptive suffix-pair comparisons and incomplete-group status.",
        "- `pilot_selection.tsv`: deterministic pilot membership and metrics.",
        "- `pilot_clr_comparison.tsv`: observed CLR versus separate TXT and NPZ reconstructions.",
        "- `summary.json`: aggregate scope and validation counts.",
        "- `figures/`: representative, metric-sensitivity, and CLR-comparison figures.",
    ]
    (output / "findings_report.md").write_text("\n".join(report) + "\n", encoding="utf-8")
    manifest = {
        "checkpoint": "7B",
        "input_manifest": str(input_manifest_path.relative_to(root)),
        "input_manifest_sha256": sha256(input_manifest_path),
        "output_files": sorted(str(path.relative_to(output)) for path in output.rglob("*") if path.is_file()),
        "analytical_window": [WINDOW_MIN, WINDOW_MAX],
        "biological_identity_assigned": False,
        "biological_usability_decided": False,
        "historical_sources_modified": False,
        "working_database_modified": False,
    }
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
