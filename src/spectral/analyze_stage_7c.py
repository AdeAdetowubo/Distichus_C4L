#!/usr/bin/env python3
"""Stage 7C repeatability, processing-sensitivity, and trait-selection analysis.

This is a descriptive analysis only. Filename suffix groups are provisional
measurement groups, not verified biological individuals, and no final
phenotypes or biological aggregates are produced.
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
BIN_WIDTH = 4.0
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
    fields = list(rows[0]) if rows else []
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


def finite_window(wavelength, reflection, lower=WINDOW_MIN, upper=WINDOW_MAX):
    mask = (
        (wavelength >= lower)
        & (wavelength <= upper)
        & np.isfinite(wavelength)
        & np.isfinite(reflection)
    )
    return wavelength[mask], reflection[mask]


def direct_metrics(wavelength, reflection):
    """Metrics on signed high-resolution values within the analytical window."""
    wavelength, reflection = finite_window(wavelength, reflection)
    if wavelength.size < 2:
        raise ValueError("At least two finite observations are required")
    return {
        "mean_signal": float(np.mean(reflection)),
        "integrated_signal": float(np.trapezoid(reflection, wavelength)),
        "peak_intensity": float(np.max(reflection)),
        "peak_wavelength": float(wavelength[np.argmax(reflection)]),
        "negative_count": int(np.sum(reflection < 0)),
        "observation_count": int(reflection.size),
    }


def compare_spectra(left_wavelength, left_reflection, right_wavelength, right_reflection):
    """Compare two spectra on their common 300--700 wavelength grid."""
    left_wavelength, left_reflection = finite_window(left_wavelength, left_reflection)
    right_wavelength, right_reflection = finite_window(right_wavelength, right_reflection)
    if left_wavelength.size != right_wavelength.size or not np.allclose(
        left_wavelength, right_wavelength, rtol=0, atol=1e-10
    ):
        raise ValueError("Comparison requires matching wavelength grids")
    difference = left_reflection - right_reflection
    return {
        "rmse": float(np.sqrt(np.mean(difference**2))),
        "mean_absolute_difference": float(np.mean(np.abs(difference))),
        "spectral_correlation": float(np.corrcoef(left_reflection, right_reflection)[0, 1]),
        "integrated_signal_difference": float(
            np.trapezoid(left_reflection, left_wavelength)
            - np.trapezoid(right_reflection, right_wavelength)
        ),
    }


def group_stem(event: str) -> str:
    suffix = event.rsplit("_", 1)[-1]
    return event.rsplit("_", 1)[0] if suffix in {"1", "2", "3"} else event


def bin_means(wavelength, reflection, bins, floor=False):
    values = []
    counts = []
    for start in bins:
        mask = (wavelength >= start) & (wavelength < start + BIN_WIDTH)
        selected = reflection[mask & np.isfinite(reflection)]
        values.append(float(np.mean(selected)) if selected.size else np.nan)
        counts.append(int(selected.size))
    values = np.asarray(values, dtype=np.float64)
    if floor:
        values = np.maximum(0, values)
    return values, np.asarray(counts, dtype=int)


def binned_metrics(bins, values):
    """Metrics for four-nm values using overlap-weighted piecewise integration."""
    bins = np.asarray(bins, dtype=np.float64)
    values = np.asarray(values, dtype=np.float64)
    finite = np.isfinite(values)
    bins = bins[finite]
    values = values[finite]
    starts = np.maximum(bins, WINDOW_MIN)
    ends = np.minimum(bins + BIN_WIDTH, WINDOW_MAX)
    widths = np.maximum(0, ends - starts)
    usable = widths > 0
    bins, values, widths = bins[usable], values[usable], widths[usable]
    centers = bins + BIN_WIDTH / 2
    weighted_mean = float(np.sum(values * widths) / np.sum(widths))
    band_values = {
        "mean_signal": weighted_mean,
        "integrated_signal": float(np.sum(values * widths)),
        "peak_intensity": float(np.max(values)),
        "peak_wavelength": float(centers[np.argmax(values)]),
        "negative_count": int(np.sum(values < 0)),
        "observation_count": int(values.size),
    }
    for lower, upper in BANDS:
        overlap = np.maximum(0, np.minimum(bins + BIN_WIDTH, upper) - np.maximum(bins, lower))
        valid = overlap > 0
        label = f"band_{lower}_{upper}"
        if np.any(valid):
            band_values[f"{label}_mean"] = float(np.sum(values[valid] * overlap[valid]) / np.sum(overlap[valid]))
            band_values[f"{label}_integrated_signal"] = float(np.sum(values[valid] * overlap[valid]))
        else:
            band_values[f"{label}_mean"] = np.nan
            band_values[f"{label}_integrated_signal"] = np.nan
    return band_values


def load_arrays(root: Path, manifest):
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
            raise ValueError(f"Expected float64 arrays: {event}")
        arrays[event] = (wavelength, reflection)
    if len(arrays) != EXPECTED_SPECTRA:
        raise ValueError(f"Expected {EXPECTED_SPECTRA} spectra, found {len(arrays)}")
    return arrays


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


def quantile_row(values):
    return {f"q{int(q * 1000):03d}": float(np.quantile(values, q)) for q in (0.0, 0.25, 0.5, 0.75, 0.9, 0.95, 1.0)}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--project-root", type=Path, default=Path.cwd())
    parser.add_argument("--output-dir", type=Path, default=Path("data/derived/spectral_analysis/stage_7c"))
    args = parser.parse_args()
    root = args.project_root.resolve()
    output = args.output_dir if args.output_dir.is_absolute() else root / args.output_dir
    output.mkdir(parents=True, exist_ok=True)

    stage_7a = load_module(root, "src/spectral/explore_stage_7a.py", "stage_7a_7c")
    manifest_path = root / "data/derived/spectral_arrays/stage_6d_1b_full_run2/manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("run_status") != "validated_complete" or not manifest["audit"]["passed"]:
        raise ValueError("Input spectral manifest is not validated_complete")
    arrays = load_arrays(root, manifest)
    clr_by_event = load_clr(root, manifest["records"], stage_7a)
    clr_bins = next(iter(clr_by_event.values()))["bins"]

    direct_by_event = {event: direct_metrics(*arrays[event]) for event in arrays}
    groups = defaultdict(dict)
    for event in arrays:
        groups[group_stem(event)][event.rsplit("_", 1)[-1]] = event

    comparison_rows = []
    group_summary = []
    for group, suffixes in sorted(groups.items()):
        complete = all(suffix in suffixes for suffix in ("1", "2", "3"))
        group_pairs = {}
        for left_suffix, right_suffix in PAIR_TYPES:
            left = suffixes.get(left_suffix)
            right = suffixes.get(right_suffix)
            row = {
                "group_stem_raw": group,
                "complete_three_suffix_group": str(complete).lower(),
                "left_suffix": left_suffix,
                "right_suffix": right_suffix,
                "left_event_raw": left or "",
                "right_event_raw": right or "",
                "comparison_status": "comparable" if left and right else "incomplete_group",
            }
            if left and right:
                metrics = compare_spectra(*arrays[left], *arrays[right])
                row.update(metrics)
                group_pairs[(left_suffix, right_suffix)] = metrics
            else:
                for key in ("rmse", "mean_absolute_difference", "spectral_correlation", "integrated_signal_difference"):
                    row[key] = np.nan
            comparison_rows.append(row)
        if complete:
            group_summary.append({
                "group_stem_raw": group,
                "rmse_1v2": group_pairs[("1", "2")]["rmse"],
                "rmse_1v3": group_pairs[("1", "3")]["rmse"],
                "rmse_2v3": group_pairs[("2", "3")]["rmse"],
                "mae_1v2": group_pairs[("1", "2")]["mean_absolute_difference"],
                "mae_1v3": group_pairs[("1", "3")]["mean_absolute_difference"],
                "mae_2v3": group_pairs[("2", "3")]["mean_absolute_difference"],
                "correlation_1v2": group_pairs[("1", "2")]["spectral_correlation"],
                "correlation_1v3": group_pairs[("1", "3")]["spectral_correlation"],
                "correlation_2v3": group_pairs[("2", "3")]["spectral_correlation"],
                "integrated_difference_1v2": group_pairs[("1", "2")]["integrated_signal_difference"],
                "integrated_difference_1v3": group_pairs[("1", "3")]["integrated_signal_difference"],
                "integrated_difference_2v3": group_pairs[("2", "3")]["integrated_signal_difference"],
            })
    write_tsv(output / "pairwise_repeatability.tsv", comparison_rows)
    write_tsv(output / "complete_group_repeatability.tsv", group_summary)

    repeatability_summary = []
    for metric in ("rmse", "mean_absolute_difference", "spectral_correlation", "integrated_signal_difference"):
        for left_suffix, right_suffix in PAIR_TYPES:
            values = np.asarray([
                row[metric] for row in comparison_rows
                if row["left_suffix"] == left_suffix
                and row["right_suffix"] == right_suffix
                and row["comparison_status"] == "comparable"
            ], dtype=float)
            repeatability_summary.append({
                "metric": metric,
                "pair": f"{left_suffix}v{right_suffix}",
                "n": int(values.size),
                **quantile_row(values),
            })
    write_tsv(output / "repeatability_distribution_summary.tsv", repeatability_summary)

    negative_rows = []
    negative_by_wavelength = defaultdict(int)
    negative_total_by_wavelength = defaultdict(int)
    for event, (wavelength, reflection) in arrays.items():
        mask = (wavelength >= WINDOW_MIN) & (wavelength <= WINDOW_MAX) & np.isfinite(reflection)
        negative = mask & (reflection < 0)
        for wave, is_negative, is_finite in zip(wavelength, negative, mask):
            key = round(float(np.floor(wave / BIN_WIDTH) * BIN_WIDTH), 6)
            if is_finite:
                negative_total_by_wavelength[key] += 1
            if is_negative:
                negative_by_wavelength[key] += 1
        negative_rows.append({
            "event_raw": event,
            "window_negative_count": int(np.sum(negative)),
            "window_negative_proportion": float(np.sum(negative) / np.sum(mask)),
            "window_minimum": float(np.min(reflection[mask])),
        })
    negative_rows.sort(key=lambda row: (-row["window_negative_count"], row["event_raw"]))
    write_tsv(output / "negative_spectrum_summary.tsv", negative_rows)
    write_tsv(output / "negative_by_4nm_bin.tsv", [
        {
            "bin_start": key,
            "negative_count": negative_by_wavelength[key],
            "finite_count": negative_total_by_wavelength[key],
            "negative_proportion": negative_by_wavelength[key] / negative_total_by_wavelength[key],
        }
        for key in sorted(negative_total_by_wavelength)
    ])

    representation_rows = []
    for event in sorted(arrays):
        wavelength, reflection = arrays[event]
        direct = direct_by_event[event]
        binned, counts = bin_means(wavelength, reflection, clr_bins, floor=True)
        clr = clr_by_event[event]
        reps = {
            "signed_high_resolution": direct,
            "npz_binned_zero_floor": binned_metrics(clr_bins, binned),
            "historical_clr_observed": binned_metrics(clr_bins, clr["values"]),
        }
        for representation, metrics in reps.items():
            row = {"event_raw": event, "representation": representation, "bin_count_with_values": int(np.sum(counts > 0)) if representation == "npz_binned_zero_floor" else int(len(clr_bins)), **{trait: metrics[trait] for trait in TRAITS}}
            for lower, upper in BANDS:
                label = f"band_{lower}_{upper}"
                row[f"{label}_mean"] = metrics.get(f"{label}_mean", np.nan)
                row[f"{label}_integrated_signal"] = metrics.get(f"{label}_integrated_signal", np.nan)
            representation_rows.append(row)
    write_tsv(output / "trait_values_by_representation.tsv", representation_rows)

    signed_rows = [row for row in representation_rows if row["representation"] == "signed_high_resolution"]
    correlation_rows = []
    correlation_matrix = np.corrcoef(np.asarray([[row[trait] for trait in TRAITS] for row in signed_rows], dtype=float), rowvar=False)
    for i, left in enumerate(TRAITS):
        for j, right in enumerate(TRAITS):
            correlation_rows.append({"left_trait": left, "right_trait": right, "pearson_correlation": float(correlation_matrix[i, j])})
    write_tsv(output / "candidate_trait_correlation_matrix.tsv", correlation_rows)

    # Sensitivity is reported as paired representation differences on shared traits.
    by_event_rep = defaultdict(dict)
    for row in representation_rows:
        by_event_rep[row["event_raw"]][row["representation"]] = row
    sensitivity_rows = []
    for event in sorted(arrays):
        for trait in TRAITS:
            signed = by_event_rep[event]["signed_high_resolution"][trait]
            for representation in ("npz_binned_zero_floor", "historical_clr_observed"):
                other = by_event_rep[event][representation][trait]
                sensitivity_rows.append({
                    "event_raw": event,
                    "trait": trait,
                    "comparison": f"{representation}_minus_signed_high_resolution",
                    "difference": float(other - signed),
                })
    write_tsv(output / "processing_sensitivity.tsv", sensitivity_rows)

    sensitivity_summary = []
    for representation in ("npz_binned_zero_floor", "historical_clr_observed"):
        for trait in TRAITS:
            differences = np.asarray([
                row["difference"] for row in sensitivity_rows
                if row["comparison"] == f"{representation}_minus_signed_high_resolution"
                and row["trait"] == trait
            ], dtype=float)
            signed_values = np.asarray([
                by_event_rep[event]["signed_high_resolution"][trait]
                for event in sorted(arrays)
            ], dtype=float)
            other_values = np.asarray([
                by_event_rep[event][representation][trait]
                for event in sorted(arrays)
            ], dtype=float)
            sensitivity_summary.append({
                "representation": representation,
                "trait": trait,
                "n": int(differences.size),
                "median_difference": float(np.median(differences)),
                "median_absolute_difference": float(np.median(np.abs(differences))),
                "q95_absolute_difference": float(np.quantile(np.abs(differences), 0.95)),
                "maximum_absolute_difference": float(np.max(np.abs(differences))),
                "correlation_with_signed_trait": float(np.corrcoef(signed_values, other_values)[0, 1]),
            })
    write_tsv(output / "processing_sensitivity_summary.tsv", sensitivity_summary)

    complete = group_summary
    pairwise_advantage = {
        "rmse_1v2_less_than_1v3": int(sum(row["rmse_1v2"] < row["rmse_1v3"] for row in complete)),
        "rmse_1v2_less_than_2v3": int(sum(row["rmse_1v2"] < row["rmse_2v3"] for row in complete)),
        "mae_1v2_less_than_1v3": int(sum(row["mae_1v2"] < row["mae_1v3"] for row in complete)),
        "mae_1v2_less_than_2v3": int(sum(row["mae_1v2"] < row["mae_2v3"] for row in complete)),
    }
    summary = {
        "spectra": len(arrays),
        "provisional_groups": len(groups),
        "complete_three_suffix_groups": len(complete),
        "pairwise_comparable_rows": sum(row["comparison_status"] == "comparable" for row in comparison_rows),
        "incomplete_pair_rows": sum(row["comparison_status"] == "incomplete_group" for row in comparison_rows),
        "window": [WINDOW_MIN, WINDOW_MAX],
        "window_negative_spectra": int(sum(row["window_negative_count"] > 0 for row in negative_rows)),
        "window_negative_observations": int(sum(row["window_negative_count"] for row in negative_rows)),
        "window_observations": int(sum(direct_by_event[event]["observation_count"] for event in arrays)),
        "pairwise_advantage_counts": pairwise_advantage,
        "historical_clr_columns": len(clr_by_event),
        "processing_representations": ["signed_high_resolution", "npz_binned_zero_floor", "historical_clr_observed"],
    }
    (output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")

    repeatability_medians = {
        f"{row['metric']}_{row['pair']}": row["q500"]
        for row in repeatability_summary
    }
    sensitivity_report_rows = [
        row for row in sensitivity_summary
        if row["trait"] in ("mean_signal", "integrated_signal")
    ]

    import os
    cache = output / "matplotlib_cache"
    cache.mkdir(exist_ok=True)
    os.environ.setdefault("MPLCONFIGDIR", str(cache))
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    figures = output / "figures"
    figures.mkdir(exist_ok=True)
    labels = ["1v2", "1v3", "2v3"]
    fig, axes = plt.subplots(1, 2, figsize=(12, 5))
    axes[0].boxplot([[row["rmse"] for row in comparison_rows if row["left_suffix"] + "v" + row["right_suffix"] == label and row["comparison_status"] == "comparable"] for label in labels], tick_labels=labels)
    axes[0].set_ylabel("RMSE (original descriptor)")
    axes[0].set_title("Within-group spectral RMSE")
    axes[1].boxplot([[row["spectral_correlation"] for row in comparison_rows if row["left_suffix"] + "v" + row["right_suffix"] == label and row["comparison_status"] == "comparable"] for label in labels], tick_labels=labels)
    axes[1].set_ylabel("Spectral correlation")
    axes[1].set_title("Within-group spectral correlation")
    fig.tight_layout()
    fig.savefig(figures / "repeatability_pair_distributions.png", dpi=180)
    plt.close(fig)

    negative_bins = sorted(negative_by_wavelength)
    fig, ax = plt.subplots(figsize=(11, 5))
    ax.plot(negative_bins, [negative_by_wavelength[key] for key in negative_bins], linewidth=0.8)
    ax.set_xlabel("Wavelength bin start (source descriptor)")
    ax.set_ylabel("Negative observations")
    ax.set_title("Negative observations within 300–700 by 4 nm bin")
    fig.tight_layout()
    fig.savefig(figures / "negative_by_4nm_bin.png", dpi=180)
    plt.close(fig)

    fig, ax = plt.subplots(figsize=(7, 6))
    image = ax.imshow(correlation_matrix, vmin=-1, vmax=1, cmap="coolwarm")
    ax.set_xticks(range(len(TRAITS)), TRAITS, rotation=45, ha="right")
    ax.set_yticks(range(len(TRAITS)), TRAITS)
    ax.set_title("Candidate-trait correlation: signed high-resolution values")
    fig.colorbar(image, ax=ax, label="Pearson correlation")
    fig.tight_layout()
    fig.savefig(figures / "candidate_trait_correlation_matrix.png", dpi=180)
    plt.close(fig)

    report = [
        "# Stage 7C — Spectral repeatability, processing sensitivity, and candidate trait selection",
        "",
        "This analysis is descriptive and methodology-focused. It does not create final phenotypes, establish exclusion thresholds, assign anatomical regions, aggregate measurements into biological individuals, or create GWAS-ready data.",
        "",
        "## Scope",
        f"- Spectra: **{len(arrays):,}**; provisional filename groups: **{len(groups):,}**; complete three-suffix groups: **{len(complete):,}**.",
        f"- Primary comparison window: **{WINDOW_MIN:g}–{WINDOW_MAX:g}**; this remains an analytical choice for comparability with historical CLR products.",
        f"- Comparable pairwise rows: **{summary['pairwise_comparable_rows']:,}**; incomplete pair rows retained: **{summary['incomplete_pair_rows']:,}**.",
        "",
        "## Repeatability findings",
        "`repeatability_distribution_summary.tsv` reports RMSE, mean absolute difference, spectral correlation, and integrated-signal differences for 1v2, 1v3, and 2v3 within the same provisional groups. `complete_group_repeatability.tsv` retains all three pairwise results per complete group, avoiding treatment of the three measurements as independent observations.",
        f"Among complete groups, RMSE for 1v2 was smaller than 1v3 in **{pairwise_advantage['rmse_1v2_less_than_1v3']}/{len(complete)}** groups and smaller than 2v3 in **{pairwise_advantage['rmse_1v2_less_than_2v3']}/{len(complete)}**. For MAE, the corresponding counts were **{pairwise_advantage['mae_1v2_less_than_1v3']}/{len(complete)}** and **{pairwise_advantage['mae_1v2_less_than_2v3']}/{len(complete)}**.",
        f"Median RMSE was **{repeatability_medians['rmse_1v2']:.4f}** for 1v2, **{repeatability_medians['rmse_1v3']:.4f}** for 1v3, and **{repeatability_medians['rmse_2v3']:.4f}** for 2v3. Median spectral correlation was **{repeatability_medians['spectral_correlation_1v2']:.4f}**, **{repeatability_medians['spectral_correlation_1v3']:.4f}**, and **{repeatability_medians['spectral_correlation_2v3']:.4f}**, respectively.",
        "These comparisons are evidence consistent or inconsistent with the center/center/margin hypothesis only. They do not verify suffix semantics or biological identity.",
        "",
        "## Negative-value findings",
        f"Within 300–700, **{summary['window_negative_spectra']:,}** spectra contained at least one negative observation, comprising **{summary['window_negative_observations']:,}** negative observations. Spectrum-level counts and proportions are in `negative_spectrum_summary.tsv`; wavelength concentrations are in `negative_by_4nm_bin.tsv` and its figure. No negative value was removed or reclassified as an error.",
        "",
        "## Processing sensitivity",
        "Three representations were retained separately: (1) signed high-resolution NPZ values, (2) NPZ values averaged within established 4 nm bins and zero-floored only for this derived comparison, and (3) observed historical CLR values. Binned integrated signals use overlap-weighted bin widths over 300–700; high-resolution integrated signals use the original wavelength grid. These are not interchangeable measurements.",
        "For mean and integrated signal, the aggregate sensitivity table reports median and 95th-percentile absolute differences and correlations against the signed representation. Zero-flooring and binning therefore remain explicit processing choices rather than invisible preprocessing steps.",
        "",
        "## Candidate traits",
        "Mean signal and integrated signal preserve negative values and are sensitive to any later decision about negative measurements. Peak intensity and peak wavelength are sensitive to isolated extrema and sampling resolution. Band means and integrals are interpretable only relative to explicitly selected boundaries. The correlation matrix describes redundancy among candidate traits but does not establish biological validity.",
        "",
        "## Recommendation",
        "For later validation, retain mean and integrated signal as transparent signed summaries, with band summaries as sensitivity candidates. Peak-based traits require additional calibration and stability checks. Before phenotype generation, obtain researcher approval for the wavelength window, unit interpretation, handling of negative values, suffix repeatability treatment, and whether any measurement-design hypothesis may be used analytically. Preserve all three source representations and do not average suffixes automatically.",
        "",
        "## Outputs",
        "- `pairwise_repeatability.tsv`, `complete_group_repeatability.tsv`, and `repeatability_distribution_summary.tsv`.",
        "- `negative_spectrum_summary.tsv` and `negative_by_4nm_bin.tsv`.",
        "- `trait_values_by_representation.tsv`, `candidate_trait_correlation_matrix.tsv`, and `processing_sensitivity.tsv`.",
        "- `processing_sensitivity_summary.tsv`: aggregate differences and correlations against signed high-resolution traits.",
        "- `summary.json`, `findings_report.md`, and publication-quality diagnostic figures.",
    ]
    (output / "findings_report.md").write_text("\n".join(report) + "\n", encoding="utf-8")
    output_manifest = {
        "checkpoint": "7C",
        "input_manifest": str(manifest_path.relative_to(root)),
        "input_manifest_sha256": sha256(manifest_path),
        "output_files": sorted(str(path.relative_to(output)) for path in output.rglob("*") if path.is_file()),
        "historical_sources_modified": False,
        "working_database_modified": False,
        "biological_identity_assigned": False,
        "final_phenotypes_generated": False,
    }
    (output / "manifest.json").write_text(json.dumps(output_manifest, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
