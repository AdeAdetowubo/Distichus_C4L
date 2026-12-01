# AGENTS.md — DistichusRevived

## Long-term research objectives

DistichusRevived is a reproducible PhD research project on *Anolis distichus*
with three linked scientific aims:

1. Use genomic clines to identify genomic regions that resist introgression.
2. Characterize the genomic architecture of dewlap signal divergence through
   GWAS, with environmental and computational integration.
3. Identify overlapping candidate regions that may connect signal divergence to
   reproductive isolation.

These long-term objectives extend beyond the current C4L implementation. C4L
milestones must not be treated as permanent limits on future research.

## C4L Track A implementation

The current C4L Track A implementation has three sequential milestones:

1. Metadata quality control of the two `Library_master` workbooks.
2. Integration of verified sample metadata with available spectral and
   phenotypic records.
3. Construction and validation of a structured research database prototype.

Complete and validate each milestone before advancing within this
implementation. Future research stages, datasets, and analytical objectives
may extend or revise this implementation after documented approval.

## Data and analysis stages

Organize work by scientific analysis stage. Preserve the distinction between:

- historical source materials;
- curated metadata;
- intermediate products;
- processed data;
- results; and
- code.

Do not treat a C4L milestone, provisional cohort, or database prototype as a
final scientific analysis.

## Historical source protection

- Treat all historical files as read-only unless the researcher explicitly
  authorizes a change.
- Do not move, rename, delete, overwrite, normalize, or silently correct
  historical files or identifiers.
- Preserve ambiguous values and competing historical versions, including:
  - the previously documented 531 total-record, 525-*distichus*-record, and
    493 tissue-positive-*distichus*-record categories;
  - both `Library_master` workbooks;
  - `P114`; and
  - legacy `.xls` ambiguity.
- Do not alter spectrum filenames or source spreadsheets.
- Keep raw historical files, spectra, photographs, genomic files, and other
  large source data outside normal tracked source-code workflows.
- Do not automatically designate a historical source as authoritative.
- Any derived or curated dataset must document source files, transformations,
  exclusions, alignment evidence, and unresolved uncertainties.

## Scientific accuracy and identity safeguards

- Separate confirmed observations, derived classifications, interpretations or
  hypotheses, unresolved discrepancies, and decisions requiring approval.
- Never imply that a cohort, sample filter, phenotype definition, genomic
  region, or biological conclusion is finalized when it is not.
- Treat sample counts as provisional until their definitions, source versions,
  and filters are reproducibly documented.
- Preserve the distinction among tissue-positive, extraction-positive,
  sequencing-successful, and genomic-data-available samples.
- Report missing data explicitly, including dewlap photographs and genomic
  sequence files absent from the currently inventoried project materials.
- Do not infer biological identity from matching row positions, filenames,
  identifiers, or values alone.
- Do not automatically merge ambiguous sample identifiers or candidate records.
- Prefer transparent alternatives and sensitivity analyses when provenance or
  biological classification is uncertain.
- Ask for clarification before making a decision that could change biological
  meaning.
- Maintain project-specific unresolved issues in
  `docs/uncertainty_register.md`.

## Metadata-QC skill reference

Use the installed `research-metadata-qc` skill when a task involves inspection,
provenance-preserving comparison, missingness review, duplicate review,
source-version alignment, or synthetic validation of biological research
metadata.

The skill provides procedural QC guidance. It does not authorize:

- changing historical files;
- selecting an authoritative source;
- assigning biological identity;
- defining an analytical cohort;
- implementing a database; or
- advancing between project stages.

For metadata-QC tasks:

- Follow the skill’s provenance, alignment, evidence-preservation, and
  inspection procedures.
- Apply this file’s project-specific safeguards and approval requirements.
- Use inspection-only mode unless another mode is explicitly authorized.
- Use synthetic fixtures only when test-artifact creation is explicitly
  authorized.
- Do not require this skill for unrelated coding, documentation, genomic,
  spectral, phenotypic, database, or administrative tasks.

## Reproducibility and validation

- Record input paths, output paths, software versions, parameters, random
  seeds, and relevant environment or scheduler settings.
- Use deterministic procedures where practical.
- Validate file existence, row counts, identifier preservation, expected
  columns, missingness, alignment evidence, and output schemas.
- Use checksums or equivalent integrity checks for preserved source files when
  required.
- Test nontrivial scripts with representative synthetic datasets and relevant
  edge cases. Synthetic data must be invented and must not copy historical
  identifiers, values, filenames, or counts.
- Document test inputs, commands, expected results, observed results, software
  context, limitations, and unresolved questions.
- Do not report an analysis or QC stage as complete without stating what was
  validated and what remains unresolved.
- Keep generated outputs separate from source data and make reruns
  understandable from the code and documentation.
- Preserve original source values and provenance when producing derived
  classifications or comparisons.

## Coding conventions

- Prefer small, single-purpose scripts and notebooks with clear inputs and
  outputs.
- Use descriptive names, explicit paths relative to the repository or
  documented configuration, and comments for non-obvious scientific decisions.
- Avoid hidden state, manual edits inside generated outputs, and undocumented
  hard-coded filters.
- Preserve original identifiers in source-derived objects; create explicit
  crosswalks for later harmonization.
- Python code should follow readable PEP 8-style formatting and use explicit
  functions for reusable operations.
- R code should use readable, explicit pipelines, stable column names, and
  clear package requirements.
- Shell scripts should fail clearly, quote paths safely, and document required
  tools.
- SLURM scripts should declare resources, inputs, outputs, logs, modules or
  environments, and rerun behavior.

## Explaining generated work

For every nontrivial Python, R, shell, or SLURM change:

- Explain its scientific purpose and expected inputs and outputs.
- Explain the code section by section in plain language.
- Identify assumptions, filters, identifier transformations, and failure modes.
- Explain how to run it, inspect its outputs, and independently verify it.
- Define unfamiliar programming, statistical, Git, and SLURM terms when first
  used.
- Prefer teaching the researcher how to modify and troubleshoot code over
  presenting opaque automation.

## Approval and change control

- Changes involving multiple files, existing code, source-derived data
  transformations, database contents, or advancement to another C4L milestone
  require researcher approval before execution.
- Preserve historical files without modification.
- Keep generated data separate from historical sources.
- Do not automatically resolve ambiguous identifiers or scientific
  discrepancies.
- Document all transformations and significant agent interactions.
- Obtain approval before creating or modifying multiple files.
- Stop at the requested stage and report remaining limitations clearly.
- Do not change an uncertainty-register entry to `Resolved with evidence`
  without documented researcher approval.

## Git practices

- Do not initialize Git, create branches, commit, push, or rewrite history
  unless explicitly requested.
- Never commit raw historical files, large spectra, large images, genomic files,
  credentials, temporary files, or generated outputs.
- Review `git diff` and `git status` before any requested commit.
- Keep commits small, focused, and scientifically interpretable.
- Include validation results in commit messages or accompanying documentation
  when appropriate.
- Do not use destructive Git commands without explicit approval.

## C4L documentation

Record significant agent interactions, validation results, assumptions,
decisions, and unresolved limitations for the C4L final presentation.
