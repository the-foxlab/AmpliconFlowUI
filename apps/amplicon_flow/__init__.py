"""AmpliconFlow application entrypoint."""

from __future__ import annotations

from typing import Sequence

from WorkflowHub.apps.amplicon_flow.core.paths import configure_paths
from WorkflowHub.apps.amplicon_flow.core.results import ensure_static_results_link


def configure_app(argv: Sequence[str] | None = None) -> None:
    """Configure workspace paths and static results symlink at UI startup."""
    configure_paths(argv)
    ensure_static_results_link()


def render_app() -> None:
    """Render the AmpliconFlow application (static left rail + active view)."""
    from WorkflowHub.apps.amplicon_flow.views.monitor import render_monitor_page
    from WorkflowHub.apps.amplicon_flow.views.new_run import render_new_run_page
    from WorkflowHub.apps.amplicon_flow.views.reports import render_reports_page
    from WorkflowHub.apps.amplicon_flow.views.settings import render_settings_page
    from WorkflowHub.apps.amplicon_flow.views.sidebar import render_sidebar

    pages = {
        "New Run": render_new_run_page,
        "Monitor": render_monitor_page,
        "Reports": render_reports_page,
        "Settings": render_settings_page,
    }
    page = render_sidebar()
    renderer = pages.get(page, render_new_run_page)
    renderer()
