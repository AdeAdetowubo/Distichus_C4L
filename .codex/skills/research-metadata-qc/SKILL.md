---
name: research-metadata-qc
description: Perform provenance-preserving quality control and evidence-based comparison of biological research metadata sources, especially spreadsheets, without silently changing, merging, or authorizing source data.
---

# Research metadata QC

## Use this skill when

Use this skill when a biological research project needs reproducible inspection of metadata files, identification of sample records, missingness and duplicate review, comparison of source versions, or a documented QC report.

Do not use it as authority to curate biological identities, select an authoritative source, define an analytical cohort, modify historical files, or implement a database. Those decisions require the current project's `AGENTS.md`, approved requirements, and explicit researcher authorization.

## Required project context

Before inspecting data:

1. Read the applicable `AGENTS.md` files, from the repository root toward the data being inspected.
2. Read the approved project requirements and identify any task-specific rules.
3. Confirm the permission mode for this invocation:
   - **Inspection-only:** read sources and report findings; create no files.
   - **Derived-report mode:** create only explicitly authorized derived reports in approved output locations.
   - **Test-artifact mode:** create only explicitly authorized synthetic fixtures or test artifacts in approved locations.
4. Treat the permission mode as a boundary. Skill invocation alone does not authorize writing.

Required inputs should be specified by the project, including source files, identifier columns, status fields, expected sample-record definition, source-version relationships, and any approved project-specific rules. Do not infer project-specific counts, identifiers, cohorts, or classification rules from this skill.

## Core safeguards

- Treat historical sources as read-only. Do not rename, move, delete, overwrite, normalize, or silently correct them.
- Preserve source filenames, paths, checksums when required, worksheet names, row numbers, column names, and original cell values.
- Keep observations, interpretations, and unresolved scientific questions separate.
- Distinguish observed missingness, unusual values, and unresolved ambiguity from confirmed data-quality errors.
- Preserve blank cells, literal missing-value strings, capitalization, narrative descriptions, and competing source values unless an approved derived classification is requested.
- Do not automatically merge identifiers or promote candidate matches to verified biological identities.
- Do not choose an authoritative source version without documented approval and evidence.
- If source-version alignment is scientifically ambiguous, stop the comparison, report the ambiguity, and request clarification.
- Do not infer that matching row positions, filenames, identifiers, or values prove biological identity or equivalence.

## Workflow

Follow the reusable procedure in [references/qc-workflow.md](references/qc-workflow.md). Use the synthetic validation cases in [references/synthetic-tests.md](references/synthetic-tests.md) when test-artifact mode is explicitly authorized.

The workflow should:

1. Inventory the supplied sources and record their provenance.
2. Inspect spreadsheet structure, worksheets, dimensions, headers, and candidate record rows.
3. Apply the project-approved record definition while retaining excluded headers, summaries, and unused rows as documented observations where relevant.
4. Report missing values, unusual values, duplicate identifiers, status distributions, and other QC observations without over-interpreting them.
5. Establish and validate an evidence-based alignment method before comparing source versions. Candidate methods may include stable source identifiers, documented row correspondence, or a reviewed crosswalk; no method is universally preferred.
6. Compare aligned records field by field, preserving both source values and provenance. Classify differences descriptively, such as biological metadata, laboratory metadata, or sequencing metadata, only when the field meaning supports that classification.
7. Record unresolved conflicts and questions for researcher review.
8. Validate the workflow with invented synthetic cases when authorized.

## Expected outputs

Depending on the approved permission mode, produce:

- A source inventory or inspection log.
- A QC findings report with source provenance for every finding.
- A conflict report retaining both original values and the alignment evidence.
- A concise validation report stating commands, inputs, outputs, software context, tests, observed results, limitations, and unresolved scientific questions.
- Synthetic test artifacts only when explicitly authorized, clearly labeled as invented, and kept separate from historical data.

Never report a derived classification as an original observation. State which outputs were generated, which files were not changed, and which decisions remain pending researcher review.
