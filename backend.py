"""Backend utilities for the CVG Amplicon Flow Streamlit UI.

Handles workspace discovery (FASTQ runs, Illumina sample sheets, paired
FASTA/BED target panels, ResPro databases), sample sheet generation and
validation, in-place config.yaml updates, Snakemake dry-run/full-run
management, log parsing, and curated results bundling.
"""

from __future__ import annotations

import csv
import fcntl
import io
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import zipfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote

WORKSPACE_ROOT = Path(__file__).resolve().parent.parent
SNAKEFILE_REL = Path("pipelines/CVG_Amplicon_Flow/Snakefile")
CONFIG_REL = Path("input/configs/amplicon_flow/config.yaml")
INPUT_DIR = WORKSPACE_ROOT / "input"
FASTQ_ROOT = INPUT_DIR / "fastq"
REF_DIR = INPUT_DIR / "reference"
BED_DIR = INPUT_DIR / "bed"
RESPRO_DIR = INPUT_DIR / "respro_db"
SAMPLE_SHEETS_DIR = INPUT_DIR / "sample_sheets" / "amplicon_flow"
RESULTS_ROOT = WORKSPACE_ROOT / "results" / "amplicon_flow"
UI_STATIC_LINK = WORKSPACE_ROOT / "workflow_ui" / "static"
UI_RUNS_DIR = WORKSPACE_ROOT / "workflow_ui" / ".runs"

# Structured metadata for every parameter in input/configs/amplicon_flow/config.yaml.
# Any additional keys present in config.yaml are also exposed automatically.
CONFIG_SECTIONS: list[tuple[str, list[tuple[str, str, str]]]] = [
    (
        "fastp — Read QC & Trimming",
        [
            ("fastp_min_base_quality", "Min base quality (Phred)", "Minimum Phred quality score for qualified bases."),
            ("fastp_min_read_length", "Min read length (bp)", "Discard reads shorter than this length after trimming."),
            ("fastp_extra", "Extra CLI flags", "Optional extra arguments passed directly to fastp."),
        ],
    ),
    (
        "BWA MEM — Alignment",
        [
            ("bwa_T", "Min alignment score (-T)", "Minimum score to output an alignment."),
            ("bwa_h", "Max XA hits (-h)", "Output all alignments in XA if fewer than INT hits score >80% of max."),
            ("bwa_mem_extra", "Extra CLI flags", "Optional extra arguments passed directly to bwa mem."),
        ],
    ),
    (
        "samtools — Post-Mapping Filtering",
        [
            ("samtools_filtering_post_mapping_f", "Require flags (-f)", "Require reads to have these SAM flags (e.g. '3' = properly paired)."),
            ("samtools_filtering_post_mapping_F", "Exclude flags (-F)", "Exclude reads with these SAM flags (e.g. '4' = unmapped)."),
            ("samtools_filtering_post_mapping_q", "Min MAPQ (-q)", "Minimum mapping quality score."),
        ],
    ),
    (
        "iVar — Primer Trimming",
        [
            ("ivar_min_length_after_trimming", "Min length after trim (-m)", "Minimum read length retained after primer trimming."),
            ("ivar_trim_offset", "Primer offset (-x)", "Primer position offset."),
            ("ivar_trim_q", "Sliding window quality (-q)", "Minimum quality threshold for sliding window to pass."),
            ("ivar_trim_s", "Sliding window size (-s)", "Sliding window size in bases."),
        ],
    ),
    (
        "iVar — Consensus Calling",
        [
            ("cons_mpileup_A", "mpileup include anomalous pairs (-A)", "Include anomalous read pairs in mpileup."),
            ("cons_mpileup_a", "mpileup output all positions (-a)", "Output all positions, including zero-coverage positions."),
            ("cons_mpileup_d", "mpileup max depth (-d)", "Max per-file depth (0 = unlimited)."),
            ("cons_mpileup_Q", "mpileup min base quality (-Q)", "Minimum base quality for mpileup."),
            ("cons_ivar_min_variant_quality", "Min quality (-q)", "Minimum Phred score for consensus calling."),
            ("cons_ivar_min_consensus_frequency", "Min consensus frequency (-t)", "Minimum base frequency threshold (0.0–1.0)."),
            ("cons_ivar_min_depth", "Min depth (-m)", "Minimum depth required to call a consensus base."),
        ],
    ),
    (
        "iVar — Variant Calling",
        [
            ("ivar_variant_mpileup_A", "mpileup include anomalous pairs (-A)", "Include anomalous read pairs in mpileup."),
            ("ivar_variant_mpileup_d", "mpileup max depth (-d)", "Max per-file depth (0 = unlimited)."),
            ("ivar_variant_mpileup_B", "mpileup disable BAQ (-B)", "Disable per-Base Alignment Quality (BAQ) computation."),
            ("ivar_variant_mpileup_Q", "mpileup min base quality (-Q)", "Minimum base quality for mpileup."),
            ("ivar_variant_min_variant_quality", "Min quality (-q)", "Minimum Phred score for variant calling."),
            ("ivar_variant_t", "Min allele frequency (-t)", "Minimum allele frequency threshold for initial calling."),
        ],
    ),
    (
        "LoFreq — Variant Filtering",
        [
            ("lofreq_filter_no_defaults", "Disable default filters (--no-defaults)", "Use only the explicitly configured filter thresholds."),
            ("lofreq_filter_v", "Min coverage (-v)", "Minimum depth required to keep a variant."),
            ("lofreq_filter_V", "Max coverage (-V)", "Maximum depth (0 = no upper limit)."),
            ("lofreq_filter_a", "Min allele frequency (-a)", "Minimum allele frequency to pass filter."),
            ("lofreq_filter_A", "Max allele frequency (-A)", "Maximum allele frequency (0.0 = no upper limit)."),
        ],
    ),
    (
        "bcftools — Normalization",
        [
            ("bcftools_normalize_check_ref", "Reference check mode (-c)", "How to handle REF mismatches (e.g. 'w' = warn, 'e' = exit, 's' = set)."),
            ("bcftools_normalize_site_win", "Site window (-w)", "Buffer window size in bp for sorting/normalization."),
            ("bcftools_normalize_sort", "Sort order (--sort)", "Sorting order for normalized variants (e.g. 'pos')."),
        ],
    ),
    (
        "BAMdash — Coverage & Variant Plots",
        [
            ("bamdash_bs", "Bin size (-bs)", "Coverage binning window size in bp."),
            ("bamdash_coverage", "Coverage threshold (-c)", "Reference line coverage threshold in plots."),
            ("bamdash_mapping_quality", "Min mapping quality (-q)", "Minimum MAPQ included in coverage plot."),
            ("bamdash_static", "Export static SVG", "Also render SVG thumbnails embedded in summary report."),
            ("bamdash_offline", "Offline Plotly JS", "Embed full Plotly JS inside each HTML plot."),
        ],
    ),
    (
        "ResPro — Resistance Profiling",
        [
            ("respro_min_af", "Min allele frequency (--min-af)", "Minimum allele frequency considered by ResPro."),
            ("respro_min_depth", "Min depth (--min-depth)", "Minimum coverage depth for ResPro."),
            ("respro_export_pdf", "Export PDF summary", "Generate PDF summary alongside HTML."),
            ("respro_export_json", "Export JSON", "Generate JSON output alongside HTML."),
            ("respro_export_tsv", "Export TSV", "Generate TSV output alongside HTML."),
        ],
    ),
]

