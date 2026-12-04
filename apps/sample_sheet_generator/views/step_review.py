"""Step 4: Final validation report, plain-text Sample Sheet preview, and browser download."""

from __future__ import annotations

import streamlit as st

from WorkflowHub.apps.sample_sheet_generator.core.generator import (
    RunSettings,
    generate_sample_sheet_csv,
)
from WorkflowHub.apps.sample_sheet_generator.core.plates import IndexPlate
from WorkflowHub.apps.sample_sheet_generator.core.validation import validate_sample_sheet
from WorkflowHub.apps.sample_sheet_generator.views.state import (
    build_sample_records,
    navigate_to,
)


def render_step_review(active_plate: IndexPlate) -> None:
    """Render Step 4 (Validation summary, plain-text Sample Sheet preview, and Download)."""
    settings: RunSettings = st.session_state["ssg_settings"]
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

    st.title("Review & Download")
    st.markdown(
        '<div class="page-subtitle">'
        "Inspect the generated Illumina MiSeq i100 Series v2 sample sheet in plain text before downloading."
        "</div>",
        unsafe_allow_html=True,
    )

    # Compact summary metrics
    m1, m2, m3, m4 = st.columns(4)
    with m1:
        st.metric("Samples", len(records))
    with m2:
        read_str = (
            f"{settings.read1_cycles} / {settings.read2_cycles}"
            if settings.read2_cycles > 0
            else f"{settings.read1_cycles} (SR)"
        )
        st.metric("Read Cycles", read_str)
    with m3:
        idx_str = (
            f"{settings.index1_cycles} / {settings.index2_cycles}"
            if settings.index2_cycles > 0
            else f"{settings.index1_cycles} (Single)"
        )
        st.metric("Index Cycles", idx_str)
    with m4:
        st.metric("Orientation", settings.index_orientation)

    # Validation panel
    with st.container(border=True):
        st.markdown('<div class="step-label">Validation</div>', unsafe_allow_html=True)
        if validation.errors:
            st.error(
                f"**{len(validation.errors)} blocking error(s) found — download disabled until resolved:**\n\n"
                + "\n".join(f"- {err}" for err in validation.errors)
            )
            fix_c1, fix_c2, _ = st.columns([1.2, 1.2, 2.0])
            with fix_c1:
                st.button(
                    "Fix Sample Names",
                    key="ssg_rev_fix_samples",
                    width="stretch",
                    on_click=navigate_to,
                    args=("samples",),
                )
            with fix_c2:
                st.button(
                    "Fix Run Options",
                    key="ssg_rev_fix_options",
                    width="stretch",
                    on_click=navigate_to,
                    args=("options",),
                )
        else:
            st.success("All Illumina MiSeq i100 Series Sample Sheet v2 checks passed.")

        if validation.warnings:
            st.warning(
                "**Advisory warning(s) (non-blocking):**\n\n"
                + "\n".join(f"- {warn}" for warn in validation.warnings)
            )

    # Plain-text preview
    with st.container(border=True):
        hdr_l, hdr_r = st.columns([2.6, 1.4], vertical_alignment="center")
        with hdr_l:
            st.markdown('<div class="step-label">Plain Text Preview</div>', unsafe_allow_html=True)
            st.markdown("#### `SampleSheet.csv`")
        with hdr_r:
            st.download_button(
                "Download SampleSheet.csv",
                data=csv_text,
                file_name="SampleSheet.csv",
                mime="text/csv",
                type="primary",
                icon=":material/download:",
                width="stretch",
                disabled=not validation.is_valid,
                key="ssg_review_download_top",
            )

        st.code(csv_text, language="text")

    # Bottom navigation
    nav_l, _, nav_r = st.columns([1.3, 1.9, 1.6])
    with nav_l:
        st.button(
            "← Back to Run Options",
            key="ssg_step4_back",
            width="stretch",
            on_click=navigate_to,
            args=("options",),
        )
    with nav_r:
        st.download_button(
            "Download SampleSheet.csv",
            data=csv_text,
            file_name="SampleSheet.csv",
            mime="text/csv",
            type="primary",
            icon=":material/download:",
            width="stretch",
            disabled=not validation.is_valid,
            key="ssg_review_download_bottom",
        )
