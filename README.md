# Distichus_C4L

## AI-Assisted Development of an Integrated Anolis distichus Research Database

Codes for Life (C4L) — Fall 2026, Track A

Adesupo Adetowubo
Computational and Integrative Biology
Rutgers University–Camden

## Project Overview

This project demonstrates the use of AI-assisted software development
to construct a quality-controlled, integrated research database for
an ongoing study of adaptation, signal divergence and speciation
in Anolis distichus.

The central product is a SQLite research database designed to organize
historical specimen metadata, spectral measurements, candidate sample
associations and data provenance.

## Project Objectives

- Develop a reproducible metadata quality-control pipeline.
- Identify missing values, conflicting observations and ambiguous identifiers.
- Integrate historical research materials into a relational database.
- Generate accessible datasets for downstream statistical analysis.
- Evaluate strategies for managing AI-assisted software development.

## Implementation Strategies

Development was conducted using Codex under researcher direction,
with four principal strategies:

1. Requirements Elicitation
2. Persistent Project Instructions
3. Defining Scope and Complexity Boundaries
4. Agreed Review-and-Commit Checkpoints

Scientific interpretation, uncertainty resolution and consequential
implementation decisions remained under researcher oversight.

## Repository Structure

| Directory or File | Purpose |
|---|---|
| src/inventory/ | Source inventory and checksum generation |
| src/qc/ | Metadata quality control and reconciliation |
| src/spectral/ | Spectral extraction, processing and analysis |
| src/database/ | SQLite construction, registration and validation |
| database/migrations/ | SQL schema migrations |
| src/exports/ | Consolidated analytical dataset generation |
| tests/synthetic/ | Automated tests using synthetic data |
| AGENTS.md | Persistent project instructions |
| .codex/skills/ | Reusable research metadata QC skill |

## Project Deliverables

- Integrated SQLite research database.
- Reproducible quality-control pipeline.
- Consolidated specimen metadata dataset (TSV).
- Consolidated spectral measurements dataset (TSV).
- Integrated candidate group dataset (TSV).
- Seven-sheet Excel workbook.
- Automated tests and provenance documentation.

## Programming Languages and Technologies

- Python
- SQL
- SQLite
- Codex

## Validation

The project implementation included automated testing,
database integrity checks, source-file checksum comparisons
and analytical export validation.

Reported validation included 24 database tests and four export
tests, with no foreign-key violations detected.

Independent reproduction and biological linkage verification
remain outstanding.

## Research Data Availability

The original research data, populated database and analytical
outputs are intentionally excluded from this repository because
they form part of an ongoing research project.

This repository contains the selected implementation code,
database schema, synthetic tests and agent instructions.

Full reconstruction of the research database requires access
to the original research materials.

## Scientific Integrity

The workflow preserves historical source observations,
documents uncertainty and distinguishes candidate associations
from verified biological relationships.

Computational integration does not imply biological verification.

## Acknowledgments

Developed as part of the Codes for Life course at
Rutgers University–Camden, using Codex as an AI-assisted
development agent under researcher supervision.
