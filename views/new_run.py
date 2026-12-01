"""View 1: New Run (select data, adapt sample sheet, validate & launch)."""

from __future__ import annotations

import shutil
from pathlib import Path

import pandas as pd
import streamlit as st

from workflow_ui.core.config_io import update_config_yaml_in_place
from workflow_ui.core.discovery import (
    TargetPanel,
    collect_initial_tags,
    discover_all_beds,
    discover_existing_sample_sheets,
    discover_illumina_sheets,
    discover_reference_panels,
    discover_respro_dbs,
    discover_run_folders,
    extract_initial_tag,
    resolve_fastq_dir,
)
from workflow_ui.core.paths import display_run_name, get_paths, sanitize_run_name
from workflow_ui.core.runner import (
    build_snakemake_command,
    get_active_run,
    run_snakemake_sync,
    start_full_run,
)
from workflow_ui.core.sample_sheet import (
    load_existing_sheet_as_rows,
    prefill_sample_rows,
    resolve_rows_to_sheet_records,
    validate_fasta_bed_pair,
    write_sample_sheet,
)
from workflow_ui.views.common import (
    df_to_rows,
    format_mtime,
    get_or_create_draft_run_id,
    rows_to_dataframe,
    sync_fastq_lookup,
)


def _filter_by_tag(names: list[str], tag: str) -> list[str]:
    if not tag or tag == "All":
        return names
    return [n for n in names if extract_initial_tag(n) == tag]


