"""Shared session-state and view helpers for the Illumina Sample Sheet Generator."""

from __future__ import annotations

import streamlit as st

from WorkflowHub.apps.sample_sheet_generator.core.generator import (
    RunSettings,
    SampleRecord,
    generate_sample_sheet_csv,
)
from WorkflowHub.apps.sample_sheet_generator.core.plates import (
    IndexPlate,
    discover_plates,
    sort_wells,
)
from WorkflowHub.apps.sample_sheet_generator.core.validation import (
    ValidationResult,
    validate_sample_sheet,
)
from WorkflowHub.common.ui import NavItem, bump_state_version

STEPS: tuple[NavItem, ...] = (
    NavItem("plate", "1. Plate & Wells", ":material/grid_on:", slug="ssg_plate"),
    NavItem("samples", "2. Sample Names", ":material/table_rows:", slug="ssg_samples"),
    NavItem("options", "3. Run Options", ":material/tune:", slug="ssg_options"),
    NavItem("review", "4. Finalize", ":material/description:", slug="ssg_review"),
)


@st.cache_data(show_spinner=False)
def get_cached_plates() -> list[IndexPlate]:
    """Load and cache built-in + custom index plates from disk."""
    return discover_plates()


def clear_plates_cache() -> None:
    """Invalidate the cached plate catalog after saving or deleting a custom plate."""
    get_cached_plates.clear()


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


def select_plate(plate: IndexPlate) -> None:
    """Switch active plate and synchronize plate-dependent RunSettings."""
    st.session_state["ssg_plate_id"] = plate.id
    settings = st.session_state.get("ssg_settings")
    if isinstance(settings, RunSettings):
        apply_plate_defaults_to_settings(settings, plate)
    else:
        st.session_state["ssg_settings"] = make_plate_default_settings(plate)
    st.session_state["ssg_settings_plate_id"] = plate.id


def init_state(plates: list[IndexPlate]) -> IndexPlate:
    """Ensure all ssg_* session keys exist and return the currently active IndexPlate."""
    if not plates:
        raise RuntimeError("No index plate definitions found in data/plates/.")

    plate_by_id = {p.id: p for p in plates}
    default_id = "neb_e6440_set1" if "neb_e6440_set1" in plate_by_id else plates[0].id

    if st.session_state.get("ssg_plate_id") not in plate_by_id:
        st.session_state["ssg_plate_id"] = default_id

    active_plate = plate_by_id[st.session_state["ssg_plate_id"]]

    st.session_state.setdefault("ssg_step", "plate")
    st.session_state.setdefault("ssg_selected_wells", set())
    st.session_state.setdefault("ssg_sample_names", {})
    st.session_state.setdefault("ssg_samples_editor_ver", 0)

    if not isinstance(st.session_state.get("ssg_settings"), RunSettings):
        st.session_state["ssg_settings"] = make_plate_default_settings(active_plate)
        st.session_state["ssg_settings_plate_id"] = active_plate.id
    elif st.session_state.get("ssg_settings_plate_id") != active_plate.id:
        select_plate(active_plate)

    valid_wells = set(active_plate.wells.keys())
    current_selected: set[str] = st.session_state["ssg_selected_wells"]
    if not current_selected.issubset(valid_wells):
        st.session_state["ssg_selected_wells"] = current_selected & valid_wells

    return active_plate


def get_ordered_selected_wells(plate: IndexPlate) -> list[str]:
    """Return currently selected wells sorted in standard column-wise plate order."""
    selected: set[str] = st.session_state.get("ssg_selected_wells", set())
    return sort_wells(w for w in selected if w in plate.wells)


def build_sample_records(plate: IndexPlate) -> list[SampleRecord]:
    """Build ordered SampleRecord objects from current well selection & sample name map."""
    names: dict[str, str] = st.session_state.get("ssg_sample_names", {})
    records: list[SampleRecord] = []
    for well_id in get_ordered_selected_wells(plate):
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


def persist_pending_sample_edits() -> dict[str, str]:
    """Flush latest data_editor edits into ssg_sample_names and return the map."""
    names: dict[str, str] = st.session_state.setdefault("ssg_sample_names", {})
    df = st.session_state.get("ssg_latest_samples_df")
    if df is not None and not df.empty and "Well" in df.columns and "Sample_ID" in df.columns:
        for row in df.itertuples(index=False):
            well = str(row.Well).strip()
            raw_val = row.Sample_ID
            sid = "" if raw_val is None or str(raw_val) == "nan" else str(raw_val).strip()
            if well:
                names[well] = sid
    return names


def navigate_to(step_id: str) -> None:
    """Navigate cleanly to a wizard step in a single render pass."""
    persist_pending_sample_edits()
    st.session_state["ssg_step"] = step_id


def reset_workflow() -> None:
    """Reset selection, sample names, widget keys, and run settings back to clean defaults."""
    keep_plate_id = st.session_state.get("ssg_plate_id")
    plates = get_cached_plates()
    plate = next((p for p in plates if p.id == keep_plate_id), plates[0])
    next_ver = bump_state_version("ssg_samples_editor_ver")

    for key in [k for k in st.session_state if k.startswith("ssg_")]:
        st.session_state.pop(key, None)

    st.session_state["ssg_plate_id"] = plate.id
    st.session_state["ssg_selected_wells"] = set()
    st.session_state["ssg_sample_names"] = {}
    st.session_state["ssg_samples_editor_ver"] = next_ver
    st.session_state["ssg_settings"] = make_plate_default_settings(plate)
    st.session_state["ssg_settings_plate_id"] = plate.id
    st.session_state["ssg_step"] = "plate"


def evaluate_current_sheet(
    active_plate: IndexPlate,
    *,
    always_generate_csv: bool = False,
) -> tuple[RunSettings, list[SampleRecord], ValidationResult, str]:
    """Build records, validate, and generate SampleSheet.csv (lazily skipping CSV if invalid unless requested)."""
    settings: RunSettings = st.session_state["ssg_settings"]
    records = build_sample_records(active_plate)
    validation = validate_sample_sheet(
        settings,
        records,
        plate_index2_orientation=active_plate.index2_orientation,
    )
    csv_text = (
        generate_sample_sheet_csv(
            settings,
            records,
            plate_index2_orientation=active_plate.index2_orientation,
        )
        if (always_generate_csv or validation.is_valid)
        else ""
    )
    return settings, records, validation, csv_text


def render_download_csv_button(csv_text: str, *, is_valid: bool, key: str) -> None:
    """Render the standard primary Download SampleSheet.csv button."""
    st.download_button(
        "Download SampleSheet.csv",
        data=csv_text,
        file_name="SampleSheet.csv",
        mime="text/csv",
        type="primary",
        icon=":material/download:",
        width="stretch",
        disabled=not is_valid,
        key=key,
    )
