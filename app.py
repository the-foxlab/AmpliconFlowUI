"""Streamlit entrypoint for the CVG_Amplicon_Flow launcher UI."""

from __future__ import annotations

import sys
from pathlib import Path

import streamlit as st

# Ensure workspace root is importable regardless of launch working directory.
_WORKSPACE_ROOT = Path(__file__).resolve().parent.parent
if str(_WORKSPACE_ROOT) not in sys.path:
    sys.path.insert(0, str(_WORKSPACE_ROOT))

from workflow_ui.core.paths import configure_paths
from workflow_ui.core.results import ensure_static_results_link

configure_paths(sys.argv[1:])
ensure_static_results_link()

from workflow_ui.views.common import load_styles
from workflow_ui.views.monitor import render_monitor_page
from workflow_ui.views.new_run import render_new_run_page
from workflow_ui.views.reports import render_reports_page
from workflow_ui.views.settings import render_settings_page
from workflow_ui.views.sidebar import render_sidebar

st.set_page_config(
    page_title="CVG Amplicon Flow",
    page_icon="🧬",
    layout="wide",
    initial_sidebar_state="expanded",
)

load_styles()

PAGES = {
    "New Run": render_new_run_page,
    "Monitor": render_monitor_page,
    "Reports": render_reports_page,
    "Settings": render_settings_page,
}


def main() -> None:
    page = render_sidebar()
    renderer = PAGES.get(page, render_new_run_page)
    renderer()


if __name__ == "__main__":
    main()