def _render_source_card(
    panels: list[TargetPanel],
    panel_by_name: dict[str, TargetPanel],
    panel_names: list[str],
    panel_labels: dict[str, str],
    bed_by_name: dict[str, Path],
    bed_names: list[str],
    respro_dbs: list[Path],
    db_names: list[str],
) -> None:
    paths = get_paths()
    all_tags = collect_initial_tags([*panel_names, *bed_names])

    with st.container(border=True):
        top_l, top_r = st.columns([3, 1.5])
        with top_l:
            st.markdown('<div class="step-label">Step 1</div>', unsafe_allow_html=True)
            st.markdown("#### Select Input Data")
        with top_r:
            source_mode = st.segmented_control(
                "Input source",
                options=["Run Folder", "Existing CSV"],
                default="Run Folder",
                label_visibility="collapsed",
            ) or "Run Folder"

        if source_mode == "Run Folder":
            run_folders = discover_run_folders()
            if not run_folders:
                st.warning(f"No run folders found under `{paths.display_rel(paths.fastq_dir)}`.")
                return

            c1, c2 = st.columns(2)
            with c1:
                selected_run = st.selectbox(
                    "Sequencing run",
                    options=run_folders,
                    format_func=lambda opt: opt.label,
                )
                fastq_dir = resolve_fastq_dir(selected_run.path)
            with c2:
                illumina_sheets = discover_illumina_sheets(selected_run.path)
                sheet_choices: list[Path | None] = [*illumina_sheets, None]
                selected_sheet = st.selectbox(
                    "Illumina sample sheet",
                    options=sheet_choices,
                    format_func=lambda p: p.name if p is not None else "Scan FASTQ filenames directly",
                )

            m_col, t_col = st.columns([2.2, 1.2])
            with m_col:
                ref_mode = st.segmented_control(
                    "Default reference selection",
                    options=["Paired (FASTA + BED)", "Separate FASTA & BED"],
                    default="Paired (FASTA + BED)",
                ) or "Paired (FASTA + BED)"
            with t_col:
                selected_tag = st.selectbox(
                    "Filter FASTA / BED by virus tag",
                    options=["All", *all_tags],
                    index=0,
                    help="Subselect targets by prefix before the first '_' (e.g. CMV, HSV).",
                )

            filtered_panel_names = _filter_by_tag(panel_names, selected_tag) or panel_names
            filtered_bed_names = _filter_by_tag(bed_names, selected_tag)

            if ref_mode == "Paired (FASTA + BED)":
                c3, c4, c5 = st.columns([2.2, 1.7, 1.3])
                with c3:
                    default_panel_name = st.selectbox(
                        "Default target panel (FASTA + BED)",
                        options=filtered_panel_names,
                        format_func=lambda n: panel_labels[n],
                    )
                    default_panel = panel_by_name[default_panel_name]
                    chosen_bed_obj = default_panel.bed_path
                with c4:
                    default_db_name = st.selectbox(
                        "Default ResPro DB",
                        options=["", *db_names],
                        format_func=lambda n: n if n else "(None)",
                    )
                pair_ok, pair_msg, _, _ = validate_fasta_bed_pair(default_panel.fasta_path, chosen_bed_obj)
                with c5:
                    st.markdown('<div class="btn-spacer"></div>', unsafe_allow_html=True)
                    load_clicked = st.button(
                        "Prepare Sample Sheet",
                        type="primary",
                        use_container_width=True,
                        disabled=not pair_ok,
                    )
                if not pair_ok:
                    st.error(pair_msg)
            else:
                c3, c4, c5, c6 = st.columns([1.7, 1.7, 1.3, 1.3])
                with c3:
                    default_panel_name = st.selectbox(
                        "Default reference FASTA",
                        options=filtered_panel_names,
                        format_func=lambda n: panel_by_name[n].fasta_path.name,
                    )
                    default_panel = panel_by_name[default_panel_name]
                with c4:
                    default_bed_name = st.selectbox(
                        "Default BED file",
                        options=["", *filtered_bed_names],
                        format_func=lambda n: n if n else "(None — unmasked)",
                    )
                    chosen_bed_obj = bed_by_name.get(default_bed_name) if default_bed_name else None
                with c5:
                    default_db_name = st.selectbox(
                        "Default ResPro DB",
                        options=["", *db_names],
                        format_func=lambda n: n if n else "(None)",
                    )
                pair_ok, pair_msg, _, _ = validate_fasta_bed_pair(default_panel.fasta_path, chosen_bed_obj)
                with c6:
                    st.markdown('<div class="btn-spacer"></div>', unsafe_allow_html=True)
                    load_clicked = st.button(
                        "Prepare Sample Sheet",
                        type="primary",
                        use_container_width=True,
                        disabled=not pair_ok,
                    )
                if pair_ok:
                    st.caption(f"✓ {pair_msg}")
                else:
                    st.error(f"✗ {pair_msg}")

            if load_clicked:
                try:
                    default_db = next((d for d in respro_dbs if d.name == default_db_name), None)
                    is_separate = ref_mode == "Separate FASTA & BED"
                    rows, missing, extra = prefill_sample_rows(
                        fastq_dir=fastq_dir,
                        illumina_sheet=selected_sheet,
                        default_panel=default_panel,
                        default_respro_db=default_db,
                        default_bed_override=chosen_bed_obj,
                        use_explicit_bed=is_separate,
                    )
                    df = rows_to_dataframe(rows)
                    sync_fastq_lookup(df)
                    st.session_state["sample_df"] = df
                    st.session_state["latest_edited_df"] = df
                    st.session_state["editor_version"] = st.session_state.get("editor_version", 0) + 1
                    st.session_state["suggested_run_name"] = sanitize_run_name(selected_run.path.name)
                    st.session_state["load_warnings"] = {"missing": missing, "extra": extra}
                    st.session_state["dry_run_result"] = None
                    st.session_state.pop("draft_run", None)
                    st.session_state["_pending_custom_bed"] = is_separate
                    st.session_state["_prev_targets"] = df["target"].tolist() if not df.empty else []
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
                    format_func=lambda p: (
                        f"{display_run_name(p.stem)}  ·  {format_mtime(p.stat().st_mtime)}"
                    ),
                )
            with c2:
                st.markdown('<div class="btn-spacer"></div>', unsafe_allow_html=True)
                if st.button("Load Sheet", type="primary", use_container_width=True):
                    try:
                        rows = load_existing_sheet_as_rows(chosen_existing, panels, respro_dbs)
                        df = rows_to_dataframe(rows)
                        sync_fastq_lookup(df)
                        st.session_state["sample_df"] = df
                        st.session_state["latest_edited_df"] = df
                        st.session_state["editor_version"] = st.session_state.get("editor_version", 0) + 1
                        base = display_run_name(chosen_existing.stem)
                        st.session_state["suggested_run_name"] = (
                            sanitize_run_name(base) if base != "sample_sheet" else "amplicon_run"
                        )
                        st.session_state["load_warnings"] = {"missing": [], "extra": []}
                        st.session_state["dry_run_result"] = None
                        st.session_state.pop("draft_run", None)
                        has_custom_bed = any(
                            (r["bed_override"] or "")
                            != (
                                panel_by_name[r["target"]].bed_path.name
                                if r["target"] in panel_by_name and panel_by_name[r["target"]].bed_path
                                else ""
                            )
                            for r in rows
                        )
                        st.session_state["_pending_custom_bed"] = has_custom_bed
                        st.session_state["_prev_targets"] = df["target"].tolist() if not df.empty else []
                        st.toast(f"Loaded {len(rows)} samples")
                        st.rerun()
                    except Exception as exc:
                        st.error(f"Could not load sheet: {exc}")


