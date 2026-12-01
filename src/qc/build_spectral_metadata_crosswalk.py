#!/usr/bin/env python3
"""Build an evidence-ranked, non-authoritative spectral metadata crosswalk."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sqlite3
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parents[2]
LIBRARY_FILES = {
    "data/raw/Library_master.xlsx",
    "data/raw/Library_master_for Lane 1.xlsx",
}
EXPECTED_SPECTRAL_GROUPS = 523
EXPECTED_DISTICHUS_IDS = 525
EXPECTED_TISSUE_IDS = 493


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def spectral_groups(project_root: Path) -> dict[str, list[str]]:
    groups: dict[str, list[str]] = defaultdict(list)
    for path in sorted((project_root / "all.DR.specs").glob("*.ProcSpec")):
        stem = path.stem
        group, suffix = stem.rsplit("_", 1)
        if suffix not in {"1", "2", "3"}:
            raise ValueError(f"Unexpected spectral suffix: {stem}")
        groups[group].append(stem)
    if len(groups) != EXPECTED_SPECTRAL_GROUPS:
        raise ValueError(f"Expected 523 spectral groups, found {len(groups)}")
    return dict(groups)


def candidate_match(spectral_stem: str, metadata_field_ids: set[str]) -> tuple[str | None, str | None, str | None]:
    """Return (raw metadata ID, tier, rule) without normalizing either value."""

    if spectral_stem in metadata_field_ids:
        return spectral_stem, "A", "exact_raw_spectral_stem_equals_raw_field_id"
    numeric_map = {str(number): f"E{number}" for number in range(118, 127)}
    if spectral_stem in numeric_map and numeric_map[spectral_stem] in metadata_field_ids:
        return numeric_map[spectral_stem], "B", "numeric_spectral_stem_to_E_prefix_candidate"
    if spectral_stem == "PP090" and "P090" in metadata_field_ids:
        return "P090", "B", "PP090_to_P090_candidate"
    if spectral_stem == "E015" and "E015 " in metadata_field_ids:
        return "E015 ", "C", "trailing_whitespace_field_id_candidate"
    return None, None, None


def load_metadata(connection: sqlite3.Connection, project_root: Path) -> tuple[dict[str, list[dict[str, Any]]], dict[str, Any]]:
    connection.row_factory = sqlite3.Row
    source_rows = connection.execute(
        "SELECT * FROM source_file WHERE relative_path IN (?, ?) ORDER BY relative_path",
        tuple(sorted(LIBRARY_FILES)),
    ).fetchall()
    if len(source_rows) != 2:
        raise ValueError("Both Library_master source_file records are required")
    for source in source_rows:
        path = project_root / source["relative_path"]
        if sha256(path) != source["sha256"]:
            raise ValueError(f"Library_master checksum mismatch: {path}")

    identifiers = connection.execute(
        """
        SELECT io.source_record_id, io.identifier_type, io.original_value
        FROM identifier_observation AS io
        JOIN source_record AS sr USING (source_record_id)
        JOIN source_file AS sf USING (source_file_id)
        WHERE sf.relative_path IN (?, ?)
        """,
        tuple(sorted(LIBRARY_FILES)),
    ).fetchall()
    identifier_map: dict[int, dict[str, str | None]] = defaultdict(dict)
    for row in identifiers:
        identifier_map[row["source_record_id"]][row["identifier_type"]] = row["original_value"]

    rows = connection.execute(
        """
        SELECT sr.source_record_id, sf.source_file_id, sf.relative_path,
               sf.filename, sf.sha256, sr.worksheet, sr.source_row,
               sfv.column_name, sfv.raw_value, sfv.value_state
        FROM source_record AS sr
        JOIN source_file AS sf USING (source_file_id)
        JOIN source_field_value AS sfv USING (source_record_id)
        WHERE sf.relative_path IN (?, ?)
        ORDER BY sf.relative_path, sr.source_row, sfv.column_ordinal
        """,
        tuple(sorted(LIBRARY_FILES)),
    ).fetchall()
    records: dict[int, dict[str, Any]] = {}
    for row in rows:
        record = records.setdefault(
            row["source_record_id"],
            {
                "source_record_id": row["source_record_id"],
                "source_file_id": row["source_file_id"],
                "source_relative_path": row["relative_path"],
                "source_filename": row["filename"],
                "source_sha256": row["sha256"],
                "worksheet": row["worksheet"],
                "source_row": row["source_row"],
                "field_id_raw": identifier_map[row["source_record_id"]].get("Field ID"),
                "lizard_id_raw": identifier_map[row["source_record_id"]].get("Lizard ID"),
                "fields": {},
            },
        )
        record["fields"][row["column_name"]] = {
            "raw_value": row["raw_value"],
            "value_state": row["value_state"],
        }

    by_field: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for record in records.values():
        if record["field_id_raw"] is not None:
            by_field[record["field_id_raw"]].append(record)
    return dict(by_field), {row["relative_path"]: dict(row) for row in source_rows}


def load_conflicts(connection: sqlite3.Connection, metadata: dict[str, list[dict[str, Any]]]) -> tuple[dict[str, list[dict[str, Any]]], list[dict[str, Any]]]:
    record_to_field = {
        record["source_record_id"]: field_id
        for field_id, records in metadata.items()
        for record in records
    }
    by_field: dict[str, list[dict[str, Any]]] = defaultdict(list)
    all_rows = []
    for row in connection.execute("SELECT * FROM field_conflict ORDER BY field_conflict_id"):
        item = dict(row)
        field_a = record_to_field.get(row["source_record_a_id"])
        field_b = record_to_field.get(row["source_record_b_id"])
        if field_a is not None and field_a == field_b:
            item["field_id_raw"] = field_a
            by_field[field_a].append(item)
            all_rows.append(item)
    return dict(by_field), all_rows


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def build_rows(groups: dict[str, list[str]], metadata: dict[str, list[dict[str, Any]]], conflicts: dict[str, list[dict[str, Any]]]) -> list[dict[str, Any]]:
    field_ids = set(metadata)
    rows = []
    for spectral_stem in sorted(groups):
        field_id, tier, rule = candidate_match(spectral_stem, field_ids)
        if field_id is None:
            raise ValueError(f"No documented candidate rule for spectral group {spectral_stem}")
        source_records = metadata[field_id]
        species = sorted({record["fields"].get("Anolis Sp.", {}).get("raw_value") for record in source_records})
        sites = sorted({record["fields"].get("Site", {}).get("raw_value") for record in source_records})
        tissue = sorted({record["fields"].get("Tissued?", {}).get("raw_value") for record in source_records})
        extracted = sorted({record["fields"].get("Extracted?", {}).get("raw_value") for record in source_records})
        ambiguity = ["biological_identity_unverified", "suffix_semantics_unresolved"]
        if len(source_records) > 1:
            ambiguity.append("two_Library_master_source_records")
        if tier != "A":
            ambiguity.append("non_exact_identifier_candidate")
        if len([row for row in rows if row.get("metadata_field_id_raw") == field_id]) > 0:
            ambiguity.append("multiple_spectral_groups_to_one_metadata_field_id")
        rows.append(
            {
                "spectral_stem_raw": spectral_stem,
                "spectral_event_count": len(groups[spectral_stem]),
                "spectral_event_names_raw_json": _json(groups[spectral_stem]),
                "metadata_field_id_raw": field_id,
                "metadata_lizard_id_values_raw_json": _json(sorted({record["lizard_id_raw"] for record in source_records})),
                "evidence_tier": tier,
                "match_rule": rule,
                "candidate_status": "candidate_unverified",
                "ambiguity_flags_json": _json(ambiguity),
                "metadata_species_values_raw_json": _json(species),
                "metadata_site_values_raw_json": _json(sites),
                "metadata_tissue_values_raw_json": _json(tissue),
                "metadata_extracted_values_raw_json": _json(extracted),
                "metadata_source_records_json": _json(source_records),
                "workbook_conflict_count": len(conflicts.get(field_id, [])),
                "workbook_conflicts_json": _json(conflicts.get(field_id, [])),
            }
        )
    return rows


def write_tsv(path: Path, rows: list[dict[str, Any]]) -> None:
    fieldnames = list(rows[0]) if rows else []
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, delimiter="\t")
        writer.writeheader()
        writer.writerows(rows)


def make_reports(
    project_root: Path,
    output_dir: Path,
    rows: list[dict[str, Any]],
    metadata: dict[str, list[dict[str, Any]]],
    metadata_sources: dict[str, Any],
    all_conflicts: list[dict[str, Any]],
    site_table_count: int,
) -> dict[str, str]:
    crosswalk_path = output_dir / "spectral_metadata_candidate_crosswalk.tsv"
    write_tsv(crosswalk_path, rows)
    target_ids = {row["metadata_field_id_raw"] for row in rows}
    unmatched = []
    for field_id, records in sorted(metadata.items()):
        if field_id not in target_ids:
            unmatched.append(
                {
                    "metadata_field_id_raw": field_id,
                    "species_values_raw_json": _json(sorted({record["fields"].get("Anolis Sp.", {}).get("raw_value") for record in records})),
                    "source_records_json": _json(records),
                    "reason": "no_exact_or_approved_candidate_spectral_rule",
                }
            )
    unmatched_path = output_dir / "metadata_identifiers_without_spectral_candidates.tsv"
    write_tsv(unmatched_path, unmatched)
    matched_conflicts = [
        conflict for conflict in all_conflicts
        if conflict["field_id_raw"] in target_ids
    ]
    conflict_path = output_dir / "matched_workbook_conflicts.tsv"
    write_tsv(conflict_path, matched_conflicts)

    tier_counts = Counter(row["evidence_tier"] for row in rows)
    event_counts = Counter()
    for row in rows:
        event_counts[row["evidence_tier"]] += int(row["spectral_event_count"])
    species_counts = Counter()
    site_counts = Counter()
    for row in rows:
        for species in json.loads(row["metadata_species_values_raw_json"]):
            species_counts[species] += 1
        for site in json.loads(row["metadata_site_values_raw_json"]):
            site_counts[site] += 1
    tissue_ids = {
        field_id for field_id, records in metadata.items()
        if any(record["fields"].get("Anolis Sp.", {}).get("raw_value") == "distichus"
               and record["fields"].get("Tissued?", {}).get("raw_value") == "y"
               for record in records)
    }
    tissue_target_ids = target_ids & tissue_ids
    exact_tissue = sum(1 for row in rows if row["evidence_tier"] == "A" and row["metadata_field_id_raw"] in tissue_ids)
    candidate_tissue = sum(1 for row in rows if row["evidence_tier"] != "A" and row["metadata_field_id_raw"] in tissue_ids)
    candidate_tissue_targets = len({
        row["metadata_field_id_raw"] for row in rows
        if row["evidence_tier"] != "A" and row["metadata_field_id_raw"] in tissue_ids
    })
    dewlap_photo = sum(1 for row in rows if any(
        record["fields"].get("Dewlap Photo Numbers", {}).get("value_state") == "observed"
        for record in json.loads(row["metadata_source_records_json"])
    ))
    coverage = [
        "# Stage 6E.2 — Spectral-to-metadata candidate crosswalk coverage",
        "",
        "This is a derived candidate crosswalk. No row represents verified biological identity or source authority.",
        "",
        "## Counting-unit reconciliation",
        "",
        f"- Spectral identifier groups: **{len(rows)}**.",
        f"- Spectral measurement events: **{sum(int(row['spectral_event_count']) for row in rows)}**.",
        f"- Distinct metadata Field ID values: **{len(metadata)}**; documented *distichus* category: **{EXPECTED_DISTICHUS_IDS}**.",
        f"- Tissue-positive *distichus* Field ID category: **{EXPECTED_TISSUE_IDS}**.",
        f"- Distinct metadata Field ID targets represented by the crosswalk: **{len(target_ids)}**.",
        f"- Metadata Field ID values without a candidate spectral group: **{len(unmatched)}**.",
        "",
        "The 523 spectral groups and 525 documented *distichus* metadata records are not assumed to be identical counting units. In particular, `PP090` is a separate spectral group that candidates to the existing `P090` metadata Field ID, so 523 spectral groups map to 522 distinct metadata Field ID targets. Three of the nine unmatched metadata Field IDs are *distichus* (`P114 (phantom)`, `P169`, and `P215`); the remaining six are other species.",
        "",
        "## Evidence tiers",
        "",
        f"- Tier A exact groups: **{tier_counts['A']}**; events: **{event_counts['A']}**.",
        f"- Tier B candidate groups: **{tier_counts['B']}**; events: **{event_counts['B']}**.",
        f"- Tier C candidate groups: **{tier_counts['C']}**; events: **{event_counts['C']}**.",
        "",
        "## Metadata-supported candidate coverage",
        "",
        f"- Candidate groups with metadata species value `distichus`: **{species_counts['distichus']}**.",
        f"- Exact tissue-positive overlap: **{exact_tissue}** groups.",
        f"- Candidate-only tissue-positive overlap: **{candidate_tissue}** groups.",
        f"- Candidate-only tissue-positive metadata targets: **{candidate_tissue_targets}**; the extra candidate group is `PP090` targeting existing `P090`.",
        f"- Candidate groups with observed Dewlap Photo Numbers metadata: **{dewlap_photo}**.",
        f"- Site-level Table1 records available: **{site_table_count}** (site evidence only).",
        "",
        "### Site counts for candidate groups",
        "",
        "| Site | Candidate spectral groups |",
        "|---|---:|",
    ]
    coverage.extend(f"| {site} | {site_counts[site]} |" for site in sorted(site_counts))
    coverage.extend(
        [
            "",
            "These site counts come from candidate-matched metadata `Site` values. They do not assign individual coordinates or prove that a spectrum belongs to that metadata record.",
            "",
            "## Workbook-version and metadata availability observations",
            "",
        f"- Workbook field-level differences documented in the original comparison: **{len(all_conflicts)}**.",
        f"- Differences involving matched candidate Field IDs: **{len(matched_conflicts)}**; **3** involve unmatched metadata Field ID `P215`.",
            "- Both `Library_master` workbooks remain separate evidence sources.",
            "- Dewlap photograph files are absent from the currently inventoried materials; observed photo-number fields do not establish image availability.",
            "- Genomic sequence files are absent from the currently inventoried materials; `Extracted?`, RAD-library, and index fields are preserved as metadata observations only.",
        ]
    )
    coverage_path = output_dir / "coverage_report.md"
    coverage_path.write_text("\n".join(coverage) + "\n", encoding="utf-8")

    ambiguity = [
        "# Stage 6E.2 — Identifier ambiguity and unresolved-evidence report",
        "",
        "## Non-exact spectral groups",
        "",
        "The 11 non-exact spectral groups are preserved as candidates:",
        "",
        "- `118`–`126` → raw metadata Field IDs `E118`–`E126`.",
        "- `PP090` → raw metadata Field ID `P090`.",
        "- `E015` → raw metadata Field ID `E015 ` with a trailing space.",
        "",
        "These rules do not modify either source value.",
        "",
        "## Workbook differences",
        "",
        f"The source comparison reports {len(all_conflicts)} field-level differences. {len(matched_conflicts)} involve Field IDs represented in the candidate crosswalk; three involve unmatched metadata Field ID `P215`. They remain source-version conflicts; no workbook was selected as authoritative.",
        "",
        "## Unresolved suffix semantics",
        "",
        "The final `_1`/`_2`/`_3` suffix is retained as a filename observation. No documentation establishes whether it means repeated acquisition, measurement position, technical replicate, or another historical convention.",
        "",
        "## P114",
        "",
        "`P114 (phantom)` remains a metadata record with unresolved identity. No filename-only relationship may verify it as a biological sample.",
        "",
        "## Legacy `.xls` limitation",
        "",
        "The two legacy `.xls` files remain unparsed. Their contents could change source completeness or historical identifier interpretation and were not used to promote any candidate.",
        "",
        "## Approval required",
        "",
        "Researcher approval and independent documentation are required before creating `spectral_sample_linkage` rows with verified status. Appropriate evidence could include acquisition logs, field notebooks, specimen labels, a reviewed identifier crosswalk, or independently corroborating photograph/tissue records.",
    ]
    ambiguity_path = output_dir / "ambiguity_report.md"
    ambiguity_path.write_text("\n".join(ambiguity) + "\n", encoding="utf-8")
    manifest = {
        "stage": "6E.2",
        "candidate_crosswalk_status": "unverified_candidates_only",
        "source_files": metadata_sources,
        "spectral_group_count": len(rows),
        "spectral_event_count": sum(int(row["spectral_event_count"]) for row in rows),
        "metadata_field_id_count": len(metadata),
        "metadata_ids_without_spectral_candidates": len(unmatched),
        "workbook_conflict_count_total": len(all_conflicts),
        "workbook_conflict_count_matched": len(matched_conflicts),
        "crosswalk_path": str(crosswalk_path.relative_to(project_root)),
        "coverage_path": str(coverage_path.relative_to(project_root)),
        "ambiguity_path": str(ambiguity_path.relative_to(project_root)),
    }
    manifest_path = output_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return {
        "crosswalk": str(crosswalk_path),
        "unmatched": str(unmatched_path),
        "conflicts": str(conflict_path),
        "coverage": str(coverage_path),
        "ambiguity": str(ambiguity_path),
        "manifest": str(manifest_path),
    }


def run(project_root: Path, database_path: Path, output_dir: Path) -> dict[str, str]:
    if output_dir.exists() and any(output_dir.iterdir()):
        raise FileExistsError(f"Refusing to overwrite crosswalk output: {output_dir}")
    output_dir.mkdir(parents=True, exist_ok=False)
    connection = sqlite3.connect(database_path)
    try:
        groups = spectral_groups(project_root)
        metadata, sources = load_metadata(connection, project_root)
        conflicts, all_conflicts = load_conflicts(connection, metadata)
        rows = build_rows(groups, metadata, conflicts)
        if len(rows) != EXPECTED_SPECTRAL_GROUPS:
            raise ValueError("Crosswalk does not contain 523 spectral groups")
        site_table_count = connection.execute(
            "SELECT COUNT(*) FROM geographic_site_observation"
        ).fetchone()[0]
        return make_reports(project_root, output_dir, rows, metadata, sources, all_conflicts, site_table_count)
    finally:
        connection.close()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--project-root", type=Path, default=PROJECT_ROOT)
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    paths = run(args.project_root.resolve(), args.database.resolve(), args.output_dir.resolve())
    for key, value in paths.items():
        print(f"{key}={value}")
    print("spectral_metadata_crosswalk: PASS")


if __name__ == "__main__":
    main()
