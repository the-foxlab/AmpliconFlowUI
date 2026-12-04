"""Static left navigation rail for the Illumina Sample Sheet Generator."""

from __future__ import annotations

import html

import streamlit as st

from WorkflowHub.apps.sample_sheet_generator.core.plates import IndexPlate
from WorkflowHub.apps.sample_sheet_generator.views.state import (
    STEPS,
    get_ordered_selected_wells,
    navigate_to,
    persist_pending_sample_edits,
    reset_workflow,
)
from WorkflowHub.common.ui import render_app_sidebar


def _go_home() -> None:
    persist_pending_sample_edits()
    st.session_state["active_app"] = None


def render_sidebar(active_plate: IndexPlate) -> str:
    """Render the static left rail matching AmpliconFlow and return the active step id."""
    current_step: str = st.session_state.get("ssg_step", "plate")
    selected_wells = get_ordered_selected_wells(active_plate)
    names: dict[str, str] = st.session_state.get("ssg_sample_names", {})
    named_count = sum(1 for w in selected_wells if str(names.get(w, "")).strip())
    total_wells = len(active_plate.wells)
    plate_short = html.escape(active_plate.catalog_number or active_plate.name)

    def _render_footer() -> None:
        st.markdown(
            f"""
            <div class="rail-divider"></div>
            <div class="rail-section-label">Current Draft</div>
            <div class="ssg-rail-summary">
              <div class="ssg-rail-row">
                <span class="ssg-rail-k">Plate</span>
                <span class="ssg-rail-v" title="{html.escape(active_plate.name)}">{plate_short}</span>
              </div>
              <div class="ssg-rail-row">
                <span class="ssg-rail-k">Wells</span>
                <span class="ssg-rail-v">{len(selected_wells)} / {total_wells}</span>
              </div>
              <div class="ssg-rail-row">
                <span class="ssg-rail-k">Named</span>
                <span class="ssg-rail-v">{named_count} / {len(selected_wells)}</span>
              </div>
            </div>
            """,
            unsafe_allow_html=True,
        )
        with st.popover("Reset Draft", icon=":material/restart_alt:", width="stretch"):
            st.caption("Clear selected wells, sample names, and reset run options to defaults?")
            st.button(
                "Confirm Reset",
                key="ssg_confirm_reset",
                type="primary",
                width="stretch",
                on_click=reset_workflow,
            )

    render_app_sidebar(
        title="Sample Sheet",
        subtitle="MiSeq i100 Series",
        icon_name="sample_sheet",
        section_label="Steps",
        items=STEPS,
        active_id=current_step,
        on_select=navigate_to,
        on_home=_go_home,
        footer=_render_footer,
    )
    return st.session_state.get("ssg_step", "plate")