def _render_sample_table_card(
    panel_by_name: dict[str, TargetPanel],
    panel_names: list[str],
    panel_labels: dict[str, str],
    bed_by_name: dict[str, Path],
    bed_names: list[str],
    orphan_beds: list[Path],
    db_names: list[str],
) -> tuple[pd.DataFrame, bool]:
    if "_pending_custom_bed" in st.session_state:
        pending_val = bool(st.session_state.pop("_pending_custom_bed"))
        st.session_state["custom_bed_toggle"] = pending_val
        st.session_state["_prev_custom_bed"] = pending_val

    all_tags = collect_initial_tags([*panel_names, *bed_names])

    with st.container(border=True):
        hdr_l, hdr_sel, hdr_m, hdr_r = st.columns([2.6, 1.1, 1.1, 1.1])
        with hdr_l:
            st.markdown('<div class="step-label">Step 2</div>', unsafe_allow_html=True)
            st.markdown("#### Review & Assign Targets")

        cur_snapshot = st.session_state.get("latest_edited_df", st.session_state["sample_df"])
        all_selected = bool(cur_snapshot["include"].all()) if "include" in cur_snapshot else True

        with hdr_sel:
            if st.button("Unselect all" if all_selected else "Select all", use_container_width=True):
                updated_df = cur_snapshot.copy()
                updated_df["include"] = not all_selected
                st.session_state["sample_df"] = updated_df
                st.session_state["latest_edited_df"] = updated_df
                st.session_state["editor_version"] = st.session_state.get("editor_version", 0) + 1
                st.rerun()

        with hdr_m:
            with st.popover("Bulk assign…", use_container_width=True):
                filter_text = st.text_input(
                    "Sample name contains",
                    placeholder="Blank = all rows (e.g. UL5, CMV, Jena)",
                    key="bulk_filter_text",
                )
                bulk_tag = st.selectbox(
                    "Filter targets / BEDs by virus tag",
                    options=["All", *all_tags],
                    index=0,
                    key="bulk_virus_tag",
                )
                bulk_panels = _filter_by_tag(panel_names, bulk_tag)
                bulk_beds = _filter_by_tag(bed_names, bulk_tag)
                bulk_target = st.selectbox(
                    "Target panel / FASTA",
                    options=["(No change)", *bulk_panels],
                    format_func=lambda n: n if n == "(No change)" else panel_labels[n],
                    key="bulk_target",
                )
                bulk_bed = st.selectbox(
                    "BED file",
                    options=["(Auto from target)", "(No change)", "(None)", *bulk_beds],
                    key="bulk_bed",
                )
                bulk_db = st.selectbox(
                    "ResPro DB",
                    options=["(No change)", "(None)", *db_names],
                    key="bulk_db",
                )
                bulk_include = st.selectbox(
                    "Include",
                    options=["(No change)", "Include", "Exclude"],
                    key="bulk_include",
                )
                if st.button("Apply to matching rows", type="primary", use_container_width=True):
                    cur_df = st.session_state.get("latest_edited_df", st.session_state["sample_df"]).copy()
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
                            st.session_state["_pending_custom_bed"] = True
                        elif bulk_bed not in {"(Auto from target)", "(No change)"}:
                            cur_df.loc[mask, "bed_override"] = bulk_bed
                            st.session_state["_pending_custom_bed"] = True
                        if bulk_db == "(None)":
                            cur_df.loc[mask, "respro_db"] = ""
                        elif bulk_db != "(No change)":
                            cur_df.loc[mask, "respro_db"] = bulk_db
                        if bulk_include == "Include":
                            cur_df.loc[mask, "include"] = True
                        elif bulk_include == "Exclude":
                            cur_df.loc[mask, "include"] = False
                        st.session_state["sample_df"] = cur_df
                        st.session_state["latest_edited_df"] = cur_df
                        st.session_state["_prev_targets"] = cur_df["target"].tolist()
                        st.session_state["editor_version"] = st.session_state.get("editor_version", 0) + 1
                        st.toast(f"Updated {matched} sample(s)")
                        st.rerun()

        with hdr_r:
            use_bed_override = st.toggle(
                "Custom BED",
                key="custom_bed_toggle",
                help="Edit BED file independently from reference FASTA",
            )

        # Synchronize bed_override when toggling Custom BED from OFF -> ON.
        prev_custom_bed = st.session_state.get("_prev_custom_bed", False)
        if use_bed_override and not prev_custom_bed:
            synced_df = st.session_state.get("latest_edited_df", st.session_state["sample_df"]).copy()
            synced_df["bed_override"] = [
                (
                    panel_by_name[t].bed_path.name
                    if t in panel_by_name and panel_by_name[t].bed_path
                    else ""
                )
                for t in synced_df["target"]
            ]
            st.session_state["sample_df"] = synced_df
            st.session_state["latest_edited_df"] = synced_df
            st.session_state["_prev_targets"] = synced_df["target"].tolist()
            st.session_state["_prev_custom_bed"] = True
            st.session_state["editor_version"] = st.session_state.get("editor_version", 0) + 1
            st.rerun()
        st.session_state["_prev_custom_bed"] = use_bed_override

        load_warnings = st.session_state.get("load_warnings") or {}
        missing = load_warnings.get("missing") or []
        extra = load_warnings.get("extra") or []
        if missing:
            st.warning(f"{len(missing)} sample(s) in Illumina sheet missing R1/R2 FASTQ: {', '.join(missing)}")
        if extra:
            st.caption(
                f"{len(extra)} extra FASTQ pair(s) in folder not in Illumina sheet: "
                + ", ".join(extra[:8])
                + ("…" if len(extra) > 8 else "")
            )

        visible_cols = ["include", "sample", "target", "respro_db"]
        if use_bed_override:
            visible_cols.append("bed_override")
        visible_cols.extend(["r1_file", "r2_file"])

        editor_key = f"sample_editor_{st.session_state.get('editor_version', 0)}"
        edited_df = st.data_editor(
            st.session_state["sample_df"],
            key=editor_key,
            column_order=visible_cols,
            hide_index=True,
            use_container_width=True,
            height=min(460, 42 + 35 * len(st.session_state["sample_df"])),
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
                "respro_db": st.column_config.SelectboxColumn(
                    "ResPro DB",
                    options=["", *db_names],
                    required=False,
                    width="medium",
                ),
                "bed_override": st.column_config.SelectboxColumn(
                    "BED File",
                    options=["", *bed_names],
                    required=False,
                    width="medium",
                ),
                "r1_file": st.column_config.TextColumn("R1", width="medium"),
                "r2_file": st.column_config.TextColumn("R2", width="medium"),
            },
        )

        # Auto-sync BED when user changes Target/FASTA while Custom BED is active.
        prev_targets = st.session_state.get("_prev_targets", [])
        cur_targets = edited_df["target"].tolist()
        if use_bed_override and len(prev_targets) == len(cur_targets) and prev_targets != cur_targets:
            auto_df = edited_df.copy()
            changed_any = False
            for idx, (old_t, new_t) in enumerate(zip(prev_targets, cur_targets)):
                if old_t != new_t and new_t in panel_by_name:
                    matched_bed = panel_by_name[new_t].bed_path
                    auto_df.iat[idx, auto_df.columns.get_loc("bed_override")] = (
                        matched_bed.name if matched_bed else ""
                    )
                    changed_any = True
            st.session_state["_prev_targets"] = cur_targets
            if changed_any:
                st.session_state["sample_df"] = auto_df
                st.session_state["latest_edited_df"] = auto_df
                st.session_state["editor_version"] = st.session_state.get("editor_version", 0) + 1
                st.rerun()
        else:
            st.session_state["_prev_targets"] = cur_targets

        st.session_state["latest_edited_df"] = edited_df

        # Live BED <-> FASTA compatibility check across all included rows.
        checked_pairs: set[tuple[str, str]] = set()
        for row in edited_df.itertuples(index=False):
            if not getattr(row, "include", True):
                continue
            t_name = str(getattr(row, "target", "") or "").strip()
            panel_obj = panel_by_name.get(t_name)
            if not panel_obj:
                continue
            if use_bed_override:
                b_name = str(getattr(row, "bed_override", "") or "").strip()
                b_obj = bed_by_name.get(b_name) if b_name else None
            else:
                b_obj = panel_obj.bed_path
                b_name = b_obj.name if b_obj else ""
            pair_key = (t_name, b_name)
            if pair_key in checked_pairs:
                continue
            checked_pairs.add(pair_key)
            ok, msg, _, _ = validate_fasta_bed_pair(panel_obj.fasta_path, b_obj)
            if not ok:
                st.error(f"BED/FASTA mismatch: {msg}")

        included_count = int(edited_df["include"].sum()) if "include" in edited_df else len(edited_df)
        foot_l, foot_r = st.columns([2, 2])
        with foot_l:
            st.caption(f"**{included_count}** of {len(edited_df)} samples selected")
        with foot_r:
            if orphan_beds:
                st.caption(f"Unpaired BED file(s): {', '.join(b.name for b in orphan_beds)}")

    return edited_df, use_bed_override


