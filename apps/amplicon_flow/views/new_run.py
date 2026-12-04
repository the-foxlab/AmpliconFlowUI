"""View 1: New Run (select data, adapt sample sheet, validate & launch)."""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import streamlit as st

from WorkflowHub.apps.amplicon_flow.core.config_io import update_config_yaml_in_place
from WorkflowHub.apps.amplicon_flow.core.discovery import (
    InputCatalog,
    discover_existing_sample_sheets,
    discover_input_catalog,
    discover_run_folders,
    extract_initial_tag,
    resolve_fastq_dir,
)
from WorkflowHub.apps.amplicon_flow.core.paths import display_run_name, get_paths, sanitize_run_name
from WorkflowHub.apps.amplicon_flow.core.runner import (
    build_snakemake_command,
    get_active_run,
    run_snakemake_sync,
    start_full_run,
)
from WorkflowHub.apps.amplicon_flow.core.sample_sheet import (
    load_existing_sheet_as_rows,
    prefill_sample_rows,
    resolve_rows_to_sheet_records,
    validate_fasta_bed_pair,
    write_sample_sheet,
)
from WorkflowHub.apps.amplicon_flow.views.ui_helpers import (
    df_to_rows,
    get_or_create_draft_run_id,
    render_page_header,
    rows_to_dataframe,
    sync_fastq_lookup,
)
from WorkflowHub.common.formatters import format_mtime
from WorkflowHub.common.ui import bump_state_version, data_editor_height, render_step_header


def _filter_by_tag(names: list[str], tag: str) -> list[str]:
    if not tag or tag == "All":
        return names
    return [n for n in names if extract_initial_tag(n) == tag]


def _commit_sample_df(df: pd.DataFrame, *, rerun: bool = True) -> None:
    st.session_state["af_sample_df"] = df
    st.session_state["af_latest_edited_df"] = df
    st.session_state["af_prev_targets"] = df["target"].tolist() if not df.empty else []
    bump_state_version("af_editor_version")
    if rerun:
        st.rerun()


def _set_loaded_samples(
    rows: list[dict],
    *,
    suggested_run_name: str,
    custom_bed: bool,
    incomplete: list[str] | None = None,
) -> pd.DataFrame:
    df = rows_to_dataframe(rows)
    sync_fastq_lookup(df)
    st.session_state["af_suggested_run_name"] = suggested_run_name
    st.session_state["af_load_warnings"] = {"incomplete": incomplete or []}
    st.session_state["af_dry_run_result"] = None
    st.session_state.pop("af_draft_run", None)
    st.session_state["af_pending_custom_bed"] = custom_bed
    _commit_sample_df(df, rerun=False)
    return df