OUT_FIELDS = ["sample", "reference_fasta", "respro_db", "bed", "r1", "r2"]

ILLUMINA_FASTQ_RE = re.compile(
    r"^(?P<sample>.+)_S\d+_L\d+_R(?P<read>[12])_\d+(?:_[^.]+)?\.fastq\.gz$"
)
GENERIC_FASTQ_RE = re.compile(
    r"^(?P<sample>.+?)[._-]R(?P<read>[12])(?:[._-][^.]*)?\.fastq\.gz$"
)
SNAKEMAKE_PROGRESS_RE = re.compile(r"(\d+)\s+of\s+(\d+)\s+steps\s+\((\d+)%\)\s+done")
SNAKEMAKE_TOTAL_JOBS_RE = re.compile(r"^\s*total\s+(\d+)\s*$", re.MULTILINE)
VALID_RUN_NAME_RE = re.compile(r"[^A-Za-z0-9._-]+")
VALID_SAMPLE_NAME_RE = re.compile(r"^[A-Za-z0-9._-]+$")
RUN_ID_SUFFIX_RE = re.compile(r"__\d{8}_\d{6}(?:_\d+)?$")

FASTA_SUFFIXES = (".fasta", ".fa", ".fna")

# Make workflow helper module importable for consistent FASTA/BED validation.
_SNAKEFILE_SCRIPTS_DIR = str(WORKSPACE_ROOT / "pipelines" / "CVG_Amplicon_Flow" / "scripts")
if _SNAKEFILE_SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SNAKEFILE_SCRIPTS_DIR)

try:
    from snakefile_helpers import read_bed_names, read_fasta_names
except Exception:  # pragma: no cover - fallback when biopython is unavailable
    def read_fasta_names(fasta_path: str) -> list[str]:
        names: list[str] = []
        seen: set[str] = set()
        with open(fasta_path, encoding="utf-8") as handle:
            for line in handle:
                if line.startswith(">"):
                    name = line[1:].strip().split()[0]
                    if name in seen:
                        raise ValueError(f"Duplicate FASTA record name '{name}' in {fasta_path}")
                    seen.add(name)
                    names.append(name)
        if not names:
            raise ValueError(f"No FASTA records found in {fasta_path}")
        return names

    def read_bed_names(bed_path: str) -> list[str]:
        names: list[str] = []
        seen: set[str] = set()
        with open(bed_path, encoding="utf-8") as handle:
            for line in handle:
                if not line.strip() or line.startswith(("#", "track", "browser")):
                    continue
                parts = line.rstrip("\n").split("\t")
                if len(parts) >= 3 and parts[0].strip():
                    name = parts[0].strip()
                    if name not in seen:
                        seen.add(name)
                        names.append(name)
        return names


@dataclass(frozen=True)
class TargetPanel:
    """A reference FASTA with its optional matching BED file."""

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


def sanitize_run_name(name: str) -> str:
    """Sanitize a run name for safe directory and file naming."""
    cleaned = VALID_RUN_NAME_RE.sub("_", name.strip()).strip("._-")
    return cleaned or f"run_{datetime.now().strftime('%Y%m%d_%H%M%S')}"


def display_run_name(folder_or_id: str) -> str:
    """Strip the internal appended run ID suffix for clean UI display."""
    cleaned = RUN_ID_SUFFIX_RE.sub("", folder_or_id.strip())
    return cleaned or folder_or_id


def make_run_id(base_name: str, results_root: Path = RESULTS_ROOT, ui_runs_dir: Path = UI_RUNS_DIR) -> str:
    """Generate a unique run ID (<base_name>__YYYYMMDD_HHMMSS) shared by results and .runs."""
    base = sanitize_run_name(display_run_name(base_name))
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    candidate = f"{base}__{stamp}"
    counter = 1
    while (results_root / candidate).exists() or (ui_runs_dir / candidate).exists():
        candidate = f"{base}__{stamp}_{counter}"
        counter += 1
    return candidate


def validate_fasta_bed_pair(
    fasta_path: Path,
    bed_path: Path | None,
) -> tuple[bool, str, list[str], list[str]]:
    """Validate that all chrom names in bed_path exist in fasta_path.

    Returns (is_valid, message, fasta_names, unknown_bed_names).
    """
    if not fasta_path.is_file():
        return False, f"Reference FASTA not found: {fasta_path.name}", [], []
    try:
        fasta_names = read_fasta_names(str(fasta_path))
    except Exception as exc:
        return False, f"Invalid FASTA `{fasta_path.name}`: {exc}", [], []

    if bed_path is None:
        return True, f"Valid FASTA ({len(fasta_names)} contig(s): {', '.join(fasta_names[:6])}" + ("…" if len(fasta_names) > 6 else "") + "); no BED file.", fasta_names, []

    if not bed_path.is_file():
        return False, f"BED file not found: {bed_path.name}", fasta_names, []
    try:
        bed_names = read_bed_names(str(bed_path))
    except Exception as exc:
        return False, f"Invalid BED `{bed_path.name}`: {exc}", fasta_names, []

    if not bed_names:
        return False, f"BED file `{bed_path.name}` contains no valid intervals.", fasta_names, []

    unknown = sorted(set(bed_names) - set(fasta_names))
    if unknown:
        return (
            False,
            f"BED chrom(s) {unknown} not found in `{fasta_path.name}` (available: {fasta_names}).",
            fasta_names,
            unknown,
        )
    return (
        True,
        f"Valid: all {len(bed_names)} BED chrom(s) found in `{fasta_path.name}` ({', '.join(bed_names[:6])}" + ("…" if len(bed_names) > 6 else "") + ").",
        fasta_names,
        [],
    )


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

            # If this directory looks like a mount/container (e.g. smb_raw_data),
            # list its immediate child run directories.
            if entry.name == "smb_raw_data" or entry.is_symlink():
                try:
                    with os.scandir(entry_path) as sub_entries:
                        for sub in sub_entries:
                            if sub.name.startswith("."):
                                continue
                            if sub.name.lower() in ignored_names:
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

    Returns (panels, orphan_beds) where orphan_beds are BED files in bed_dir
    that do not have an identically named FASTA file in ref_dir.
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


