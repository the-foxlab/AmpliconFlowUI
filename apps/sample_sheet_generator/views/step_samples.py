"""Step 2: Editable sample-to-well mapping ([BCLConvert_Data]) with batch prefix/suffix helpers."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from WorkflowHub.apps.sample_sheet_generator.core.plates import IndexPlate, apply_affix
from WorkflowHub.apps.sample_sheet_generator.views.state import (
    get_ordered_selected_wells,
    navigate_to,
    persist_pending_sample_edits,
)


def _bump_editor_version() -> None:
    st.session_state["ssg_samples_editor_ver"] = int(st.session_state.get("ssg_samples_editor_ver", 0)) + 1


def _build_samples_dataframe(plate: IndexPlate, ordered_wells: list[str]) -> pd.DataFrame:
    names: dict[str, str] = st.session_state.get("ssg_sample_names", {})
    rows = []
    for idx, well_id in enumerate(ordered_wells, start=1):
        w = plate.wells[well_id]
        row = {
            "#": idx,
            "Well": well_id,
            "Sample_ID": str(names.get(well_id, "")),
            "I7_Index_ID": w.i7_name,
            "Index": w.i7_seq,
        }
        if plate.is_dual_index:
            row["I5_Index_ID"] = w.i5_name
            row["Index2"] = w.i5_seq
        rows.append(row)
    return pd.DataFrame(rows)


def render_step_samples(active_plate: IndexPlate) -> None:
    """Render Step 2 (Editable [BCLConvert_Data] table with inline paste and prefix/suffix toolbar)."""
    ordered_sel = get_ordered_selected_wells(active_plate)

    st.title("Sample Names & Indices")
    st.markdown(
        f'<div class="page-subtitle">'
        f"Enter or paste sample IDs directly into the `Sample_ID` column for your {len(ordered_sel)} selected well(s)."
        f"</div>",
        unsafe_allow_html=True,
    )

    if not ordered_sel:
        with st.container(border=True):
            st.info("No wells are selected yet. Pick wells on the 96-well plate first.")
            st.button(
                "← Back to Plate & Wells",
                type="primary",
                on_click=navigate_to,
                args=("plate",),
            )
        return

    with st.container(border=True):
        st.markdown('<div class="step-label">Step 2</div>', unsafe_allow_html=True)
        st.markdown("#### Editable Sample & Index Table (`[BCLConvert_Data]`)")
        st.caption(
            "Click the first `Sample_ID` cell and paste a column directly (`Ctrl+V` / `Cmd+V`), or edit rows individually. "
            "Allowed characters: letters, digits, `-`, and `_` (no spaces or trailing `-`/`_`)."
        )

        # Compact inline Prefix / Suffix + Clear Names toolbar
        aff_c1, aff_c2, aff_c3, aff_c4 = st.columns([1.5, 1.5, 1.15, 0.95], vertical_alignment="bottom")
        with aff_c1:
            prefix_val = st.text_input("Batch prefix", placeholder="e.g. CVG-", key="ssg_batch_prefix")
        with aff_c2:
            suffix_val = st.text_input("Batch suffix", placeholder="e.g. -194", key="ssg_batch_suffix")
        with aff_c3:
            if st.button(
                "Apply Prefix / Suffix",
                key="ssg_apply_affix_btn",
                width="stretch",
                disabled=not (prefix_val.strip() or suffix_val.strip()),
            ):
                persist_pending_sample_edits()
                st.session_state["ssg_sample_names"] = apply_affix(
                    st.session_state.get("ssg_sample_names", {}),
                    ordered_sel,
                    prefix=prefix_val,
                    suffix=suffix_val,
                )
                _bump_editor_version()
                st.rerun()
        with aff_c4:
            if st.button("Clear Names", key="ssg_clear_names_btn", width="stretch"):
                names_map = st.session_state.setdefault("ssg_sample_names", {})
                for w in ordered_sel:
                    names_map[w] = ""
                _bump_editor_version()
                st.rerun()

        source_df = _build_samples_dataframe(active_plate, ordered_sel)
        editor_ver = int(st.session_state.get("ssg_samples_editor_ver", 0))

        col_cfg: dict[str, st.column_config.Column] = {
            "#": st.column_config.NumberColumn("#", width="small", disabled=True),
            "Well": st.column_config.TextColumn("Well", width="small", disabled=True),
            "Sample_ID": st.column_config.TextColumn(
                "Sample_ID",
                width="large",
                help="Unique Illumina Sample_ID (A-Z, a-z, 0-9, -, _).",
            ),
            "I7_Index_ID": st.column_config.TextColumn("I7 Name", width="small", disabled=True),
            "Index": st.column_config.TextColumn("Index (i7)", width="medium", disabled=True),
        }
        disabled_cols = ["#", "Well", "I7_Index_ID", "Index"]
        if active_plate.is_dual_index:
            col_cfg["I5_Index_ID"] = st.column_config.TextColumn("I5 Name", width="small", disabled=True)
            col_cfg["Index2"] = st.column_config.TextColumn("Index2 (i5)", width="medium", disabled=True)
            disabled_cols.extend(["I5_Index_ID", "Index2"])

        table_height = min(580, max(160, 38 + len(source_df) * 35))
        edited_df = st.data_editor(
            source_df,
            key=f"ssg_samples_editor_{editor_ver}",
            hide_index=True,
            width="stretch",
            height=table_height,
            num_rows="fixed",
            disabled=disabled_cols,
            column_config=col_cfg,
        )

        # Immediately persist every cell edit into session state.
        st.session_state["ssg_latest_samples_df"] = edited_df
        names_map = st.session_state.setdefault("ssg_sample_names", {})
        named_count = 0
        seen_lower: set[str] = set()
        dup_ids: list[str] = []
        for row in edited_df.itertuples(index=False):
            well = str(row.Well).strip()
            raw_sid = row.Sample_ID
            sid = "" if raw_sid is None or str(raw_sid) == "nan" else str(raw_sid).strip()
            names_map[well] = sid
            if sid:
                named_count += 1
                low = sid.lower()
                if low in seen_lower:
                    dup_ids.append(sid)
                else:
                    seen_lower.add(low)

        if dup_ids:
            st.error(f"Duplicate Sample_ID(s) detected: {', '.join(sorted(set(dup_ids)))}")
        elif named_count < len(ordered_sel):
            missing = len(ordered_sel) - named_count
            st.info(f"{named_count} / {len(ordered_sel)} wells named ({missing} remaining).")
        else:
            st.success(f"All {named_count} selected wells have unique sample names.")

    # Bottom navigation bar
    nav_l, _, nav_r = st.columns([1.3, 2.0, 1.5])
    with nav_l:
        st.button(
            "← Back to Plate",
            key="ssg_step2_back",
            width="stretch",
            on_click=navigate_to,
            args=("plate",),
        )
    with nav_r:
        st.button(
            "Next: Run Options →",
            key="ssg_step2_next",
            type="primary",
            width="stretch",
            on_click=navigate_to,
            args=("options",),
        )
