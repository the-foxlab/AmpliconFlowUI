"""Index plate catalog, YAML storage, starter-template CSV import, and 96-well ordering."""

from __future__ import annotations

import csv
import io
import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

import yaml

PLATE_ROWS: tuple[str, ...] = ("A", "B", "C", "D", "E", "F", "G", "H")
PLATE_COLS: tuple[int, ...] = tuple(range(1, 13))

_WELL_RE = re.compile(r"^([A-Ha-h])\s*0?([1-9]|1[0-2])$")
_DNA_RE = re.compile(r"^[ACGT]+$")
_SLUG_RE = re.compile(r"[^a-z0-9_-]+")

DEFAULT_PLATES_DIR = Path(__file__).resolve().parent.parent / "data" / "plates"

TEMPLATE_HEADERS: tuple[str, ...] = ("Well", "I7_Index_ID", "Index", "I5_Index_ID", "Index2")


@dataclass(frozen=True)
class IndexWell:
    """Single well on an index plate."""

    well: str
    i7_name: str
    i7_seq: str
    i5_name: str = ""
    i5_seq: str = ""

    @property
    def row(self) -> str:
        return self.well[0]

    @property
    def col(self) -> int:
        return int(self.well[1:])


@dataclass(frozen=True)
class IndexPlate:
    """Complete 96-well index plate definition."""

    id: str
    name: str
    vendor: str
    catalog_number: str
    url: str
    description: str
    index1_cycles: int
    index2_cycles: int
    adapter_read1: str
    adapter_read2: str
    index2_orientation: str
    wells: dict[str, IndexWell]
    is_builtin: bool = True
    source_path: Path | None = None

    @property
    def is_dual_index(self) -> bool:
        return self.index2_cycles > 0 and any(w.i5_seq for w in self.wells.values())


def normalize_well_id(raw: str) -> str:
    """Normalize a 96-well coordinate (e.g. 'a01', 'A01', 'A1') to canonical 'A1'..'H12'."""
    match = _WELL_RE.match(str(raw).strip())
    if not match:
        raise ValueError(f"Invalid 96-well coordinate: {raw!r} (expected A1–H12).")
    return f"{match.group(1).upper()}{int(match.group(2))}"


def ordered_wells() -> list[str]:
    """Return all 96 canonical well IDs in column-major plate order (A1..H1, A2..H2, ..., H12)."""
    return [f"{row}{col}" for col in PLATE_COLS for row in PLATE_ROWS]


def sort_wells(wells: Iterable[str]) -> list[str]:
    """Deduplicate and sort well IDs in column-major 96-well plate order."""
    rank = {w: idx for idx, w in enumerate(ordered_wells())}
    normalized = {normalize_well_id(w) for w in wells}
    return sorted(normalized, key=lambda w: rank[w])


def sanitize_plate_id(name: str) -> str:
    """Turn a user-provided plate name into a filesystem-safe identifier."""
    slug = _SLUG_RE.sub("_", name.strip().lower()).strip("_-")
    return slug or "custom_plate"


def apply_affix(
    sample_names: dict[str, str],
    wells: list[str],
    *,
    prefix: str = "",
    suffix: str = "",
    skip_if_present: bool = True,
) -> dict[str, str]:
    """Return updated well -> sample_id mapping with optional prefix/suffix applied to non-empty IDs."""
    updated = dict(sample_names)
    clean_prefix = prefix.strip()
    clean_suffix = suffix.strip()
    if not clean_prefix and not clean_suffix:
        return updated

    for well in wells:
        current = str(updated.get(well, "")).strip()
        if not current:
            continue
        new_val = current
        if clean_prefix and (not skip_if_present or not new_val.startswith(clean_prefix)):
            new_val = f"{clean_prefix}{new_val}"
        if clean_suffix and (not skip_if_present or not new_val.endswith(clean_suffix)):
            new_val = f"{new_val}{clean_suffix}"
        updated[well] = new_val
    return updated