def read_illumina_sample_names(sheet_path: Path) -> list[str]:
    """Extract Sample_Name values from the [Data] section of an Illumina CSV."""
    ids: list[str] = []
    in_data = False
    header: list[str] = []
    with sheet_path.open("r", encoding="utf-8-sig", newline="") as handle:
        for row in csv.reader(handle):
            if not row or not row[0].strip():
                continue
            first = row[0].strip()
            if first.startswith("["):
                in_data = first.lower() == "[data]"
                header = []
                continue
            if not in_data:
                continue
            if not header:
                header = [cell.strip() for cell in row]
                if "Sample_Name" not in header and "Sample_ID" not in header:
                    raise ValueError(
                        f"No Sample_Name or Sample_ID column in [Data] section of {sheet_path.name}"
                    )
                continue
            col_name = "Sample_Name" if "Sample_Name" in header else "Sample_ID"
            idx = header.index(col_name)
            if idx < len(row):
                val = row[idx].strip()
                if not val and "Sample_ID" in header:
                    sid_idx = header.index("Sample_ID")
                    if sid_idx < len(row):
                        val = row[sid_idx].strip()
                if val:
                    ids.append(val)
    if not ids:
        raise ValueError(f"No samples found in [Data] section of {sheet_path.name}")
    return ids


def collect_fastq_pairs(fastq_dir: Path) -> dict[str, dict[str, str]]:
    """Map sample name -> {'r1': abs_path, 'r2': abs_path} for a FASTQ folder."""
    pairs: dict[str, dict[str, str]] = {}
    if not fastq_dir.is_dir():
        return pairs

    for f in sorted(fastq_dir.glob("*.fastq.gz")):
        match = ILLUMINA_FASTQ_RE.match(f.name) or GENERIC_FASTQ_RE.match(f.name)
        if not match:
            continue
        sample = match["sample"]
        if sample.lower() == "undetermined":
            continue
        entry = pairs.setdefault(sample, {})
        entry[f"r{match['read']}"] = str(f.resolve())
    return pairs


def prefill_sample_rows(
    fastq_dir: Path,
    illumina_sheet: Path | None,
    default_panel: TargetPanel,
    default_respro_db: Path | None,
    default_bed_override: Path | None = None,
    use_explicit_bed: bool = False,
) -> tuple[list[dict[str, Any]], list[str], list[str]]:
    """Build editable UI rows from an Illumina sheet + FASTQ folder (or FASTQs only).

    Returns (rows, missing_from_fastq, extra_in_fastq).
    """
    pairs = collect_fastq_pairs(fastq_dir)
    if illumina_sheet is not None:
        sample_ids = read_illumina_sample_names(illumina_sheet)
    else:
        sample_ids = sorted(pairs.keys())

    if use_explicit_bed:
        bed_name = default_bed_override.name if default_bed_override else ""
    else:
        bed_name = default_panel.bed_path.name if default_panel.bed_path else ""

    rows: list[dict[str, Any]] = []
    missing_from_fastq: list[str] = []
    seen_ids: set[str] = set()

    for sample_id in sample_ids:
        seen_ids.add(sample_id)
        entry = pairs.get(sample_id)
        if not entry or "r1" not in entry or "r2" not in entry:
            missing_from_fastq.append(sample_id)
            continue
        rows.append(
            {
                "include": True,
                "sample": sample_id,
                "target": default_panel.name,
                "respro_db": default_respro_db.name if default_respro_db else "",
                "bed_override": bed_name,
                "r1": entry["r1"],
                "r2": entry["r2"],
            }
        )

    extra_in_fastq = sorted(
        s for s, pair in pairs.items() if s not in seen_ids and "r1" in pair and "r2" in pair
    )
    return rows, missing_from_fastq, extra_in_fastq


def load_existing_sheet_as_rows(
    sheet_path: Path,
    panels: list[TargetPanel],
    respro_dbs: list[Path],
) -> list[dict[str, Any]]:
    """Load an existing pipeline sample_sheet.csv into UI row format."""
    panel_by_fasta = {str(p.fasta_path.resolve()): p for p in panels}
    panel_by_stem = {p.name: p for p in panels}
    db_by_path = {str(d.resolve()): d.name for d in respro_dbs}

    rows: list[dict[str, Any]] = []
    with sheet_path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        for raw in reader:
            sample = (raw.get("sample") or "").strip()
            if not sample:
                continue
            fasta_str = (raw.get("reference_fasta") or "").strip()
            bed_str = (raw.get("bed") or "").strip()
            db_str = (raw.get("respro_db") or "").strip()

            target_name = ""
            if fasta_str:
                fasta_path = Path(fasta_str)
                resolved = str(fasta_path.resolve()) if fasta_path.exists() else fasta_str
                matched = panel_by_fasta.get(resolved) or panel_by_stem.get(fasta_path.stem)
                target_name = matched.name if matched else fasta_path.stem

            db_name = ""
            if db_str:
                db_path = Path(db_str)
                resolved_db = str(db_path.resolve()) if db_path.exists() else db_str
                db_name = db_by_path.get(resolved_db, db_path.name)

            bed_name = Path(bed_str).name if bed_str else ""

            rows.append(
                {
                    "include": True,
                    "sample": sample,
                    "target": target_name,
                    "respro_db": db_name,
                    "bed_override": bed_name,
                    "r1": (raw.get("r1") or "").strip(),
                    "r2": (raw.get("r2") or "").strip(),
                }
            )
    return rows


