"""Sidebar navigation and live active-run status indicator."""

from __future__ import annotations

from pathlib import Path

import streamlit as st

from workflow_ui.core.runner import get_active_run, parse_snakemake_progress
from workflow_ui.views.common import NAV_ITEMS, format_elapsed, status_pill_html


def render_sidebar() -> str:
    if "_redirect_page" in st.session_state:
        st.session_state["nav_page"] = st.session_state.pop("_redirect_page")
    elif "nav_page" not in st.session_state:
        st.session_state["nav_page"] = "New Run"

    with st.sidebar:
        st.markdown("### 🧬 CVG Amplicon Flow")
        st.caption("Amplicon sequencing launcher")

        st.markdown("")
        selected = st.radio(
            "Navigation",
            options=NAV_ITEMS,
            key="nav_page",
            label_visibility="collapsed",
        )

        # Preserve unsaved manual table edits whenever leaving New Run.
        prev_page = st.session_state.get("_prev_nav_page")
        if prev_page == "New Run" and selected != "New Run":
            if "latest_edited_df" in st.session_state and not st.session_state["latest_edited_df"].empty:
                st.session_state["sample_df"] = st.session_state["latest_edited_df"].copy()
        st.session_state["_prev_nav_page"] = selected

        st.divider()

        active = get_active_run()
        if active:
            status_str = str(active.get("status", "running"))
            prog = parse_snakemake_progress(Path(active["log_file"]))
            st.markdown(status_pill_html(status_str), unsafe_allow_html=True)
            st.markdown(f"**{active.get('display_name', 'Run')}**")
            if prog["total_steps"] > 0:
                st.progress(min(100, prog["percent"]) / 100.0)
                st.caption(
                    f"{prog['completed_steps']}/{prog['total_steps']} steps · "
                    f"{format_elapsed(active.get('started_at'))}"
                )
            else:
                st.caption(f"Starting… · {format_elapsed(active.get('started_at'))}")
        else:
            st.markdown(status_pill_html("idle"), unsafe_allow_html=True)
            st.caption("No active run")

        st.divider()
        if st.button("Refresh files", use_container_width=True):
            st.rerun()

    return st.session_state["nav_page"]
