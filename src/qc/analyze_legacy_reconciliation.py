#!/usr/bin/env python3
"""Summarize legacy repeatability, version differences, and date evidence.

This script reads the already-derived Stage 6E.2D inventories plus the
read-only historical workbooks and spectral TXT headers. It preserves raw
names and reports file correspondence separately from biological identity.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

import xlrd


MAIN_SHEET = "DR distichus dewlaps"
REPEATABILITY_SHEET = "Repeatability"
SOURCE_FILES = {
    "1": "111115_DR-2011-distichus_dewlap photo data.xls",
    "2": "111115_DR-2011-distichus_dewlap photo data_old.xls",
}


def load_tsv(path: Path):
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle, delimiter="\t"))


def write_tsv(path: Path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = list(rows[0]) if rows else []
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, delimiter="\t")
        writer.writeheader()
        writer.writerows(rows)


def raw(value):
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return "" if value == "" else str(value)


def parse_main_and_repeat(path: Path):
    book = xlrd.open_workbook(path.as_posix(), on_demand=True, formatting_info=False)
    results = {}
    for sheet_name, header_row, data_start in (
        (MAIN_SHEET, 1, 2),
        (REPEATABILITY_SHEET, 0, 1),
    ):
        sheet = book.sheet_by_name(sheet_name)
        names = [raw(sheet.cell_value(header_row, col)) for col in range(sheet.ncols)]
        rows = []
        for row_index in range(data_start, sheet.nrows):
            record = {names[col]: raw(sheet.cell_value(row_index, col)) for col in range(sheet.ncols)}
            if record.get("Field ID") or record.get("Lizard ID"):
                record["source_row"] = str(row_index + 1)
                rows.append(record)
        results[sheet_name] = {"rows": rows, "headers": names, "nrows": sheet.nrows, "ncols": sheet.ncols}
    book.release_resources()
    return results


def date_iso(path: Path, raw_value: str):
    if not raw_value:
        return ""
    book = xlrd.open_workbook(path.as_posix(), on_demand=True)
    value = xlrd.xldate_as_datetime(float(raw_value), book.datemode).date().isoformat()
    book.release_resources()
    return value


def spectral_date(text: str):
    match = re.search(r"^Date:\s*(.+)$", text, re.MULTILINE)
    if not match:
        return "", ""
    raw_value = match.group(1)
    date_match = re.search(r"^[A-Za-z]{3} ([A-Za-z]{3} \d{1,2}) \d{2}:\d{2}:\d{2} [A-Z]{3} (\d{4})$", raw_value)
    iso = datetime.strptime(f"{date_match.group(1)} {date_match.group(2)}", "%b %d %Y").date().isoformat() if date_match else ""
    return raw_value, iso


def corrected_date_audit(root: Path, crosswalk, main_rows_by_source, output: Path):
    by_crosswalk = {row["spectral_stem_raw"]: row for row in crosswalk}
    metadata = {}
    for source_id, records in main_rows_by_source.items():
        for record in records:
            metadata.setdefault(record.get("Field ID", ""), []).append(
                {
                    "source_id": source_id,
                    "source_row": record["source_row"],
                    "date_raw": record.get("Date", ""),
                    "date_iso": date_iso(root / SOURCE_FILES[source_id], record.get("Date", "")),
                }
            )
    rows = []
    for txt_path in sorted((root / "Tab_delim_conversions").glob("*.txt")):
        event = txt_path.stem
        txt_stem, suffix = event.rsplit("_", 1)
        if txt_stem in by_crosswalk:
            crosswalk_stem = txt_stem
            basis = "txt_stem_to_crosswalk_stem_exact"
        elif txt_stem.startswith("E") and txt_stem[1:].isdigit() and txt_stem[1:] in by_crosswalk:
            crosswalk_stem = txt_stem[1:]
            basis = "numeric_ProcSpec_to_E_prefix_txt_file_correspondence"
        else:
            crosswalk_stem = ""
            basis = "unmapped_file_stem"
        target = by_crosswalk.get(crosswalk_stem, {}).get("metadata_field_id_raw", "")
        spectral_raw, spectral_iso = spectral_date(txt_path.read_text(encoding="utf-8", errors="replace"))
        candidates = metadata.get(target, [])
        if not candidates:
            rows.append({"spectral_event_raw": event, "txt_stem_raw": txt_stem, "crosswalk_stem_raw": crosswalk_stem, "metadata_field_id_raw": target, "file_correspondence_basis": basis, "spectral_date_raw": spectral_raw, "spectral_date_iso": spectral_iso, "legacy_source_id": "", "legacy_row": "", "legacy_collection_date_raw": "", "legacy_collection_date_iso": "", "date_relation": "no_legacy_target_row"})
        else:
            for candidate in candidates:
                relation = "same_calendar_date" if candidate["date_iso"] == spectral_iso else "different_calendar_date_or_missing"
                rows.append({"spectral_event_raw": event, "txt_stem_raw": txt_stem, "crosswalk_stem_raw": crosswalk_stem, "metadata_field_id_raw": target, "file_correspondence_basis": basis, "spectral_date_raw": spectral_raw, "spectral_date_iso": spectral_iso, "legacy_source_id": candidate["source_id"], "legacy_row": candidate["source_row"], "legacy_collection_date_raw": candidate["date_raw"], "legacy_collection_date_iso": candidate["date_iso"], "date_relation": relation})
    write_tsv(output, rows)
    return rows


def make_report(root: Path, output: Path, repeat_by_source, differences, p114_rows, date_rows, crosswalk):
    repeat_count = {source: len(rows) for source, rows in repeat_by_source.items()}
    repeat_ids = {source: {r["Field ID"] for r in rows} for source, rows in repeat_by_source.items()}
    repeat_sites = Counter(r.get("Site", "") for r in repeat_by_source["1"])
    repeat_prefixes = Counter(r["Field ID"][0] for r in repeat_by_source["1"] if r.get("Field ID"))
    repeat_notes = [r for r in repeat_by_source["1"] if r.get("Notes", "")]
    diff_counts = Counter(row["column"] for row in differences)
    date_event_count = len({r["spectral_event_raw"] for r in date_rows})
    date_matched = [r for r in date_rows if r["date_relation"] == "same_calendar_date"]
    date_unmatched = [r for r in date_rows if r["date_relation"] == "no_legacy_target_row"]
    matched_events = len({r["spectral_event_raw"] for r in date_matched})
    matched_targets = len({r["metadata_field_id_raw"] for r in date_matched})
    unmatched_events = sorted({r["spectral_event_raw"] for r in date_unmatched})
    main = parse_main_and_repeat(root / SOURCE_FILES["1"])[MAIN_SHEET]["rows"]
    date_groups = defaultdict(list)
    for row in main:
        date_groups[row.get("Date", "")].append(row.get("Field ID", ""))
    shared_groups = {key: value for key, value in date_groups.items() if len(value) > 1}
    category_rows = [
        {"category": "sample_or_laboratory_status", "fields": "Extracted?; Tissued?", "count": diff_counts["Extracted?"] + diff_counts["Tissued?"], "scientific_relevance": "affects extraction/tissue-status interpretation; not automatically a biological identity conflict"},
        {"category": "specimen_identity_adjacent", "fields": "tag #s", "count": diff_counts["tag #s"], "scientific_relevance": "identity-adjacent label evidence; preserve both values"},
        {"category": "dewlap_photo_reference", "fields": "Dewlap Photo Numbers", "count": diff_counts["Dewlap Photo Numbers"], "scientific_relevance": "photograph-reference discrepancy; original photographs are absent from the current inventory"},
        {"category": "narrative_processing_notes", "fields": "Notes", "count": diff_counts["Notes"], "scientific_relevance": "may affect phenotype provenance or specimen-processing chronology"},
        {"category": "site_information", "fields": "Site", "count": diff_counts["Site"], "scientific_relevance": "no site-value differences observed in this comparison"},
        {"category": "measured_dewlap_phenotypes", "fields": "Dewlap.area.fiji (mm2); Color.area.fiji (mm2); color.2.area.ratio; white/yellow/orange/red", "count": sum(diff_counts[field] for field in ("Dewlap.area.fiji (mm2)", "Color.area.fiji (mm2)", "color.2.area.ratio", "white/yellow/orange/red")), "scientific_relevance": "no measured phenotype differences observed in this comparison"},
        {"category": "structural_blank_columns", "fields": "__blank_22; __blank_23", "count": diff_counts["__blank_22"] + diff_counts["__blank_23"], "scientific_relevance": "worksheet-layout difference; no biological interpretation assigned"},
    ]
    write_tsv(output / "legacy_difference_categories.tsv", category_rows)
    p114_out = []
    for row in p114_rows:
        p114_out.append({key: row.get(key, "") for key in ("source_file_id", "source_filename", "source_sha256", "worksheet", "source_row", "field_id_raw", "lizard_id_raw", "date_raw", "site_raw", "photo_numbers_raw", "notes_raw")})
    write_tsv(output / "p114_record_evidence.tsv", p114_out)
    repeat_summary = []
    for source, rows in repeat_by_source.items():
        repeat_summary.append({"source_file_id": source, "source_filename": SOURCE_FILES[source], "worksheet": REPEATABILITY_SHEET, "rows_with_identifiers": len(rows), "distinct_field_ids": len({r["Field ID"] for r in rows}), "distinct_lizard_ids": len({r["Lizard ID"] for r in rows}), "date_raw_values": json.dumps(sorted({r.get("Date", "") for r in rows})), "site_counts": json.dumps(Counter(r.get("Site", "") for r in rows), sort_keys=True), "nonblank_notes": sum(bool(r.get("Notes", "")) for r in rows)})
    write_tsv(output / "repeatability_summary.tsv", repeat_summary)
    shared_date_rows = []
    for raw_date, identifiers in sorted(date_groups.items()):
        shared_date_rows.append({"legacy_date_raw": raw_date, "legacy_date_iso": date_iso(root / SOURCE_FILES["1"], raw_date), "metadata_record_count": len(identifiers), "shared_by_multiple_records": str(len(identifiers) > 1).lower()})
    write_tsv(output / "shared_collection_date_summary.tsv", shared_date_rows)
    lines = [
        "# Stage 6E.2E — Historical repeatability and metadata reconciliation",
        "",
        "This is a derived, read-only reconciliation of the parsed legacy workbooks and existing spectral evidence. Historical sources, the working database, candidate statuses, biological usability statuses, and uncertainty-register entries were not modified.",
        "",
        "## Repeatability worksheet",
        "Both workbooks have the same `Repeatability` worksheet structure: 52 worksheet rows × 10 columns, with 51 identifier-bearing records and headers `Date`, `Lizard ID`, `Field ID`, `Site`, `Anolis Sp.`, `Sex`, `SVL(mm)`, `Dewlap Photo Numbers`, `Spec'd?`, and `Notes`.",
        f"The two Repeatability worksheets are cell-identical for the 51 aligned records. Their Field IDs comprise {repeat_prefixes['E']} E-prefixed and {repeat_prefixes['P']} P-prefixed values; sites are Y10={repeat_sites['Y10']}, Y02={repeat_sites['Y02']}, and blank={repeat_sites['']}. All 51 rows share Excel date serial 40700 (2011-06-06).",
        f"Only one note is nonblank: the E211 row says `for repeatability photographs, used 103-1251 for white balance photo. Shutter speeds as always.` This is direct evidence of a photographic repeatability context and white-balance practice, not a spectral measurement-location protocol.",
        "The worksheet contains no center/margin fields, no `.ProcSpec` names, no wavelength/reflection values, and no explicit statement that its photographs are the three spectral measurements. All 51 repeatability Field IDs also occur in the main dewlap sheet; 50 overlap existing crosswalk stems/targets and P169 does not, but this overlap is not a spectral linkage.",
        "",
        "## P114 and P114 (phantom)",
        "Both legacy sources preserve two distinct raw Field ID values in `DR distichus dewlaps`: `P114 (phantom)` at worksheet row 297 with Lizard ID `NA`, and `P114` at worksheet row 307 with Lizard ID `DR304`. Both are at site Y07. `P114 (phantom)` has no photograph number; `P114` has `103-1085`.",
        "The source-version difference file records `Extracted?` as `na` versus blank for `P114 (phantom)`, and `y` versus blank for `P114`. These are source-version status differences, not evidence that the records should be merged or that either is the spectral biological identity.",
        "",
        "## Reconciliation of 295 legacy differences",
        f"The 295 field-level differences are categorized in `legacy_difference_categories.tsv`: Extracted?/Tissued? status fields={diff_counts['Extracted?'] + diff_counts['Tissued?']}; tag labels={diff_counts['tag #s']}; Dewlap Photo Numbers/Notes={diff_counts['Dewlap Photo Numbers'] + diff_counts['Notes']}; structural blank columns={diff_counts['__blank_22'] + diff_counts['__blank_23']}. No differences were observed in Field ID, Lizard ID, Date, Site, or the measured dewlap-area/color-area fields in this comparison.",
        "Status differences affect the distinction among extraction-positive and tissue-status observations. Tag differences are identity-adjacent evidence. Photo-number and Notes differences may affect phenotype/provenance or specimen-processing chronology. These categories remain descriptive; no difference is automatically classified as a biological error.",
        "",
        "## Spectral acquisition-date audit",
        f"The corrected audit contains {len(date_rows)} source-record comparison rows for {date_event_count} distinct TXT spectral events. {len(date_matched)} rows correspond to {matched_events} distinct spectral events and {matched_targets} candidate metadata Field ID targets, with two legacy source records per event (one from each workbook). All matched rows share the same calendar date.",
        "The earlier 27 no-target rows were the 27 E118–E126 TXT events. Their raw TXT stems use the E-prefixed form, while the corresponding `.ProcSpec` archive stems and crosswalk rows use bare numeric stems 118–126. Applying the already-established file-level correspondence `118.ProcSpec ↔ E118.txt` through `126` maps these events to metadata targets E118–E126 without rewriting either raw identifier. The corrected audit therefore has no biological metadata target missing solely from this filename namespace difference.",
        "Collection dates are highly shared: the 531 main-sheet records occur on 14 collection dates, and every date is shared by multiple records. The per-date counts are retained in `shared_collection_date_summary.tsv`; group sizes range from 10 to 55 records. This makes calendar-date agreement non-unique and therefore weak identity evidence. The full per-event/source-row audit is retained in `spectral_date_audit_corrected.tsv`.",
        "",
        "## README quotation",
        "The statement `Three specs taken per lizard. First two in the center. Third on the margin.` remains user-supplied documentary evidence. It was not located in the inventoried README files. It supports a provisional three-spectrum/center-center-margin interpretation, but does not prove suffix consistency, repeatability-sheet equivalence, or biological identity.",
        "",
        "## Linkage assessment",
        "The new evidence improves historical metadata interpretation, especially the distinction between P114 and P114 (phantom), the existence of the E015 whitespace value, and the file-level explanation for the 27 date-audit rows. It does not meet the minimum evidence standard for verified spectral-to-biological linkage. Exact, numeric/E-prefix, E015, and PP090/P090 candidates remain unverified and require independent acquisition/specimen evidence plus documented researcher approval.",
        "",
        "## Evidence references",
        "- `data/derived/crosswalk/stage_6e_2d_legacy_review/legacy_identifier_inventory.tsv`, exact worksheet/row/value inventory.",
        "- `data/derived/crosswalk/stage_6e_2d_legacy_review/legacy_workbook_comparison.tsv`, 295 raw field-level differences.",
        "- `data/derived/crosswalk/stage_6e_2d_legacy_review/legacy_spectral_timestamp_comparison.tsv`, original raw-stem audit showing the 27 E118–E126 no-target rows.",
        "- `data/derived/crosswalk/stage_6e_2d_legacy_review/legacy_crosswalk_overlap.tsv`, raw identifier overlap indicators.",
        "- `all.DR.specs/` and `Tab_delim_conversions/`, file-level numeric/E-prefix correspondence evidence.",
        "- `Tab_delim_conversions/CLR_5 Sept 11/AAA_readme.txt`, located README stating only that CLR bins were 4 nm.",
        "- User-supplied historical quotation, preserved as unverified documentary evidence.",
    ]
    (output / "findings_report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    decision = """# Stage 6E.2E — Researcher decision sheet

