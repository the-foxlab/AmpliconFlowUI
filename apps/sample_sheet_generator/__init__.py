"""Illumina MiSeq i100 Series Sample Sheet Generator app entrypoint."""

from __future__ import annotations

from WorkflowHub.apps.sample_sheet_generator.core.plates import discover_plates
from WorkflowHub.apps.sample_sheet_generator.views.sidebar import render_sidebar
from WorkflowHub.apps.sample_sheet_generator.views.state import init_state
from WorkflowHub.apps.sample_sheet_generator.views.step_options import render_step_options
from WorkflowHub.apps.sample_sheet_generator.views.step_plate import render_step_plate
from WorkflowHub.apps.sample_sheet_generator.views.step_review import render_step_review
from WorkflowHub.apps.sample_sheet_generator.views.step_samples import render_step_samples


def render_app() -> None:
    """Render the Illumina Sample Sheet Generator wizard inside CVG Workflow Hub."""
    plates = discover_plates()
    active_plate = init_state(plates)
    step = render_sidebar(active_plate)

    if step == "plate":
        render_step_plate(plates, active_plate)
    elif step == "samples":
        render_step_samples(active_plate)
    elif step == "options":
        render_step_options(active_plate)
    else:
        render_step_review(active_plate)
