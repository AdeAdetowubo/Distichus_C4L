#!/usr/bin/env python3
"""Inventory approved historical source materials without modifying them."""

from __future__ import annotations

import argparse
import csv
import hashlib
from dataclasses import dataclass
from pathlib import Path


CHUNK_SIZE = 1024 * 1024


@dataclass(frozen=True)
class InventoryEntry:
    """Metadata and checksum information for one inventoried file."""

    relative_path: str
    filename: str
    extension: str
    file_type: str
    size_bytes: int
    sha256: str
    source_category: str


def sha256_file(path: Path) -> str:
    """Return the SHA-256 checksum of *path* using bounded memory."""

    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(CHUNK_SIZE):
            digest.update(chunk)
    return digest.hexdigest()


def source_category(relative_path: Path) -> str:
    """Classify an approved path without interpreting its scientific content."""

    path_text = relative_path.as_posix()
    if relative_path.name == ".DS_Store":
        return "historical_metadata"
    if path_text.startswith("all.DR.specs/"):
        return "historical_processed_product"
    if path_text.startswith("Tab_delim_conversions/"):
        return "historical_processed_product"
    return "original_historical_source"


def approved_files(project_root: Path) -> list[Path]:
    """Return the approved historical files in deterministic path order."""

    paths: set[Path] = set()
    paths.update((project_root / "all.DR.specs").rglob("*"))
    paths.update((project_root / "Tab_delim_conversions").rglob("*"))
    paths.update(
        {
            project_root / "Table1.xlsx",
            project_root / "111115_DR-2011-distichus_dewlap photo data.xls",
            project_root / "111115_DR-2011-distichus_dewlap photo data_old.xls",
            project_root / "Methods_Anolis distichus_MS.docx",
            project_root / "data/raw/Library_master.xlsx",
            project_root / "data/raw/Library_master_for Lane 1.xlsx",
        }
    )
    return sorted(path for path in paths if path.is_file())


def file_type(path: Path) -> str:
    """Return a stable, extension-based file-type label."""

    return path.suffix.lower().lstrip(".") or "<none>"


def build_inventory(project_root: Path) -> list[InventoryEntry]:
    """Build inventory entries for the approved files."""

    entries = []
    for path in approved_files(project_root):
        relative_path = path.relative_to(project_root)
        entries.append(
            InventoryEntry(
                relative_path=relative_path.as_posix(),
                filename=path.name,
                extension=path.suffix.lower() or "<none>",
                file_type=file_type(path),
                size_bytes=path.stat().st_size,
                sha256=sha256_file(path),
                source_category=source_category(relative_path),
            )
        )
    return entries


def write_tsv(path: Path, fieldnames: list[str], rows: list[dict[str, object]]) -> None:
    """Write a deterministic tab-separated report."""

    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, delimiter="\t")
        writer.writeheader()
        writer.writerows(rows)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--project-root",
        type=Path,
        default=Path(__file__).resolve().parents[2],
        help="Project root; defaults to the repository containing this script.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="Output directory; defaults to data/derived/inventory.",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    project_root = args.project_root.resolve()
    output_dir = (args.output_dir or project_root / "data/derived/inventory").resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    entries = build_inventory(project_root)
    inventory_fields = [
        "relative_path",
        "filename",
        "extension",
        "file_type",
        "size_bytes",
        "sha256",
        "source_category",
    ]
    inventory_rows = [entry.__dict__ for entry in entries]
    write_tsv(output_dir / "source_inventory.tsv", inventory_fields, inventory_rows)

    checksum_fields = ["relative_path", "sha256"]
    checksum_rows = [
        {"relative_path": entry.relative_path, "sha256": entry.sha256}
        for entry in entries
    ]
    write_tsv(output_dir / "source_checksums.tsv", checksum_fields, checksum_rows)

    category_counts: dict[str, int] = {}
    for entry in entries:
        category_counts[entry.source_category] = (
            category_counts.get(entry.source_category, 0) + 1
        )
    print(f"Inventoried {len(entries)} files.")
    for category in sorted(category_counts):
        print(f"{category}: {category_counts[category]}")


if __name__ == "__main__":
    main()