def resolve_rows_to_sheet_records(
    rows: list[dict[str, Any]],
    panels: list[TargetPanel],
    respro_dbs: list[Path],
    all_beds: list[Path],
    use_bed_override: bool = False,
) -> tuple[list[dict[str, str]], list[str]]:
    """Convert UI rows to final CSV records and run full validation.

    Returns (records, errors). Empty errors list means valid and ready to save.
    """
    panel_map = {p.name: p for p in panels}
    db_map = {d.name: d for d in respro_dbs}
    bed_map = {b.name: b for b in all_beds}

    errors: list[str] = []
    records: list[dict[str, str]] = []
    seen_samples: set[str] = set()
    validated_pairs: set[tuple[str, str]] = set()

    for idx, row in enumerate(rows, start=1):
        if not row.get("include", True):
            continue

        sample = str(row.get("sample") or "").strip()
        if not sample:
            errors.append(f"Row {idx}: sample name is empty.")
            continue
        if not VALID_SAMPLE_NAME_RE.match(sample) or sample in {".", ".."}:
            errors.append(
                f"Row {idx}: invalid sample name '{sample}' (only letters, digits, '.', '_', '-' allowed)."
            )
            continue
        if sample in seen_samples:
            errors.append(f"Duplicate sample name: '{sample}'.")
            continue
        seen_samples.add(sample)

        target_name = str(row.get("target") or "").strip()
        panel = panel_map.get(target_name)
        if panel is None:
            errors.append(f"Sample '{sample}': unknown reference target '{target_name}'.")
            continue

        fasta_path = panel.fasta_path.resolve()
        if not fasta_path.is_file():
            errors.append(f"Sample '{sample}': reference FASTA not found: {fasta_path}")
            continue

        if use_bed_override:
            bed_choice = str(row.get("bed_override") or "").strip()
            if bed_choice:
                bed_obj = bed_map.get(bed_choice)
                if bed_obj is None or not bed_obj.is_file():
                    errors.append(f"Sample '{sample}': BED file not found: '{bed_choice}'.")
                    continue
                bed_path_str = str(bed_obj.resolve())
            else:
                bed_path_str = ""
        else:
            bed_path_str = str(panel.bed_path.resolve()) if panel.bed_path else ""
            if bed_path_str and not Path(bed_path_str).is_file():
                errors.append(f"Sample '{sample}': BED file not found: {bed_path_str}")
                continue

        db_choice = str(row.get("respro_db") or "").strip()
        if db_choice:
            db_obj = db_map.get(db_choice)
            if db_obj is None or not db_obj.is_file():
                errors.append(f"Sample '{sample}': ResPro DB not found: '{db_choice}'.")
                continue
            db_path_str = str(db_obj.resolve())
        else:
            db_path_str = ""

        r1 = str(row.get("r1") or "").strip()
        r2 = str(row.get("r2") or "").strip()
        if not r1 or not Path(r1).is_file():
            errors.append(f"Sample '{sample}': R1 FASTQ not found: '{r1}'.")
            continue
        if not r2 or not Path(r2).is_file():
            errors.append(f"Sample '{sample}': R2 FASTQ not found: '{r2}'.")
            continue

        # Validate FASTA/BED contig compatibility once per unique (fasta, bed) pair.
        pair_key = (str(fasta_path), bed_path_str)
        if pair_key not in validated_pairs:
            try:
                fasta_names = read_fasta_names(str(fasta_path))
                if bed_path_str:
                    bed_names = read_bed_names(bed_path_str)
                    unknown = sorted(set(bed_names) - set(fasta_names))
                    if unknown:
                        errors.append(
                            f"Target '{target_name}': BED references {unknown} not found in FASTA {fasta_path.name}."
                        )
                        continue
            except Exception as exc:
                errors.append(f"Target '{target_name}': validation error: {exc}")
                continue
            validated_pairs.add(pair_key)

        records.append(
            {
                "sample": sample,
                "reference_fasta": str(fasta_path),
                "respro_db": db_path_str,
                "bed": bed_path_str,
                "r1": str(Path(r1).resolve()),
                "r2": str(Path(r2).resolve()),
            }
        )

    if not records and not errors:
        errors.append("At least one sample must be included.")

    return records, errors


def write_sample_sheet(records: list[dict[str, str]], out_path: Path) -> Path:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=OUT_FIELDS)
        writer.writeheader()
        writer.writerows(records)
    return out_path


def read_config_yaml(config_path: Path = WORKSPACE_ROOT / CONFIG_REL) -> dict[str, Any]:
    """Read key-value pairs from config.yaml."""
    import yaml

    with config_path.open("r", encoding="utf-8") as handle:
        return yaml.safe_load(handle) or {}


def update_config_yaml_in_place(
    updates: dict[str, Any],
    config_path: Path = WORKSPACE_ROOT / CONFIG_REL,
) -> None:
    """Update top-level keys in config.yaml while preserving comments and layout."""
    lines = config_path.read_text(encoding="utf-8").splitlines(keepends=True)
    remaining = dict(updates)
    new_lines: list[str] = []

    def _format_val(val: Any) -> str:
        if isinstance(val, bool):
            return "True" if val else "False"
        if isinstance(val, (int, float)):
            return str(val)
        text = str(val)
        needs_quote = (
            text == ""
            or text.lower() in {"true", "false", "null", "none", "yes", "no"}
            or bool(re.fullmatch(r"[+-]?\d+(?:\.\d+)?", text))
            or any(ch in text for ch in (":", "#", "{", "}", "[", "]", "\n", " "))
        )
        if needs_quote:
            escaped = text.replace('"', '\\"')
            return f'"{escaped}"'
        return text

    for line in lines:
        stripped = line.lstrip()
        if not stripped or stripped.startswith("#"):
            new_lines.append(line)
            continue

        matched_key = None
        for key in remaining:
            if re.match(rf"^{re.escape(key)}\s*:", line):
                matched_key = key
                break

        if matched_key is not None:
            # Preserve inline comment if present.
            comment = ""
            m_comment = re.search(r"(\s+#.*)$", line.rstrip("\r\n"))
            if m_comment:
                comment = m_comment.group(1)
            val_str = _format_val(remaining.pop(matched_key))
            eol = "\n" if line.endswith("\n") else ""
            new_lines.append(f"{matched_key}: {val_str}{comment}{eol}")
        else:
            new_lines.append(line)

    # Append any new keys that didn't already exist.
    for key, val in remaining.items():
        if new_lines and not new_lines[-1].endswith("\n"):
            new_lines[-1] += "\n"
        new_lines.append(f"{key}: {_format_val(val)}\n")

    # Atomic write via temp file in same directory.
    tmp_path = config_path.with_suffix(".yaml.tmp")
    tmp_path.write_text("".join(new_lines), encoding="utf-8")
    tmp_path.replace(config_path)


