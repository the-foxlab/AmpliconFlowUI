"""Run sample sheet prefill, reload, FASTA/BED contig validation, and CSV writing."""

from __future__ import annotations

import csv
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

from WorkflowHub.apps.amplicon_flow.core.discovery import TargetPanel
from WorkflowHub.apps.amplicon_flow.core.paths import VALID_SAMPLE_NAME_RE

OUT_FIELDS = ["sample", "reference_fasta", "respro_db", "bed", "r1", "r2"]

ILLUMINA_FASTQ_RE = re.compile(
    r"^(?P<sample>.+)_S\d+_L\d+_R(?P<read>[12])_\d+(?:_[^.]+)?\.fastq\.gz$"
)
GENERIC_FASTQ_RE = re.compile(
    r"^(?P<sample>.+?)[._-]R(?P<read>[12])(?:[._-][^.]*)?\.fastq\.gz$"
)


def _file_stat_key(path: Path) -> tuple[str, int, int]:
    st = path.stat()
    return str(path.resolve()), st.st_mtime_ns, st.st_size


@lru_cache(maxsize=256)
def _read_fasta_names_cached(resolved_path: str, _mtime_ns: int, _size: int) -> tuple[str, ...]:
    names: list[str] = []
    seen: set[str] = set()
    with open(resolved_path, encoding="utf-8") as handle:
        for line in handle:
            if line.startswith(">"):
                name = line[1:].strip().split()[0]
                if name in seen:
                    raise ValueError(f"Duplicate FASTA record name '{name}' in {resolved_path}")
                seen.add(name)
                names.append(name)
    if not names:
        raise ValueError(f"No FASTA records found in {resolved_path}")
    return tuple(names)


@lru_cache(maxsize=256)
def _read_bed_names_cached(resolved_path: str, _mtime_ns: int, _size: int) -> tuple[str, ...]:
    names: list[str] = []
    seen: set[str] = set()
    with open(resolved_path, encoding="utf-8") as handle:
        for line in handle:
            if not line.strip() or line.startswith(("#", "track", "browser")):
                continue
            parts = line.rstrip("\n").split("\t")
            if len(parts) >= 3 and parts[0].strip():
                name = parts[0].strip()
                if name not in seen:
                    seen.add(name)
                    names.append(name)
    return tuple(names)


def read_fasta_names(fasta_path: str | Path) -> list[str]:
    """Return unique FASTA record names in order of appearance (cached by mtime/size)."""
    return list(_read_fasta_names_cached(*_file_stat_key(Path(fasta_path))))


def read_bed_names(bed_path: str | Path) -> list[str]:
    """Return unique chromosome/contig names referenced in a BED file (cached by mtime/size)."""
    return list(_read_bed_names_cached(*_file_stat_key(Path(bed_path))))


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
        fasta_names = read_fasta_names(fasta_path)
    except Exception as exc:
        return False, f"Invalid FASTA `{fasta_path.name}`: {exc}", [], []

    if bed_path is None:
        preview = ", ".join(fasta_names[:6]) + ("…" if len(fasta_names) > 6 else "")
        return True, f"Valid FASTA ({len(fasta_names)} contig(s): {preview}); no BED file.", fasta_names, []

    if not bed_path.is_file():
        return False, f"BED file not found: {bed_path.name}", fasta_names, []
    try:
        bed_names = read_bed_names(bed_path)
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
    preview = ", ".join(bed_names[:6]) + ("…" if len(bed_names) > 6 else "")
    return (
        True,
        f"Valid: all {len(bed_names)} BED chrom(s) found in `{fasta_path.name}` ({preview}).",
        fasta_names,
        [],
    )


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
        pairs.setdefault(sample, {})[f"r{match['read']}"] = str(f.resolve())
    return pairs


def prefill_sample_rows(
    fastq_dir: Path,
    default_panel: TargetPanel,
    default_respro_db: Path | None,
    default_bed_override: Path | None = None,
    use_explicit_bed: bool = False,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Build editable UI rows directly from paired FASTQ filenames in fastq_dir."""
    pairs = collect_fastq_pairs(fastq_dir)
    bed_name = (
        (default_bed_override.name if default_bed_override else "")
        if use_explicit_bed
        else (default_panel.bed_path.name if default_panel.bed_path else "")
    )

    rows: list[dict[str, Any]] = []
    incomplete_samples: list[str] = []

    for sample_id in sorted(pairs.keys()):
        entry = pairs[sample_id]
        if "r1" not in entry or "r2" not in entry:
            incomplete_samples.append(sample_id)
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

    return rows, incomplete_samples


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
        for raw in csv.DictReader(handle):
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

            rows.append(
                {
                    "include": True,
                    "sample": sample,
                    "target": target_name,
                    "respro_db": db_name,
                    "bed_override": Path(bed_str).name if bed_str else "",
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
    """Convert UI rows to final CSV records and run full validation."""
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

        pair_key = (str(fasta_path), bed_path_str)
        if pair_key not in validated_pairs:
            ok, msg, _, _ = validate_fasta_bed_pair(
                fasta_path, Path(bed_path_str) if bed_path_str else None
            )
            if not ok:
                errors.append(f"Target '{target_name}': {msg}")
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
    """Write validated sample sheet records to CSV."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=OUT_FIELDS)
        writer.writeheader()
        writer.writerows(records)
    return out_path
