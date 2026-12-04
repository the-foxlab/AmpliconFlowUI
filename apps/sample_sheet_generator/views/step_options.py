"""Step 3: Required/primary run options and collapsible optional/advanced MiSeq i100+ settings."""

from __future__ import annotations

import html

import streamlit as st

from WorkflowHub.apps.sample_sheet_generator.core.generator import (
    ANALYSIS_LOCATIONS,
    COMPRESSION_FORMATS,
    CYCLE_KIT_PRESETS,
    INDEX_ORIENTATIONS,
    INSTRUMENT_PLATFORMS,
    RunSettings,
    compute_override_cycles,
    detect_cycle_preset,
    generate_sample_sheet_csv,
)
from WorkflowHub.apps.sample_sheet_generator.core.plates import IndexPlate
from WorkflowHub.apps.sample_sheet_generator.core.validation import validate_sample_sheet
from WorkflowHub.apps.sample_sheet_generator.views.state import (
    build_sample_records,
    navigate_to,
)


def render_step_options(active_plate: IndexPlate) -> None:
    """Render Step 3 (Primary run parameters + collapsible optional MiSeq i100+ settings)."""
    settings: RunSettings = st.session_state["ssg_settings"]

    st.title("Run Options & BCL Convert Settings")
    st.markdown(
        '<div class="page-subtitle">'
        "Verify the run name and sequencing cycles below. Advanced MiSeq i100 Series defaults are prefilled."
        "</div>",
        unsafe_allow_html=True,
    )

    # Card 1: Primary / Always-Checked Settings
    with st.container(border=True):
        st.markdown('<div class="step-label">Required · Always Verify</div>', unsafe_allow_html=True)
        st.markdown("#### Run Identity & Sequencing Cycles")

        top_l, top_r = st.columns([1.8, 2.2], vertical_alignment="bottom")
        with top_l:
            run_name = st.text_input(
                "RunName *",
                value=settings.run_name,
                placeholder="e.g. Run_195",
                help="Stored in [Header] -> RunName. Avoid spaces or special punctuation.",
                key="ssg_opt_run_name",
            )
            settings.run_name = run_name

        with top_r:
            preset_names = list(CYCLE_KIT_PRESETS.keys())
            detected_preset = detect_cycle_preset(settings.read1_cycles, settings.read2_cycles)

            def _on_preset_change() -> None:
                selected = st.session_state.get("ssg_opt_cycle_preset")
                pair = CYCLE_KIT_PRESETS.get(selected)
                if pair is not None:
                    st.session_state["ssg_settings"].read1_cycles = pair[0]
                    st.session_state["ssg_settings"].read2_cycles = pair[1]

            st.session_state["ssg_opt_cycle_preset"] = detected_preset
            st.selectbox(
                "MiSeq i100 cycle kit preset",
                options=preset_names,
                help="Quickly sets Read1Cycles and Read2Cycles for common MiSeq i100 reagent kits.",
                key="ssg_opt_cycle_preset",
                on_change=_on_preset_change,
            )

        c1, c2, c3, c4 = st.columns(4)
        with c1:
            settings.read1_cycles = int(
                st.number_input(
                    "Read1Cycles",
                    min_value=1,
                    max_value=1000,
                    value=int(settings.read1_cycles),
                    step=1,
                    help="Number of sequencing cycles for Read 1 (e.g. 151 for 300-cycle kit, 301 for 600-cycle kit).",
                )
            )
        with c2:
            settings.read2_cycles = int(
                st.number_input(
                    "Read2Cycles",
                    min_value=0,
                    max_value=1000,
                    value=int(settings.read2_cycles),
                    step=1,
                    help="Number of sequencing cycles for Read 2 (set 0 for single-read runs).",
                )
            )
        with c3:
            settings.index1_cycles = int(
                st.number_input(
                    "Index1Cycles (i7)",
                    min_value=1,
                    max_value=32,
                    value=int(settings.index1_cycles),
                    step=1,
                    help=f"Prefilled from plate ({active_plate.index1_cycles} bp).",
                )
            )
        with c4:
            settings.index2_cycles = int(
                st.number_input(
                    "Index2Cycles (i5)",
                    min_value=0,
                    max_value=32,
                    value=int(settings.index2_cycles),
                    step=1,
                    help=f"Prefilled from plate ({active_plate.index2_cycles} bp). Set 0 for single-index.",
                )
            )

        auto_override = compute_override_cycles(
            settings.read1_cycles,
            settings.read2_cycles,
            settings.index1_cycles,
            settings.index2_cycles,
        )
        effective_override = settings.effective_override_cycles
        mode_badge = "Manual" if settings.override_cycles_manual else "Auto-synced"
        st.markdown(
            f'<div class="ssg-override-preview">'
            f'<span class="ssg-override-label">OverrideCycles ({mode_badge}):</span> '
            f'<code>{html.escape(effective_override)}</code>'
            f"</div>",
            unsafe_allow_html=True,
        )

    # Card 2: Optional / Advanced Settings (collapsed by default)
    with st.expander("Optional / Advanced Settings (prefilled for MiSeq i100 Series)", expanded=False):
        st.markdown("**`[Header]` Settings**")
        h1, h2, h3, h4 = st.columns([0.8, 1.3, 1.2, 1.0])
        with h1:
            settings.file_format_version = int(
                st.number_input(
                    "FileFormatVersion",
                    min_value=2,
                    max_value=2,
                    value=int(settings.file_format_version),
                    help="Sample Sheet v2 is required for MiSeq i100 Series DRAGEN BCL Convert.",
                )
            )
        with h2:
            plat_options = list(INSTRUMENT_PLATFORMS)
            if settings.instrument_platform not in plat_options:
                plat_options.append(settings.instrument_platform)
            settings.instrument_platform = st.selectbox(
                "InstrumentPlatform",
                options=plat_options,
                index=plat_options.index(settings.instrument_platform),
            )
        with h3:
            settings.index_orientation = st.selectbox(
                "IndexOrientation",
                options=list(INDEX_ORIENTATIONS),
                index=INDEX_ORIENTATIONS.index(settings.index_orientation)
                if settings.index_orientation in INDEX_ORIENTATIONS
                else 0,
                help=(
                    "MiSeq i100 Index-First runs use Forward. Switching to ReverseComplement "
                    "automatically reverse-complements Index2 in [BCLConvert_Data]."
                ),
            )
        with h4:
            settings.analysis_location = st.selectbox(
                "AnalysisLocation",
                options=list(ANALYSIS_LOCATIONS),
                index=ANALYSIS_LOCATIONS.index(settings.analysis_location)
                if settings.analysis_location in ANALYSIS_LOCATIONS
                else 0,
            )

        if settings.index_orientation == "ReverseComplement":
            st.info(
                "Index2 sequences in `[BCLConvert_Data]` will be automatically reverse-complemented "
                "to match `IndexOrientation,ReverseComplement`."
            )

        st.divider()
        st.markdown("**`[BCLConvert_Settings]`**")

        b1, b2, b3, b4 = st.columns([1.0, 1.0, 1.0, 1.1], vertical_alignment="bottom")
        with b1:
            settings.software_version = st.text_input(
                "SoftwareVersion",
                value=settings.software_version,
                help="DRAGEN BCL Convert version installed on the MiSeq i100 instrument (e.g. 4.4.6).",
            )
        with b2:
            settings.fastq_compression_format = st.selectbox(
                "FastqCompressionFormat",
                options=list(COMPRESSION_FORMATS),
                index=COMPRESSION_FORMATS.index(settings.fastq_compression_format)
                if settings.fastq_compression_format in COMPRESSION_FORMATS
                else 0,
            )
        with b3:
            settings.no_lane_splitting = st.checkbox(
                "NoLaneSplitting",
                value=bool(settings.no_lane_splitting),
                help="Combine reads from all lanes into a single FASTQ pair per sample.",
            )
        with b4:
            settings.generate_fastqc_metrics = st.checkbox(
                "GenerateFastqcMetrics",
                value=bool(settings.generate_fastqc_metrics),
                help="Generate FastQC quality metrics during onboard DRAGEN demultiplexing.",
            )

        ad1_col, ad2_col, ad_rst_col = st.columns([2.0, 2.0, 0.9], vertical_alignment="bottom")
        with ad1_col:
            settings.adapter_read1 = st.text_input(
                "AdapterRead1 (from plate)",
                value=settings.adapter_read1,
                help="Prefilled from the selected index plate. Leave blank to disable R1 adapter trimming.",
            )
        with ad2_col:
            settings.adapter_read2 = st.text_input(
                "AdapterRead2 (from plate)",
                value=settings.adapter_read2,
                help="Prefilled from the selected index plate. Leave blank to disable R2 adapter trimming.",
            )
        with ad_rst_col:
            if st.button("Plate Defaults", key="ssg_reset_adapters", width="stretch"):
                settings.adapter_read1 = active_plate.adapter_read1
                settings.adapter_read2 = active_plate.adapter_read2
                st.rerun()

        st.divider()
        st.markdown("**`OverrideCycles`**")
        manual_override = st.checkbox(
            "Edit OverrideCycles manually (otherwise auto-updates when Read or Index cycles change)",
            value=bool(settings.override_cycles_manual),
            key="ssg_opt_manual_override_cb",
        )
        if manual_override and not settings.override_cycles_manual:
            # Seed manual box with current auto value on first enable.
            settings.override_cycles = auto_override
        settings.override_cycles_manual = manual_override

        if settings.override_cycles_manual:
            ov_col, ov_rst_col = st.columns([3.5, 1.0], vertical_alignment="bottom")
            with ov_col:
                settings.override_cycles = st.text_input(
                    "Manual OverrideCycles",
                    value=settings.override_cycles or auto_override,
                    placeholder=auto_override,
                    help="Example: R1:Y151;I1:I8;I2:I8;R2:Y151 or R1:Y301;I1:I10;I2:I10;R2:Y301",
                )
            with ov_rst_col:
                if st.button("Reset to Auto", key="ssg_reset_override_btn", width="stretch"):
                    settings.override_cycles_manual = False
                    settings.override_cycles = ""
                    st.session_state["ssg_opt_manual_override_cb"] = False
                    st.rerun()
        else:
            st.text_input(
                "Auto-computed OverrideCycles",
                value=auto_override,
                disabled=True,
                help="Automatically reflects Read1Cycles, Index1Cycles, Index2Cycles, and Read2Cycles.",
            )

    # Live Validation Summary + Review & Download Action Bar
    records = build_sample_records(active_plate)
    validation = validate_sample_sheet(
        settings,
        records,
        plate_index2_orientation=active_plate.index2_orientation,
    )
    csv_text = generate_sample_sheet_csv(
        settings,
        records,
        plate_index2_orientation=active_plate.index2_orientation,
    )

    if validation.errors:
        with st.container(border=True):
            st.error(
                f"**{len(validation.errors)} validation error(s)** must be resolved before downloading:\n\n"
                + "\n".join(f"- {e}" for e in validation.errors[:8])
                + (f"\n- …and {len(validation.errors) - 8} more (see Review)." if len(validation.errors) > 8 else "")
            )
    elif validation.warnings:
        st.warning(
            "**Advisory warning(s):**\n\n" + "\n".join(f"- {w}" for w in validation.warnings)
        )
    else:
        st.success(
            f"All MiSeq i100 Series v2 validation checks passed ({len(records)} sample(s) ready)."
        )

    act_back, _, act_review, act_dl = st.columns([1.3, 0.7, 1.35, 1.45])
    with act_back:
        st.button(
            "← Back to Samples",
            key="ssg_step3_back",
            width="stretch",
            on_click=navigate_to,
            args=("samples",),
        )
    with act_review:
        st.button(
            "Review Plain Text",
            key="ssg_step3_review",
            icon=":material/visibility:",
            width="stretch",
            on_click=navigate_to,
            args=("review",),
        )
    with act_dl:
        st.download_button(
            "Download SampleSheet.csv",
            data=csv_text,
            file_name="SampleSheet.csv",
            mime="text/csv",
            type="primary",
            icon=":material/download:",
            width="stretch",
            disabled=not validation.is_valid,
            key="ssg_step3_download",
        )
