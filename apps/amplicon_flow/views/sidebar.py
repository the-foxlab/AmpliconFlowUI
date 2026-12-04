"""Static left navigation rail for AmpliconFlow."""

from __future__ import annotations

import streamlit as st

from WorkflowHub.common.ui import NavItem, render_app_sidebar

NAV_TILES: tuple[NavItem, ...] = (
    NavItem("New Run", "New Run", ":material/add_circle:", slug="new_run"),
    NavItem("Monitor", "Monitor", ":material/monitoring:", slug="monitor"),
    NavItem("Reports", "Reports", ":material/assessment:", slug="reports"),
    NavItem("Settings", "Settings", ":material/tune:", slug="settings"),
)


def _persist_new_run_edits() -> None:
    """Preserve unsaved manual sample-table edits when leaving New Run."""
    if st.session_state.get("af_nav_page") == "New Run":
        edited = st.session_state.get("af_latest_edited_df")
        if edited is not None and not edited.empty:
            st.session_state["af_sample_df"] = edited.copy()


def _select_page(label: str) -> None:
    if st.session_state.get("af_nav_page") != label:
        _persist_new_run_edits()
        st.session_state["af_nav_page"] = label


def _go_home() -> None:
    _persist_new_run_edits()
    st.session_state["active_app"] = None


def render_sidebar() -> str:
    """Render the static left navigation rail and return the active page name."""
    if "af_redirect_page" in st.session_state:
        st.session_state["af_nav_page"] = st.session_state.pop("af_redirect_page")
    else:
        st.session_state.setdefault("af_nav_page", "New Run")

    render_app_sidebar(
        title="AmpliconFlow",
        subtitle="CVG Workflow",
        icon_name="amplicon",
        section_label="Workspace",
        items=NAV_TILES,
        active_id=st.session_state["af_nav_page"],
        on_select=_select_page,
        on_home=_go_home,
    )
    return st.session_state["af_nav_page"]
