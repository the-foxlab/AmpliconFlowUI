"""Illumina MiSeq i100 Series Sample Sheet v2 validation (blocking errors + advisory warnings)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from WorkflowHub.apps.sample_sheet_generator.core.generator import (
    RunSettings,
    SampleRecord,
    resolve_index2_for_output,
)
from WorkflowHub.apps.sample_sheet_generator.core.plates import DNA_RE

_RUN_NAME_RE = re.compile(r"^[A-Za-z0-9_-][A-Za-z0-9._ -]*$")
_SAMPLE_ID_RE = re.compile(r"^[A-Za-z0-9_-]+$")
_ADAPTER_RE = re.compile(r"^[ACGT]+(\+[ACGT]+)*$")
_TOKEN_RE = re.compile(r"([YNIU])(\d+)")
_SEGMENT_PREFIX_RE = re.compile(r"^(R1|R2|I1|I2):(.+)$")

# 2-channel XLEAP-SBS dye encoding per base: bit 0 = blue (A/C), bit 1 = green (A/T), G = 0 (dark).
_BASE_CHANNEL_MASK: dict[str, int] = {"A": 3, "C": 1, "T": 2, "G": 0}


@dataclass
class ValidationResult:
    """Validation output split into blocking errors and non-blocking lab warnings."""

    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def is_valid(self) -> bool:
        return not self.errors


def _parse_cycle_tokens(expr: str) -> list[tuple[str, int]] | None:
    pos = 0
    tokens: list[tuple[str, int]] = []
    for match in _TOKEN_RE.finditer(expr):
        if match.start() != pos:
            return None
        count = int(match.group(2))
        if count <= 0:
            return None
        tokens.append((match.group(1), count))
        pos = match.end()
    return tokens if pos == len(expr) and tokens else None


def _validate_override_cycles(settings: RunSettings, errors: list[str]) -> tuple[int, int]:
    """Validate OverrideCycles syntax and cycle sums; return expected (i1_len, i2_len)."""
    expected_i1 = settings.index1_cycles
    expected_i2 = settings.index2_cycles
    override = settings.effective_override_cycles.strip()
    if not override:
        return expected_i1, expected_i2

    segments = [seg.strip() for seg in override.split(";")]
    if any(not seg for seg in segments):
        errors.append("OverrideCycles contains an empty segment (check semicolons).")
        return expected_i1, expected_i2

    expected_reads = {
        label: count
        for label, count in (
            ("R1", settings.read1_cycles),
            ("I1", settings.index1_cycles),
            ("I2", settings.index2_cycles),
            ("R2", settings.read2_cycles),
        )
        if count > 0
    }

    has_prefixes = any(":" in seg for seg in segments)
    all_prefixed = all(":" in seg for seg in segments)
    if has_prefixes and not all_prefixed:
        errors.append(
            "OverrideCycles mixes prefixed (e.g. R1:Y151) and unprefixed segments; use one style consistently."
        )
        return expected_i1, expected_i2

    labeled_segments: list[tuple[str, str, str]] = []
    if all_prefixed:
        for seg in segments:
            m = _SEGMENT_PREFIX_RE.match(seg)
            if not m:
                errors.append(
                    f"OverrideCycles segment '{seg}' is invalid (expected R1:/I1:/I2:/R2: followed by Y/I/N/U counts)."
                )
                return expected_i1, expected_i2
            labeled_segments.append((m.group(1), m.group(2), seg))
    else:
        ordered_labels = list(expected_reads.keys())
        if len(segments) != len(ordered_labels):
            errors.append(
                f"OverrideCycles has {len(segments)} segment(s), expected {len(ordered_labels)} "
                f"matching [Reads] ({', '.join(ordered_labels)})."
            )
            return expected_i1, expected_i2
        labeled_segments = [(lbl, seg, seg) for lbl, seg in zip(ordered_labels, segments)]

    parsed_by_read: dict[str, list[tuple[str, int]]] = {}
    for label, expr, raw_seg in labeled_segments:
        if label in parsed_by_read:
            errors.append(f"OverrideCycles specifies '{label}:' more than once.")
            return expected_i1, expected_i2
        tokens = _parse_cycle_tokens(expr)
        if tokens is None:
            errors.append(
                f"OverrideCycles segment '{raw_seg}' has invalid cycle mask (expected tokens like Y151, I8, N2, U8)."
            )
            return expected_i1, expected_i2
        parsed_by_read[label] = tokens

    missing = [lbl for lbl in expected_reads if lbl not in parsed_by_read]
    extra = [lbl for lbl in parsed_by_read if lbl not in expected_reads]
    if missing:
        errors.append(f"OverrideCycles is missing active read(s): {', '.join(missing)}.")
    if extra:
        errors.append(f"OverrideCycles references read(s) with 0 cycles in [Reads]: {', '.join(extra)}.")

    for label, expected_total in expected_reads.items():
        tokens = parsed_by_read.get(label)
        if not tokens:
            continue
        actual_total = sum(cnt for _, cnt in tokens)
        if actual_total != expected_total:
            errors.append(
                f"OverrideCycles {label} sums to {actual_total} cycles, but [Reads] sets {label} to {expected_total}."
            )
        if label in ("R1", "R2") and any(kind == "I" for kind, _ in tokens):
            errors.append(f"OverrideCycles {label} cannot use 'I' (index) mask on a template read.")
        if label in ("I1", "I2") and any(kind == "Y" for kind, _ in tokens):
            errors.append(f"OverrideCycles {label} cannot use 'Y' (read) mask on an index read.")

    if "I1" in parsed_by_read:
        expected_i1 = sum(cnt for kind, cnt in parsed_by_read["I1"] if kind == "I")
    if "I2" in parsed_by_read:
        expected_i2 = sum(cnt for kind, cnt in parsed_by_read["I2"] if kind == "I")

    return expected_i1, expected_i2


@dataclass
class ColorBalanceReport:
    """MiSeq i100 XLEAP-SBS 2-channel (blue/green) color-balance evaluation."""

    critical: list[str] = field(default_factory=list)
    advisory: list[str] = field(default_factory=list)
    dark_cycles: dict[str, list[int]] = field(default_factory=dict)
    single_ch_cycles: dict[str, list[int]] = field(default_factory=dict)
    gg_start_reads: list[str] = field(default_factory=list)

    @property
    def status(self) -> str:
        if self.critical:
            return "fail"
        if self.advisory:
            return "suboptimal"
        return "optimal"

    @property
    def issues(self) -> list[str]:
        return [*self.critical, *self.advisory]

    @property
    def meets_minimum(self) -> bool:
        return not self.critical

    def compact_summary(self) -> str:
        """Return a concise single-line summary for the plate action bar."""
        if self.status == "optimal":
            return "2-ch optimal"
        if self.status == "fail":
            bits: list[str] = []
            if self.gg_start_reads:
                bits.append(f"GG start ({'/'.join(self.gg_start_reads)})")
            for key in ("i7", "i5"):
                if self.dark_cycles.get(key):
                    bits.append(f"{key} c{','.join(map(str, self.dark_cycles[key]))}")
            return "Dark cycle(s): " + " · ".join(bits)
        bits = [
            f"{key} c{','.join(map(str, self.single_ch_cycles[key]))}"
            for key in ("i7", "i5")
            if self.single_ch_cycles.get(key)
        ]
        return "Valid (1-ch at " + ", ".join(bits) + ")"


def _cycle_channel_masks(seqs: list[str]) -> list[int]:
    """Compute per-cycle 2-channel signal bitmasks (1=blue, 2=green, 3=both, 0=dark)."""
    if not seqs:
        return []
    seq_len = min(len(s) for s in seqs)
    masks = [0] * seq_len
    for seq in seqs:
        for pos in range(seq_len):
            masks[pos] |= _BASE_CHANNEL_MASK.get(seq[pos], 0)
    return masks


def evaluate_two_channel_balance(
    i7_sequences: list[str],
    i5_sequences: list[str] | None = None,
) -> ColorBalanceReport:
    """Evaluate 2-channel XLEAP-SBS (blue/green) index color balance for any pool size."""
    critical: list[str] = []
    advisory: list[str] = []
    dark_by_read: dict[str, list[int]] = {}
    single_by_read: dict[str, list[int]] = {}
    gg_reads: list[str] = []

    groups: list[tuple[str, str, list[str]]] = [
        ("i7", "Index / i7", [s.strip().upper() for s in i7_sequences if s.strip()])
    ]
    if i5_sequences:
        valid_i5 = [s.strip().upper() for s in i5_sequences if s.strip()]
        if valid_i5:
            groups.append(("i5", "Index2 / i5", valid_i5))

    for short_key, label, seqs in groups:
        if not seqs:
            continue
        masks = _cycle_channel_masks(seqs)
        dark = [i + 1 for i, m in enumerate(masks) if m == 0]
        no_blue = [i + 1 for i, m in enumerate(masks) if m == 2]
        no_green = [i + 1 for i, m in enumerate(masks) if m == 1]

        dark_by_read[short_key] = dark
        single_by_read[short_key] = sorted(no_blue + no_green)

        if 1 in dark and 2 in dark:
            gg_reads.append(short_key)
            critical.append(
                f"{label}: cycles 1 & 2 are both all-'G' (2 consecutive dark cycles at start — "
                "high risk of cluster registration failure)."
            )
            other_dark = [c for c in dark if c not in (1, 2)]
            if other_dark:
                critical.append(
                    f"{label}: cycle(s) {', '.join(map(str, other_dark))} are all-'G' "
                    "(dark cycle — no signal in blue or green channel)."
                )
        elif dark:
            critical.append(
                f"{label}: cycle(s) {', '.join(map(str, dark))} are all-'G' "
                "(dark cycle — no signal in blue or green channel)."
            )

        if no_blue:
            advisory.append(
                f"{label}: cycle(s) {', '.join(map(str, no_blue))} have green signal only "
                "(no A or C for blue channel; both channels preferred)."
            )
        if no_green:
            advisory.append(
                f"{label}: cycle(s) {', '.join(map(str, no_green))} have blue signal only "
                "(no A or T for green channel; both channels preferred)."
            )

    return ColorBalanceReport(
        critical=critical,
        advisory=advisory,
        dark_cycles=dark_by_read,
        single_ch_cycles=single_by_read,
        gg_start_reads=gg_reads,
    )


@dataclass(frozen=True)
class NextWellSuggestions:
    """Unselected candidate wells that improve the current pool's 2-channel balance."""

    optimal_wells: set[str] = field(default_factory=set)
    valid_min_wells: set[str] = field(default_factory=set)


