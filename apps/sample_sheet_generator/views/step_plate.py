"""Step 1: Index plate selection, template-based custom plate import, and 96-well grid selector."""

from __future__ import annotations

import html

import streamlit as st

from WorkflowHub.apps.sample_sheet_generator.core.generator import (
    RunSettings,
    resolve_index2_for_output,
)
from WorkflowHub.apps.sample_sheet_generator.core.plates import (
    PLATE_COLS,
    PLATE_ROWS,
    IndexPlate,
    delete_custom_plate,
    parse_plate_csv,
    plate_template_csv,
    save_custom_plate,
)
from WorkflowHub.apps.sample_sheet_generator.core.validation import (
    evaluate_two_channel_balance,
    find_compatible_next_wells,
)
from WorkflowHub.apps.sample_sheet_generator.views.state import (
    apply_plate_defaults_to_settings,
    get_ordered_selected_wells,
    navigate_to,
)


def _toggle_well(well_id: str) -> None:
    selected: set[str] = st.session_state.setdefault("ssg_selected_wells", set())
    if well_id in selected:
        selected.remove(well_id)
    else:
        selected.add(well_id)


def _toggle_group(well_ids: list[str]) -> None:
    selected: set[str] = st.session_state.setdefault("ssg_selected_wells", set())
    group = set(well_ids)
    if group and group.issubset(selected):
        selected.difference_update(group)
    else:
        selected.update(group)


