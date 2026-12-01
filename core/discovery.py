"""Workspace input discovery: run folders, Illumina CSVs, FASTA/BED panels, ResPro DBs."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from workflow_ui.core.paths import get_paths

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
    """A selectable sequencing run directory under the configured FASTQ root."""

    label: str
    path: Path
    mtime: float
    source: str


def extract_initial_tag(name: str) -> str:
    """Return the initial tag before the first '_' (e.g. 'HSV_1_UL23.bed' -> 'HSV')."""
    stem = Path(name).stem
    return stem.split("_", 1)[0] if "_" in stem else stem


def collect_initial_tags(names: list[str]) -> list[str]:
    """Return sorted unique initial tags across filenames/stems."""
    tags = {extract_initial_tag(n) for n in names if n}
    return sorted(tags, key=str.lower)


def discover_run_folders(fastq_root: Path | None = None) -> list[RunFolderOption]:
    """List candidate run directories under the configured FASTQ directory, newest first.

    Only lists one level inside SMB mounts to remain fast over network shares.
    """
    root = fastq_root or get_paths().fastq_dir
    options: list[RunFolderOption] = []
    if not root.exists():
        return options

    ignored_names = {"failed runs", "new folder", "phix", "__pycache__"}

    with os.scandir(root) as top_entries:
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
    ref_dir: Path | None = None,
    bed_dir: Path | None = None,
) -> tuple[list[TargetPanel], list[Path]]:
    """Pair reference FASTA files with matching-stem BED files.

    Returns (panels, orphan_beds) where orphan_beds are BED files without an
    identically named FASTA file in ref_dir.
    """
    p = get_paths()
    r_dir = ref_dir or p.ref_dir
    b_dir = bed_dir or p.bed_dir

    beds_by_stem: dict[str, Path] = {}
    if b_dir.is_dir():
        for f in sorted(b_dir.iterdir()):
            if f.is_file() and f.suffix.lower() == ".bed":
                beds_by_stem[f.stem] = f

    panels: list[TargetPanel] = []
    matched_bed_stems: set[str] = set()

    if r_dir.is_dir():
        for f in sorted(r_dir.iterdir()):
            if f.is_file() and f.suffix.lower() in FASTA_SUFFIXES:
                bed = beds_by_stem.get(f.stem)
                if bed is not None:
                    matched_bed_stems.add(f.stem)
                panels.append(TargetPanel(name=f.stem, fasta_path=f, bed_path=bed))

    orphan_beds = [
        path for stem, path in sorted(beds_by_stem.items()) if stem not in matched_bed_stems
    ]
    return panels, orphan_beds


def discover_all_beds(bed_dir: Path | None = None) -> list[Path]:
    b_dir = bed_dir or get_paths().bed_dir
    if not b_dir.is_dir():
        return []
    return sorted(f for f in b_dir.iterdir() if f.is_file() and f.suffix.lower() == ".bed")


def discover_respro_dbs(respro_dir: Path | None = None) -> list[Path]:
    """List ResPro .db files available under the configured ResPro DB directory."""
    d_dir = respro_dir or get_paths().respro_dir
    if not d_dir.is_dir():
        return []
    return sorted(f for f in d_dir.iterdir() if f.is_file() and f.suffix.lower() == ".db")


def discover_existing_sample_sheets(sheets_dir: Path | None = None) -> list[Path]:
    """List saved pipeline sample sheets, newest first."""
    s_dir = sheets_dir or get_paths().sample_sheets_dir
    if not s_dir.is_dir():
        return []
    sheets = [f for f in s_dir.iterdir() if f.is_file() and f.suffix.lower() == ".csv"]
    sheets.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return sheets