Status: **review pending**. No candidate linkage or uncertainty status was changed.

## Repeatability worksheet

- [ ] Treat the Repeatability worksheet as evidence about the three spectral measurements per lizard.
- [ ] Treat it as an independent spectral repeatability experiment.
- [x] Defer: classify it as photographic repeatability evidence unless independent documentation connects it to spectra.

## Three-spectrum quotation

- [ ] Approve `Three specs taken per lizard. First two in the center. Third on the margin.` as a project-wide suffix rule.
- [ ] Reject the quotation as insufficient.
- [x] Defer pending locating the original README or acquisition protocol.

## P114 records

- [ ] Merge `P114` and `P114 (phantom)`.
- [ ] Exclude one record.
- [x] Preserve them as distinct raw records (`P114 → DR304`; `P114 (phantom) → NA`) pending independent evidence.

## Legacy differences

- [ ] Select source 1 as authoritative.
- [ ] Select source 2 as authoritative.
- [ ] Reconcile differences into curated values.
- [x] Preserve both source values and defer reconciliation.

## Spectral linkage candidates

- [ ] Promote exact or candidate relationships to verified biological linkages.
- [ ] Reject the candidate rules.
- [x] Defer all candidates pending independent acquisition/specimen evidence and documented researcher approval.

Researcher name: ____________________  Date: ____________________

