"""Workspace input discovery: run folders, Illumina CSVs, FASTA/BED panels, ResPro DBs."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from workflow_ui.core.paths import BED_DIR, FASTQ_ROOT, REF_DIR, RESPRO_DIR, SAMPLE_SHEETS_DIR

FASTA_SUFFIXES = (".fasta", ".fa", ".fna")


@dataclass(frozen=True)
class TargetPanel:
    """A reference FASTA with its optional matching-stem BED file."""

    name: str
    fasta_path: Path
    bed_path: Path | None

    @property
    def label(self) -> str:
        if self.bed_path is not None:
            return f"{self.name} (FASTA + BED)"
        return f"{self.name} (FASTA only)"


@dataclass(frozen=True)
class RunFolderOption:
    """A selectable sequencing run directory under input/fastq."""

    label: str
    path: Path
    mtime: float
    source: str


def discover_run_folders(fastq_root: Path = FASTQ_ROOT) -> list[RunFolderOption]:
    """List candidate run directories under input/fastq, newest first.

    Only lists one level inside SMB mounts to remain fast over network shares.
    """
    options: list[RunFolderOption] = []
    if not fastq_root.exists():
        return options

    ignored_names = {"failed runs", "new folder", "phix", "__pycache__"}

    with os.scandir(fastq_root) as top_entries:
        for entry in top_entries:
            if entry.name.startswith("."):
                continue
            entry_path = Path(entry.path)
            if not entry_path.is_dir():
                continue

            if entry.name == "smb_raw_data" or entry.is_symlink():
                try:
                    with os.scandir(entry_path) as sub_entries:
                        for sub in sub_entries:
                            if sub.name.startswith(".") or sub.name.lower() in ignored_names:
                                continue
                            sub_path = Path(sub.path)
                            try:
                                if not sub_path.is_dir():
                                    continue
                                mtime = sub.stat().st_mtime
                            except OSError:
                                continue
                            options.append(
                                RunFolderOption(
                                    label=f"{sub.name}  ({entry.name})",
                                    path=sub_path,
                                    mtime=mtime,
                                    source=entry.name,
                                )
                            )
                except OSError:
                    continue
            else:
                try:
                    mtime = entry.stat().st_mtime
                except OSError:
                    mtime = 0.0
                options.append(
                    RunFolderOption(
                        label=f"{entry.name}  (local)",
                        path=entry_path,
                        mtime=mtime,
                        source="local",
                    )
                )

    options.sort(key=lambda item: item.mtime, reverse=True)
    return options


def resolve_fastq_dir(run_dir: Path) -> Path:
    """Find the directory containing FASTQ files inside a selected run folder."""
    for sub in ("Fastq", "fastq", "FASTQ", "FastQ"):
        candidate = run_dir / sub
        if candidate.is_dir():
            return candidate
    return run_dir


def discover_illumina_sheets(run_dir: Path) -> list[Path]:
    """Return CSV files found directly inside a run folder (SampleSheet.csv first)."""
    if not run_dir.is_dir():
        return []
    csvs = [p for p in run_dir.iterdir() if p.is_file() and p.suffix.lower() == ".csv"]
    csvs.sort(key=lambda p: (0 if p.name.lower() == "samplesheet.csv" else 1, p.name.lower()))
    return csvs


def discover_reference_panels(
    ref_dir: Path = REF_DIR,
    bed_dir: Path = BED_DIR,
) -> tuple[list[TargetPanel], list[Path]]:
    """Pair reference FASTA files with matching-stem BED files.

    Returns (panels, orphan_beds) where orphan_beds are BED files without an
    identically named FASTA file in ref_dir.
    """
    beds_by_stem: dict[str, Path] = {}
    if bed_dir.is_dir():
        for f in sorted(bed_dir.iterdir()):
            if f.is_file() and f.suffix.lower() == ".bed":
                beds_by_stem[f.stem] = f

    panels: list[TargetPanel] = []
    matched_bed_stems: set[str] = set()

    if ref_dir.is_dir():
        for f in sorted(ref_dir.iterdir()):
            if f.is_file() and f.suffix.lower() in FASTA_SUFFIXES:
                bed = beds_by_stem.get(f.stem)
                if bed is not None:
                    matched_bed_stems.add(f.stem)
                panels.append(TargetPanel(name=f.stem, fasta_path=f, bed_path=bed))

    orphan_beds = [
        path for stem, path in sorted(beds_by_stem.items()) if stem not in matched_bed_stems
    ]
    return panels, orphan_beds


def discover_all_beds(bed_dir: Path = BED_DIR) -> list[Path]:
    if not bed_dir.is_dir():
        return []
    return sorted(f for f in bed_dir.iterdir() if f.is_file() and f.suffix.lower() == ".bed")


def discover_respro_dbs(respro_dir: Path = RESPRO_DIR) -> list[Path]:
    """List ResPro .db files available under input/respro_db."""
    if not respro_dir.is_dir():
        return []
    return sorted(f for f in respro_dir.iterdir() if f.is_file() and f.suffix.lower() == ".db")


def discover_existing_sample_sheets(sheets_dir: Path = SAMPLE_SHEETS_DIR) -> list[Path]:
    """List saved pipeline sample sheets, newest first."""
    if not sheets_dir.is_dir():
        return []
    sheets = [f for f in sheets_dir.iterdir() if f.is_file() and f.suffix.lower() == ".csv"]
    sheets.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return sheets
