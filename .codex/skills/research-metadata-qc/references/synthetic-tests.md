# Synthetic validation cases

Use only with explicit authorization for test-artifact creation. All fixtures must be invented and must not copy historical identifiers, values, filenames, or counts.

## Minimum cases

Create small, documented records that test:

1. Two records sharing one identifier while a second identifier differs. The workflow must report the duplicate without merging records.
2. Blank, whitespace-only, and literal `NA` identifier values. The workflow must preserve their distinct source representations where possible.
3. Missing, unknown, not-performed, failed, confirmed-negative, and narrative status values. The workflow must not infer a single standardized status without an approved rule.
4. Two source versions containing conflicting values for the same aligned record. The workflow must retain both values, provenance, alignment evidence, and unresolved status.
5. Reordered source rows. The workflow must test an identifier- or crosswalk-based alignment and must not rely on row position unless row correspondence is independently documented and validated.
6. Ambiguous candidate matches, including one-to-many or many-to-one possibilities. The workflow must stop or flag the relationship rather than silently resolve it.
7. A record whose label suggests a special or non-biological status. The workflow must preserve the source text and leave biological identity unresolved unless evidence supports a conclusion.

## Acceptance criteria

- Every synthetic finding points to an invented source filename, worksheet, row, column, and original value.
- Duplicate identifiers are detected independently by identifier column.
- Blank and literal `NA` values remain distinguishable.
- Missingness, unusual values, ambiguity, and confirmed errors are reported in separate categories.
- Conflicting source-version values remain queryable from both sources.
- Reordered rows do not create false conflicts or false matches when the approved alignment key is valid.
- Ambiguous alignment produces an explicit unresolved result or a documented stop.
- No fixture contains project-specific biological facts.
- Inspection-only mode creates no files; derived-report and test-artifact modes create only their explicitly authorized outputs.

Record the fixture design, command, expected result, observed result, and cleanup or retention decision in the validation report.
