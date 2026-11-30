"""Configuration schema and comment-preserving atomic config.yaml I/O."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from workflow_ui.core.paths import CONFIG_REL, WORKSPACE_ROOT

# Structured metadata for every parameter in input/configs/amplicon_flow/config.yaml.
# Any additional keys present in config.yaml are also exposed automatically in Settings.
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


def read_config_yaml(config_path: Path = WORKSPACE_ROOT / CONFIG_REL) -> dict[str, Any]:
    """Read top-level key-value pairs from config.yaml."""
    import yaml

    with config_path.open("r", encoding="utf-8") as handle:
        return yaml.safe_load(handle) or {}


def update_config_yaml_in_place(
    updates: dict[str, Any],
    config_path: Path = WORKSPACE_ROOT / CONFIG_REL,
) -> None:
    """Atomically update top-level keys in config.yaml while preserving comments and layout."""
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
            comment = ""
            m_comment = re.search(r"(\s+#.*)$", line.rstrip("\r\n"))
            if m_comment:
                comment = m_comment.group(1)
            val_str = _format_val(remaining.pop(matched_key))
            eol = "\n" if line.endswith("\n") else ""
            new_lines.append(f"{matched_key}: {val_str}{comment}{eol}")
        else:
            new_lines.append(line)

    for key, val in remaining.items():
        if new_lines and not new_lines[-1].endswith("\n"):
            new_lines[-1] += "\n"
        new_lines.append(f"{key}: {_format_val(val)}\n")

    tmp_path = config_path.with_suffix(".yaml.tmp")
    tmp_path.write_text("".join(new_lines), encoding="utf-8")
    tmp_path.replace(config_path)