def _render_launch_card(
    edited_df: pd.DataFrame,
    panels: list[TargetPanel],
    respro_dbs: list[Path],
    all_beds: list[Path],
    use_bed_override: bool,
) -> None:
    paths = get_paths()

    with st.container(border=True):
        st.markdown('<div class="step-label">Step 3</div>', unsafe_allow_html=True)
        st.markdown("#### Validate & Launch")

        default_run_name = st.session_state.get("suggested_run_name") or "amplicon_run"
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
            cores = st.slider(
                "CPU cores",
                min_value=1,
                max_value=paths.max_cores,
                value=paths.max_cores,
            )
            notemp = st.checkbox(
                "Keep temporary files (`--notemp`)",
                value=False,
                help="Retain intermediate trimmed/mapped files instead of deleting them after completion.",
            )

        preview_cmd = " ".join(build_snakemake_command(cores=cores, dry_run=False, notemp=notemp))
        with st.expander("Snakemake command", expanded=False):
            st.code(preview_cmd, language="bash")

        active = get_active_run()

        def _validate_and_persist() -> tuple[int, str, Path, Path, list[str]]:
            records, errs = resolve_rows_to_sheet_records(
                rows=df_to_rows(edited_df),
                panels=panels,
                respro_dbs=respro_dbs,
                all_beds=all_beds,
                use_bed_override=use_bed_override,
            )
            if errs:
                return 0, "", Path(), Path(), errs

            run_id = get_or_create_draft_run_id(base_run_name)
            target_res_dir = (paths.results_dir / run_id).resolve()
            target_sheet_path = (paths.sample_sheets_dir / f"{run_id}.csv").resolve()
            write_sample_sheet(records, target_sheet_path)
            update_config_yaml_in_place(
                {"sample_sheet": str(target_sheet_path), "res_dir": str(target_res_dir)}
            )
            return len(records), run_id, target_sheet_path, target_res_dir, []

        b1, b2, b3 = st.columns([1.2, 1.4, 1.6])
        with b1:
            save_only = st.button("Save Sheet Only", use_container_width=True, disabled=bool(active))
        with b2:
            dry_clicked = st.button("Save & Dry-Run", use_container_width=True, disabled=bool(active))
        with b3:
            start_clicked = st.button(
                "Save & Start Run",
                type="primary",
                use_container_width=True,
                disabled=bool(active),
            )

        if active:
            st.caption("Saving, dry-run, and launch are paused while another run is active. Check **Monitor**.")

        if save_only:
            count, _rid, _sheet, _res, errs = _validate_and_persist()
            if errs:
                for e in errs:
                    st.error(e)
            else:
                st.success(f"Saved {count} validated sample(s) for `{base_run_name}` and updated `config.yaml`.")

        if dry_clicked:
            count, _rid, _sheet, _res, errs = _validate_and_persist()
            if errs:
                for e in errs:
                    st.error(e)
            else:
                with st.spinner("Running Snakemake dry-run…"):
                    rc, output, summary = run_snakemake_sync(cores=cores, dry_run=True, notemp=notemp)
                st.session_state["dry_run_result"] = {
                    "rc": rc,
                    "output": output,
                    "summary": summary,
                    "count": count,
                }

        if start_clicked:
            count, run_id, target_sheet_path, target_res_dir, errs = _validate_and_persist()
            if errs:
                for e in errs:
                    st.error(e)
            else:
                try:
                    started = start_full_run(
                        run_name=base_run_name,
                        sample_sheet_path=target_sheet_path,
                        res_dir=target_res_dir,
                        cores=cores,
                        notemp=notemp,
                        run_id=run_id,
                    )
                    run_meta_dir = Path(started["log_file"]).parent
                    if target_sheet_path.is_file():
                        shutil.copy2(target_sheet_path, run_meta_dir / "sample_sheet.csv")
                    if paths.config_file.is_file():
                        shutil.copy2(paths.config_file, run_meta_dir / "config.yaml")
                    st.session_state.pop("draft_run", None)
                    st.session_state["_redirect_page"] = "Monitor"
                    st.toast(f"Started run {base_run_name} ({count} samples)")
                    st.rerun()
                except Exception as exc:
                    st.error(f"Could not launch run: {exc}")

        dry_res = st.session_state.get("dry_run_result")
        if dry_res:
            rc = dry_res["rc"]
            summary = dry_res["summary"]
            if rc == 0:
                if summary.get("nothing_to_do"):
                    st.info("Dry-run passed: all target outputs already exist (nothing to do).")
                else:
                    jobs = summary.get("total_jobs")
                    msg = f"Dry-run passed ({jobs} jobs planned)." if jobs is not None else "Dry-run passed."
                    st.success(msg)
            else:
                st.error(f"Dry-run failed (exit code {rc}).")
            with st.expander("Dry-run log", expanded=(rc != 0)):
                st.code(dry_res["output"], language="text")