def find_snakemake_executable() -> str:
    """Find snakemake executable (prefer active env, fall back to cvg_amp_flow_base)."""
    found = shutil.which("snakemake")
    if found:
        return found
    for candidate in (
        Path(sys.executable).parent / "snakemake",
        Path.home() / ".conda" / "envs" / "cvg_amp_flow_ui" / "bin" / "snakemake",
        Path.home() / ".conda" / "envs" / "cvg_amp_flow_base" / "bin" / "snakemake",
    ):
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return "snakemake"


def _write_json_atomic(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(".json.tmp")
    tmp_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    tmp_path.replace(path)


def build_snakemake_command(
    cores: int = 45,
    dry_run: bool = False,
    unlock: bool = False,
    notemp: bool = False,
    snakemake_bin: str | None = None,
) -> list[str]:
    """Build the standard CVG_Amplicon_Flow Snakemake CLI command."""
    exe = snakemake_bin or find_snakemake_executable()
    cmd = [
        exe,
        "-s",
        str(SNAKEFILE_REL),
        "--configfile",
        str(CONFIG_REL),
        "--cores",
        str(cores),
        "--use-conda",
        "--verbose",
        "--conda-frontend",
        "conda",
    ]
    if notemp:
        cmd.append("--notemp")
    if dry_run:
        cmd.append("-n")
    if unlock:
        cmd.append("--unlock")
    return cmd


def run_snakemake_sync(
    cores: int = 45,
    dry_run: bool = True,
    unlock: bool = False,
    notemp: bool = False,
    timeout_sec: int = 180,
) -> tuple[int, str, dict[str, Any]]:
    """Run Snakemake synchronously (for dry-run or unlock) and parse summary."""
    cmd = build_snakemake_command(cores=cores, dry_run=dry_run, unlock=unlock, notemp=notemp)
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(WORKSPACE_ROOT),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=timeout_sec,
        )
        output = proc.stdout or ""
        returncode = proc.returncode
    except subprocess.TimeoutExpired as exc:
        output = (exc.stdout or "") + f"\n[Timed out after {timeout_sec}s]"
        returncode = 124
    except FileNotFoundError:
        output = f"Snakemake executable not found: {cmd[0]}"
        returncode = 127

    total_jobs = None
    m_total = SNAKEMAKE_TOTAL_JOBS_RE.search(output)
    if m_total:
        total_jobs = int(m_total.group(1))
    nothing_to_do = "Nothing to be done" in output

    return returncode, output, {
        "command": " ".join(cmd),
        "total_jobs": total_jobs,
        "nothing_to_do": nothing_to_do,
    }


def _pid_is_alive(pid: int | None) -> bool:
    if not pid or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def parse_snakemake_progress(
    log_path: Path,
    tail_bytes: int = 262144,
    head_bytes: int = 16384,
) -> dict[str, Any]:
    """Extract latest progress metrics and tail lines in O(1) memory via bounded seeks."""
    if not log_path.is_file():
        return {"completed_steps": 0, "total_steps": 0, "percent": 0, "tail": ""}

    try:
        file_size = log_path.stat().st_size
        with log_path.open("rb") as fh:
            if file_size <= tail_bytes:
                tail_text = fh.read().decode("utf-8", errors="replace")
                head_text = tail_text
            else:
                head_text = fh.read(head_bytes).decode("utf-8", errors="replace")
                fh.seek(max(0, file_size - tail_bytes))
                tail_text = fh.read().decode("utf-8", errors="replace")
    except OSError:
        return {"completed_steps": 0, "total_steps": 0, "percent": 0, "tail": ""}

    completed = 0
    total = 0
    percent = 0
    for match in SNAKEMAKE_PROGRESS_RE.finditer(tail_text):
        completed = int(match.group(1))
        total = int(match.group(2))
        percent = int(match.group(3))

    if total == 0:
        m_total = SNAKEMAKE_TOTAL_JOBS_RE.search(tail_text) or SNAKEMAKE_TOTAL_JOBS_RE.search(head_text)
        if m_total:
            total = int(m_total.group(1))

    lines = tail_text.splitlines()
    tail = "\n".join(lines[-100:])
    return {
        "completed_steps": completed,
        "total_steps": total,
        "percent": percent,
        "tail": tail,
        "total_lines": len(lines),
    }


def list_ui_runs(ui_runs_dir: Path = UI_RUNS_DIR) -> list[dict[str, Any]]:
    """Return tracked UI runs sorted newest-first, reconciling live PID state."""
    if not ui_runs_dir.is_dir():
        return []

    runs: list[dict[str, Any]] = []
    for run_dir in ui_runs_dir.iterdir():
        if not run_dir.is_dir():
            continue
        status_file = run_dir / "status.json"
        if not status_file.is_file():
            continue
        try:
            data = json.loads(status_file.read_text(encoding="utf-8"))
        except Exception:
            continue

        # Reconcile if wrapper died unexpectedly without updating status.json.
        raw_status = data.get("status")
        if raw_status in {"running", "cancelling"}:
            alive = _pid_is_alive(data.get("wrapper_pid")) or _pid_is_alive(data.get("child_pid"))
            if not alive:
                data["status"] = "cancelled" if raw_status == "cancelling" else "interrupted"

        data["run_id"] = data.get("run_id") or run_dir.name
        data["display_name"] = display_run_name(data.get("run_name") or run_dir.name)
        data["status_file"] = str(status_file)
        data["ui_run_dir"] = str(run_dir)
        runs.append(data)

    runs.sort(key=lambda r: r.get("started_at") or "", reverse=True)
    return runs


def get_active_run(ui_runs_dir: Path = UI_RUNS_DIR) -> dict[str, Any] | None:
    for run in list_ui_runs(ui_runs_dir):
        if run.get("status") in {"running", "cancelling"}:
            return run
    return None


