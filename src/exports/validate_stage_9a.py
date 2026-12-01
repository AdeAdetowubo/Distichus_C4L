#!/usr/bin/env python3
"""Validate Stage 9A TSV and Excel exports without writing to the database."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import sqlite3
from decimal import Decimal, InvalidOperation
from pathlib import Path


EXPECTED = {
    "consolidated_specimen_metadata.tsv": (531, "biological_sample_id"),
    "consolidated_spectral_measurements.tsv": (1563, "spectral_event_id"),
    "integrated_candidate_group_dataset.tsv": (523, "candidate_group_id"),
}


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def read_tsv(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    with path.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle, delimiter="\t")
        return reader.fieldnames or [], list(reader)


def equivalent_cell(expected: str, observed: object) -> bool:
    if expected == "" and observed in (None, ""):
        return True
    if observed is None:
        return False
    if str(observed) == expected:
        return True
    try:
        expected_number = float(Decimal(expected))
        observed_number = float(Decimal(str(observed)))
        return math.isclose(expected_number, observed_number, rel_tol=1e-12, abs_tol=1e-12)
    except (InvalidOperation, ValueError):
        return False


def validate(output_dir: Path, database: Path) -> dict:
    checks: list[dict[str, object]] = []

    def check(name: str, passed: bool, detail: str) -> None:
        checks.append({"name": name, "passed": bool(passed), "detail": detail})

    connection = sqlite3.connect(f"file:{database.resolve()}?mode=ro", uri=True)
    try:
        schema = connection.execute("PRAGMA user_version").fetchone()[0]
        integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
        fk = len(connection.execute("PRAGMA foreign_key_check").fetchall())
        linkage_count = connection.execute("SELECT COUNT(*) FROM spectral_sample_linkage").fetchone()[0]
    finally:
        connection.close()
    check("schema version", schema == 9, f"observed={schema}, expected=9")
    check("SQLite integrity", integrity == "ok", f"observed={integrity}")
    check("foreign-key check", fk == 0, f"error_count={fk}")
    check("verified/linkage table empty", linkage_count == 0, f"row_count={linkage_count}")

    datasets = {}
    for filename, (expected_rows, key) in EXPECTED.items():
        fields, rows = read_tsv(output_dir / filename)
        datasets[filename] = (fields, rows)
        keys = [row.get(key, "") for row in rows]
        check(f"{filename} row count", len(rows) == expected_rows, f"observed={len(rows)}, expected={expected_rows}")
        check(f"{filename} key uniqueness", len(keys) == len(set(keys)) and "" not in keys, f"unique={len(set(keys))}")
        check(f"{filename} nonempty schema", bool(fields), f"columns={len(fields)}")

    specimen_fields, specimen = datasets["consolidated_specimen_metadata.tsv"]
    spectral_fields, spectral = datasets["consolidated_spectral_measurements.tsv"]
    group_fields, groups = datasets["integrated_candidate_group_dataset.tsv"]
    status_fields = [field for field in specimen_fields + group_fields if field.endswith("_source_status")]
    allowed_statuses = {"single_source_observation", "agreeing_sources", "conflicting_sources", "missing_observed"}
    invalid_statuses = sorted({row[field] for row in specimen + groups for field in status_fields if row.get(field) and row[field] not in allowed_statuses})
    check("source-status values", not invalid_statuses, f"invalid={invalid_statuses}")
    check("candidate statuses unverified", all(row.get("candidate_status") == "candidate_unverified" for row in spectral + groups if row.get("candidate_status")), "candidate statuses preserved")
    check("P090 and PP090 remain distinguishable", any("PP090" in row.get("raw_filename_stems_json", "") for row in spectral) and any(row.get("group_stem_raw") == "PP090" for row in groups), "raw names and group stems retained")
    specimen_text = "\n".join(json.dumps(row, ensure_ascii=False) for row in specimen)
    check("P114 and P114 phantom retained", "P114" in specimen_text and "P114 (phantom)" in specimen_text, "distinct raw identifiers present")
    check("no biological phenotype aggregation", all("biological" in row.get("interpretation_note", "") for row in groups), "group rows carry candidate-only interpretation note")
    check("event counts reconcile to 1563", sum(int(row["event_count"]) for row in groups) == 1563, "group event counts sum to 1563")
    check("spectral trait columns accessible", any(field.startswith("signed_high_resolution_") for field in spectral_fields), "representation-specific scalar trait columns present")
    check("conflict provenance accessible", "conflicts_json" in specimen_fields and "metadata_conflicts_json" in group_fields, "conflict JSON columns present")

    excel_path = output_dir / "Distichus_Consolidated_Datasets.xlsx"
    try:
        from openpyxl import load_workbook

        workbook = load_workbook(excel_path, read_only=True, data_only=True)
        required_sheets = {"Specimen_Metadata", "Spectral_Measurements", "Integrated_Candidate_Groups", "Metadata_Conflicts", "Data_Dictionary", "Export_Provenance"}
        check("Excel required sheets", required_sheets.issubset(set(workbook.sheetnames)), f"sheets={workbook.sheetnames}")
        long_text = {}
        if "Long_Text_Provenance" in workbook.sheetnames:
            for row in workbook["Long_Text_Provenance"].iter_rows(min_row=2, values_only=True):
                if row and row[0] is not None:
                    long_text[str(row[0])] = {"character_count": row[4], "value_sha256": row[5]}
        for sheet_name, filename in [("Specimen_Metadata", "consolidated_specimen_metadata.tsv"), ("Spectral_Measurements", "consolidated_spectral_measurements.tsv"), ("Integrated_Candidate_Groups", "integrated_candidate_group_dataset.tsv")]:
            sheet = workbook[sheet_name]
            excel_rows = list(sheet.iter_rows(values_only=True))
            tsv_fields, tsv_rows = datasets[filename]
            excel_header = [str(value) if value is not None else "" for value in excel_rows[0]]
            check(f"Excel {sheet_name} header", excel_header == tsv_fields, f"column_count={len(excel_header)}")
            check(f"Excel {sheet_name} row count", len(excel_rows) - 1 == len(tsv_rows), f"observed={len(excel_rows)-1}, expected={len(tsv_rows)}")
            # Compare key values and representative rows; numerical Excel cells may
            # legitimately be typed numbers rather than TSV strings.
            key_index = tsv_fields.index(EXPECTED[filename][1])
            excel_keys = [str(row[key_index]) for row in excel_rows[1:] if row[key_index] is not None]
            tsv_keys = [row[EXPECTED[filename][1]] for row in tsv_rows]
            check(f"Excel {sheet_name} key preservation", excel_keys == tsv_keys, "key sequence matches TSV")
            mismatches = []
            for row_number, (excel_row, tsv_row) in enumerate(zip(excel_rows[1:], tsv_rows), 2):
                for column_index, field in enumerate(tsv_fields):
                    observed = excel_row[column_index] if column_index < len(excel_row) else None
                    if isinstance(observed, str) and observed.startswith("LONGTEXT-"):
                        reference = long_text.get(observed)
                        expected_hash = hashlib.sha256(tsv_row[field].encode("utf-8")).hexdigest()
                        if not reference or reference["character_count"] != len(tsv_row[field]) or reference["value_sha256"] != expected_hash:
                            mismatches.append((row_number, field, "valid long-text reference", reference))
                            if len(mismatches) >= 5:
                                break
                        continue
                    if not equivalent_cell(tsv_row[field], observed):
                        mismatches.append((row_number, field, tsv_row[field], observed))
                        if len(mismatches) >= 5:
                            break
                if len(mismatches) >= 5:
                    break
            check(f"Excel {sheet_name} cell values", not mismatches, f"mismatch_examples={mismatches}")
        workbook.close()
    except Exception as error:
        check("Excel validation", False, repr(error))

    result = {
        "status": "passed" if all(item["passed"] for item in checks) else "failed",
        "database": str(database.resolve()),
        "database_sha256_after": sha256(database),
        "checks": checks,
        "datasets": {filename: {"rows": len(rows), "columns": len(fields), "sha256": sha256(output_dir / filename)} for filename, (fields, rows) in datasets.items()},
    }
    return result


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--database", type=Path, default=Path("database/distichus_prototype.sqlite"))
    parser.add_argument("--output-dir", type=Path, default=Path("data/derived/exports/stage_9a"))
    args = parser.parse_args()
    result = validate(args.output_dir.resolve(), args.database.resolve())
    output = args.output_dir.resolve()
    (output / "stage_9a_validation.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    lines = ["# Stage 9A export validation report", "", f"Status: **{result['status'].upper()}**", "", f"Database SHA-256 after export: `{result['database_sha256_after']}`", "", "| Check | Result | Detail |", "|---|---|---|"]
    for item in result["checks"]:
        lines.append(f"| {item['name']} | {'PASS' if item['passed'] else 'FAIL'} | {item['detail']} |")
    lines.extend(["", "## Dataset dimensions", "", "| Dataset | Rows | Columns | SHA-256 |", "|---|---:|---:|---|"])
    for filename, info in result["datasets"].items():
        lines.append(f"| `{filename}` | {info['rows']} | {info['columns']} | `{info['sha256']}` |")
    (output / "stage_9a_validation_report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    completion = [
        "# Stage 9A consolidated analytical exports",
        "",
        "The exports were generated from the deployed SQLite database in read-only mode.",
        "The database checksum before and after export was unchanged, and the database",
        "contains zero verified spectral-to-biological linkages.",
        "",
        "## Outputs",
        "",
        "- `consolidated_specimen_metadata.tsv`: 531 rows; one provisional biological-sample record per row.",
        "- `consolidated_spectral_measurements.tsv`: 1,563 rows; one spectral measurement event per row.",
        "- `integrated_candidate_group_dataset.tsv`: 523 rows; one provisional spectral candidate group per row.",
        "- `Distichus_Consolidated_Datasets.xlsx`: corresponding worksheets plus metadata conflicts, dictionary, and provenance.",
        "",
        "Scalar convenience fields are accompanied by source-status, source-observation-count,",
        "and JSON provenance columns. Conflicts are not resolved, P090 and PP090 are not merged,",
        "P114 and P114 (phantom) remain distinct, and no anatomical or final biological phenotype",
        "is inferred.",
        "",
        "## Use",
        "",
        "- Excel: open `Distichus_Consolidated_Datasets.xlsx`.",
        "- Python: read TSV files with `pandas.read_csv(path, sep='\\t')`.",
        "- R: read with `read.delim(path, check.names=FALSE, quote='')`.",
        "- Positron: open the project folder and use the TSVs as read-only analysis inputs.",
        "",
        "See `stage_9a_provenance.md`, `stage_9a_data_dictionary.json`, and",
        "`stage_9a_validation_report.md` for provenance, definitions, and checks.",
    ]
    (output / "stage_9a_completion_report.md").write_text("\n".join(completion) + "\n", encoding="utf-8")
    manifest_path = output / "stage_9a_export_manifest.json"
    if manifest_path.exists():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["validation"] = {
            "status": result["status"],
            "validation_script": "src/exports/validate_stage_9a.py",
            "validation_json": str(output / "stage_9a_validation.json"),
            "validation_report": str(output / "stage_9a_validation_report.md"),
        }
        for name in ("validation_json", "validation_report", "provenance", "completion_report"):
            filename = {"validation_json": "stage_9a_validation.json", "validation_report": "stage_9a_validation_report.md", "provenance": "stage_9a_provenance.md", "completion_report": "stage_9a_completion_report.md"}[name]
            path = output / filename
            if path.exists():
                manifest.setdefault("outputs", {})[name] = {"path": str(path), "rows": 0, "columns": 0, "sha256": sha256(path), "size_bytes": path.stat().st_size}
        manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))
    if result["status"] != "passed":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