def _masks_status(i7_masks: list[int], i5_masks: list[int]) -> str:
    combined = i7_masks + i5_masks
    if any(m == 0 for m in combined):
        return "fail"
    if any(m != 3 for m in combined):
        return "suboptimal"
    return "optimal"


def find_compatible_next_wells(
    selected_wells: list[str],
    well_sequences: dict[str, tuple[str, str]],
    *,
    max_guided_plex: int = 8,
) -> NextWellSuggestions:
    """Identify unselected wells that achieve optimal or minimum-valid 2-channel balance."""
    if not selected_wells or len(selected_wells) >= max_guided_plex:
        return NextWellSuggestions()

    sel_set = set(selected_wells)
    cur_i7 = [well_sequences[w][0].strip().upper() for w in selected_wells if w in well_sequences]
    cur_i5 = [
        well_sequences[w][1].strip().upper()
        for w in selected_wells
        if w in well_sequences and well_sequences[w][1].strip()
    ]
    base_i7 = _cycle_channel_masks(cur_i7)
    base_i5 = _cycle_channel_masks(cur_i5)
    cur_status = _masks_status(base_i7, base_i5)
    if cur_status == "optimal":
        return NextWellSuggestions()

    optimal_wells: set[str] = set()
    valid_min_wells: set[str] = set()

    for well_id, (raw_i7, raw_i5) in well_sequences.items():
        if well_id in sel_set:
            continue
        i7 = raw_i7.strip().upper()
        i5 = raw_i5.strip().upper()
        cand_i7 = [m | _BASE_CHANNEL_MASK.get(c, 0) for m, c in zip(base_i7, i7)]
        cand_i5 = [m | _BASE_CHANNEL_MASK.get(c, 0) for m, c in zip(base_i5, i5)] if base_i5 and i5 else []
        cand_status = _masks_status(cand_i7, cand_i5)
        if cand_status == "optimal":
            optimal_wells.add(well_id)
        elif cur_status == "fail" and cand_status == "suboptimal":
            valid_min_wells.add(well_id)

    remaining_count = len(well_sequences) - len(sel_set)
    if remaining_count > 0 and len(optimal_wells) == remaining_count:
        return NextWellSuggestions()

    return NextWellSuggestions(optimal_wells=optimal_wells, valid_min_wells=valid_min_wells)


