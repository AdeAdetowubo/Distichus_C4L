#!/usr/bin/env python3
"""Read legacy dewlap .xls workbooks and emit provenance-preserving evidence.

The input workbooks are opened read-only with xlrd.  Raw identifier strings,
sheet names, one-based row numbers, and source checksums are retained.  This
script does not write to the source files, the working database, or the
uncertainty register.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

import xlrd


WORKBOOKS = (
    (1, "111115_DR-2011-distichus_dewlap photo data.xls"),
    (2, "111115_DR-2011-distichus_dewlap photo data_old.xls"),
)
MAIN_SHEET = "DR distichus dewlaps"
REPEAT_SHEET = "Repeatability"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def raw_value(value):
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def cell_to_raw(sheet, row_index: int, col_index: int) -> str:
    cell = sheet.cell(row_index, col_index)
    if cell.ctype == xlrd.XL_CELL_EMPTY:
        return ""
    return raw_value(cell.value)


def header_row_for(sheet_name: str) -> int:
    return {MAIN_SHEET: 1, REPEAT_SHEET: 0, "Site information": 2, "Sheet1": 0}.get(sheet_name, 0)


def headers(sheet, header_row=None):
    if header_row is None:
        header_row = header_row_for(sheet.name)
    result = []
    seen = Counter()
    for index in range(sheet.ncols):
        header = cell_to_raw(sheet, header_row, index) if sheet.nrows > header_row else ""
        if not header:
            header = f"__blank_{index + 1}"
        seen[header] += 1
        if seen[header] > 1:
            header = f"{header}__{seen[header]}"
        result.append(header)
    return result


def row_record(sheet, row_index: int, header_row=None):
    names = headers(sheet, header_row)
    return {name: cell_to_raw(sheet, row_index, col) for col, name in enumerate(names)}


def workbook_records(path: Path, source_id: int):
    book = xlrd.open_workbook(path.as_posix(), on_demand=True, formatting_info=False)
    records = []
    sheet_summaries = []
    for sheet in book.sheets():
        sheet_header_row = header_row_for(sheet.name)
        sheet_summaries.append(
            {
                "worksheet": sheet.name,
                "rows": sheet.nrows,
                "columns": sheet.ncols,
                "headers": headers(sheet, sheet_header_row) if sheet.nrows > sheet_header_row else [],
            }
        )
        if sheet.name not in {MAIN_SHEET, REPEAT_SHEET} or sheet.nrows <= sheet_header_row + 1:
            continue
        for row_index in range(sheet_header_row + 1, sheet.nrows):
            record = row_record(sheet, row_index, sheet_header_row)
            field_id = record.get("Field ID", "")
            lizard_id = record.get("Lizard ID", "")
            if not field_id and not lizard_id:
                continue
            records.append(
                {
                    "source_file_id": source_id,
                    "source_filename": path.name,
                    "source_sha256": sha256(path),
                    "worksheet": sheet.name,
                    "source_row": row_index + 1,
                    "field_id_raw": field_id,
                    "lizard_id_raw": lizard_id,
                    "date_raw": record.get("Date", ""),
                    "site_raw": record.get("Site", ""),
                    "species_raw": record.get("Anolis Sp.", ""),
                    "photo_numbers_raw": record.get("Dewlap Photo Numbers", ""),
                    "photo_used_raw": record.get("photo.used", ""),
                    "dewlap_notes_raw": record.get("dewlap.notes", ""),
                    "notes_raw": record.get("Notes", ""),
                    "record": record,
                }
            )
    return book, records, sheet_summaries


def write_tsv(path: Path, fieldnames, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, delimiter="\t")
        writer.writeheader()
        writer.writerows(rows)


def excel_date_raw(path: Path, value: str) -> str:
    try:
        serial = float(value)
    except ValueError:
        return ""
    book = xlrd.open_workbook(path.as_posix(), on_demand=True)
    return xlrd.xldate_as_datetime(serial, book.datemode).date().isoformat()


def spectral_date_iso(value: str) -> str:
    match = re.search(r"^[A-Za-z]{3} ([A-Za-z]{3} \d{1,2}) \d{2}:\d{2}:\d{2} [A-Z]{3} (\d{4})$", value)
    if not match:
        return ""
    return datetime.strptime(f"{match.group(1)} {match.group(2)}", "%b %d %Y").date().isoformat()


def load_crosswalk(path: Path):
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle, delimiter="\t"))


def spectral_events(project_root: Path):
    events = []
    for path in sorted((project_root / "Tab_delim_conversions").glob("*.txt")):
        text = path.read_text(encoding="utf-8", errors="replace")
        match = re.search(r"^Date:\s*(.+)$", text, re.MULTILINE)
        date_raw = match.group(1) if match else ""
        events.append({"event_name": path.stem, "date_raw": date_raw, "path": str(path.relative_to(project_root))})
    return events


def indexed(records):
    result = defaultdict(list)
    for record in records:
        result[record["field_id_raw"]].append(record)
    return result


def write_identifier_inventory(output: Path, records):
    rows = []
    for record in records:
        rows.append(
            {
                key: record[key]
                for key in (
                    "source_file_id", "source_filename", "source_sha256", "worksheet",
                    "source_row", "field_id_raw", "lizard_id_raw", "date_raw", "site_raw",
                    "species_raw", "photo_numbers_raw", "photo_used_raw", "dewlap_notes_raw",
                    "notes_raw",
                )
            }
        )
    write_tsv(output, list(rows[0]) if rows else [], rows)


def compare_main_versions(output: Path, records_by_source):
    left = indexed([r for r in records_by_source[1] if r["worksheet"] == MAIN_SHEET])
    right = indexed([r for r in records_by_source[2] if r["worksheet"] == MAIN_SHEET])
    rows = []
    for field_id in sorted(set(left) | set(right)):
        left_rows = left.get(field_id, [])
        right_rows = right.get(field_id, [])
        max_len = max(len(left_rows), len(right_rows))
        for occurrence in range(max_len):
            lrec = left_rows[occurrence] if occurrence < len(left_rows) else None
            rrec = right_rows[occurrence] if occurrence < len(right_rows) else None
            keys = sorted(set((lrec or {}).get("record", {})) | set((rrec or {}).get("record", {})))
            for key in keys:
                lv = (lrec or {}).get("record", {}).get(key, "")
                rv = (rrec or {}).get("record", {}).get(key, "")
                if lv != rv:
                    rows.append(
                        {
                            "field_id_raw": field_id,
                            "occurrence": occurrence + 1,
                            "column": key,
                            "source1_value_raw": lv,
                            "source2_value_raw": rv,
                            "source1_row": (lrec or {}).get("source_row", ""),
                            "source2_row": (rrec or {}).get("source_row", ""),
                            "classification": "unresolved_legacy_version_difference",
                        }
                    )
    write_tsv(output, list(rows[0]) if rows else ["field_id_raw"], rows)
    return rows, left, right


def crosswalk_overlap(output: Path, records, crosswalk):
    legacy_ids = sorted({r["field_id_raw"] for r in records if r["field_id_raw"]})
    legacy_lizards = sorted({r["lizard_id_raw"] for r in records if r["lizard_id_raw"]})
    crosswalk_stems = {r["spectral_stem_raw"] for r in crosswalk}
    crosswalk_targets = {r["metadata_field_id_raw"] for r in crosswalk}
    rows = []
    for identifier in sorted(set(legacy_ids) | crosswalk_stems | crosswalk_targets | {"P114", "P169", "P215"}):
        rows.append(
            {
                "identifier_raw": identifier,
                "legacy_field_id_present": str(identifier in legacy_ids).lower(),
                "crosswalk_spectral_stem_present": str(identifier in crosswalk_stems).lower(),
                "crosswalk_metadata_target_present": str(identifier in crosswalk_targets).lower(),
                "legacy_lizard_id_present": str(identifier in legacy_lizards).lower(),
                "interpretation": "raw_overlap_only_no_biological_linkage",
            }
        )
    write_tsv(output, list(rows[0]), rows)
    return legacy_ids, legacy_lizards


def timestamp_comparison(output: Path, project_root: Path, records_by_source, crosswalk):
    by_field = indexed(
        [r for r in records_by_source[1] + records_by_source[2] if r["worksheet"] == MAIN_SHEET]
    )
    events = spectral_events(project_root)
    mapping = {row["spectral_stem_raw"]: row["metadata_field_id_raw"] for row in crosswalk}
    rows = []
    for event in events:
        stem = re.sub(r"_[123]$", "", event["event_name"])
        target = mapping.get(stem, "")
        candidates = by_field.get(target, [])
        if not candidates:
            rows.append({"spectral_event_raw": event["event_name"], "spectral_date_raw": event["date_raw"], "spectral_date_iso": spectral_date_iso(event["date_raw"]), "metadata_field_id_raw": target, "legacy_collection_date_raw": "", "legacy_collection_date_iso": "", "legacy_source_id": "", "legacy_row": "", "date_relation": "no_legacy_target_row"})
            continue
        for candidate in candidates:
            date_iso = excel_date_raw(project_root / candidate["source_filename"], candidate["date_raw"]) if candidate["date_raw"] else ""
            spectral_iso = spectral_date_iso(event["date_raw"])
            if not date_iso:
                relation = "missing_metadata_date"
            elif date_iso == spectral_iso:
                relation = "same_calendar_date"
            elif date_iso[:4] == spectral_iso[:4]:
                relation = "different_calendar_date_same_year"
            else:
                relation = "different_calendar_date_and_year"
            rows.append({"spectral_event_raw": event["event_name"], "spectral_date_raw": event["date_raw"], "spectral_date_iso": spectral_iso, "metadata_field_id_raw": target, "legacy_collection_date_raw": candidate["date_raw"], "legacy_collection_date_iso": date_iso, "legacy_source_id": candidate["source_file_id"], "legacy_row": candidate["source_row"], "date_relation": relation})
    write_tsv(output, list(rows[0]), rows)
    return rows


def report(path: Path, project_root: Path, sheets, records_by_source, differences, overlap_ids, overlap_lizards, timestamp_rows, readme_found):
    source_counts = {str(k): len(v) for k, v in records_by_source.items()}
    field_counts = {str(k): len({r["field_id_raw"] for r in v if r["field_id_raw"]}) for k, v in records_by_source.items()}
    workbook_lines = []
    for source_id, summaries in sheets.items():
        workbook_lines.append(f"### Source ID {source_id}")
        for summary in summaries:
            workbook_lines.append(f"- `{summary['worksheet']}`: {summary['rows']} rows × {summary['columns']} columns; headers: {', '.join(summary['headers'])}")
    date_counts = Counter(row["date_relation"] for row in timestamp_rows)
    main_field_ids = {
        r["field_id_raw"]
        for records in records_by_source.values()
        for r in records
        if r["worksheet"] == MAIN_SHEET and r["field_id_raw"]
    }
    crosswalk_path = project_root / "data/derived/crosswalk/stage_6e_2/spectral_metadata_candidate_crosswalk.tsv"
    crosswalk = load_crosswalk(crosswalk_path)
    crosswalk_stems = {r["spectral_stem_raw"] for r in crosswalk}
    crosswalk_targets = {r["metadata_field_id_raw"] for r in crosswalk}
    overlap_count = len(main_field_ids & (crosswalk_stems | crosswalk_targets))
    exact_stem_count = len(main_field_ids & crosswalk_stems)
    target_count = len(main_field_ids & crosswalk_targets)
    lines = [
        "# Stage 6E.2D — Legacy spreadsheet parsing and historical acquisition evidence",
        "",
        "This derived report was produced by a read-only `xlrd 2.0.2` parse. The two original `.xls` files, working SQLite database, biological linkage tables, usability statuses, and uncertainty-register statuses were not modified.",
        "",
        "## Workbook structure",
        *workbook_lines,
        "",
        "## Parsed record inventory",
        f"- Parsed identifier-bearing rows: source 1 = **{source_counts['1']}**; source 2 = **{source_counts['2']}**.",
        f"- Distinct raw Field ID values: source 1 = **{field_counts['1']}**; source 2 = **{field_counts['2']}**.",
        f"- Field-ID/row comparison differences: **{len(differences)}** field-level differences, retained in the comparison TSV; no workbook was selected as authoritative.",
        f"- Distinct raw main-sheet Field ID values: **{len(main_field_ids)}**; values overlapping a crosswalk spectral stem or metadata target: **{overlap_count}** (exact spectral-stem overlap **{exact_stem_count}**, metadata-target overlap **{target_count}**). These are raw overlaps, not biological linkages.",
        f"- Legacy Lizard ID values were preserved separately; raw spectral stems were not treated as Lizard IDs. Distinct legacy Lizard IDs: **{len(overlap_lizards)}**.",
        "",
        "## README evidence",
        ("The quoted statement was not found in the currently inventoried README files. The located `Tab_delim_conversions/CLR_5 Sept 11/AAA_readme.txt` only states that the CLR iteration used 4 nm bins. The quotation is recorded verbatim as user-supplied historical documentation: `all.DR.Specs - the raw spec data. Three specs taken per lizard. First two in the center. Third on the margin. These are .ProcSpec files that hopefully can be analyzed still.` It is not independently verified project-file evidence." if not readme_found else "The quoted statement was located in a project README and is preserved with its path and checksum in the manifest."),
        "",
        "## Measurement-design interpretation",
        "The user-supplied statement documents a three-spectrum acquisition design and says the first two were center readings and the third a margin reading. It does not, by itself, prove that every filename suffix is consistently assigned that way, nor does it establish biological identity or explain E/P prefixes. Accordingly, `_1`/`_2`/`_3` remain an evidence-supported but not independently validated suffix interpretation.",
        "",
        "## Acquisition dates",
        f"- Spectral text headers were inspected for `Date:` values; the E001_1 export records `Sat May 28 13:26:11 EDT 2011`.",
        f"- Date comparison rows generated: **{len(timestamp_rows)}**; classifications: " + ", ".join(f"{k}={v}" for k, v in sorted(date_counts.items())) + ".",
        "- These comparisons report calendar-year/date observations only. They do not explain discrepancies, establish acquisition-to-specimen identity, or prove that a spectrum and metadata row refer to the same biological individual.",
        "",
        "## Identifier questions",
        "- E/P prefixes: legacy workbooks provide raw Field ID values and do not, from the inspected fields alone, document their semantic meaning.",
        "- `P090`/`PP090`: the existing numerical file correspondence remains file-level evidence. Legacy raw identifiers are retained in the overlap inventory; no biological identity is promoted.",
        "- Numeric/E-prefix candidates: raw legacy Field IDs include the `E`-prefixed targets `E118`–`E126`; no bare numeric `118`–`126` Field IDs were observed in the parsed main sheets. This documents the metadata-side naming pattern but does not explain the spectral filenames.",
        f"- `E015`: both workbooks preserve the raw Field ID `E015 ` with a trailing space; raw `E015` without the space was not observed. This strengthens the existence of the historical whitespace variant, not the biological identity claim.",
        f"- `P090` was present in both workbooks; `PP090` was not observed as a legacy Field ID. Existing `PP090`/`P090` evidence therefore remains a numerical file correspondence plus a candidate name relationship.",
        f"- `P114`: both workbooks contain distinct raw values `P114` and `P114 (phantom)`. The `P114` row has Lizard ID `DR304`; the `P114 (phantom)` row has Lizard ID `NA`. This supports preserving them as distinct historical records, but does not independently link the spectral event to either biological record.",
        f"- `P169` and `P215` were present in both workbooks with raw Lizard IDs `DR404` and `DR516`, respectively. These are workbook co-occurrences, not verified spectral linkages.",
        "",
        "## Evidence classification and review requirement",
        "**Confirmed observations:** workbook structure, raw identifiers, source locators, exact source checksums, workbook-version differences, and available spectral header dates.",
        "",
        "**Interpretations:** the three-spectrum design supports a provisional suffix-position interpretation; it does not establish universal suffix semantics or identity.",
        "",
        "**Unresolved:** the biological meaning of Field ID, the Field ID/Lizard ID relationship, E/P prefix semantics, suffix consistency, causes of workbook differences, and the relationship between spectral acquisition and individual lizards.",
        "",
        "**Approval:** no relationship meets the minimum evidence standard for verified biological linkage solely from these parsed workbooks and the user-supplied README quotation. Independent acquisition/specimen documentation and researcher approval remain required.",
        "",
        "## Output references",
        "- `legacy_identifier_inventory.tsv` — exact raw identifier and source-locator inventory.",
        "- `legacy_workbook_comparison.tsv` — field-level comparison retaining both raw values.",
        "- `legacy_spectral_timestamp_comparison.tsv` — spectral header dates and legacy collection-date evidence.",
        "- `evidence_matrix.md`, `researcher_decision_sheet.md`, and `readiness_summary.md` — updated review package.",
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--project-root", type=Path, default=Path.cwd())
    parser.add_argument("--output-dir", type=Path, default=Path("data/derived/crosswalk/stage_6e_2d_legacy_review"))
    args = parser.parse_args()
    root = args.project_root.resolve()
    output = (root / args.output_dir).resolve() if not args.output_dir.is_absolute() else args.output_dir
    output.mkdir(parents=True, exist_ok=True)
    records_by_source = {}
    sheets = {}
    source_manifest = []
    for source_id, filename in WORKBOOKS:
        path = root / filename
        book, records, summaries = workbook_records(path, source_id)
        records_by_source[source_id] = records
        sheets[source_id] = summaries
        source_manifest.append({"source_file_id": source_id, "relative_path": filename, "sha256": sha256(path), "size_bytes": path.stat().st_size, "xlrd_version": xlrd.__version__, "sheet_names": book.sheet_names(), "record_rows": len(records)})
        book.release_resources()
    all_records = records_by_source[1] + records_by_source[2]
    write_identifier_inventory(output / "legacy_identifier_inventory.tsv", all_records)
    differences, left, right = compare_main_versions(output / "legacy_workbook_comparison.tsv", records_by_source)
    crosswalk = load_crosswalk(root / "data/derived/crosswalk/stage_6e_2/spectral_metadata_candidate_crosswalk.tsv")
    legacy_ids, legacy_lizards = crosswalk_overlap(output / "legacy_crosswalk_overlap.tsv", all_records, crosswalk)
    timestamp_rows = timestamp_comparison(output / "legacy_spectral_timestamp_comparison.tsv", root, records_by_source, crosswalk)
    readme_candidates = list((root / "all.DR.specs").glob("*README*")) + list((root / "Tab_delim_conversions").glob("**/*README*"))
    readme_found = any("Three specs taken per lizard" in p.read_text(encoding="utf-8", errors="replace") for p in readme_candidates)
    report(output / "legacy_evidence_report.md", root, sheets, records_by_source, differences, legacy_ids, legacy_lizards, timestamp_rows, readme_found)
    manifest = {"checkpoint": "6E.2D", "parser": "xlrd", "xlrd_version": xlrd.__version__, "python_executable": sys.executable, "sources": source_manifest, "outputs": sorted(p.name for p in output.iterdir() if p.is_file()), "legacy_identifier_rows": len(all_records), "legacy_workbook_difference_cells": len(differences), "readme_statement_independently_verified": readme_found, "biological_linkages_created": 0, "uncertainty_register_modified": False, "working_database_modified": False, "historical_sources_modified": False}
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
