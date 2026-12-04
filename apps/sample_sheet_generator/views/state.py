"""Shared session-state helpers for the Illumina Sample Sheet Generator."""

from __future__ import annotations

import streamlit as st

from WorkflowHub.apps.sample_sheet_generator.core.generator import RunSettings, SampleRecord
from WorkflowHub.apps.sample_sheet_generator.core.plates import (
    IndexPlate,
    discover_plates,
    sort_wells,
)

STEPS: tuple[tuple[str, str, str], ...] = (
    ("plate", "1. Plate & Wells", ":material/grid_on:"),
    ("samples", "2. Sample Names", ":material/table_rows:"),
    ("options", "3. Run Options", ":material/tune:"),
    ("review", "4. Finalize", ":material/description:"),
)


def init_state(plates: list[IndexPlate]) -> IndexPlate:
    """Ensure all ssg_* session keys exist and return the currently active IndexPlate."""
    if not plates:
        raise RuntimeError("No index plate definitions found in data/plates/.")

    plate_by_id = {p.id: p for p in plates}
    default_id = "neb_e6440_set1" if "neb_e6440_set1" in plate_by_id else plates[0].id

    if st.session_state.get("ssg_plate_id") not in plate_by_id:
        st.session_state["ssg_plate_id"] = default_id

    active_plate = plate_by_id[st.session_state["ssg_plate_id"]]

    if "ssg_step" not in st.session_state:
        st.session_state["ssg_step"] = "plate"
    if "ssg_selected_wells" not in st.session_state:
        st.session_state["ssg_selected_wells"] = set()
    if "ssg_sample_names" not in st.session_state:
        st.session_state["ssg_sample_names"] = {}
    if "ssg_samples_editor_ver" not in st.session_state:
        st.session_state["ssg_samples_editor_ver"] = 0

    if "ssg_settings" not in st.session_state or not isinstance(
        st.session_state["ssg_settings"], RunSettings
    ):
        st.session_state["ssg_settings"] = make_plate_default_settings(active_plate)
        st.session_state["ssg_settings_plate_id"] = active_plate.id
    elif st.session_state.get("ssg_settings_plate_id") != active_plate.id:
        apply_plate_defaults_to_settings(st.session_state["ssg_settings"], active_plate)
        st.session_state["ssg_settings_plate_id"] = active_plate.id

    valid_wells = set(active_plate.wells.keys())
    current_selected: set[str] = st.session_state["ssg_selected_wells"]
    if not current_selected.issubset(valid_wells):
        st.session_state["ssg_selected_wells"] = current_selected & valid_wells

    return active_plate


def make_plate_default_settings(plate: IndexPlate) -> RunSettings:
    """Create fresh MiSeq i100 Series RunSettings prefilled from an IndexPlate."""
    return RunSettings(
        run_name="",
        read1_cycles=151,
        read2_cycles=151,
        index1_cycles=plate.index1_cycles,
        index2_cycles=plate.index2_cycles,
        adapter_read1=plate.adapter_read1,
        adapter_read2=plate.adapter_read2,
        index_orientation="Forward",
    )


def apply_plate_defaults_to_settings(settings: RunSettings, plate: IndexPlate) -> None:
    """Update plate-dependent settings (index cycles & adapters) when switching plates."""
    settings.index1_cycles = plate.index1_cycles
    settings.index2_cycles = plate.index2_cycles
    settings.adapter_read1 = plate.adapter_read1
    settings.adapter_read2 = plate.adapter_read2


def get_ordered_selected_wells(plate: IndexPlate) -> list[str]:
    """Return currently selected wells sorted in standard column-wise plate order."""
    selected: set[str] = st.session_state.get("ssg_selected_wells", set())
    valid = [w for w in selected if w in plate.wells]
    return sort_wells(valid)


def build_sample_records(plate: IndexPlate) -> list[SampleRecord]:
    """Build ordered SampleRecord objects from current well selection & sample name map."""
    ordered = get_ordered_selected_wells(plate)
    names: dict[str, str] = st.session_state.get("ssg_sample_names", {})
    records: list[SampleRecord] = []
    for well_id in ordered:
        well = plate.wells[well_id]
        records.append(
            SampleRecord(
                well=well_id,
                sample_id=str(names.get(well_id, "")).strip(),
                i7_name=well.i7_name,
                index=well.i7_seq,
                i5_name=well.i5_name,
                index2=well.i5_seq,
            )
        )
    return records


def persist_pending_sample_edits() -> None:
    """Flush latest data_editor edits into ssg_sample_names before step/app transitions."""
    df = st.session_state.get("ssg_latest_samples_df")
    if df is not None and not df.empty and "Well" in df.columns and "Sample_ID" in df.columns:
        names: dict[str, str] = st.session_state.setdefault("ssg_sample_names", {})
        for row in df.itertuples(index=False):
            well = str(row.Well).strip()
            raw_val = row.Sample_ID
            sid = "" if raw_val is None or str(raw_val) == "nan" else str(raw_val).strip()
            if well:
                names[well] = sid


def navigate_to(step_id: str) -> None:
    """Navigate cleanly to a wizard step in a single render pass."""
    persist_pending_sample_edits()
    st.session_state["ssg_step"] = step_id


def reset_workflow() -> None:
    """Reset selection, sample names, and run settings back to clean defaults."""
    plates = discover_plates()
    plate_by_id = {p.id: p for p in plates}
    plate = plate_by_id.get(st.session_state.get("ssg_plate_id", "")) or plates[0]
    st.session_state["ssg_selected_wells"] = set()
    st.session_state["ssg_sample_names"] = {}
    st.session_state["ssg_latest_samples_df"] = None
    st.session_state["ssg_samples_editor_ver"] = int(st.session_state.get("ssg_samples_editor_ver", 0)) + 1
    st.session_state["ssg_settings"] = make_plate_default_settings(plate)
    st.session_state["ssg_settings_plate_id"] = plate.id
    for widget_key in (
        "ssg_batch_prefix",
        "ssg_batch_suffix",
        "ssg_opt_run_name",
        "ssg_opt_cycle_preset",
        "ssg_opt_manual_override_cb",
    ):
        st.session_state.pop(widget_key, None)
    st.session_state["ssg_step"] = "plate"
