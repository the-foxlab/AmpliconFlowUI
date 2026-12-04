"""Illumina MiSeq i100 Series Sample Sheet v2 generator and cycle helpers."""

from __future__ import annotations

from dataclasses import dataclass

from WorkflowHub.apps.sample_sheet_generator.core.plates import (
    DEFAULT_ADAPTER_READ1,
    DEFAULT_ADAPTER_READ2,
    INDEX_ORIENTATIONS,
)

_COMPLEMENT_TABLE = str.maketrans("ACGTacgt", "TGCAtgca")

CYCLE_KIT_PRESETS: dict[str, tuple[int, int] | None] = {
    "2 × 151 bp (300-cycle kit)": (151, 151),
    "2 × 301 bp (600-cycle kit)": (301, 301),
    "2 × 501 bp (1000-cycle kit)": (501, 501),
    "1 × 101 bp (100-cycle kit)": (101, 0),
    "Custom": None,
}

INSTRUMENT_PLATFORMS: tuple[str, ...] = (
    "MiSeqi100Series",
    "MiSeq",
    "NextSeq1k2k",
    "NovaSeqXSeries",
)

ANALYSIS_LOCATIONS: tuple[str, ...] = ("Local", "Cloud")
COMPRESSION_FORMATS: tuple[str, ...] = ("gzip", "dragen")

__all__ = [
    "ANALYSIS_LOCATIONS",
    "COMPRESSION_FORMATS",
    "CYCLE_KIT_PRESETS",
    "INDEX_ORIENTATIONS",
    "INSTRUMENT_PLATFORMS",
    "RunSettings",
    "SampleRecord",
    "compute_override_cycles",
    "detect_cycle_preset",
    "generate_sample_sheet_csv",
    "resolve_index2_for_output",
    "reverse_complement",
]


@dataclass
class RunSettings:
    """All header, read-cycle, and BCLConvert settings for a MiSeq i100 Series v2 sample sheet."""

    # Primary (always checked)
    run_name: str = ""
    read1_cycles: int = 151
    read2_cycles: int = 151
    index1_cycles: int = 8
    index2_cycles: int = 8

    # Optional / Advanced (prefilled defaults matching MiSeq i100 Plus DRAGEN BCL Convert)
    file_format_version: int = 2
    instrument_platform: str = "MiSeqi100Series"
    index_orientation: str = "Forward"
    analysis_location: str = "Local"
    software_version: str = "4.4.6"
    adapter_read1: str = DEFAULT_ADAPTER_READ1
    adapter_read2: str = DEFAULT_ADAPTER_READ2
    override_cycles_manual: bool = False
    override_cycles: str = ""
    fastq_compression_format: str = "gzip"
    no_lane_splitting: bool = True
    generate_fastqc_metrics: bool = True

    @property
    def effective_override_cycles(self) -> str:
        """Return manual OverrideCycles when enabled, otherwise auto-compute from cycle counts."""
        if self.override_cycles_manual:
            return self.override_cycles.strip()
        return compute_override_cycles(
            read1_cycles=self.read1_cycles,
            read2_cycles=self.read2_cycles,
            index1_cycles=self.index1_cycles,
            index2_cycles=self.index2_cycles,
        )


@dataclass(frozen=True)
class SampleRecord:
    """Single sample row aligned to a plate well."""

    well: str
    sample_id: str
    i7_name: str
    index: str
    i5_name: str = ""
    index2: str = ""


def reverse_complement(seq: str) -> str:
    """Return the DNA reverse complement of an ACGT sequence."""
    return seq.strip().upper().translate(_COMPLEMENT_TABLE)[::-1]


def resolve_index2_for_output(
    seq: str,
    plate_orientation: str = "Forward",
    target_orientation: str = "Forward",
) -> str:
    """Return Index2 in the target orientation, reverse-complementing if it differs from plate."""
    clean = seq.strip().upper()
    if not clean:
        return ""
    return clean if plate_orientation == target_orientation else reverse_complement(clean)


def compute_override_cycles(
    read1_cycles: int,
    read2_cycles: int,
    index1_cycles: int,
    index2_cycles: int,
) -> str:
    """Build an order-independent BCL Convert OverrideCycles string for MiSeq i100 Series."""
    parts: list[str] = []
    if read1_cycles > 0:
        parts.append(f"R1:Y{read1_cycles}")
    if index1_cycles > 0:
        parts.append(f"I1:I{index1_cycles}")
    if index2_cycles > 0:
        parts.append(f"I2:I{index2_cycles}")
    if read2_cycles > 0:
        parts.append(f"R2:Y{read2_cycles}")
    return ";".join(parts)


def detect_cycle_preset(read1_cycles: int, read2_cycles: int) -> str:
    """Return the matching MiSeq i100 cycle preset label or 'Custom'."""
    for label, pair in CYCLE_KIT_PRESETS.items():
        if pair == (read1_cycles, read2_cycles):
            return label
    return "Custom"


def generate_sample_sheet_csv(
    settings: RunSettings,
    records: list[SampleRecord],
    *,
    plate_index2_orientation: str = "Forward",
) -> str:
    """Render a complete Illumina MiSeq i100 Series Sample Sheet v2 CSV string."""
    lines: list[str] = [
        "[Header]",
        f"FileFormatVersion,{settings.file_format_version}",
        f"RunName,{settings.run_name.strip()}",
        f"InstrumentPlatform,{settings.instrument_platform.strip()}",
        f"IndexOrientation,{settings.index_orientation.strip()}",
        f"AnalysisLocation,{settings.analysis_location.strip()}",
        "",
        "[Reads]",
        f"Read1Cycles,{settings.read1_cycles}",
    ]
    if settings.read2_cycles > 0:
        lines.append(f"Read2Cycles,{settings.read2_cycles}")
    if settings.index1_cycles > 0:
        lines.append(f"Index1Cycles,{settings.index1_cycles}")
    if settings.index2_cycles > 0:
        lines.append(f"Index2Cycles,{settings.index2_cycles}")

    lines.extend(
        [
            "",
            "[BCLConvert_Settings]",
            f"SoftwareVersion,{settings.software_version.strip()}",
        ]
    )
    if settings.adapter_read1.strip():
        lines.append(f"AdapterRead1,{settings.adapter_read1.strip().upper()}")
    if settings.read2_cycles > 0 and settings.adapter_read2.strip():
        lines.append(f"AdapterRead2,{settings.adapter_read2.strip().upper()}")

    override = settings.effective_override_cycles
    if override:
        lines.append(f"OverrideCycles,{override}")

    lines.extend(
        [
            f"FastqCompressionFormat,{settings.fastq_compression_format.strip()}",
            f"NoLaneSplitting,{'true' if settings.no_lane_splitting else 'false'}",
            f"GenerateFastqcMetrics,{'true' if settings.generate_fastqc_metrics else 'false'}",
            "",
            "[BCLConvert_Data]",
        ]
    )

    use_index2 = settings.index2_cycles > 0 and any(r.index2.strip() for r in records)
    lines.append("Sample_ID,Index,Index2" if use_index2 else "Sample_ID,Index")
    for rec in records:
        i7 = rec.index.strip().upper()
        if use_index2:
            i5 = resolve_index2_for_output(
                rec.index2,
                plate_orientation=plate_index2_orientation,
                target_orientation=settings.index_orientation,
            )
            lines.append(f"{rec.sample_id.strip()},{i7},{i5}")
        else:
            lines.append(f"{rec.sample_id.strip()},{i7}")

    return "\n".join(lines) + "\n"
