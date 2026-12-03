"""Static left navigation rail for AmpliconFlow."""

from __future__ import annotations

import streamlit as st

from WorkflowHub.common.assets import load_svg_icon

NAV_TILES: list[tuple[str, str, str]] = [
    ("New Run", ":material/add_circle:", "new_run"),
    ("Monitor", ":material/monitoring:", "monitor"),
    ("Reports", ":material/assessment:", "reports"),
    ("Settings", ":material/tune:", "settings"),
]


def _persist_new_run_edits() -> None:
    """Preserve unsaved manual sample-table edits when leaving New Run."""
    if st.session_state.get("nav_page") == "New Run":
        edited = st.session_state.get("latest_edited_df")
        if edited is not None and not edited.empty:
            st.session_state["sample_df"] = edited.copy()


def _select_page(label: str) -> None:
    """Callback run before script re-execution so navigation happens in one render pass."""
    if st.session_state.get("nav_page") != label:
        _persist_new_run_edits()
        st.session_state["nav_page"] = label


def _go_home() -> None:
    """Return to CVG Workflow Hub in a single render pass."""
    _persist_new_run_edits()
    st.session_state["active_app"] = None


def render_sidebar() -> str:
    """Render the static left navigation rail and return the active page name."""
    if "_redirect_page" in st.session_state:
        st.session_state["nav_page"] = st.session_state.pop("_redirect_page")
    elif "nav_page" not in st.session_state:
        st.session_state["nav_page"] = "New Run"

    current_page: str = st.session_state["nav_page"]

    with st.sidebar:
        st.button(
            "All Apps",
            key="nav_back_home",
            icon=":material/arrow_back:",
            use_container_width=True,
            on_click=_go_home,
        )

        st.markdown(
            f"""
            <div class="rail-brand">
              <div class="rail-brand-icon">{load_svg_icon("amplicon")}</div>
              <div class="rail-brand-text">
                <div class="rail-brand-title">AmpliconFlow</div>
                <div class="rail-brand-sub">CVG Workflow</div>
              </div>
            </div>
            <div class="rail-divider"></div>
            <div class="rail-section-label">Workspace</div>
            """,
            unsafe_allow_html=True,
        )

        for label, icon, slug in NAV_TILES:
            is_active = current_page == label
            st.button(
                label,
                key=f"nav_tile_{slug}",
                icon=icon,
                type="primary" if is_active else "secondary",
                use_container_width=True,
                on_click=_select_page,
                args=(label,),
            )

    return st.session_state["nav_page"]