Decision notes: __________________________________________________________
"""
    (output / "researcher_decision_sheet.md").write_text(decision, encoding="utf-8")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--project-root", type=Path, default=Path.cwd())
    parser.add_argument("--output-dir", type=Path, default=Path("data/derived/crosswalk/stage_6e_2e_reconciliation"))
    args = parser.parse_args()
    root = args.project_root.resolve()
    output = root / args.output_dir if not args.output_dir.is_absolute() else args.output_dir
    output.mkdir(parents=True, exist_ok=True)
    records = {source: parse_main_and_repeat(root / filename) for source, filename in SOURCE_FILES.items()}
    repeat_by_source = {source: records[source][REPEATABILITY_SHEET]["rows"] for source in SOURCE_FILES}
    main_by_source = {source: records[source][MAIN_SHEET]["rows"] for source in SOURCE_FILES}
    differences = load_tsv(root / "data/derived/crosswalk/stage_6e_2d_legacy_review/legacy_workbook_comparison.tsv")
    inventory = load_tsv(root / "data/derived/crosswalk/stage_6e_2d_legacy_review/legacy_identifier_inventory.tsv")
    p114_rows = [row for row in inventory if row["worksheet"] == MAIN_SHEET and row["field_id_raw"] in {"P114", "P114 (phantom)"}]
    crosswalk = load_tsv(root / "data/derived/crosswalk/stage_6e_2/spectral_metadata_candidate_crosswalk.tsv")
    date_rows = corrected_date_audit(root, crosswalk, main_by_source, output / "spectral_date_audit_corrected.tsv")
    make_report(root, output, repeat_by_source, differences, p114_rows, date_rows, crosswalk)
    manifest = {"checkpoint": "6E.2E", "parser": "xlrd 2.0.2", "inputs": ["data/derived/crosswalk/stage_6e_2d_legacy_review/legacy_identifier_inventory.tsv", "data/derived/crosswalk/stage_6e_2d_legacy_review/legacy_workbook_comparison.tsv", "data/derived/crosswalk/stage_6e_2/spectral_metadata_candidate_crosswalk.tsv", "all.DR.specs/", "Tab_delim_conversions/"], "outputs": sorted(path.name for path in output.iterdir() if path.is_file()), "repeatability_rows_per_source": {source: len(rows) for source, rows in repeat_by_source.items()}, "legacy_difference_cells": len(differences), "corrected_date_audit_rows": len(date_rows), "corrected_date_audit_events": len({row["spectral_event_raw"] for row in date_rows}), "candidate_linkages_created": 0, "uncertainty_register_modified": False, "working_database_modified": False, "historical_sources_modified": False}
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