def _render_plate_selector_card(plates: list[IndexPlate], active_plate: IndexPlate) -> None:
    plate_by_id = {p.id: p for p in plates}
    plate_ids = [p.id for p in plates]

    def _on_plate_change() -> None:
        new_id = st.session_state["ssg_plate_select_widget"]
        if new_id != st.session_state.get("ssg_plate_id"):
            st.session_state["ssg_plate_id"] = new_id
            new_plate = plate_by_id[new_id]
            apply_plate_defaults_to_settings(st.session_state["ssg_settings"], new_plate)
            st.session_state["ssg_settings_plate_id"] = new_id

    with st.container(border=True):
        st.markdown('<div class="step-label">Step 1A</div>', unsafe_allow_html=True)
        st.markdown("#### Select Index Plate")

        sel_col, act_col = st.columns([3.4, 1.2], vertical_alignment="bottom")
        with sel_col:
            current_idx = plate_ids.index(active_plate.id)
            st.selectbox(
                "Index plate / kit",
                options=plate_ids,
                index=current_idx,
                key="ssg_plate_select_widget",
                format_func=lambda pid: (
                    f"{plate_by_id[pid].name}"
                    + ("" if plate_by_id[pid].is_builtin else "  [Custom]")
                ),
                on_change=_on_plate_change,
            )
        with act_col:
            if not active_plate.is_builtin:
                with st.popover("Delete Plate", icon=":material/delete:", width="stretch"):
                    st.caption(f"Remove custom plate **{active_plate.name}** from the saved library?")
                    if st.button(
                        "Confirm Delete",
                        type="primary",
                        width="stretch",
                        key="ssg_del_plate_btn",
                    ):
                        delete_custom_plate(active_plate.id)
                        st.session_state["ssg_plate_id"] = "neb_e6440_set1"
                        st.rerun()

        # Compact metadata summary bar
        meta_bits: list[str] = []
        if active_plate.vendor:
            meta_bits.append(f"<span><strong>Vendor:</strong> {html.escape(active_plate.vendor)}</span>")
        if active_plate.catalog_number:
            meta_bits.append(
                f"<span><strong>Cat. #:</strong> {html.escape(active_plate.catalog_number)}</span>"
            )
        idx_desc = (
            f"{active_plate.index1_cycles} bp i7 + {active_plate.index2_cycles} bp i5 (Dual)"
            if active_plate.is_dual_index
            else f"{active_plate.index1_cycles} bp i7 (Single)"
        )
        meta_bits.append(f"<span><strong>Indices:</strong> {idx_desc}</span>")
        meta_bits.append(f"<span><strong>Wells:</strong> {len(active_plate.wells)}</span>")
        if active_plate.url:
            meta_bits.append(
                f'<a href="{html.escape(active_plate.url)}" target="_blank" rel="noopener noreferrer">'
                "Product sheet ↗</a>"
            )
        st.markdown(
            f'<div class="ssg-plate-meta">{" · ".join(meta_bits)}</div>',
            unsafe_allow_html=True,
        )

        # Collapsible Custom Plate Importer (starter CSV template only)
        with st.expander("Import / save a custom index plate (CSV template)", expanded=False):
            st.caption(
                "Download the starter CSV template (`Well, I7_Index_ID, Index, I5_Index_ID, Index2`), "
                "fill in your plate wells, and upload it below. Saved plates appear permanently in the selector above."
            )
            dl_col, _ = st.columns([1.4, 2.6])
            with dl_col:
                st.download_button(
                    "Download Starter CSV Template",
                    data=plate_template_csv(),
                    file_name="index_plate_template.csv",
                    mime="text/csv",
                    icon=":material/download:",
                    width="stretch",
                )

            uploaded = st.file_uploader(
                "Index plate CSV",
                type=["csv"],
                key="ssg_custom_plate_upload",
            )

            c1, c2, c3 = st.columns([2.2, 1.3, 1.0])
            with c1:
                imp_name = st.text_input(
                    "Plate name *",
                    placeholder="e.g. NEBNext 96 UDI Set 2 (E6442)",
                    key="ssg_imp_name",
                )
            with c2:
                imp_vendor = st.text_input("Vendor", value="New England Biolabs", key="ssg_imp_vendor")
            with c3:
                imp_cat = st.text_input("Catalog #", placeholder="e.g. E6442", key="ssg_imp_cat")

            c4, c5, c6 = st.columns([1.8, 1.8, 1.0])
            with c4:
                imp_ad1 = st.text_input(
                    "AdapterRead1",
                    value="AGATCGGAAGAGCACACGTCTGAACTCCAGTCA",
                    key="ssg_imp_ad1",
                )
            with c5:
                imp_ad2 = st.text_input(
                    "AdapterRead2",
                    value="AGATCGGAAGAGCGTCGTGTAGGGAAAGAGTGT",
                    key="ssg_imp_ad2",
                )
            with c6:
                imp_orient = st.selectbox(
                    "Plate i5 strand",
                    options=["Forward", "ReverseComplement"],
                    index=0,
                    key="ssg_imp_orient",
                )

            if st.button(
                "Import & Save Plate",
                type="primary",
                icon=":material/upload_file:",
                disabled=uploaded is None or not imp_name.strip(),
                key="ssg_import_plate_btn",
            ):
                try:
                    raw_csv = uploaded.getvalue().decode("utf-8", errors="replace")
                    new_plate = parse_plate_csv(
                        raw_csv,
                        name=imp_name,
                        vendor=imp_vendor,
                        catalog_number=imp_cat,
                        adapter_read1=imp_ad1,
                        adapter_read2=imp_ad2,
                        index2_orientation=imp_orient,
                    )
                    save_custom_plate(new_plate)
                    st.session_state["ssg_plate_id"] = new_plate.id
                    apply_plate_defaults_to_settings(st.session_state["ssg_settings"], new_plate)
                    st.session_state["ssg_settings_plate_id"] = new_plate.id
                    st.success(f"Saved custom plate '{new_plate.name}' ({len(new_plate.wells)} wells).")
                    st.rerun()
                except Exception as exc:
                    st.error(f"Could not import plate: {exc}")


