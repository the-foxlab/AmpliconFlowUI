"""Streamlit entrypoint for CVG Workflow Hub (multi-app router)."""

from __future__ import annotations

import sys
from pathlib import Path

import streamlit as st

# Ensure workspace root is importable regardless of launch working directory.
_WORKSPACE_ROOT = Path(__file__).resolve().parent.parent
if str(_WORKSPACE_ROOT) not in sys.path:
    sys.path.insert(0, str(_WORKSPACE_ROOT))

from WorkflowHub.apps import amplicon_flow, sample_sheet_generator
from WorkflowHub.common.assets import load_styles
from WorkflowHub.common.home import render_home_page


@st.cache_resource
def _init_hub_apps(argv: tuple[str, ...]) -> bool:
    """Run one-time startup configuration for hub apps once per server process."""
    amplicon_flow.configure_app(argv)
    return True


_init_hub_apps(tuple(sys.argv[1:]))

st.set_page_config(
    page_title="CVG Workflow Hub",
    page_icon="🧬",
    layout="wide",
    initial_sidebar_state="expanded",
)

load_styles()

APPS = {
    "amplicon_flow": amplicon_flow.render_app,
    "sample_sheet_generator": sample_sheet_generator.render_app,
}


def main() -> None:
    active_app = st.session_state.get("active_app")
    renderer = APPS.get(active_app)
    if renderer is None:
        render_home_page()
        return
    renderer()


if __name__ == "__main__":
    main()