def _render_source_card(catalog: InputCatalog) -> None:
    paths = get_paths()
    panel_by_name = catalog.panel_by_name
    panel_names = catalog.panel_names
    panel_labels = catalog.panel_labels
    bed_by_name = catalog.bed_by_name
    bed_names = catalog.bed_names
    db_names = catalog.db_names

    with st.container(border=True):
        top_l, top_r = st.columns([3, 1.5])
        with top_l:
            render_step_header("Step 1", "Select Input Data")
        with top_r:
            source_mode = (
                st.segmented_control(
                    "Input source",
                    options=["Run Folder", "Existing CSV"],
                    default="Run Folder",
                    label_visibility="collapsed",
                )
                or "Run Folder"
            )

        if source_mode == "Run Folder":
            run_folders = discover_run_folders()
            if not run_folders:
                st.warning(f"No run folders found under `{paths.display_rel(paths.fastq_dir)}`.")
                return

            selected_run = st.selectbox(
                "Sequencing run",
                options=run_folders,
                format_func=lambda opt: opt.label,
            )
            fastq_dir = resolve_fastq_dir(selected_run.path)

            m_col, t_col = st.columns([2.2, 1.2])
            with m_col:
                ref_mode = (
                    st.segmented_control(
                        "Default reference selection",
                        options=["Paired (FASTA + BED)", "Separate FASTA & BED"],
                        default="Paired (FASTA + BED)",
                    )
                    or "Paired (FASTA + BED)"
                )
            with t_col:
                selected_tag = st.selectbox(
                    "Filter FASTA / BED by virus tag",
                    options=["All", *catalog.all_tags],
                    index=0,
                    help="Subselect targets by prefix before the first '_' (e.g. CMV, HSV).",
                )

            is_separate = ref_mode == "Separate FASTA & BED"
            filtered_panels = _filter_by_tag(panel_names, selected_tag) or panel_names
            filtered_beds = _filter_by_tag(bed_names, selected_tag)

            cols = st.columns([1.7, 1.7, 1.3, 1.3] if is_separate else [2.2, 1.7, 1.3])
            with cols[0]:
                default_panel_name = st.selectbox(
                    "Default reference FASTA" if is_separate else "Default target panel (FASTA + BED)",
                    options=filtered_panels,
                    format_func=(lambda n: panel_by_name[n].fasta_path.name) if is_separate else panel_labels.__getitem__,
                )
                default_panel = panel_by_name[default_panel_name]

            if is_separate:
                with cols[1]:
                    default_bed_name = st.selectbox(
                        "Default BED file",
                        options=["", *filtered_beds],
                        format_func=lambda n: n if n else "(None — unmasked)",
                    )
                    chosen_bed_obj = bed_by_name.get(default_bed_name) if default_bed_name else None
                db_col, btn_col = cols[2], cols[3]
            else:
                chosen_bed_obj = default_panel.bed_path
                db_col, btn_col = cols[1], cols[2]

            with db_col:
                default_db_name = st.selectbox(
                    "Default ResPro DB",
                    options=["", *db_names],
                    format_func=lambda n: n if n else "(None)",
                )

            pair_ok, pair_msg, _, _ = validate_fasta_bed_pair(default_panel.fasta_path, chosen_bed_obj)
            with btn_col:
                st.markdown('<div class="btn-spacer"></div>', unsafe_allow_html=True)
                load_clicked = st.button(
                    "Prepare Sample Sheet",
                    type="primary",
                    width="stretch",
                    disabled=not pair_ok,
                )

            if not pair_ok:
                st.error(f"✗ {pair_msg}" if is_separate else pair_msg)
            elif is_separate:
                st.caption(f"✓ {pair_msg}")

            if load_clicked:
                try:
                    default_db = next((d for d in catalog.respro_dbs if d.name == default_db_name), None)
                    rows, incomplete = prefill_sample_rows(
                        fastq_dir=fastq_dir,
                        default_panel=default_panel,
                        default_respro_db=default_db,
                        default_bed_override=chosen_bed_obj,
                        use_explicit_bed=is_separate,
                    )
                    _set_loaded_samples(
                        rows,
                        suggested_run_name=sanitize_run_name(selected_run.path.name),
                        custom_bed=is_separate,
                        incomplete=incomplete,
                    )
                    if rows:
                        st.toast(f"Prepared sample sheet with {len(rows)} sample(s) from {selected_run.path.name}")
                        st.rerun()
                    else:
                        st.warning("No matching R1/R2 FASTQ pairs were found in this folder.")
                except Exception as exc:
                    st.error(f"Could not prepare sample sheet: {exc}")
        else:
            existing_sheets = discover_existing_sample_sheets()
            if not existing_sheets:
                st.warning(f"No saved sample sheets found in `{paths.display_rel(paths.sample_sheets_dir)}`.")
                return

            c1, c2 = st.columns([3.5, 1.2])
            with c1:
                chosen_existing = st.selectbox(
                    "Saved sample sheet",
                    options=existing_sheets,
                    format_func=lambda p: f"{display_run_name(p.stem)}  ·  {format_mtime(p.stat().st_mtime)}",
                )
            with c2:
                st.markdown('<div class="btn-spacer"></div>', unsafe_allow_html=True)
                if st.button("Load Sheet", type="primary", width="stretch"):
                    try:
                        rows = load_existing_sheet_as_rows(chosen_existing, catalog.panels, catalog.respro_dbs)
                        base = display_run_name(chosen_existing.stem)
                        has_custom_bed = any(
                            (r["bed_override"] or "")
                            != (
                                panel_by_name[r["target"]].bed_path.name
                                if r["target"] in panel_by_name and panel_by_name[r["target"]].bed_path
                                else ""
                            )
                            for r in rows
                        )
                        _set_loaded_samples(
                            rows,
                            suggested_run_name=sanitize_run_name(base) if base != "sample_sheet" else "amplicon_run",
                            custom_bed=has_custom_bed,
                        )
                        st.toast(f"Loaded {len(rows)} samples")
                        st.rerun()
                    except Exception as exc:
                        st.error(f"Could not load sheet: {exc}")