def start_full_run(
    run_name: str,
    sample_sheet_path: Path,
    res_dir: Path,
    cores: int = 45,
    notemp: bool = False,
    run_id: str | None = None,
) -> dict[str, Any]:
    """Launch Snakemake as a detached background process via run_wrapper.py.

    Uses an exclusive file lock around active-run verification + spawn and
    atomically records wrapper_pid before returning to avoid startup races.
    """
    UI_RUNS_DIR.mkdir(parents=True, exist_ok=True)
    lock_path = UI_RUNS_DIR / ".launch.lock"

    with lock_path.open("a+", encoding="utf-8") as lock_file:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
        try:
            active = get_active_run()
            if active is not None:
                raise RuntimeError(
                    f"A run is already active ({active.get('display_name')}, PID {active.get('wrapper_pid')}). "
                    "Wait for it to finish or cancel it before starting another."
                )

            resolved_run_id = run_id or res_dir.name or make_run_id(run_name)
            base_display = display_run_name(run_name)
            run_meta_dir = UI_RUNS_DIR / resolved_run_id
            run_meta_dir.mkdir(parents=True, exist_ok=True)

            status_file = run_meta_dir / "status.json"
            log_file = run_meta_dir / "snakemake.log"

            snakemake_cmd = build_snakemake_command(cores=cores, dry_run=False, notemp=notemp)
            initial_status: dict[str, Any] = {
                "run_id": resolved_run_id,
                "run_name": base_display,
                "sample_sheet": str(sample_sheet_path),
                "res_dir": str(res_dir),
                "cores": cores,
                "notemp": bool(notemp),
                "status": "running",
                "started_at": datetime.now(timezone.utc).isoformat(),
                "command": snakemake_cmd,
                "log_file": str(log_file),
            }
            _write_json_atomic(status_file, initial_status)

            wrapper_script = WORKSPACE_ROOT / "workflow_ui" / "run_wrapper.py"
            wrapper_cmd = [
                sys.executable,
                str(wrapper_script),
                "--status-file",
                str(status_file),
                "--log-file",
                str(log_file),
                "--cwd",
                str(WORKSPACE_ROOT),
                "--",
                *snakemake_cmd,
            ]

            with (run_meta_dir / "wrapper.stderr.log").open("a", encoding="utf-8") as err_handle:
                proc = subprocess.Popen(
                    wrapper_cmd,
                    cwd=str(WORKSPACE_ROOT),
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=err_handle,
                    start_new_session=True,
                )

            initial_status["wrapper_pid"] = proc.pid
            _write_json_atomic(status_file, initial_status)
            return initial_status
        finally:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def cancel_run(run_record: dict[str, Any]) -> bool:
    """Send SIGTERM to the active run wrapper and mark status as cancelling."""
    pid = run_record.get("wrapper_pid") or run_record.get("child_pid")
    if not pid or not _pid_is_alive(pid):
        return False
    status_file_str = run_record.get("status_file")
    if status_file_str:
        status_path = Path(status_file_str)
        if status_path.is_file():
            try:
                cur = json.loads(status_path.read_text(encoding="utf-8"))
                cur["status"] = "cancelling"
                _write_json_atomic(status_path, cur)
            except Exception:
                pass
    try:
        os.kill(int(pid), signal.SIGTERM)
        return True
    except ProcessLookupError:
        return False


def _is_dedicated_run_dir(child: Path) -> bool:
    """Return True if a directory under results/amplicon_flow represents a dedicated run folder."""
    if not child.is_dir() or child.name in {"references", ".snakemake", "_ui_exports", "logs"}:
        return False
    # A direct sample directory contains `<name>.consensus.fasta` or `<name>.bam`.
    if (child / f"{child.name}.consensus.fasta").is_file() or (child / f"{child.name}.bam").is_file():
        return False
    if (child / "report_summary.html").is_file() or (child / "references").is_dir():
        return True
    try:
        return any(
            (sub / f"{sub.name}.consensus.fasta").is_file() or (sub / f"{sub.name}.bam").is_file()
            for sub in child.iterdir()
            if sub.is_dir()
        )
    except OSError:
        return False


def discover_result_directories(results_root: Path = RESULTS_ROOT) -> list[dict[str, Any]]:
    """Find completed or in-progress run output directories under results/amplicon_flow."""
    found: list[dict[str, Any]] = []
    if not results_root.is_dir():
        return found

    def _summarize(path: Path, display_label: str, is_legacy_root: bool = False) -> dict[str, Any] | None:
        report = path / "report_summary.html"
        sample_dirs = [
            d for d in path.iterdir()
            if d.is_dir()
            and d.name not in {"references", ".snakemake", "logs", "_ui_exports"}
            and not (is_legacy_root and _is_dedicated_run_dir(d))
            and any(d.glob("*.consensus.fasta"))
        ]
        if not report.is_file() and not sample_dirs:
            return None
        mtime = report.stat().st_mtime if report.is_file() else path.stat().st_mtime
        return {
            "label": display_label,
            "folder_name": path.name,
            "is_legacy_root": is_legacy_root,
            "path": path,
            "has_report": report.is_file(),
            "report_path": report if report.is_file() else None,
            "sample_count": len(sample_dirs),
            "mtime": mtime,
        }

    # Check dedicated run subdirectories first.
    for child in results_root.iterdir():
        if _is_dedicated_run_dir(child):
            summary = _summarize(child, display_run_name(child.name), is_legacy_root=False)
            if summary:
                found.append(summary)

    # Also check legacy top-level results/amplicon_flow directory if it has direct outputs.
    root_summary = _summarize(results_root, "amplicon_flow (default root)", is_legacy_root=True)
    if root_summary:
        found.append(root_summary)

    found.sort(key=lambda item: item["mtime"], reverse=True)
    return found


def list_run_deliverables(res_dir: Path) -> list[dict[str, Any]]:
    """Collect per-sample output artifacts from a completed run directory."""
    rows: list[dict[str, Any]] = []
    if not res_dir.is_dir():
        return rows

    is_root = res_dir.resolve() == RESULTS_ROOT.resolve()
    for child in sorted(res_dir.iterdir()):
        if not child.is_dir() or child.name in {"references", ".snakemake", "logs", "_ui_exports"}:
            continue
        if is_root and _is_dedicated_run_dir(child):
            continue
        sample = child.name
        consensus = child / f"{sample}.consensus.fasta"
        vcf = child / f"{sample}.vcf"
        variants = child / f"{sample}_variants.tsv"
        plot = child / f"{sample}_plot.html"
        respro = child / f"{sample}.respro.html"
        bam = child / f"{sample}.bam"
        if not any(p.is_file() for p in (consensus, vcf, plot, respro, bam)):
            continue
        rows.append(
            {
                "sample": sample,
                "consensus": consensus if consensus.is_file() else None,
                "vcf": vcf if vcf.is_file() else None,
                "variants": variants if variants.is_file() else None,
                "plot": plot if plot.is_file() else None,
                "respro": respro if respro.is_file() else None,
                "bam": bam if bam.is_file() else None,
            }
        )
    return rows


