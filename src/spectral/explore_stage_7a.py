#!/usr/bin/env python3
"""Stage 7A exploratory analysis of validated spectral arrays.

This analysis is descriptive only. It preserves raw high-resolution values,
keeps historical CLR values separate from reconstructed 4 nm bin means, and
uses filename groups as provisional measurement groups rather than biological
specimens. No source file or database is modified.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
from collections import Counter, defaultdict
from itertools import combinations
from pathlib import Path

import numpy as np


BIN_WIDTH = 4.0
CLR_TOLERANCE = 0.0005001
EXTREME_NEGATIVE_THRESHOLD = -1000.0
BOUNDARY_POINTS = 100
EXPECTED_SPECTRA = 1563
EXPECTED_POINTS = 3648


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def write_tsv(path: Path, rows: list[dict]):
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = list(rows[0]) if rows else []
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, delimiter="\t")
        writer.writeheader()
        writer.writerows(rows)


def load_clr(path: Path):
    lines = path.read_text(encoding="utf-8").splitlines()
    if len(lines) < 106 or not lines[2].startswith("File Name:\t"):
        raise ValueError(f"Unexpected CLR structure: {path}")
    names = lines[2].split("\t")[1:]
    rows = [line.split("\t") for line in lines[5:106]]
    bins = np.asarray([float(row[0]) for row in rows], dtype=np.float64)
    records = []
    for column, name in enumerate(names, start=1):
        if not name:
            continue
        records.append({
            "raw_name": name,
            "bins": bins,
            "values": np.asarray([float(row[column]) for row in rows], dtype=np.float64),
            "source_path": str(path),
            "source_sha256": sha256(path),
            "column_ordinal": column + 1,
        })
    return records


def parse_txt_header_date(path: Path) -> str:
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith("Date:"):
            return line.split("\t", 1)[-1]
    return ""


def load_txt_spectrum(path: Path):
    """Read a historical tab-delimited export without changing its values."""
    rows = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        fields = line.split("\t")
        if len(fields) < 2:
            continue
        try:
            rows.append((float(fields[0]), float(fields[1])))
        except ValueError:
            continue
    if not rows:
        raise ValueError(f"No numeric wavelength/reflection rows found: {path}")
    return (
        np.asarray([row[0] for row in rows], dtype=np.float64),
        np.asarray([row[1] for row in rows], dtype=np.float64),
    )


def group_stem(event: str) -> str:
    return re.sub(r"_[123]$", "", event)


def load_arrays(root: Path, manifest: dict):
    records = []
    arrays = {}
    for record in manifest["records"]:
        artifact = root / record["derived_relative_path"]
        if not artifact.exists() or sha256(artifact) != record["derived_sha256"]:
            raise ValueError(f"Validated artifact checksum failure: {artifact}")
        with np.load(artifact, allow_pickle=False) as loaded:
            wavelength = np.asarray(loaded["wavelength"])
            reflection = np.asarray(loaded["reflection"])
        event = record["proc_spec_stem_observed"]
        if wavelength.dtype != np.float64 or reflection.dtype != np.float64:
            raise ValueError(f"Expected float64 arrays: {event}")
        if wavelength.shape != (EXPECTED_POINTS,) or reflection.shape != (EXPECTED_POINTS,):
            raise ValueError(f"Unexpected shape for {event}: {wavelength.shape}, {reflection.shape}")
        arrays[event] = (wavelength, reflection)
        records.append(record)
    if len(records) != EXPECTED_SPECTRA or len(arrays) != EXPECTED_SPECTRA:
        raise ValueError("Validated manifest does not contain exactly 1,563 unique spectra")
    return records, arrays


def interpolate_bin_means(wavelength, reflection, bins):
    result = []
    counts = []
    for start in bins:
        mask = (wavelength >= start) & (wavelength < start + BIN_WIDTH)
        values = reflection[mask]
        result.append(float(np.mean(values)) if values.size else np.nan)
        counts.append(int(values.size))
    return np.asarray(result), np.asarray(counts)


def spectrum_rows(records, arrays, clr_by_event):
    rows = []
    for record in records:
        event = record["proc_spec_stem_observed"]
        wavelength, reflection = arrays[event]
        finite = np.isfinite(reflection)
        negative = finite & (reflection < 0)
        extreme = finite & (reflection <= EXTREME_NEGATIVE_THRESHOLD)
        boundary = np.zeros(reflection.shape, dtype=bool)
        boundary[:BOUNDARY_POINTS] = True
        boundary[-BOUNDARY_POINTS:] = True
        historical = clr_by_event.get(event)
        rows.append({
            "event_raw": event,
            "group_stem_raw": group_stem(event),
            "suffix_raw": event.rsplit("_", 1)[-1],
            "procspec_source_file_id": record["procspec_source_file_id"],
            "procspec_sha256": record["procspec_sha256"],
            "artifact_relative_path": record["derived_relative_path"],
            "wavelength_min": float(np.nanmin(wavelength)),
            "wavelength_max": float(np.nanmax(wavelength)),
            "observation_count": int(reflection.size),
            "finite_count": int(finite.sum()),
            "nonfinite_count": int((~finite).sum()),
            "negative_count": int(negative.sum()),
            "negative_proportion": float(negative.sum() / reflection.size),
            "extreme_negative_count": int(extreme.sum()),
            "boundary_negative_count": int((negative & boundary).sum()),
            "boundary_extreme_negative_count": int((extreme & boundary).sum()),
            "minimum_reflection": float(np.nanmin(reflection)),
            "minimum_wavelength": float(wavelength[np.nanargmin(reflection)]),
            "maximum_reflection": float(np.nanmax(reflection)),
            "maximum_wavelength": float(wavelength[np.nanargmax(reflection)]),
            "clr_present": str(historical is not None).lower(),
            "txt_date_raw": parse_txt_header_date(Path(record["txt_relative_path"]).resolve()) if False else "",
        })
    return rows


def group_rows(arrays):
    groups = defaultdict(list)
    for event in arrays:
        groups[group_stem(event)].append(event)
    rows = []
    for stem, events in sorted(groups.items()):
        events = sorted(events, key=lambda value: value.rsplit("_", 1)[-1])
        suffixes = [event.rsplit("_", 1)[-1] for event in events]
        pairwise = []
        for left, right in combinations(events, 2):
            a = arrays[left][1]
            b = arrays[right][1]
            pairwise.append({
                "left": left,
                "right": right,
                "rmse": float(np.sqrt(np.mean((a - b) ** 2))),
                "mean_abs_difference": float(np.mean(np.abs(a - b))),
                "correlation": float(np.corrcoef(a, b)[0, 1]) if np.std(a) and np.std(b) else np.nan,
            })
        rows.append({
            "group_stem_raw": stem,
            "event_count": len(events),
            "event_names_raw": json.dumps(events),
            "suffixes_raw": json.dumps(suffixes),
            "complete_three_event_group": str(set(suffixes) == {"1", "2", "3"}).lower(),
            "pair_count": len(pairwise),
            "mean_pair_rmse": float(np.mean([x["rmse"] for x in pairwise])) if pairwise else np.nan,
            "max_pair_rmse": float(np.max([x["rmse"] for x in pairwise])) if pairwise else np.nan,
            "mean_pair_mean_abs_difference": float(np.mean([x["mean_abs_difference"] for x in pairwise])) if pairwise else np.nan,
            "min_pair_correlation": float(np.min([x["correlation"] for x in pairwise])) if pairwise else np.nan,
            "mean_pair_correlation": float(np.mean([x["correlation"] for x in pairwise])) if pairwise else np.nan,
        })
    return rows


def negative_by_wavelength(arrays):
    first = next(iter(arrays.values()))[0]
    neg = np.zeros(first.shape, dtype=np.int64)
    extreme = np.zeros(first.shape, dtype=np.int64)
    total = np.zeros(first.shape, dtype=np.int64)
    for wavelength, reflection in arrays.values():
        finite = np.isfinite(reflection)
        total += finite
        neg += finite & (reflection < 0)
        extreme += finite & (reflection <= EXTREME_NEGATIVE_THRESHOLD)
    return [{
        "wavelength": float(first[i]),
        "finite_observation_count": int(total[i]),
        "negative_count": int(neg[i]),
        "negative_proportion": float(neg[i] / total[i]) if total[i] else np.nan,
        "extreme_negative_count": int(extreme[i]),
        "extreme_negative_proportion": float(extreme[i] / total[i]) if total[i] else np.nan,
    } for i in range(first.size)]


def make_figures(output: Path, arrays, clr_by_event, txt_by_event, group_summary):
    os.environ.setdefault("MPLCONFIGDIR", str(output / "matplotlib_cache"))
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    figures = output / "figures"
    figures.mkdir(parents=True, exist_ok=True)

    def plot_events(events, filename, title, xlim=None):
        fig, ax = plt.subplots(figsize=(11, 6))
        for event in events:
            wavelength, reflection = arrays[event]
            ax.plot(wavelength, reflection, linewidth=0.8, label=event)
        if xlim:
            ax.set_xlim(*xlim)
        ax.set_xlabel("Wavelength (source descriptor; nominal spectral coordinate)")
        ax.set_ylabel("Reflection intensity (original descriptor)")
        ax.set_title(title)
        ax.legend(loc="best", fontsize=8)
        fig.tight_layout()
        fig.savefig(figures / filename, dpi=160)
        plt.close(fig)

    plot_events(["E001_1", "E059_1", "P070_2", "P125_1"], "representative_and_extreme_raw.png", "Representative and extreme high-resolution spectra")
    plot_events(["P070_2", "E059_1", "P125_1"], "requested_extreme_examples.png", "Requested extreme examples", (177, 260))

    first = next(iter(arrays.values()))[0]
    negative = np.zeros(first.shape, dtype=np.int64)
    total = np.zeros(first.shape, dtype=np.int64)
    for wavelength, reflection in arrays.values():
        finite = np.isfinite(reflection)
        total += finite
        negative += finite & (reflection < 0)
    fig, ax = plt.subplots(figsize=(11, 5))
    ax.plot(first, negative / total, linewidth=0.8)
    ax.set_xlabel("Wavelength (source descriptor)")
    ax.set_ylabel("Proportion of finite spectra with negative value")
    ax.set_title("Negative-value frequency by wavelength")
    fig.tight_layout()
    fig.savefig(figures / "negative_frequency_by_wavelength.png", dpi=160)
    plt.close(fig)

    event = "E001_1"
    wavelength, reflection = arrays[event]
    clr = clr_by_event.get(event)
    fig, ax = plt.subplots(figsize=(11, 6))
    ax.plot(wavelength, reflection, linewidth=0.7, label="Original high-resolution NPZ")
    if clr:
        txt_wavelength, txt_reflection = txt_by_event[event]
        reconstructed, _ = interpolate_bin_means(
            txt_wavelength, txt_reflection, clr["bins"]
        )
        ax.plot(clr["bins"] + BIN_WIDTH / 2, clr["values"], "o-", markersize=2, linewidth=0.8, label="Historical CLR observed")
        ax.plot(clr["bins"] + BIN_WIDTH / 2, np.maximum(0, reconstructed), "--", linewidth=0.8, label="Reconstructed max(0, bin mean)")
    ax.set_xlim(290, 710)
    ax.set_xlabel("Wavelength (source descriptor)")
    ax.set_ylabel("Reflection intensity (original descriptor)")
    ax.set_title("High-resolution versus historical 4 nm representation: E001_1")
    ax.legend(fontsize=8)
    fig.tight_layout()
    fig.savefig(figures / "high_resolution_vs_historical_clr_E001_1.png", dpi=160)
    plt.close(fig)

    for stem in ["E001", "E059", "P070", "P125"]:
        events = sorted([event for event in arrays if group_stem(event) == stem])
        if events:
            plot_events(events, f"within_group_{stem}.png", f"Provisional filename group {stem}", (290, 710))

    return sorted(str(path.relative_to(output)) for path in figures.glob("*.png"))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--project-root", type=Path, default=Path.cwd())
    parser.add_argument("--output-dir", type=Path, default=Path("data/derived/spectral_analysis/stage_7a"))
    args = parser.parse_args()
    root = args.project_root.resolve()
    output = root / args.output_dir if not args.output_dir.is_absolute() else args.output_dir
    output.mkdir(parents=True, exist_ok=True)

    manifest_path = root / "data/derived/spectral_arrays/stage_6d_1b_full_run2/manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not manifest["audit"]["passed"] or manifest.get("run_status") != "validated_complete":
        raise ValueError("Stage 6D.1B manifest is not validated_complete")
    records, arrays = load_arrays(root, manifest)

    clr_records = []
    for path in sorted((root / "Tab_delim_conversions/CLR_5 Sept 11").glob("*.clr")):
        clr_records.extend(load_clr(path))
    clr_by_name = {record["raw_name"]: record for record in clr_records}
    if len(clr_by_name) != len(clr_records) or len(clr_records) != EXPECTED_SPECTRA:
        raise ValueError(f"Expected 1,563 unique CLR columns; found {len(clr_records)}")
    # Map each CLR/TXT name to the validated NPZ event through the Stage 6D
    # file-correspondence manifest, preserving both raw names.
    txt_to_proc = {record["txt_stem_observed"]: record["proc_spec_stem_observed"] for record in records}
    clr_to_proc = {
        name: txt_to_proc.get(name[:-4] if name.endswith(".txt") else name, name)
        for name in clr_by_name
    }
    clr_by_event = {clr_to_proc[name]: record for name, record in clr_by_name.items() if clr_to_proc[name] in arrays}
    txt_by_event = {}
    for name, event in clr_to_proc.items():
        txt_stem = name[:-4] if name.endswith(".txt") else name
        txt_path = root / "Tab_delim_conversions" / f"{txt_stem}.txt"
        txt_by_event[event] = load_txt_spectrum(txt_path)

    rows = spectrum_rows(records, arrays, clr_by_event)
    for row in rows:
        row.pop("txt_date_raw", None)
    write_tsv(output / "spectrum_summary.tsv", rows)
    write_tsv(output / "negative_by_wavelength.tsv", negative_by_wavelength(arrays))
    groups = group_rows(arrays)
    write_tsv(output / "provisional_group_summary.tsv", groups)

    clr_rows = []
    max_difference = 0.0
    tolerance_failures = []
    total_zero = 0
    for name, clr in sorted(clr_by_name.items()):
        event = clr_to_proc[name]
        txt_wavelength, txt_reflection = txt_by_event[event]
        reconstructed_mean, counts = interpolate_bin_means(
            txt_wavelength, txt_reflection, clr["bins"]
        )
        reconstructed_floor = np.maximum(0, reconstructed_mean)
        differences = np.abs(reconstructed_floor - clr["values"])
        max_difference = max(max_difference, float(np.nanmax(differences)))
        if np.any(counts == 0) or np.any(differences > CLR_TOLERANCE):
            tolerance_failures.append(name)
        total_zero += int(np.sum(clr["values"] == 0))
        clr_rows.append({
            "clr_name_raw": name,
            "npz_event_raw": event,
            "clr_source_path": clr["source_path"],
            "clr_source_sha256": clr["source_sha256"],
            "clr_column_ordinal": clr["column_ordinal"],
            "bin_count": len(clr["bins"]),
            "historical_zero_bin_count": int(np.sum(clr["values"] == 0)),
            "max_abs_difference_reconstructed_floor": float(np.max(differences)),
            "mean_abs_difference_reconstructed_floor": float(np.mean(differences)),
            "all_within_established_tolerance": str(bool(np.all(differences <= CLR_TOLERANCE))).lower(),
        })
    write_tsv(output / "clr_comparison_summary.tsv", clr_rows)

    finite_values = np.concatenate([reflection[np.isfinite(reflection)] for _, reflection in arrays.values()])
    wavelength = next(iter(arrays.values()))[0]
    reflection_matrix = np.vstack([arrays[event][1] for event in sorted(arrays)])
    stats = {
        "spectrum_count": len(arrays),
        "observations": int(reflection_matrix.size),
        "wavelength_points_per_spectrum": int(wavelength.size),
        "wavelength_min": float(wavelength.min()),
        "wavelength_max": float(wavelength.max()),
        "wavelength_grid_min_step": float(np.min(np.diff(wavelength))),
        "wavelength_grid_max_step": float(np.max(np.diff(wavelength))),
        "nonfinite_count": int(reflection_matrix.size - finite_values.size),
        "negative_count": int(np.sum(reflection_matrix < 0)),
        "negative_proportion": float(np.mean(reflection_matrix < 0)),
        "extreme_negative_threshold": EXTREME_NEGATIVE_THRESHOLD,
        "extreme_negative_count": int(np.sum(reflection_matrix <= EXTREME_NEGATIVE_THRESHOLD)),
        "global_minimum": float(np.min(finite_values)),
        "global_maximum": float(np.max(finite_values)),
        "quantiles": {str(q): float(np.quantile(finite_values, q)) for q in (0.001, 0.01, 0.5, 0.99, 0.999)},
        "range_300_700_observations": int(np.sum((wavelength >= 300) & (wavelength <= 700)) * len(arrays)),
        "range_300_700_negative_count": int(np.sum(reflection_matrix[:, (wavelength >= 300) & (wavelength <= 700)] < 0)),
        "range_300_700_negative_proportion": float(np.mean(reflection_matrix[:, (wavelength >= 300) & (wavelength <= 700)] < 0)),
        "range_300_700_minimum": float(np.min(reflection_matrix[:, (wavelength >= 300) & (wavelength <= 700)])),
        "range_300_700_maximum": float(np.max(reflection_matrix[:, (wavelength >= 300) & (wavelength <= 700)])),
        "boundary_points_each_side": BOUNDARY_POINTS,
        "boundary_extreme_negative_count": int(sum(row["boundary_extreme_negative_count"] for row in rows)),
        "historical_clr_columns": len(clr_records),
        "historical_clr_zero_bins": total_zero,
        "clr_max_abs_difference": max_difference,
        "clr_tolerance": CLR_TOLERANCE,
        "clr_tolerance_failures": tolerance_failures,
        "provisional_group_count": len(groups),
        "complete_three_event_group_count": sum(row["complete_three_event_group"] == "true" for row in groups),
    }
    (output / "summary.json").write_text(json.dumps(stats, indent=2) + "\n", encoding="utf-8")
    figures = make_figures(output, arrays, clr_by_event, txt_by_event, groups)

    report = [
        "# Stage 7A — Exploratory spectral analysis and measurement quality assessment",
        "",
        "This is a descriptive analysis of the validated Stage 6D.1B NPZ artifacts. Original high-resolution arrays and historical CLR values were read-only inputs. No clipping, normalization, exclusion, biological linkage, or biological usability decision was performed.",
        "",
        "## Scope and provenance",
        f"- Validated NPZ artifacts: **{len(arrays)}**; each contains float64 wavelength and reflection arrays with **{EXPECTED_POINTS}** points.",
        f"- High-resolution observations: **{reflection_matrix.size:,}**.",
        f"- Historical CLR columns: **{len(clr_records)}**, each with 101 bins; CLR source checksums and column ordinals are retained in `clr_comparison_summary.tsv`.",
        "- Instrument/software descriptors remain those preserved by Stage 6D.1B. No formal percent-reflectance calibration is assumed.",
        "- Filename groups are provisional measurement groups only. They are not verified biological specimens.",
        "",
        "## Numerical observations",
        f"- Wavelength coverage: **{wavelength.min():.6f}–{wavelength.max():.6f}** in the source wavelength descriptor; grid step range **{np.min(np.diff(wavelength)):.6f}–{np.max(np.diff(wavelength)):.6f}**.",
        f"- Nonfinite reflection values: **{stats['nonfinite_count']}**.",
        f"- Negative values: **{stats['negative_count']:,}** ({stats['negative_proportion']:.6%}).",
        f"- Global reflection minimum/maximum: **{stats['global_minimum']:.6f} / {stats['global_maximum']:.6f}**.",
        f"- Values at or below the descriptive extreme threshold ({EXTREME_NEGATIVE_THRESHOLD:g}): **{stats['extreme_negative_count']:,}**.",
        f"- In the 300–700 wavelength range: **{stats['range_300_700_observations']:,}** observations, **{stats['range_300_700_negative_count']:,}** negative values, minimum **{stats['range_300_700_minimum']:.6f}**, maximum **{stats['range_300_700_maximum']:.6f}**.",
        f"- The 300–700 negative-value proportion is **{stats['range_300_700_negative_proportion']:.6%}**, compared with **{stats['negative_proportion']:.6%}** across the complete measured range.",
        "",
        "## Boundary behavior",
        f"The first and last {BOUNDARY_POINTS} high-resolution points were used as descriptive boundary windows. They contain **{stats['boundary_extreme_negative_count']:,}** of **{stats['extreme_negative_count']:,}** extreme-negative observations ({stats['boundary_extreme_negative_count'] / stats['extreme_negative_count']:.3%} when the denominator is nonzero). This is a concentration pattern, not evidence of instrument malfunction or a biological cause.",
        "",
        "## Requested extreme examples",
        "The per-spectrum table records exact metrics for P070_2, E059_1, and P125_1. P070_2 is retained as the global-minimum example identified in Stage 6D.2; E059_1 has 83 historical CLR zero bins; P125_1 is included as an additional extreme spectrum. These are filename-level observations only.",
        "",
        "## Provisional groups and suffixes",
        f"Removing only the final `_1`, `_2`, or `_3` for descriptive grouping yields **{len(groups)}** provisional groups; **{sum(row['complete_three_event_group'] == 'true' for row in groups)}** contain all three suffixes. Pairwise within-group RMSE, mean absolute difference, and correlation are descriptive and do not treat the three files as independent biological replicates. The user-supplied statement that the first two spectra were center readings and the third a margin reading is preserved as a documentation-supported hypothesis, not a verified database assignment.",
        "",
        "## Historical CLR comparison",
        f"The derived transformation `max(0, mean(tab-delimited export values within each historical 4 nm bin))` was compared with observed CLR values. Maximum absolute difference was **{max_difference:.9f}** against the established tolerance **{CLR_TOLERANCE}**; failing columns: **{len(tolerance_failures)}**. This numerically reconstructs the accepted transformation relationship but does not prove the historical processing method. Observed CLR values and reconstructed values remain separate in the comparison outputs; the NPZ arrays remain the precision-preserving high-resolution source for exploratory plots and later approved storage use.",
        "",
        "## Interpretation and next review points",
        "Negative and extreme values are preserved observations, not automatically errors. The most important follow-up regions are the short-wavelength boundary where extreme negatives concentrate, spectra with unusually large negative counts, and spectra with many historical CLR zero bins. No exclusion rule, final color phenotype, population comparison, or biological usability decision was applied.",
        "",
        "## Outputs",
        "- `spectrum_summary.tsv`: one row per validated spectral event.",
        "- `negative_by_wavelength.tsv`: negative and extreme-negative frequencies by wavelength.",
        "- `provisional_group_summary.tsv`: suffix-group descriptive similarity metrics.",
        "- `clr_comparison_summary.tsv`: historical CLR versus reconstructed 4 nm summaries.",
        "- `summary.json`: aggregate counts, ranges, tolerances, and validation results.",
        "- `figures/`: diagnostic plots using raw filename labels and source descriptors.",
    ]
    (output / "findings_report.md").write_text("\n".join(report) + "\n", encoding="utf-8")
    manifest_out = {
        "checkpoint": "7A",
        "input_manifest": str(manifest_path.relative_to(root)),
        "input_manifest_sha256": sha256(manifest_path),
        "output_files": sorted(str(path.relative_to(output)) for path in output.rglob("*") if path.is_file()),
        "summary": stats,
        "biological_identity_assigned": False,
        "biological_usability_decided": False,
        "historical_sources_modified": False,
        "working_database_modified": False,
    }
    (output / "manifest.json").write_text(json.dumps(manifest_out, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