def _render_sample_table_card(catalog: InputCatalog) -> tuple[pd.DataFrame, bool]:
    panel_by_name = catalog.panel_by_name
    panel_names = catalog.panel_names
    panel_labels = catalog.panel_labels
    bed_by_name = catalog.bed_by_name
    bed_names = catalog.bed_names
    db_names = catalog.db_names

    if "af_pending_custom_bed" in st.session_state:
        pending_val = bool(st.session_state.pop("af_pending_custom_bed"))
        st.session_state["af_custom_bed"] = pending_val
        st.session_state["af_prev_custom_bed"] = pending_val

    with st.container(border=True):
        hdr_l, hdr_sel, hdr_m, hdr_r = st.columns([2.6, 1.1, 1.1, 1.1])
        with hdr_l:
            render_step_header("Step 2", "Review & Assign Targets")

        cur_snapshot = st.session_state.get("af_latest_edited_df", st.session_state["af_sample_df"])
        all_selected = bool(cur_snapshot["include"].all()) if "include" in cur_snapshot else True

        with hdr_sel:
            if st.button("Unselect all" if all_selected else "Select all", width="stretch"):
                updated_df = cur_snapshot.copy()
                updated_df["include"] = not all_selected
                _commit_sample_df(updated_df)

        with hdr_m:
            with st.popover("Bulk assign…", width="stretch"):
                filter_text = st.text_input(
                    "Sample name contains",
                    placeholder="Blank = all rows (e.g. UL5, CMV, HSV)",
                    key="af_bulk_filter_text",
                )
                bulk_tag = st.selectbox(
                    "Filter targets / BEDs by virus tag",
                    options=["All", *catalog.all_tags],
                    index=0,
                    key="af_bulk_virus_tag",
                )
                bulk_panels = _filter_by_tag(panel_names, bulk_tag)
                bulk_beds = _filter_by_tag(bed_names, bulk_tag)
                bulk_target = st.selectbox(
                    "Target panel / FASTA",
                    options=["(No change)", *bulk_panels],
                    format_func=lambda n: n if n == "(No change)" else panel_labels[n],
                    key="af_bulk_target",
                )
                bulk_bed = st.selectbox(
                    "BED file",
                    options=["(Auto from target)", "(No change)", "(None)", *bulk_beds],
                    key="af_bulk_bed",
                )
                bulk_db = st.selectbox(
                    "ResPro DB",
                    options=["(No change)", "(None)", *db_names],
                    key="af_bulk_db",
                )
                bulk_include = st.selectbox(
                    "Include",
                    options=["(No change)", "Include", "Exclude"],
                    key="af_bulk_include",
                )
                if st.button("Apply to matching rows", type="primary", width="stretch"):
                    cur_df = st.session_state.get("af_latest_edited_df", st.session_state["af_sample_df"]).copy()
                    needle = filter_text.strip().lower()
                    mask = (
                        cur_df["sample"].astype(str).str.lower().str.contains(needle, regex=False)
                        if needle
                        else pd.Series(True, index=cur_df.index)
                    )
                    matched = int(mask.sum())
                    if matched == 0:
                        st.warning(f"No samples match `{filter_text}`.")
                    else:
                        if bulk_target != "(No change)":
                            cur_df.loc[mask, "target"] = bulk_target
                            if bulk_bed == "(Auto from target)":
                                pbed = panel_by_name[bulk_target].bed_path
                                cur_df.loc[mask, "bed_override"] = pbed.name if pbed else ""
                        if bulk_bed == "(None)":
                            cur_df.loc[mask, "bed_override"] = ""
                            st.session_state["af_pending_custom_bed"] = True
                        elif bulk_bed not in {"(Auto from target)", "(No change)"}:
                            cur_df.loc[mask, "bed_override"] = bulk_bed
                            st.session_state["af_pending_custom_bed"] = True
                        if bulk_db == "(None)":
                            cur_df.loc[mask, "respro_db"] = ""
                        elif bulk_db != "(No change)":
                            cur_df.loc[mask, "respro_db"] = bulk_db
                        if bulk_include != "(No change)":
                            cur_df.loc[mask, "include"] = bulk_include == "Include"
                        st.toast(f"Updated {matched} sample(s)")
                        _commit_sample_df(cur_df)

        with hdr_r:
            use_bed_override = st.toggle(
                "Custom BED",
                key="af_custom_bed",
                help="Edit BED file independently from reference FASTA",
            )

        if use_bed_override and not st.session_state.get("af_prev_custom_bed", False):
            synced_df = st.session_state.get("af_latest_edited_df", st.session_state["af_sample_df"]).copy()
            synced_df["bed_override"] = [
                panel_by_name[t].bed_path.name if t in panel_by_name and panel_by_name[t].bed_path else ""
                for t in synced_df["target"]
            ]
            st.session_state["af_prev_custom_bed"] = True
            _commit_sample_df(synced_df)
        st.session_state["af_prev_custom_bed"] = use_bed_override

        incomplete = (st.session_state.get("af_load_warnings") or {}).get("incomplete") or []
        if incomplete:
            st.warning(
                f"{len(incomplete)} sample(s) skipped due to missing R1 or R2 FASTQ: {', '.join(incomplete)}"
            )

        visible_cols = ["include", "sample", "target", "respro_db"]
        if use_bed_override:
            visible_cols.append("bed_override")
        visible_cols.extend(["r1_file", "r2_file"])

        edited_df = st.data_editor(
            st.session_state["af_sample_df"],
            key=f"af_sample_editor_{st.session_state.get('af_editor_version', 0)}",
            column_order=visible_cols,
            hide_index=True,
            width="stretch",
            height=data_editor_height(len(st.session_state["af_sample_df"]), min_height=110, max_height=460),
            num_rows="fixed",
            disabled=["r1_file", "r2_file"],
            column_config={
                "include": st.column_config.CheckboxColumn("Use", width="small"),
                "sample": st.column_config.TextColumn("Sample", width="medium"),
                "target": st.column_config.SelectboxColumn(
                    "Reference FASTA" if use_bed_override else "Target Panel",
                    options=panel_names,
                    required=True,
                    width="large",
                ),
                "respro_db": st.column_config.SelectboxColumn("ResPro DB", options=["", *db_names], required=False, width="medium"),
                "bed_override": st.column_config.SelectboxColumn("BED File", options=["", *bed_names], required=False, width="medium"),
                "r1_file": st.column_config.TextColumn("R1", width="medium"),
                "r2_file": st.column_config.TextColumn("R2", width="medium"),
            },
        )

        # Auto-sync BED when user changes Target/FASTA while Custom BED is active.
        prev_targets = st.session_state.get("af_prev_targets", [])
        cur_targets = edited_df["target"].tolist()
        if use_bed_override and len(prev_targets) == len(cur_targets) and prev_targets != cur_targets:
            auto_df = edited_df.copy()
            changed_any = False
            bed_col_idx = auto_df.columns.get_loc("bed_override")
            for idx, (old_t, new_t) in enumerate(zip(prev_targets, cur_targets)):
                if old_t != new_t and new_t in panel_by_name:
                    matched_bed = panel_by_name[new_t].bed_path
                    auto_df.iat[idx, bed_col_idx] = matched_bed.name if matched_bed else ""
                    changed_any = True
            if changed_any:
                _commit_sample_df(auto_df)
        st.session_state["af_prev_targets"] = cur_targets
        st.session_state["af_latest_edited_df"] = edited_df

        checked_pairs: set[tuple[str, str]] = set()
        for row in edited_df.itertuples(index=False):
            if not getattr(row, "include", True):
                continue
            t_name = str(getattr(row, "target", "") or "").strip()
            panel_obj = panel_by_name.get(t_name)
            if not panel_obj:
                continue
            b_obj = (
                bed_by_name.get(str(getattr(row, "bed_override", "") or "").strip())
                if use_bed_override
                else panel_obj.bed_path
            )
            pair_key = (t_name, b_obj.name if b_obj else "")
            if pair_key not in checked_pairs:
                checked_pairs.add(pair_key)
                ok, msg, _, _ = validate_fasta_bed_pair(panel_obj.fasta_path, b_obj)
                if not ok:
                    st.error(f"BED/FASTA mismatch: {msg}")

        included_count = int(edited_df["include"].sum()) if "include" in edited_df else len(edited_df)
        foot_l, foot_r = st.columns([2, 2])
        with foot_l:
            st.caption(f"**{included_count}** of {len(edited_df)} samples selected")
        with foot_r:
            if catalog.orphan_beds:
                st.caption(f"Unpaired BED file(s): {', '.join(b.name for b in catalog.orphan_beds)}")

    return edited_df, use_bed_override