def _write_curated_zip(res_dir: Path, target: io.BytesIO | Path, include_bams: bool = False) -> None:
    """Write curated final pipeline deliverables from res_dir into a ZIP file or buffer."""
    allowed_suffixes = {
        ".html",
        ".fasta",
        ".vcf",
        ".tsv",
        ".pdf",
        ".json",
        ".csv",
        ".yaml",
    }
    if include_bams:
        allowed_suffixes.update({".bam", ".bai"})

    skip_dirs = {"references", "qc", "trimmed", "mapped", "_ui_exports"}
    is_root = res_dir.resolve() == RESULTS_ROOT.resolve()
    nested_run_dirs = {
        child.name for child in res_dir.iterdir() if is_root and _is_dedicated_run_dir(child)
    }
    archive_root = sanitize_run_name(display_run_name(res_dir.name))

    with zipfile.ZipFile(target, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(res_dir.rglob("*")):
            if not path.is_file():
                continue
            rel = path.relative_to(res_dir)
            if rel.parts and rel.parts[0] in nested_run_dirs:
                continue
            if any(part.startswith(".") or part in skip_dirs for part in rel.parts):
                continue
            if path.suffix.lower() not in allowed_suffixes:
                continue
            zf.write(path, arcname=str(Path(archive_root) / rel))


def build_curated_results_zip(res_dir: Path, include_bams: bool = False) -> bytes:
    """Create an in-memory ZIP bundle of curated final pipeline deliverables."""
    buf = io.BytesIO()
    _write_curated_zip(res_dir, buf, include_bams=include_bams)
    return buf.getvalue()


def export_curated_results_zip(res_dir: Path, include_bams: bool = False) -> tuple[Path, str, int]:
    """Write a curated ZIP archive into results/amplicon_flow/_ui_exports for Save-As download.

    Removes older temporary ZIPs in _ui_exports so only the latest prepared archive is kept.
    Returns (zip_path, static_url, size_bytes).
    """
    exports_dir = RESULTS_ROOT / "_ui_exports"
    exports_dir.mkdir(parents=True, exist_ok=True)
    for old_zip in exports_dir.glob("*.zip"):
        try:
            old_zip.unlink()
        except OSError:
            pass

    clean_name = sanitize_run_name(display_run_name(res_dir.name))
    file_name = f"{clean_name}_results.zip"
    zip_path = exports_dir / file_name
    _write_curated_zip(res_dir, zip_path, include_bams=include_bams)
    static_url = get_static_report_url(zip_path) or ""
    return zip_path, static_url, zip_path.stat().st_size


def ensure_static_results_link() -> bool:
    """Ensure workflow_ui/static symlinks to results/amplicon_flow for live report rendering."""
    try:
        RESULTS_ROOT.mkdir(parents=True, exist_ok=True)
        if UI_STATIC_LINK.is_symlink():
            if UI_STATIC_LINK.resolve() == RESULTS_ROOT.resolve():
                return True
            UI_STATIC_LINK.unlink()
        elif UI_STATIC_LINK.exists():
            return False
        UI_STATIC_LINK.symlink_to(RESULTS_ROOT)
        return True
    except OSError:
        return False


def get_static_report_url(file_path: Path) -> str | None:
    """Return the Streamlit static URL (/app/static/...) for a file inside results/amplicon_flow."""
    try:
        rel = file_path.resolve().relative_to(RESULTS_ROOT.resolve())
    except ValueError:
        return None
    encoded = "/".join(quote(part) for part in rel.parts)
    return f"/app/static/{encoded}"


def extract_snakemake_rule_errors(log_path: Path, max_errors: int = 5) -> list[dict[str, str]]:
    """Parse failing Snakemake rule blocks and read their rule-level stderr logs."""
    if not log_path.is_file():
        return []
    try:
        text = log_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []

    errors: list[dict[str, str]] = []
    seen_keys: set[tuple[str, str]] = set()
    block_re = re.compile(
        r"Error in rule (?P<rule>[^\s:]+):(?P<body>.*?)(?=\n\[|\nShutting down|\nExiting because|\Z)",
        re.DOTALL,
    )

    for match in block_re.finditer(text):
        rule = match.group("rule").strip()
        body = match.group("body")

        log_match = re.search(r"^\s*log:\s*(.+)$", body, re.MULTILINE)
        out_match = re.search(r"^\s*output:\s*(.+)$", body, re.MULTILINE)

        stderr_path = ""
        stderr_text = ""
        if log_match:
            raw_logs = re.sub(r"\s*\(check log file.*$", "", log_match.group(1)).strip()
            candidates = [part.strip() for part in raw_logs.split(",") if part.strip()]
            stderr_candidates = [c for c in candidates if "stderr" in Path(c).name.lower()]
            chosen = stderr_candidates[0] if stderr_candidates else (candidates[-1] if candidates else "")
            if chosen:
                p = Path(chosen)
                if not p.is_absolute():
                    p = WORKSPACE_ROOT / p
                stderr_path = str(p)
                if p.is_file():
                    try:
                        stderr_text = p.read_text(encoding="utf-8", errors="replace").strip()
                    except OSError:
                        stderr_text = ""

        sample = ""
        if out_match:
            first_out = out_match.group(1).split(",")[0].strip()
            sample = Path(first_out).parent.name

        dedup_key = (rule, stderr_path or sample)
        if dedup_key in seen_keys:
            continue
        seen_keys.add(dedup_key)

        hint = ""
        if rule == "profile_with_respro" and "Selected=[]" in stderr_text:
            hint = (
                "No variants or aligned reference contigs were matched for this sample. "
                "This typically means 0 reads mapped to the assigned reference FASTA "
                "(for example, an HSV sample assigned to a CMV reference/DB)."
            )

        errors.append(
            {
                "rule": rule,
                "sample": sample,
                "stderr_path": stderr_path,
                "stderr_text": "\n".join(stderr_text.splitlines()[-25:]) if stderr_text else "",
                "hint": hint,
            }
        )
        if len(errors) >= max_errors:
            break

    return errors


def _dir_size_bytes(path: Path) -> int:
    total = 0
    if path.is_file() and not path.is_symlink():
        try:
            return path.stat().st_size
        except OSError:
            return 0
    if not path.is_dir():
        return 0
    for p in path.rglob("*"):
        if p.is_file() and not p.is_symlink():
            try:
                total += p.stat().st_size
            except OSError:
                pass
    return total


def get_results_storage_summary(results_root: Path = RESULTS_ROOT) -> dict[str, Any]:
    """Return top-level entry count and total disk size (bytes) under results/amplicon_flow."""
    if not results_root.is_dir():
        return {"entry_count": 0, "total_bytes": 0}
    entries = list(results_root.iterdir())
    return {"entry_count": len(entries), "total_bytes": _dir_size_bytes(results_root)}


def list_cleanable_runs(
    results_root: Path = RESULTS_ROOT,
    ui_runs_dir: Path = UI_RUNS_DIR,
) -> list[dict[str, Any]]:
    """List every cleanable run under results/amplicon_flow (and any orphaned .runs entries)."""
    items: list[dict[str, Any]] = []
    if not results_root.is_dir():
        return items

    active = get_active_run(ui_runs_dir)
    active_run_id = active.get("run_id") if active else None
    active_res_real = str(Path(active["res_dir"]).resolve()) if active and active.get("res_dir") else None

    ui_runs_by_id = {r["run_id"]: r for r in list_ui_runs(ui_runs_dir)}
    legacy_root_bytes = 0
    legacy_root_entries = 0
    legacy_mtime = 0.0

    for child in results_root.iterdir():
        if child.name == "_ui_exports":
            continue
        if _is_dedicated_run_dir(child):
            child_real = str(child.resolve())
            is_active = (child.name == active_run_id) or (child_real == active_res_real)
            meta = ui_runs_by_id.get(child.name)
            try:
                mtime = (
                    (child / "report_summary.html").stat().st_mtime
                    if (child / "report_summary.html").is_file()
                    else child.stat().st_mtime
                )
            except OSError:
                mtime = 0.0
            items.append(
                {
                    "key": child.name,
                    "display_name": display_run_name(child.name),
                    "is_legacy_root": False,
                    "path": child,
                    "size_bytes": _dir_size_bytes(child),
                    "mtime": mtime,
                    "has_report": (child / "report_summary.html").is_file(),
                    "has_ui_run": meta is not None,
                    "is_active": is_active,
                }
            )
        else:
            legacy_root_entries += 1
            legacy_root_bytes += _dir_size_bytes(child)
            try:
                legacy_mtime = max(legacy_mtime, child.stat().st_mtime)
            except OSError:
                pass

    if legacy_root_entries > 0:
        items.append(
            {
                "key": "__LEGACY_ROOT__",
                "display_name": "amplicon_flow (default root)",
                "is_legacy_root": True,
                "path": results_root,
                "size_bytes": legacy_root_bytes,
                "mtime": legacy_mtime,
                "has_report": (results_root / "report_summary.html").is_file(),
                "has_ui_run": False,
                "is_active": active_res_real == str(results_root.resolve()),
            }
        )

    items.sort(key=lambda x: x["mtime"], reverse=True)
    return items


def _remove_matching_ui_runs(
    folder_name: str,
    target_res_real: str,
    ui_runs_dir: Path = UI_RUNS_DIR,
) -> int:
    """Remove matching .runs/<folder_name> and any .runs entry pointing at target_res_real."""
    if not ui_runs_dir.is_dir():
        return 0
    ui_real = ui_runs_dir.resolve()
    removed = 0
    for run_dir in list(ui_runs_dir.iterdir()):
        if not run_dir.is_dir():
            continue
        matched = run_dir.name == folder_name
        if not matched:
            status_file = run_dir / "status.json"
            if status_file.is_file():
                try:
                    data = json.loads(status_file.read_text(encoding="utf-8"))
                    res_str = data.get("res_dir")
                    if res_str and str(Path(res_str).resolve()) == target_res_real:
                        matched = True
                except Exception:
                    pass
        if matched:
            run_real = run_dir.resolve()
            if os.path.commonpath([str(ui_real), str(run_real)]) == str(ui_real):
                shutil.rmtree(run_dir)
                removed += 1
    return removed


def delete_cleanable_runs(
    keys: list[str],
    results_root: Path = RESULTS_ROOT,
    ui_runs_dir: Path = UI_RUNS_DIR,
) -> dict[str, int]:
    """Delete selected run result folders AND their corresponding .runs folders."""
    if get_active_run(ui_runs_dir) is not None:
        raise RuntimeError("Cannot delete results while a pipeline run is active.")
    if not results_root.is_dir():
        return {"results_removed": 0, "runs_removed": 0}

    root_real = results_root.resolve()
    results_removed = 0
    runs_removed = 0

    for key in keys:
        if key == "__LEGACY_ROOT__":
            for child in list(results_root.iterdir()):
                if child.name == "_ui_exports" or _is_dedicated_run_dir(child):
                    continue
                if child.is_symlink() or child.is_file():
                    child.unlink()
                    results_removed += 1
                elif child.is_dir():
                    child_real = child.resolve()
                    if os.path.commonpath([str(root_real), str(child_real)]) == str(root_real):
                        shutil.rmtree(child)
                        results_removed += 1
            runs_removed += _remove_matching_ui_runs("__LEGACY_ROOT__", str(root_real), ui_runs_dir)
        else:
            child = results_root / key
            if not child.exists():
                continue
            child_real = child.resolve()
            if os.path.commonpath([str(root_real), str(child_real)]) != str(root_real):
                continue
            if child.is_symlink() or child.is_file():
                child.unlink()
            elif child.is_dir():
                shutil.rmtree(child)
            results_removed += 1
            runs_removed += _remove_matching_ui_runs(key, str(child_real), ui_runs_dir)

    return {"results_removed": results_removed, "runs_removed": runs_removed}


def clear_all_results(
    results_root: Path = RESULTS_ROOT,
    ui_runs_dir: Path = UI_RUNS_DIR,
) -> dict[str, int]:
    """Remove all files/subdirectories inside results/amplicon_flow and matching .runs folders.

    Keeps results_root itself intact so the workflow_ui/static symlink stays valid.
    Refuses to run while a Snakemake workflow is active.
    """
    if get_active_run(ui_runs_dir) is not None:
        raise RuntimeError("Cannot clear results while a pipeline run is active.")

    results_removed = 0
    if results_root.is_dir():
        root_real = results_root.resolve()
        for child in list(results_root.iterdir()):
            if child.is_symlink() or child.is_file():
                child.unlink()
                results_removed += 1
            elif child.is_dir():
                child_real = child.resolve()
                if os.path.commonpath([str(root_real), str(child_real)]) != str(root_real):
                    continue
                shutil.rmtree(child)
                results_removed += 1

    runs_removed = 0
    if ui_runs_dir.is_dir():
        ui_real = ui_runs_dir.resolve()
        for run_dir in list(ui_runs_dir.iterdir()):
            if not run_dir.is_dir():
                continue
            run_real = run_dir.resolve()
            if os.path.commonpath([str(ui_real), str(run_real)]) == str(ui_real):
                shutil.rmtree(run_dir)
                runs_removed += 1

    return {"results_removed": results_removed, "runs_removed": runs_removed}