def _hamming(a: str, b: str) -> int:
    return sum(c1 != c2 for c1, c2 in zip(a, b))


def validate_sample_sheet(
    settings: RunSettings,
    records: list[SampleRecord],
    *,
    plate_index2_orientation: str = "Forward",
) -> ValidationResult:
    """Validate RunSettings and SampleRecords against MiSeq i100 Series v2 / BCL Convert rules."""
    errors: list[str] = []
    warnings: list[str] = []

    # 1. Header / RunName
    run_name = settings.run_name.strip()
    if not run_name:
        errors.append("RunName is required (e.g. Run_195).")
    else:
        if len(run_name) > 255:
            errors.append(f"RunName exceeds 255 characters ({len(run_name)}).")
        if not _RUN_NAME_RE.match(run_name):
            errors.append(
                "RunName must start with a letter, digit, '-' or '_' and contain only letters, digits, '.', '_', '-', or spaces."
            )
        if " " in run_name:
            warnings.append("RunName contains spaces; underscores ('_') or hyphens ('-') are recommended.")

    if not settings.software_version.strip():
        errors.append("SoftwareVersion in [BCLConvert_Settings] cannot be empty.")

    # 2. Read & index cycles
    if settings.read1_cycles < 1:
        errors.append("Read1Cycles must be at least 1.")
    if settings.read2_cycles < 0:
        errors.append("Read2Cycles cannot be negative.")
    if settings.index1_cycles < 1:
        errors.append("Index1Cycles must be at least 1.")
    if settings.index2_cycles < 0:
        errors.append("Index2Cycles cannot be negative.")

    # 3. Adapters
    if settings.adapter_read1.strip() and not _ADAPTER_RE.match(settings.adapter_read1.strip().upper()):
        errors.append("AdapterRead1 contains invalid characters (only A/C/G/T, optionally joined by '+').")
    if settings.read2_cycles > 0 and settings.adapter_read2.strip():
        if not _ADAPTER_RE.match(settings.adapter_read2.strip().upper()):
            errors.append("AdapterRead2 contains invalid characters (only A/C/G/T, optionally joined by '+').")

    # 4. OverrideCycles
    expected_i1, expected_i2 = _validate_override_cycles(settings, errors)

    # 5. Orientation advisory
    if settings.index_orientation == "ReverseComplement":
        warnings.append(
            "IndexOrientation is set to ReverseComplement — Index2 sequences in [BCLConvert_Data] "
            "are automatically reverse-complemented relative to the Forward plate. "
            "(MiSeq i100 Index-First runs normally use Forward.)"
        )

    # 6. Sample records
    if not records:
        errors.append("At least one well/sample must be selected.")
        return ValidationResult(errors=errors, warnings=warnings)

    seen_ids_lower: dict[str, str] = {}
    seen_index_pairs: dict[tuple[str, str], str] = {}
    long_id_wells: list[str] = []
    output_i7s: list[str] = []
    output_i5s: list[str] = []
    resolved_seqs: list[tuple[str, str, str]] = []

    use_index2 = settings.index2_cycles > 0 and expected_i2 > 0

    for rec in records:
        sid = rec.sample_id.strip()
        if not sid:
            errors.append(f"Well {rec.well}: Sample_ID is empty.")
        else:
            if not _SAMPLE_ID_RE.match(sid):
                errors.append(
                    f"Well {rec.well} ('{sid}'): Sample_ID may only contain letters, digits, '-' and '_' (no spaces or special characters)."
                )
            elif sid.endswith(("-", "_")):
                errors.append(f"Well {rec.well} ('{sid}'): Sample_ID cannot end with '-' or '_'.")
            if len(sid) > 100:
                errors.append(f"Well {rec.well} ('{sid}'): Sample_ID exceeds 100 characters.")
            elif len(sid) > 40:
                long_id_wells.append(f"{rec.well} ({len(sid)} chars)")

            sid_lower = sid.lower()
            if sid_lower in seen_ids_lower:
                errors.append(
                    f"Duplicate Sample_ID '{sid}' (wells {seen_ids_lower[sid_lower]} and {rec.well})."
                )
            else:
                seen_ids_lower[sid_lower] = rec.well

        i7 = rec.index.strip().upper()
        if expected_i1 > 0:
            if not i7 or not DNA_RE.match(i7):
                errors.append(f"Well {rec.well}: invalid Index (i7) sequence '{i7}'.")
            elif len(i7) != expected_i1:
                errors.append(f"Well {rec.well}: Index (i7) length is {len(i7)} bp, expected {expected_i1} bp.")
            else:
                output_i7s.append(i7)

        i5_out = ""
        if use_index2:
            i5_out = resolve_index2_for_output(
                rec.index2,
                plate_orientation=plate_index2_orientation,
                target_orientation=settings.index_orientation,
            )
            if not i5_out or not DNA_RE.match(i5_out):
                errors.append(f"Well {rec.well}: missing or invalid Index2 (i5) sequence '{i5_out}'.")
            elif len(i5_out) != expected_i2:
                errors.append(f"Well {rec.well}: Index2 (i5) length is {len(i5_out)} bp, expected {expected_i2} bp.")
            else:
                output_i5s.append(i5_out)

        resolved_seqs.append((rec.well, i7, i5_out))
        if i7:
            pair = (i7, i5_out)
            if pair in seen_index_pairs:
                errors.append(
                    f"Duplicate index combination ({i7}"
                    + (f" / {i5_out}" if i5_out else "")
                    + f") in wells {seen_index_pairs[pair]} and {rec.well}."
                )
            else:
                seen_index_pairs[pair] = rec.well

    if long_id_wells:
        warnings.append(
            "Sample_IDs longer than 40 characters may be rejected on older MiSeq/LRM workflows: "
            + ", ".join(long_id_wells[:5])
            + ("…" if len(long_id_wells) > 5 else "")
        )

    # 7. Index collision proximity check (Hamming distance <= 1 on all active indices)
    if len(resolved_seqs) >= 2 and not errors:
        close_pairs: list[str] = []
        for idx_a, (wa, i7a, i5a) in enumerate(resolved_seqs):
            for wb, i7b, i5b in resolved_seqs[idx_a + 1 :]:
                d7 = _hamming(i7a, i7b) if len(i7a) == len(i7b) else 99
                if use_index2:
                    d5 = _hamming(i5a, i5b) if len(i5a) == len(i5b) else 99
                    if d7 <= 1 and d5 <= 1:
                        close_pairs.append(f"{wa}/{wb}")
                elif d7 <= 1:
                    close_pairs.append(f"{wa}/{wb}")
        if close_pairs:
            warnings.append(
                "Potential barcode collision (Hamming distance ≤ 1 with default 1-mismatch demultiplexing): "
                + ", ".join(close_pairs[:5])
                + ("…" if len(close_pairs) > 5 else "")
            )

    # 8. 2-channel XLEAP-SBS color balance check (handles both i7 & i5 natively)
    balance = evaluate_two_channel_balance(output_i7s, output_i5s if use_index2 else None)
    warnings.extend(f"2-channel critical ({msg})" for msg in balance.critical)
    warnings.extend(f"2-channel balance ({msg})" for msg in balance.advisory)

    return ValidationResult(errors=errors, warnings=warnings)