def render_new_run_page() -> None:
    paths = get_paths()
    st.title("New Run")
    st.markdown(
        '<div class="page-subtitle">Select a sequencing run, assign reference panels and ResPro databases per sample, then validate and launch.</div>',
        unsafe_allow_html=True,
    )

    panels, orphan_beds = discover_reference_panels()
    all_beds = discover_all_beds()
    respro_dbs = discover_respro_dbs()

    if not panels:
        st.error(f"No reference FASTA files found in `{paths.display_rel(paths.ref_dir)}`.")
        return

    panel_by_name = {p.name: p for p in panels}
    panel_names = [p.name for p in panels]
    panel_labels = {p.name: p.label for p in panels}
    bed_by_name = {b.name: b for b in all_beds}
    bed_names = [b.name for b in all_beds]
    db_names = [d.name for d in respro_dbs]

    _render_source_card(
        panels=panels,
        panel_by_name=panel_by_name,
        panel_names=panel_names,
        panel_labels=panel_labels,
        bed_by_name=bed_by_name,
        bed_names=bed_names,
        respro_dbs=respro_dbs,
        db_names=db_names,
    )

    if "sample_df" not in st.session_state or st.session_state["sample_df"].empty:
        return

    st.markdown("")
    edited_df, use_bed_override = _render_sample_table_card(
        panel_by_name=panel_by_name,
        panel_names=panel_names,
        panel_labels=panel_labels,
        bed_by_name=bed_by_name,
        bed_names=bed_names,
        orphan_beds=orphan_beds,
        db_names=db_names,
    )

    st.markdown("")
    _render_launch_card(
        edited_df=edited_df,
        panels=panels,
        respro_dbs=respro_dbs,
        all_beds=all_beds,
        use_bed_override=use_bed_override,
    )