def load_plate_yaml(path: Path, *, is_builtin: bool = True) -> IndexPlate:
    """Load and validate an IndexPlate definition from a YAML file."""
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"Plate file {path.name} does not contain a YAML mapping.")

    raw_wells = data.get("wells")
    if not isinstance(raw_wells, list) or not raw_wells:
        raise ValueError(f"Plate file {path.name} has no 'wells' entries.")

    wells: dict[str, IndexWell] = {}
    for entry in raw_wells:
        if not isinstance(entry, dict):
            raise ValueError(f"Invalid well entry in {path.name}: {entry!r}")
        well_id = normalize_well_id(str(entry.get("well", "")))
        if well_id in wells:
            raise ValueError(f"Duplicate well {well_id} in {path.name}.")
        i7_seq = str(entry.get("i7_seq", "")).strip().upper()
        i5_seq = str(entry.get("i5_seq", "")).strip().upper()
        if not i7_seq or not _DNA_RE.match(i7_seq):
            raise ValueError(f"Well {well_id} in {path.name} has invalid i7 sequence {i7_seq!r}.")
        if i5_seq and not _DNA_RE.match(i5_seq):
            raise ValueError(f"Well {well_id} in {path.name} has invalid i5 sequence {i5_seq!r}.")
        wells[well_id] = IndexWell(
            well=well_id,
            i7_name=str(entry.get("i7_name") or well_id).strip(),
            i7_seq=i7_seq,
            i5_name=str(entry.get("i5_name") or (well_id if i5_seq else "")).strip(),
            i5_seq=i5_seq,
        )

    i7_lengths = {len(w.i7_seq) for w in wells.values()}
    i5_lengths = {len(w.i5_seq) for w in wells.values() if w.i5_seq}
    default_i1 = next(iter(i7_lengths)) if len(i7_lengths) == 1 else max(i7_lengths)
    default_i2 = (
        (next(iter(i5_lengths)) if len(i5_lengths) == 1 else max(i5_lengths))
        if i5_lengths
        else 0
    )

    orientation = str(data.get("index2_orientation") or "Forward").strip()
    if orientation not in ("Forward", "ReverseComplement"):
        orientation = "Forward"

    return IndexPlate(
        id=str(data.get("id") or path.stem).strip(),
        name=str(data.get("name") or path.stem).strip(),
        vendor=str(data.get("vendor") or "").strip(),
        catalog_number=str(data.get("catalog_number") or "").strip(),
        url=str(data.get("url") or "").strip(),
        description=str(data.get("description") or "").strip(),
        index1_cycles=int(data.get("index1_cycles") or default_i1),
        index2_cycles=int(
            data.get("index2_cycles") if data.get("index2_cycles") is not None else default_i2
        ),
        adapter_read1=str(data.get("adapter_read1") or "").strip().upper(),
        adapter_read2=str(data.get("adapter_read2") or "").strip().upper(),
        index2_orientation=orientation,
        wells=wells,
        is_builtin=is_builtin,
        source_path=path,
    )


def discover_plates(plates_dir: Path | None = None) -> list[IndexPlate]:
    """Discover all built-in and custom saved index plates."""
    root = plates_dir or DEFAULT_PLATES_DIR
    custom_dir = root / "custom"

    plates: list[IndexPlate] = []
    if root.is_dir():
        for path in sorted(root.glob("*.y*ml")):
            if path.is_file():
                plates.append(load_plate_yaml(path, is_builtin=True))

    if custom_dir.is_dir():
        for path in sorted(custom_dir.glob("*.y*ml")):
            if path.is_file():
                plates.append(load_plate_yaml(path, is_builtin=False))

    return plates