def _render_launch_card(
    edited_df: pd.DataFrame,
    catalog: InputCatalog,
    use_bed_override: bool,
) -> None:
    paths = get_paths()

    with st.container(border=True):
        render_step_header("Step 3", "Validate & Launch")

        default_run_name = st.session_state.get("af_suggested_run_name") or "amplicon_run"
        r1, r2 = st.columns([2.2, 1.5])
        with r1:
            run_name_input = st.text_input(
                "Run name",
                value=default_run_name,
                help="Each launch creates an isolated output folder and matching app logs.",
            )
            base_run_name = sanitize_run_name(display_run_name(run_name_input))
            st.caption(f"Output base name: `{base_run_name}` (stored in a dedicated run folder)")
        with r2:
            cores = st.slider("CPU cores", min_value=1, max_value=paths.max_cores, value=paths.max_cores)
            notemp = st.checkbox(
                "Keep temporary files (`--notemp`)",
                value=False,
                help="Retain intermediate trimmed/mapped files instead of deleting them after completion.",
            )

        preview_cmd = " ".join(build_snakemake_command(cores=cores, dry_run=False, notemp=notemp))
        if paths.snakemake_conda_env:
            preview_cmd = f"conda activate {paths.snakemake_conda_env} && {preview_cmd}"
        with st.expander("Snakemake command", expanded=False):
            st.code(preview_cmd, language="bash")

        active = get_active_run()

        def _validate_and_persist() -> tuple[int, str, Path, Path] | None:
            records, errs = resolve_rows_to_sheet_records(
                rows=df_to_rows(edited_df),
                panels=catalog.panels,
                respro_dbs=catalog.respro_dbs,
                all_beds=catalog.all_beds,
                use_bed_override=use_bed_override,
            )
            if errs:
                for e in errs:
                    st.error(e)
                return None

            run_id = get_or_create_draft_run_id(base_run_name)
            target_res_dir = (paths.results_dir / run_id).resolve()
            target_sheet_path = (paths.sample_sheets_dir / f"{run_id}.csv").resolve()
            write_sample_sheet(records, target_sheet_path)
            update_config_yaml_in_place(
                {"sample_sheet": str(target_sheet_path), "res_dir": str(target_res_dir)}
            )
            return len(records), run_id, target_sheet_path, target_res_dir

        b1, b2, b3 = st.columns([1.2, 1.4, 1.6])
        with b1:
            save_only = st.button("Save Sheet Only", width="stretch", disabled=bool(active))
        with b2:
            dry_clicked = st.button("Save & Dry-Run", width="stretch", disabled=bool(active))
        with b3:
            start_clicked = st.button("Save & Start Run", type="primary", width="stretch", disabled=bool(active))

        if active:
            st.caption("Saving, dry-run, and launch are paused while another run is active. Check **Monitor**.")

        if save_only:
            persisted = _validate_and_persist()
            if persisted:
                st.success(f"Saved {persisted[0]} validated sample(s) for `{base_run_name}` and updated `config.yaml`.")

        if dry_clicked:
            persisted = _validate_and_persist()
            if persisted:
                with st.spinner("Running Snakemake dry-run…"):
                    rc, output, summary = run_snakemake_sync(cores=cores, dry_run=True, notemp=notemp)
                st.session_state["af_dry_run_result"] = {
                    "rc": rc,
                    "output": output,
                    "summary": summary,
                    "count": persisted[0],
                }

        if start_clicked:
            persisted = _validate_and_persist()
            if persisted:
                count, run_id, target_sheet_path, target_res_dir = persisted
                try:
                    start_full_run(
                        run_name=base_run_name,
                        sample_sheet_path=target_sheet_path,
                        res_dir=target_res_dir,
                        cores=cores,
                        notemp=notemp,
                        run_id=run_id,
                    )
                    st.session_state.pop("af_draft_run", None)
                    st.session_state["af_redirect_page"] = "Monitor"
                    st.toast(f"Started run {base_run_name} ({count} samples)")
                    st.rerun()
                except Exception as exc:
                    st.error(f"Could not launch run: {exc}")

        dry_res = st.session_state.get("af_dry_run_result")
        if dry_res:
            rc = dry_res["rc"]
            summary = dry_res["summary"]
            if rc == 0:
                if summary.get("nothing_to_do"):
                    st.info("Dry-run passed: all target outputs already exist (nothing to do).")
                else:
                    jobs = summary.get("total_jobs")
                    st.success(f"Dry-run passed ({jobs} jobs planned)." if jobs is not None else "Dry-run passed.")
            else:
                st.error(f"Dry-run failed (exit code {rc}).")
            with st.expander("Dry-run log", expanded=(rc != 0)):
                st.code(dry_res["output"], language="text")


def render_new_run_page() -> None:
    paths = get_paths()
    render_page_header(
        "New Run",
        "Select a sequencing run, assign reference panels and ResPro databases per sample, then validate and launch.",
    )

    catalog = discover_input_catalog()
    if not catalog.panels:
        st.error(f"No reference FASTA files found in `{paths.display_rel(paths.ref_dir)}`.")
        return

    _render_source_card(catalog)

    if "af_sample_df" not in st.session_state or st.session_state["af_sample_df"].empty:
        return

    st.markdown("")
    edited_df, use_bed_override = _render_sample_table_card(catalog)

    st.markdown("")
    _render_launch_card(edited_df=edited_df, catalog=catalog, use_bed_override=use_bed_override)