def _render_96_well_grid(active_plate: IndexPlate) -> None:
    available_wells = set(active_plate.wells.keys())
    selected_wells: set[str] = st.session_state.get("ssg_selected_wells", set())
    ordered_sel = get_ordered_selected_wells(active_plate)

    # Build oriented sequence lookup for all wells on the active plate.
    settings: RunSettings = st.session_state["ssg_settings"]
    well_sequences: dict[str, tuple[str, str]] = {}
    for w_id, w_obj in active_plate.wells.items():
        i5_out = (
            resolve_index2_for_output(
                w_obj.i5_seq,
                plate_orientation=active_plate.index2_orientation,
                target_orientation=settings.index_orientation,
            )
            if active_plate.is_dual_index
            else ""
        )
        well_sequences[w_id] = (w_obj.i7_seq, i5_out)

    # Evaluate live MiSeq i100 2-channel XLEAP-SBS color balance & compatible next wells.
    balance_report = None
    if ordered_sel:
        i7_seqs = [well_sequences[w][0] for w in ordered_sel]
        i5_seqs = [well_sequences[w][1] for w in ordered_sel] if active_plate.is_dual_index else None
        balance_report = evaluate_two_channel_balance(i7_seqs, i5_seqs)

    balance_status = balance_report.status if balance_report is not None else "none"
    suggestions = find_compatible_next_wells(ordered_sel, well_sequences, max_guided_plex=8)

    with st.container(border=True):
        st.markdown('<div class="step-label">Step 1B</div>', unsafe_allow_html=True)
        st.markdown("#### Select Used Wells on 96-Well Plate")

        # Build dynamic CSS rules (pool balance tint + compatible next-well highlights) and embed
        # them inside the fixed help block so the DOM element count above/inside the 96-well grid
        # NEVER changes on click (eliminating any vertical jump).
        dynamic_css_parts: list[str] = []
        if balance_status == "fail":
            dynamic_css_parts.append(
                ".st-key-ssg_plate_grid_wrap { background: #FEF2F2; border-color: #FECACA; }"
                '.st-key-ssg_plate_grid_wrap [class*="st-key-ssg_well_"] button[data-testid="stBaseButton-primary"] {'
                "  background-color: #DC2626 !important; border: 1.5px solid #B91C1C !important;"
                "  color: #FFFFFF !important; box-shadow: 0 2px 5px rgba(220, 38, 38, 0.25) !important; }"
                '.st-key-ssg_plate_grid_wrap [class*="st-key-ssg_well_"] button[data-testid="stBaseButton-primary"]:hover {'
                "  background-color: #B91C1C !important; border-color: #991B1B !important; }"
                '.st-key-ssg_plate_grid_wrap [class*="st-key-ssg_hdr_"] button[data-testid="stBaseButton-primary"] {'
                "  background-color: #EF4444 !important; border: 1px solid #DC2626 !important; color: #FFFFFF !important; }"
            )
        elif balance_status == "suboptimal":
            dynamic_css_parts.append(
                ".st-key-ssg_plate_grid_wrap { background: #FFFBEB; border-color: #FDE68A; }"
                '.st-key-ssg_plate_grid_wrap [class*="st-key-ssg_well_"] button[data-testid="stBaseButton-primary"] {'
                "  background-color: #D97706 !important; border: 1.5px solid #B45309 !important;"
                "  color: #FFFFFF !important; box-shadow: 0 2px 5px rgba(217, 119, 6, 0.24) !important; }"
                '.st-key-ssg_plate_grid_wrap [class*="st-key-ssg_well_"] button[data-testid="stBaseButton-primary"]:hover {'
                "  background-color: #B45309 !important; border-color: #92400E !important; }"
                '.st-key-ssg_plate_grid_wrap [class*="st-key-ssg_hdr_"] button[data-testid="stBaseButton-primary"] {'
                "  background-color: #F59E0B !important; border: 1px solid #D97706 !important; color: #FFFFFF !important; }"
            )

        if suggestions.optimal_wells:
            opt_sel = ", ".join(
                f'.st-key-ssg_plate_grid_wrap .st-key-ssg_well_{w} button[data-testid="stBaseButton-secondary"]'
                for w in sorted(suggestions.optimal_wells)
            )
            dynamic_css_parts.append(
                f"{opt_sel} {{"
                "  background-color: #CCFBF1 !important;"
                "  border: 1.5px solid #0D9488 !important;"
                "  color: #0F766E !important;"
                "  font-weight: 650 !important;"
                "}"
            )
        if suggestions.valid_min_wells:
            min_sel = ", ".join(
                f'.st-key-ssg_plate_grid_wrap .st-key-ssg_well_{w} button[data-testid="stBaseButton-secondary"]'
                for w in sorted(suggestions.valid_min_wells)
            )
            dynamic_css_parts.append(
                f"{min_sel} {{"
                "  background-color: #FEF3C7 !important;"
                "  border: 1.5px solid #D97706 !important;"
                "  color: #92400E !important;"
                "  font-weight: 600 !important;"
                "}"
            )

        style_tag = f"<style>{''.join(dynamic_css_parts)}</style>"
        help_html = (
            '<div class="ssg-plate-help">'
            f"{style_tag}"
            "Click wells, rows (<strong>A–H</strong>), columns (<strong>1–12</strong>), or <strong>All</strong> to toggle; "
            "hover a well for its index sequences. MiSeq i100 2-channel balance "
            "(<code>A</code>=blue+green, <code>C</code>=blue, <code>T</code>=green, <code>G</code>=dark): "
            "avoid dark all-<code>G</code> cycles (≥1 channel/cycle required, both preferred)."
            '<div class="ssg-legend-row">'
            '<span class="ssg-legend-item"><span class="ssg-swatch ssg-sw-teal"></span>Selected: optimal (both channels)</span>'
            '<span class="ssg-legend-item"><span class="ssg-swatch ssg-sw-amber"></span>Selected: valid (≥1 channel)</span>'
            '<span class="ssg-legend-item"><span class="ssg-swatch ssg-sw-red"></span>Selected: dark all-G cycle(s)</span>'
            "</div>"
            '<div class="ssg-legend-row ssg-legend-row-sub">'
            '<span class="ssg-legend-item"><span class="ssg-swatch ssg-sw-cand-opt"></span>Next well → optimal</span>'
            '<span class="ssg-legend-item"><span class="ssg-swatch ssg-sw-cand-min"></span>Next well → valid minimum</span>'
            "</div>"
            "</div>"
        )
        st.markdown(help_html, unsafe_allow_html=True)

        # Interactive 96-well microtiter grid (fixed DOM structure — zero conditional children)
        col_weights = [0.65] + [1.0] * 12
        with st.container(key="ssg_plate_grid_wrap"):

            # Header row: corner + columns 1..12
            hdr_cols = st.columns(col_weights, gap="small")
            with hdr_cols[0]:
                all_selected = bool(available_wells) and available_wells.issubset(selected_wells)
                st.button(
                    "✓" if all_selected else "All",
                    key="ssg_hdr_corner",
                    help="Toggle all wells on plate",
                    type="primary" if all_selected else "secondary",
                    width="stretch",
                    on_click=_toggle_group,
                    args=(list(available_wells),),
                )
            for idx, col_num in enumerate(PLATE_COLS, start=1):
                col_wells = [f"{r}{col_num}" for r in PLATE_ROWS if f"{r}{col_num}" in available_wells]
                col_full = bool(col_wells) and set(col_wells).issubset(selected_wells)
                with hdr_cols[idx]:
                    st.button(
                        str(col_num),
                        key=f"ssg_hdr_col_{col_num}",
                        help=f"Toggle column {col_num} ({len(col_wells)} wells)",
                        type="primary" if col_full else "secondary",
                        width="stretch",
                        disabled=not col_wells,
                        on_click=_toggle_group,
                        args=(col_wells,),
                    )

            # Rows A..H
            for row_letter in PLATE_ROWS:
                row_cols = st.columns(col_weights, gap="small")
                row_wells = [f"{row_letter}{c}" for c in PLATE_COLS if f"{row_letter}{c}" in available_wells]
                row_full = bool(row_wells) and set(row_wells).issubset(selected_wells)
                with row_cols[0]:
                    st.button(
                        row_letter,
                        key=f"ssg_hdr_row_{row_letter}",
                        help=f"Toggle row {row_letter} ({len(row_wells)} wells)",
                        type="primary" if row_full else "secondary",
                        width="stretch",
                        disabled=not row_wells,
                        on_click=_toggle_group,
                        args=(row_wells,),
                    )

                for idx, col_num in enumerate(PLATE_COLS, start=1):
                    well_id = f"{row_letter}{col_num}"
                    well_obj = active_plate.wells.get(well_id)
                    is_selected = well_id in selected_wells
                    if well_obj is not None:
                        tooltip = f"{well_id} · i7 {well_obj.i7_name}: {well_obj.i7_seq}"
                        if well_obj.i5_seq:
                            tooltip += f" · i5 {well_obj.i5_name}: {well_obj.i5_seq}"
                        if not is_selected:
                            if well_id in suggestions.optimal_wells:
                                tooltip += " · Adding this well reaches optimal 2-channel balance"
                            elif well_id in suggestions.valid_min_wells:
                                tooltip += " · Adding this well resolves dark cycles (valid minimum)"
                    else:
                        tooltip = f"{well_id} (not defined on this plate)"

                    with row_cols[idx]:
                        st.button(
                            well_id,
                            key=f"ssg_well_{well_id}",
                            help=tooltip,
                            type="primary" if is_selected else "secondary",
                            width="stretch",
                            disabled=well_obj is None,
                            on_click=_toggle_well,
                            args=(well_id,),
                        )

        # Single-line aligned status/warning bar + Next button
        with st.container(key="ssg_plate_footer"):
            foot_l, foot_r = st.columns([3.3, 1.3], vertical_alignment="center")
            with foot_l:
                if ordered_sel and balance_report is not None:
                    if balance_status == "fail":
                        pill_cls = "ssg-selection-pill ssg-selection-pill-warn"
                    elif balance_status == "suboptimal":
                        pill_cls = "ssg-selection-pill ssg-selection-pill-amber"
                    else:
                        pill_cls = "ssg-selection-pill"

                    summary_text = balance_report.compact_summary()
                    cand_note = ""
                    if suggestions.optimal_wells or suggestions.valid_min_wells:
                        next_plex = len(ordered_sel) + 1
                        total_cands = len(suggestions.optimal_wells) + len(suggestions.valid_min_wells)
                        cand_note = f" · {total_cands} compatible {next_plex}-plex well{'s' if total_cands != 1 else ''} highlighted"

                    full_detail = " | ".join(balance_report.issues) if balance_report.issues else ", ".join(ordered_sel)
                    st.markdown(
                        f'<div class="{pill_cls}" title="{html.escape(full_detail)}">'
                        f'<strong>{len(ordered_sel)} well{"s" if len(ordered_sel) != 1 else ""}</strong>'
                        f'<span class="ssg-pill-sep">·</span>'
                        f'<span class="ssg-pill-msg">{html.escape(summary_text + cand_note)}</span>'
                        f"</div>",
                        unsafe_allow_html=True,
                    )
                else:
                    st.markdown(
                        '<div class="ssg-selection-pill ssg-selection-pill-empty">'
                        "Select at least one well on the 96-well plate to continue."
                        "</div>",
                        unsafe_allow_html=True,
                    )
            with foot_r:
                st.button(
                    "Next: Sample Names →",
                    key="ssg_step1_next",
                    type="primary",
                    width="stretch",
                    disabled=len(ordered_sel) == 0,
                    on_click=navigate_to,
                    args=("samples",),
                )


def render_step_plate(plates: list[IndexPlate], active_plate: IndexPlate) -> None:
    """Render Step 1 (Plate selection + 96-well selector)."""
    st.title("Index Plate & Well Selection")
    st.markdown(
        '<div class="page-subtitle">'
        "Choose an index plate and mark every well used for library preparation."
        "</div>",
        unsafe_allow_html=True,
    )
    _render_plate_selector_card(plates, active_plate)
    _render_96_well_grid(active_plate)