def parse_plate_csv(
    csv_text: str,
    *,
    name: str,
    vendor: str = "Custom",
    catalog_number: str = "",
    description: str = "",
    adapter_read1: str = "AGATCGGAAGAGCACACGTCTGAACTCCAGTCA",
    adapter_read2: str = "AGATCGGAAGAGCGTCGTGTAGGGAAAGAGTGT",
    index2_orientation: str = "Forward",
    plate_id: str | None = None,
) -> IndexPlate:
    """Parse a custom index plate CSV following the starter template format.

    Required columns: ``Well``, ``Index``.
    Optional columns: ``I7_Index_ID``, ``I5_Index_ID``, ``Index2``.
    """
    if not name.strip():
        raise ValueError("Plate name cannot be empty.")

    cleaned_text = csv_text.lstrip("\ufeff")
    lines = [ln for ln in cleaned_text.splitlines() if ln.strip()]
    if len(lines) < 2:
        raise ValueError(
            "CSV must contain a header row (Well,I7_Index_ID,Index,I5_Index_ID,Index2) and at least one well."
        )

    delimiter = ";" if lines[0].count(";") > lines[0].count(",") else ","
    reader = csv.reader(io.StringIO("\n".join(lines)), delimiter=delimiter)
    rows = list(reader)
    if len(rows) < 2:
        raise ValueError("CSV must contain a header row and at least one well row.")

    col_map = {h.strip().lower(): idx for idx, h in enumerate(rows[0])}
    if "well" not in col_map or "index" not in col_map:
        raise ValueError(
            "Invalid template headers. Expected columns: Well, I7_Index_ID, Index, I5_Index_ID, Index2."
        )

    well_col = col_map["well"]
    i7_seq_col = col_map["index"]
    i7_name_col = col_map.get("i7_index_id")
    i5_name_col = col_map.get("i5_index_id")
    i5_seq_col = col_map.get("index2")

    wells: dict[str, IndexWell] = {}
    for row_num, row in enumerate(rows[1:], start=2):
        if not any(cell.strip() for cell in row):
            continue

        def _cell(col_idx: int | None) -> str:
            if col_idx is None or col_idx >= len(row):
                return ""
            return row[col_idx].strip()

        raw_well = _cell(well_col)
        if not raw_well:
            raise ValueError(f"Row {row_num}: missing well coordinate.")
        well_id = normalize_well_id(raw_well)
        if well_id in wells:
            raise ValueError(f"Row {row_num}: duplicate well {well_id}.")

        i7_seq = _cell(i7_seq_col).upper()
        if not i7_seq or not _DNA_RE.match(i7_seq):
            raise ValueError(
                f"Row {row_num} (well {well_id}): invalid Index sequence {i7_seq!r} (only A/C/G/T allowed)."
            )

        i5_seq = _cell(i5_seq_col).upper()
        if i5_seq and not _DNA_RE.match(i5_seq):
            raise ValueError(
                f"Row {row_num} (well {well_id}): invalid Index2 sequence {i5_seq!r} (only A/C/G/T allowed)."
            )

        i7_name = _cell(i7_name_col) or f"i7_{well_id}"
        i5_name = _cell(i5_name_col) or (f"i5_{well_id}" if i5_seq else "")

        wells[well_id] = IndexWell(
            well=well_id,
            i7_name=i7_name,
            i7_seq=i7_seq,
            i5_name=i5_name,
            i5_seq=i5_seq,
        )

    if not wells:
        raise ValueError("No valid well rows were found in the uploaded CSV.")

    i7_lengths = {len(w.i7_seq) for w in wells.values()}
    if len(i7_lengths) != 1:
        raise ValueError(f"Inconsistent Index (i7) lengths across plate: {sorted(i7_lengths)}.")

    i5_present = [w.i5_seq for w in wells.values() if w.i5_seq]
    if i5_present and len(i5_present) != len(wells):
        raise ValueError("Some wells have an Index2 sequence while others do not.")
    i5_lengths = {len(seq) for seq in i5_present}
    if len(i5_lengths) > 1:
        raise ValueError(f"Inconsistent Index2 (i5) lengths across plate: {sorted(i5_lengths)}.")

    orientation = (
        index2_orientation if index2_orientation in ("Forward", "ReverseComplement") else "Forward"
    )
    clean_id = sanitize_plate_id(plate_id or name)

    return IndexPlate(
        id=clean_id,
        name=name.strip(),
        vendor=vendor.strip(),
        catalog_number=catalog_number.strip(),
        url="",
        description=description.strip(),
        index1_cycles=next(iter(i7_lengths)),
        index2_cycles=next(iter(i5_lengths)) if i5_lengths else 0,
        adapter_read1=adapter_read1.strip().upper(),
        adapter_read2=adapter_read2.strip().upper(),
        index2_orientation=orientation,
        wells=wells,
        is_builtin=False,
        source_path=None,
    )


def save_custom_plate(plate: IndexPlate, custom_dir: Path | None = None) -> Path:
    """Persist a custom IndexPlate atomically to data/plates/custom/<id>.yaml."""
    target_dir = custom_dir or (DEFAULT_PLATES_DIR / "custom")
    target_dir.mkdir(parents=True, exist_ok=True)

    safe_id = sanitize_plate_id(plate.id or plate.name)
    target_path = target_dir / f"{safe_id}.yaml"

    ordered = sort_wells(plate.wells.keys())
    payload = {
        "id": safe_id,
        "name": plate.name,
        "vendor": plate.vendor,
        "catalog_number": plate.catalog_number,
        "url": plate.url,
        "description": plate.description,
        "index1_cycles": plate.index1_cycles,
        "index2_cycles": plate.index2_cycles,
        "adapter_read1": plate.adapter_read1,
        "adapter_read2": plate.adapter_read2,
        "index2_orientation": plate.index2_orientation,
        "wells": [
            {
                "well": plate.wells[w].well,
                "i7_name": plate.wells[w].i7_name,
                "i7_seq": plate.wells[w].i7_seq,
                "i5_name": plate.wells[w].i5_name,
                "i5_seq": plate.wells[w].i5_seq,
            }
            for w in ordered
        ],
    }

    content = yaml.safe_dump(payload, sort_keys=False, allow_unicode=True)
    fd, tmp_name = tempfile.mkstemp(dir=target_dir, prefix=f".{safe_id}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
        os.replace(tmp_name, target_path)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise
    return target_path


def delete_custom_plate(plate_id: str, custom_dir: Path | None = None) -> bool:
    """Delete a previously saved custom plate by ID (never deletes built-in plates)."""
    target_dir = custom_dir or (DEFAULT_PLATES_DIR / "custom")
    safe_id = sanitize_plate_id(plate_id)
    for suffix in (".yaml", ".yml"):
        candidate = target_dir / f"{safe_id}{suffix}"
        if candidate.is_file():
            candidate.unlink()
            return True
    return False


def plate_template_csv() -> str:
    """Return the starter CSV template for importing a custom index plate."""
    return (
        "Well,I7_Index_ID,Index,I5_Index_ID,Index2\n"
        "A1,UDP0001_i7,TTACCGAC,UDP0001_i5,CGAATACG\n"
        "B1,UDP0002_i7,TCGTCTGA,UDP0002_i5,GTCCTTGA\n"
        "C1,UDP0003_i7,TTCCAGGT,UDP0003_i5,CAGTGCTT\n"
    )
