# Reusable metadata QC workflow

Use this reference only when `research-metadata-qc` applies. Follow the project's permission mode and approved requirements first.

## 1. Establish scope and provenance

Record:

- project root and applicable `AGENTS.md` files;
- exact input paths relative to the project root;
- filenames, extensions, file sizes, and checksums when required;
- software and library versions used for inspection;
- authorized output paths, if any;
- identifier columns, status fields, and the project's expected sample-record definition.

Do not assume that every spreadsheet row is a sample record. Retain the evidence needed to explain how headers, summaries, notes, blank rows, and records were distinguished.

## 2. Inspect spreadsheet structure

For every workbook and worksheet, record:

- workbook filename;
- worksheet name;
- used dimensions and observed data bounds;
- header row and exact column names;
- source row numbers for every inspected record;
- unsupported features, formulas, merged cells, hidden content, or parser limitations.

Preserve values as read from the source. If a parser represents a blank, error value, date, or formula result specially, document that representation and avoid claiming it is the literal stored cell unless verified.

## 3. Identify and describe records

Apply only the approved record definition. For each retained source record, preserve its source location and original values.

Report separately:

- actual sample-record rows;
- headers, summaries, notes, and unused rows;
- blank or missing identifiers;
- literal missing-value strings such as `NA` when present;
- unusual identifier syntax, capitalization, whitespace, or narrative values;
- duplicate values within each identifier column;
- identifiers that occur together in a row versus relationships independently verified by evidence.

Do not assume that two identifier columns are interchangeable or that a duplicate value identifies the same biological individual.

## 4. Inspect fields and statuses

For relevant fields, report exact source values and counts, preserving capitalization and punctuation. Keep distinct where supported:

- blank or missing;
- literal missing-value text;
- unknown or not recorded;
- not performed;
- failed;
- confirmed negative;
- narrative or ambiguous descriptions.

Missingness and unusual values are observations. A confirmed data-quality error requires a project-supported rule or external evidence. Derived standardized statuses must retain the original value and document the classification rule.

## 5. Compare source versions

Before comparison, define the proposed alignment unit and evidence. Possible evidence includes a documented stable source key, a reviewed identifier crosswalk, a validated row correspondence, or a combination.

Validate the method using available invariants, such as:

- expected record counts under the approved record definition;
- uniqueness and completeness of the alignment key;
- agreement of stable fields expected to remain constant;
- documented source history or laboratory records;
- targeted review of unmatched and multiply matched records.

Do not prefer row alignment over identifier alignment universally. If more than one method is plausible and the evidence does not distinguish them, stop and report that the comparison is not scientifically resolved.

For each aligned pair, preserve:

- both source filenames;
- worksheet and row for each source record;
- alignment method and validation evidence;
- original identifier values;
- field name;
- value from each source;
- difference type, if supported by field meaning;
- resolution status, which should remain unresolved unless approved evidence supports resolution.

Do not designate either workbook authoritative. A later resolution must record the evidence, decision maker, date, and rationale.

## 6. Separate findings from interpretation

Use explicit categories such as:

- **Observed:** directly present in a source or produced by a deterministic count.
- **Derived:** produced by an explicit, documented rule.
- **Interpretation:** a scientific explanation or hypothesis.
- **Unresolved:** a question requiring evidence or researcher decision.
- **Confirmed error:** supported by a documented rule or independent evidence.

The report should identify which category applies to every substantive conclusion.

## 7. Validation report

The concise report should state:

- inputs and provenance;
- alignment method and validation evidence;
- record and field counts;
- missingness and duplicate findings;
- conflicts and their unresolved status;
- synthetic tests run, if authorized;
- commands or reproducible invocation instructions;
- software context;
- source-integrity result;
- limitations and questions requiring scientific review.

Never use a reference count as a hard-coded expected result merely to make a test pass. Explain discrepancies between prior observations and independently calculated results.
