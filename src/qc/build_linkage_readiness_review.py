#!/usr/bin/env python3
"""Create a researcher-review package without creating biological linkages."""

from __future__ import annotations

import argparse
import csv
import json
from collections import Counter
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[2]


def load_crosswalk(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle, delimiter="\t"))


def write_tsv(path: Path, rows: list[dict[str, str]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]), delimiter="\t")
        writer.writeheader()
        writer.writerows(rows)


def run(project_root: Path, crosswalk_path: Path, output_dir: Path) -> dict[str, str]:
    if output_dir.exists() and any(output_dir.iterdir()):
        raise FileExistsError(f"Refusing to overwrite review package: {output_dir}")
    output_dir.mkdir(parents=True, exist_ok=False)
    rows = load_crosswalk(crosswalk_path)
    if len(rows) != 523 or sum(int(row["spectral_event_count"]) for row in rows) != 1563:
        raise ValueError("Accepted crosswalk does not contain 523 groups and 1,563 events")

    tier_counts = Counter(row["evidence_tier"] for row in rows)
    tier_events = Counter()
    for row in rows:
        tier_events[row["evidence_tier"]] += int(row["spectral_event_count"])
    target_ids = {row["metadata_field_id_raw"] for row in rows}
    candidate_rows = [row for row in rows if row["evidence_tier"] != "A"]
    p090_rows = [row for row in rows if row["metadata_field_id_raw"] == "P090"]
    groups = [
        {
            "review_group": "tier_A_exact_stem_field_id",
            "evidence_tier": "A",
            "group_count": str(tier_counts["A"]),
            "event_count": str(tier_events["A"]),
            "review_status": "candidate_unverified",
            "review_rule": "Review exact raw stem=Field ID candidates together, but do not promote without independent identity evidence.",
            "exception_flag": "suffix_and_Field_ID_semantics_unresolved",
        },
        {
            "review_group": "tier_B_numeric_to_E_prefix",
            "evidence_tier": "B",
            "group_count": "9",
            "event_count": "27",
            "review_status": "candidate_unverified",
            "review_rule": "Review 118-126 to E118-E126 only under an explicitly approved numeric/E rule.",
            "exception_flag": "historical_identifier_rule_not_documented",
        },
        {
            "review_group": "tier_B_PP090_to_P090",
            "evidence_tier": "B",
            "group_count": "1",
            "event_count": "1",
            "review_status": "individual_review_required",
            "review_rule": "Review PP090 and P090 together as a possible file-label relationship, not as verified biological identity.",
            "exception_flag": "two_spectral_groups_to_one_metadata_target",
        },
        {
            "review_group": "tier_C_E015_trailing_space",
            "evidence_tier": "C",
            "group_count": "1",
            "event_count": "3",
            "review_status": "individual_review_required",
            "review_rule": "Review raw E015 against raw metadata E015-space without trimming either value.",
            "exception_flag": "whitespace_discrepancy",
        },
        {
            "review_group": "metadata_without_candidate",
            "evidence_tier": "none",
            "group_count": "9",
            "event_count": "0",
            "review_status": "unmatched",
            "review_rule": "Do not create spectral linkage candidates without new evidence.",
            "exception_flag": "includes_P114_P169_P215_distichus_records",
        },
    ]
    groups_path = output_dir / "candidate_review_groups.tsv"
    write_tsv(groups_path, groups)

    summary = [
        "# Stage 6E.2B — Biological linkage evidence and readiness summary",
        "",
        "This package is for researcher review only. It creates no biological sample linkages and does not change uncertainty-register statuses.",
        "",
        "## Counting units",
        "",
        "- 523 spectral identifier groups.",
        "- 1,563 spectral measurement events.",
        "- 522 distinct metadata Field ID targets.",
        "- 493 tissue-positive *distichus* metadata IDs potentially represented by exact or candidate target rules.",
        "- Nine metadata Field IDs without spectral candidates; three are *distichus* (`P114 (phantom)`, `P169`, `P215`).",
        "",
        "The counts are not interchangeable. `PP090` is a separate spectral group that candidates to `P090`, creating 523 spectral groups but 522 metadata targets. Tissue-positive status is metadata evidence only, not spectral identity evidence.",
        "",
        "## P090/PP090 assessment",
        "",
        "Confirmed evidence:",
        "",
        "- `PP090_1.ProcSpec` and `P090_1.txt` were numerically corresponding file representations in the accepted spectral validation.",
        "- The metadata crosswalk contains raw `P090` as a Field ID target.",
        "- `P090` and `PP090` are distinct raw spectral groups; the candidate rule does not merge or rename them.",
        "",
        "Limitations:",
        "",
        "- No source document establishes whether `PP090` is a typo, alternate file label, duplicate acquisition, or another historical record.",
        "- Numerical file correspondence does not establish that either file represents a particular biological lizard.",
        "- `P090` and `PP090` require individual review; they should not be approved under the Tier A batch rule.",
        "",
        "## Review grouping",
        "",
        "- Tier A exact-stem candidates may be reviewed under one evidence protocol, but remain `candidate_unverified`.",
        "- Numeric/E-prefix candidates require confirmation of the historical naming rule before batch treatment.",
        "- `PP090/P090`, `E015`, `P114`, and all unmatched records require individual review.",
        "- Suffix meanings must be resolved before treating `_1`, `_2`, and `_3` as biological or technical units.",
        "",
        "## Minimum evidence standard for verified linkage",
        "",
        "A relationship should not be promoted to verified unless it has:",
        "",
        "1. A preserved raw identifier crosswalk with exact source paths, worksheets, rows, and checksums.",
        "2. Independent evidence connecting the spectral acquisition record to a biological sample or specimen label.",
        "3. A documented explanation of prefix and suffix semantics where applicable.",
        "4. Review of both Library_master versions and all relevant conflicts.",
        "5. Explicit handling of unmatched, duplicate, phantom, and multiply matched records.",
        "6. Documented researcher approval naming the reviewer, date, rule, and affected records.",
        "",
        "Filename, Field ID, site, tissue status, or numerical spectral correspondence alone should not meet this standard.",
    ]
    summary_path = output_dir / "readiness_summary.md"
    summary_path.write_text("\n".join(summary) + "\n", encoding="utf-8")

    matrix = [
        "# Stage 6E.2B — Evidence matrix",
        "",
        "| Question | Available evidence | Confidence limitation | Documentation or researcher confirmation needed |",
        "|---|---|---|---|",
        "| What do E and P prefixes represent? | 512 exact spectral stem/Field ID matches; Library_master uses E/P Field IDs. Methods documentation does not define the prefixes. Evidence: accepted crosswalk, Library_master `Library_info`, `Methods_Anolis distichus_MS.docx`. | Candidate naming correspondence only; no semantic definition. | Field-ID codebook, field notebook, acquisition log, or researcher confirmation of prefix meaning. |",
        "| What do `_1`, `_2`, `_3` represent? | 523 groups use final suffixes; suffix counts are 522/521/520 and four groups are incomplete. Evidence: `all.DR.specs/` inventory and crosswalk. | No documentation distinguishes replicate, position, or repeated acquisition. | Acquisition records or instrument worksheet defining suffix semantics. |",
        "| Does Field ID uniquely identify a biological specimen? | Field IDs occur in both Library_master versions; 192 version differences remain, and P114 is explicitly unresolved. Evidence: QC summary, conflicts TSV, uncertainty register U-002/U-003/U-007. | Row alignment and repeated values do not prove specimen uniqueness. | Researcher-approved identity policy with independent specimen evidence. |",
        "| How do Field ID and Lizard ID relate? | Library rows preserve both fields; spectral candidates match Field ID, while Lizard IDs are generally DR-form identifiers. Evidence: crosswalk source-record JSON and Library_master source rows. | Co-occurrence in a workbook row is not an independent biological crosswalk. | Field notebook, specimen label, or reviewed source crosswalk linking the two identifier systems. |",
        "| Which source documents spectral acquisition-to-lizard relationships? | Methods document describes Ocean Optics/SpectraSuite acquisition; no reviewed source links acquisition filenames to individual lizards. | Acquisition method evidence is not identity evidence. | Original acquisition log, field sheet, specimen label, or researcher-confirmed crosswalk. |",
        "| Which Library_master version is authoritative? | Both workbooks are inventoried separately; 192 field differences are retained. Evidence: QC summary, conflicts TSV, U-003. | No authority decision is documented. | Explicit source-version decision or continued parallel-source policy approved by researcher. |",
        "| Can legacy `.xls` files add evidence? | Two `.xls` files are inventoried but unparsed. Evidence: inventory README, QC limitations, U-004. | Their contents and relationship to newer workbooks are unknown. | Approval to parse, parser/version record, checksum-preserving inspection, and comparison plan. |",
        "",
        "All evidence supports candidate review only. No question is resolved by this package.",
    ]
    matrix_path = output_dir / "evidence_matrix.md"
    matrix_path.write_text("\n".join(matrix) + "\n", encoding="utf-8")

    decisions = [
        "# Stage 6E.2B — Researcher decision sheet",
        "",
        "No option is selected automatically.",
        "",
        "## Candidate handling",
        "",
        "- [ ] **Approve** Tier A exact-stem candidates for verified linkage.",
        "- [ ] **Reject** Tier A exact-stem candidates as insufficiently supported.",
        "- [x] **Defer** Tier A candidates as `candidate_unverified` pending independent evidence. *(Recommended.)*",
        "",
        "- [ ] **Approve** numeric/E-prefix candidates under a documented naming rule.",
        "- [ ] **Reject** numeric/E-prefix candidates.",
        "- [x] **Defer** numeric/E-prefix candidates for researcher confirmation. *(Recommended.)*",
        "",
        "- [ ] **Approve** `PP090` as the same biological sample as `P090`.",
        "- [ ] **Reject** the `PP090/P090` relationship.",
        "- [x] **Defer** `PP090/P090` for individual review. *(Recommended.)*",
        "",
        "- [ ] **Approve** `E015` and raw metadata `E015 ` as the same record.",
        "- [ ] **Reject** the whitespace candidate.",
        "- [x] **Defer** the whitespace candidate pending source review. *(Recommended.)*",
        "",
        "## Source and evidence decisions",
        "",
        "- [ ] Select one Library_master workbook as authoritative.",
        "- [x] Retain both workbooks as parallel evidence sources. *(Current safeguard.)*",
        "- [ ] Approve parsing of the legacy `.xls` files.",
        "- [x] Defer legacy `.xls` parsing. *(Current safeguard.)*",
        "- [ ] Approve any biological linkage based on filename, Field ID, site, or tissue status alone.",
        "- [x] Require independent acquisition/specimen evidence before verification. *(Recommended.)*",
        "",
        "Researcher decision/date: ____________________",
        "",
        "Notes: ____________________________________________________________________",
    ]
    decisions_path = output_dir / "researcher_decision_sheet.md"
    decisions_path.write_text("\n".join(decisions) + "\n", encoding="utf-8")

    proposed = [
        "# Proposed uncertainty-register additions — not applied",
        "",
        "The existing eight uncertainty entries were not modified. The following additions are proposed for researcher review only.",
        "",
        "## Proposed addition to U-007 — Field ID and biological identity",
        "",
        "The accepted crosswalk contains 523 spectral groups mapping to 522 distinct metadata Field ID targets. The `PP090` spectral group candidates to existing `P090`, and both Library_master versions preserve source records separately. This confirms candidate identifier overlap, not biological specimen identity.",
        "",
        "## Proposed addition to U-008 — Evidence-ranked spectral crosswalk",
        "",
        "The 523-group crosswalk is derived and unverified. Tier A exact matches, Tier B numeric/E and PP090/P090 candidates, and Tier C E015 whitespace candidates require different review rules. No candidate should become a verified linkage without independent acquisition or specimen evidence and documented researcher approval.",
        "",
        "## Proposed new entry — Prefix and suffix semantics",
        "",
        "The available sources do not document the meaning of E/P prefixes or `_1`/`_2`/`_3` suffixes. This remains a project-specific unresolved interpretation affecting spectral event grouping and biological linkage.",
        "",
        "These proposals should be incorporated only after researcher approval and with evidence references to the generated crosswalk and evidence matrix.",
    ]
    proposed_path = output_dir / "proposed_uncertainty_additions.md"
    proposed_path.write_text("\n".join(proposed) + "\n", encoding="utf-8")

    manifest = {
        "stage": "6E.2B",
        "status": "researcher_review_pending",
        "source_crosswalk": str(crosswalk_path.relative_to(project_root)),
        "spectral_group_count": len(rows),
        "spectral_event_count": sum(int(row["spectral_event_count"]) for row in rows),
        "distinct_metadata_target_count": len(target_ids),
        "verified_linkages_created": 0,
        "uncertainty_register_modified": False,
        "candidate_review_groups": str(groups_path.relative_to(project_root)),
        "readiness_summary": str(summary_path.relative_to(project_root)),
        "evidence_matrix": str(matrix_path.relative_to(project_root)),
        "decision_sheet": str(decisions_path.relative_to(project_root)),
        "proposed_uncertainty_additions": str(proposed_path.relative_to(project_root)),
    }
    manifest_path = output_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return {key: str(output_dir / Path(value).name) for key, value in {
        "groups": groups_path,
        "summary": summary_path,
        "matrix": matrix_path,
        "decisions": decisions_path,
        "proposed_uncertainty": proposed_path,
        "manifest": manifest_path,
    }.items()}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--project-root", type=Path, default=PROJECT_ROOT)
    parser.add_argument("--crosswalk", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    paths = run(args.project_root.resolve(), args.crosswalk.resolve(), args.output_dir.resolve())
    for key, value in paths.items():
        print(f"{key}={value}")
    print("linkage_readiness_review: PASS")


if __name__ == "__main__":
    main()
