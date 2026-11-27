"""Streamlit web UI for configuring, running, and monitoring CVG_Amplicon_Flow."""

from __future__ import annotations

import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

# Ensure workspace root is importable regardless of working directory.
_WORKSPACE_ROOT = Path(__file__).resolve().parent.parent
if str(_WORKSPACE_ROOT) not in sys.path:
    sys.path.insert(0, str(_WORKSPACE_ROOT))

from workflow_ui.backend import (
    CONFIG_REL,
    RESULTS_ROOT,
    SAMPLE_SHEETS_DIR,
    WORKSPACE_ROOT,
    build_curated_results_zip,
    build_snakemake_command,
    cancel_run,
    discover_all_beds,
    discover_existing_sample_sheets,
    discover_illumina_sheets,
    discover_reference_panels,
    discover_respro_dbs,
    discover_result_directories,
    discover_run_folders,
    get_active_run,
    list_run_deliverables,
    list_ui_runs,
    load_existing_sheet_as_rows,
    parse_snakemake_progress,
    prefill_sample_rows,
    read_config_yaml,
    resolve_fastq_dir,
    resolve_rows_to_sheet_records,
    run_snakemake_sync,
    sanitize_run_name,
    start_full_run,
    update_config_yaml_in_place,
    write_sample_sheet,
)

st.set_page_config(
    page_title="CVG Amplicon Flow",
    page_icon="🧬",
    layout="wide",
)


def _format_elapsed(started_iso: str | None, finished_iso: str | None = None) -> str:
    if not started_iso:
        return "-"
    try:
        start = datetime.fromisoformat(started_iso)
        end = datetime.fromisoformat(finished_iso) if finished_iso else datetime.now(timezone.utc)
        secs = max(0, int((end - start).total_seconds()))
        mins, rem = divmod(secs, 60)
        hrs, mins = divmod(mins, 60)
        if hrs:
            return f"{hrs}h {mins:02d}m {rem:02d}s"
        return f"{mins}m {rem:02d}s"
    except Exception:
        return "-"


def _rows_to_dataframe(rows: list[dict[str, Any]]) -> pd.DataFrame:
    enriched = []
    for row in rows:
        r1 = str(row.get("r1") or "")
        r2 = str(row.get("r2") or "")
        enriched.append(
            {
                "include": bool(row.get("include", True)),
                "sample": str(row.get("sample") or ""),
                "target": str(row.get("target") or ""),
                "respro_db": str(row.get("respro_db") or ""),
                "bed_override": str(row.get("bed_override") or ""),
                "r1_file": Path(r1).name if r1 else "",
                "r2_file": Path(r2).name if r2 else "",
                "r1": r1,
                "r2": r2,
            }
        )
    return pd.DataFrame(enriched)


def _sync_fastq_lookup(df: pd.DataFrame) -> None:
    lookup = st.session_state.setdefault("fastq_lookup", {})
    for row in df.itertuples(index=False):
        if row.r1_file and row.r1:
            lookup[(row.r1_file, row.r2_file)] = (row.r1, row.r2)


def _df_to_rows(df: pd.DataFrame) -> list[dict[str, Any]]:
    lookup: dict[tuple[str, str], tuple[str, str]] = st.session_state.get("fastq_lookup", {})
    rows: list[dict[str, Any]] = []
    for row in df.to_dict(orient="records"):
        r1 = str(row.get("r1") or "")
        r2 = str(row.get("r2") or "")
        if (not r1 or not r2) and (row.get("r1_file"), row.get("r2_file")) in lookup:
            r1, r2 = lookup[(row["r1_file"], row["r2_file"])]
        row["r1"] = r1
        row["r2"] = r2
        rows.append(row)
    return rows


def _render_sidebar() -> None:
    with st.sidebar:
        st.title("CVG Amplicon Flow")
        st.caption("Internal workflow launcher & monitor")

        active = get_active_run()
        if active:
            prog = parse_snakemake_progress(Path(active["log_file"]))
            st.warning(f"Run active: **{active.get('run_name')}**")
            if prog["total_steps"] > 0:
                st.progress(min(100, prog["percent"]) / 100.0)
                st.caption(
                    f"{prog['completed_steps']} / {prog['total_steps']} steps ({prog['percent']}%) · "
                    f"Elapsed {_format_elapsed(active.get('started_at'))}"
                )
            else:
                st.caption(f"Starting… Elapsed {_format_elapsed(active.get('started_at'))}")
        else:
            st.success("Idle — ready for a new run")

        st.divider()
        cfg = read_config_yaml()
        st.markdown("**Current `config.yaml` targets**")
        st.caption(f"Sample sheet: `{Path(str(cfg.get('sample_sheet', ''))).name}`")
        res_dir_str = str(cfg.get("res_dir", ""))
        try:
            rel_res = Path(res_dir_str).resolve().relative_to(WORKSPACE_ROOT.resolve())
            st.caption(f"Output dir: `{rel_res}`")
        except Exception:
            st.caption(f"Output dir: `{res_dir_str}`")

        st.divider()
        if st.button("Refresh workspace files", use_container_width=True):
            st.rerun()


def _render_setup_tab() -> None:
    st.header("1. Sample Sheet & Run Setup")

    panels, orphan_beds = discover_reference_panels()
    all_beds = discover_all_beds()
    respro_dbs = discover_respro_dbs()

    if not panels:
        st.error("No reference FASTA files found in `input/reference/`.")
        return

    if orphan_beds:
        orphan_names = ", ".join(b.name for b in orphan_beds)
        st.info(
            f"Note: {len(orphan_beds)} BED file(s) in `input/bed/` have no identically named FASTA "
            f"in `input/reference/`: `{orphan_names}`. Enable **Custom BED override** below if you need to select them."
        )

    panel_by_name = {p.name: p for p in panels}
    panel_names = [p.name for p in panels]
    panel_labels = {p.name: p.label for p in panels}
    db_names = [d.name for d in respro_dbs]
    bed_names = [b.name for b in all_beds]

    source_mode = st.radio(
        "How would you like to initialize the sample sheet?",
        options=["From Sequencing Run Folder", "Load Existing Sample Sheet"],
        horizontal=True,
    )

    if source_mode == "From Sequencing Run Folder":
        run_folders = discover_run_folders()
        if not run_folders:
            st.warning("No sequencing run folders found under `input/fastq/`.")
        else:
            col1, col2 = st.columns([2, 2])
            with col1:
                selected_run = st.selectbox(
                    "Sequencing run folder (newest first)",
                    options=run_folders,
                    format_func=lambda opt: opt.label,
                )
                fastq_dir = resolve_fastq_dir(selected_run.path)
                st.caption(f"FASTQ folder: `{fastq_dir}`")

            with col2:
                illumina_sheets = discover_illumina_sheets(selected_run.path)
                sheet_choices: list[Path | None] = [*illumina_sheets, None]
                selected_sheet = st.selectbox(
                    "Illumina sample sheet",
                    options=sheet_choices,
                    format_func=lambda p: p.name if p is not None else "No sheet — scan FASTQ filenames directly",
                )
                if not illumina_sheets:
                    st.caption("No `.csv` found in this folder; FASTQ files will be scanned directly.")

            col3, col4, col5 = st.columns([2, 2, 1.5])
            with col3:
                default_panel_name = st.selectbox(
                    "Default Target Panel (FASTA + BED pair)",
                    options=panel_names,
                    format_func=lambda n: panel_labels[n],
                )
            with col4:
                default_db_name = st.selectbox(
                    "Default ResPro Database",
                    options=["", *db_names],
                    format_func=lambda n: n if n else "(None)",
                )
            with col5:
                st.write("")
                st.write("")
                load_clicked = st.button("Load / Prefill Samples", type="primary", use_container_width=True)

            if load_clicked:
                try:
                    default_panel = panel_by_name[default_panel_name]
                    default_db = next((d for d in respro_dbs if d.name == default_db_name), None)
                    rows, missing, extra = prefill_sample_rows(
                        fastq_dir=fastq_dir,
                        illumina_sheet=selected_sheet,
                        default_panel=default_panel,
                        default_respro_db=default_db,
                    )
                    df = _rows_to_dataframe(rows)
                    _sync_fastq_lookup(df)
                    st.session_state["sample_df"] = df
                    st.session_state["editor_version"] = st.session_state.get("editor_version", 0) + 1
                    st.session_state["suggested_run_name"] = sanitize_run_name(selected_run.path.name)
                    st.session_state["load_warnings"] = {"missing": missing, "extra": extra}
                    st.session_state["dry_run_result"] = None
                    if rows:
                        st.success(f"Loaded {len(rows)} matched sample(s) from `{selected_run.path.name}`.")
                    else:
                        st.warning("No matching R1/R2 FASTQ pairs were found.")
                except Exception as exc:
                    st.error(f"Failed to load samples: {exc}")
    else:
        existing_sheets = discover_existing_sample_sheets()
        if not existing_sheets:
            st.warning("No existing sample sheets found in `input/sample_sheets/amplicon_flow/`.")
        else:
            col1, col2 = st.columns([3, 1])
            with col1:
                chosen_existing = st.selectbox(
                    "Existing pipeline sample sheet",
                    options=existing_sheets,
                    format_func=lambda p: p.name,
                )
            with col2:
                st.write("")
                st.write("")
                if st.button("Load Sheet", type="primary", use_container_width=True):
                    try:
                        rows = load_existing_sheet_as_rows(chosen_existing, panels, respro_dbs)
                        df = _rows_to_dataframe(rows)
                        _sync_fastq_lookup(df)
                        st.session_state["sample_df"] = df
                        st.session_state["editor_version"] = st.session_state.get("editor_version", 0) + 1
                        stem = chosen_existing.stem
                        st.session_state["suggested_run_name"] = (
                            sanitize_run_name(stem) if stem != "sample_sheet" else "amplicon_run"
                        )
                        st.session_state["load_warnings"] = {"missing": [], "extra": []}
                        st.session_state["dry_run_result"] = None
                        st.success(f"Loaded {len(rows)} sample(s) from `{chosen_existing.name}`.")
                    except Exception as exc:
                        st.error(f"Failed to load sample sheet: {exc}")

    # Display load warnings if any.
    load_warnings = st.session_state.get("load_warnings") or {}
    missing = load_warnings.get("missing") or []
    extra = load_warnings.get("extra") or []
    if missing:
        st.warning(
            f"**{len(missing)} sample(s) in the Illumina sheet had no R1/R2 pair in the FASTQ folder:** "
            + ", ".join(missing)
        )
    if extra:
        with st.expander(f"{len(extra)} additional FASTQ pair(s) in folder not listed in Illumina sheet"):
            st.write(", ".join(extra))

    if "sample_df" not in st.session_state or st.session_state["sample_df"].empty:
        st.info("Select a run folder above and click **Load / Prefill Samples** to begin.")
        return

    st.divider()
    st.subheader("Adapt Per-Sample Targets & ResPro Databases")

    # Bulk-edit helper for large runs.
    with st.expander("Bulk assign by sample name filter (handy for mixed runs)", expanded=True):
        b1, b2, b3, b4, b5 = st.columns([2, 2, 1.8, 1.3, 1.2])
        with b1:
            filter_text = st.text_input(
                "Sample name contains (blank = all)",
                placeholder="e.g. UL5, CMV, 4P",
                key="bulk_filter_text",
            )
        with b2:
            bulk_target = st.selectbox(
                "Set Target Panel",
                options=["(No change)", *panel_names],
                format_func=lambda n: n if n == "(No change)" else panel_labels[n],
                key="bulk_target",
            )
        with b3:
            bulk_db = st.selectbox(
                "Set ResPro DB",
                options=["(No change)", "(None)", *db_names],
                key="bulk_db",
            )
        with b4:
            bulk_include = st.selectbox(
                "Include",
                options=["(No change)", "Include", "Exclude"],
                key="bulk_include",
            )
        with b5:
            st.write("")
            st.write("")
            apply_bulk = st.button("Apply Bulk", use_container_width=True)

        if apply_bulk:
            cur_df = st.session_state.get("latest_edited_df", st.session_state["sample_df"]).copy()
            needle = filter_text.strip().lower()
            if needle:
                mask = cur_df["sample"].astype(str).str.lower().str.contains(needle, regex=False)
            else:
                mask = pd.Series(True, index=cur_df.index)

            matched_count = int(mask.sum())
            if matched_count == 0:
                st.warning(f"No samples matched `{filter_text}`.")
            else:
                if bulk_target != "(No change)":
                    cur_df.loc[mask, "target"] = bulk_target
                    panel_bed = panel_by_name[bulk_target].bed_path
                    cur_df.loc[mask, "bed_override"] = panel_bed.name if panel_bed else ""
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
                st.session_state["editor_version"] = st.session_state.get("editor_version", 0) + 1
                st.success(f"Updated {matched_count} sample(s).")
                st.rerun()

    use_bed_override = st.checkbox(
        "Advanced: allow selecting BED file independently from FASTA",
        value=False,
        help="By default, each Target Panel automatically pairs its matching FASTA and BED file.",
    )

    visible_columns = ["include", "sample", "target", "respro_db"]
    if use_bed_override:
        visible_columns.append("bed_override")
    visible_columns.extend(["r1_file", "r2_file"])

    editor_key = f"sample_editor_{st.session_state.get('editor_version', 0)}"
    edited_df = st.data_editor(
        st.session_state["sample_df"],
        key=editor_key,
        column_order=visible_columns,
        hide_index=True,
        use_container_width=True,
        num_rows="fixed",
        disabled=["r1_file", "r2_file"],
        column_config={
            "include": st.column_config.CheckboxColumn("Include", width="small"),
            "sample": st.column_config.TextColumn("Sample", width="medium"),
            "target": st.column_config.SelectboxColumn(
                "Target Panel (FASTA + BED)",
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
                "BED Override",
                options=["", *bed_names],
                required=False,
                width="medium",
            ),
            "r1_file": st.column_config.TextColumn("R1 FASTQ", width="medium"),
            "r2_file": st.column_config.TextColumn("R2 FASTQ", width="medium"),
        },
    )
    st.session_state["latest_edited_df"] = edited_df

    included_count = int(edited_df["include"].sum()) if "include" in edited_df else len(edited_df)
    st.caption(f"Selected **{included_count}** of **{len(edited_df)}** sample(s).")

    st.divider()
    st.subheader("Output Folder & Save Configuration")

    default_run_name = st.session_state.get("suggested_run_name") or "amplicon_run"
    c1, c2 = st.columns([2, 2])
    with c1:
        run_name_input = st.text_input(
            "Run name (creates a dedicated output folder & sample sheet)",
            value=default_run_name,
            help="Used for `results/amplicon_flow/<run_name>` and `input/sample_sheets/amplicon_flow/<run_name>.csv`.",
        )
        run_name = sanitize_run_name(run_name_input)
        target_res_dir = (RESULTS_ROOT / run_name).resolve()
        target_sheet_path = (SAMPLE_SHEETS_DIR / f"{run_name}.csv").resolve()
    with c2:
        st.markdown("**Resolved output paths**")
        st.caption(f"Sample sheet: `input/sample_sheets/amplicon_flow/{run_name}.csv`")
        st.caption(f"Results dir: `results/amplicon_flow/{run_name}`")
        st.caption(f"Config edited in place: `{CONFIG_REL}`")

    if target_res_dir.exists() and any(target_res_dir.iterdir()):
        st.warning(
            f"Output folder `results/amplicon_flow/{run_name}` already contains files. "
            "Snakemake will reuse existing outputs or update changed targets — change the run name if you want a clean folder."
        )

    # Optional advanced config.yaml overrides.
    current_cfg = read_config_yaml()
    config_overrides: dict[str, Any] = {}
    with st.expander("Optional: adjust workflow parameters in `config.yaml`", expanded=False):
        st.caption("Leave unchanged to keep the lab defaults. Changes are saved in place to `config.yaml`.")
        ac1, ac2, ac3 = st.columns(3)
        with ac1:
            config_overrides["cons_ivar_min_depth"] = st.number_input(
                "Consensus min depth (`cons_ivar_min_depth`)",
                min_value=1,
                max_value=10000,
                value=int(current_cfg.get("cons_ivar_min_depth", 20)),
            )
            config_overrides["cons_ivar_min_consensus_frequency"] = st.number_input(
                "Consensus min freq (`cons_ivar_min_consensus_frequency`)",
                min_value=0.0,
                max_value=1.0,
                step=0.05,
                value=float(current_cfg.get("cons_ivar_min_consensus_frequency", 0.75)),
            )
        with ac2:
            config_overrides["lofreq_filter_v"] = st.number_input(
                "LoFreq min depth (`lofreq_filter_v`)",
                min_value=1,
                max_value=10000,
                value=int(current_cfg.get("lofreq_filter_v", 20)),
            )
            config_overrides["lofreq_filter_a"] = st.number_input(
                "LoFreq min AF (`lofreq_filter_a`)",
                min_value=0.0,
                max_value=1.0,
                step=0.01,
                value=float(current_cfg.get("lofreq_filter_a", 0.1)),
            )
        with ac3:
            config_overrides["respro_min_depth"] = st.number_input(
                "ResPro min depth (`respro_min_depth`)",
                min_value=1,
                max_value=10000,
                value=int(current_cfg.get("respro_min_depth", 10)),
            )
            config_overrides["respro_min_af"] = st.number_input(
                "ResPro min AF (`respro_min_af`)",
                min_value=0.0,
                max_value=1.0,
                step=0.01,
                value=float(current_cfg.get("respro_min_af", 0.01)),
            )

    if st.button("Validate & Save Configuration", type="primary"):
        rows_to_validate = _df_to_rows(edited_df)
        records, errors = resolve_rows_to_sheet_records(
            rows=rows_to_validate,
            panels=panels,
            respro_dbs=respro_dbs,
            all_beds=all_beds,
            use_bed_override=use_bed_override,
        )
        if errors:
            st.error("Validation failed — please fix the issues below before saving:")
            for err in errors:
                st.markdown(f"- {err}")
        else:
            write_sample_sheet(records, target_sheet_path)
            updates = {
                "sample_sheet": str(target_sheet_path),
                "res_dir": str(target_res_dir),
                **config_overrides,
            }
            update_config_yaml_in_place(updates)
            st.session_state["last_saved_run"] = {
                "run_name": run_name,
                "sample_sheet": str(target_sheet_path),
                "res_dir": str(target_res_dir),
                "sample_count": len(records),
            }
            st.session_state["dry_run_result"] = None
            st.success(
                f"Validated and saved **{len(records)} sample(s)** to `{target_sheet_path.name}` "
                f"and updated `{CONFIG_REL}`. Proceed to **2. Dry-Run, Start & Monitor**."
            )


@st.fragment(run_every=5)
def _render_live_monitor() -> None:
    st.subheader("Run Monitor")
    runs = list_ui_runs()
    if not runs:
        st.info("No workflow runs have been launched from this UI yet.")
        return

    active = next((r for r in runs if r.get("status") == "running"), None)
    focus_run = active or runs[0]

    status = str(focus_run.get("status", "unknown")).upper()
    prog = parse_snakemake_progress(Path(focus_run["log_file"]))

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Run", focus_run.get("run_name", "-"))
    m2.metric("Status", status)
    m3.metric(
        "Progress",
        f"{prog['completed_steps']}/{prog['total_steps']} ({prog['percent']}%)"
        if prog["total_steps"]
        else ("Done" if status == "COMPLETED" else "Initializing…"),
    )
    m4.metric("Elapsed", _format_elapsed(focus_run.get("started_at"), focus_run.get("finished_at")))

    if prog["total_steps"] > 0:
        st.progress(min(100, prog["percent"]) / 100.0)
    elif status == "COMPLETED":
        st.progress(1.0)

    btn_col1, btn_col2 = st.columns([1, 1])
    with btn_col1:
        if status == "RUNNING":
            if st.button("Cancel Active Run", type="secondary", use_container_width=True):
                if cancel_run(focus_run):
                    st.warning("Cancellation signal sent to Snakemake. Waiting for clean shutdown…")
                else:
                    st.info("Process is no longer running.")
    with btn_col2:
        log_path = Path(focus_run["log_file"])
        if log_path.is_file():
            st.download_button(
                "Download Full Snakemake Log",
                data=log_path.read_bytes(),
                file_name=f"{focus_run.get('run_id', 'snakemake')}.log",
                mime="text/plain",
                use_container_width=True,
            )

    with st.expander("Live log tail (last 100 lines)", expanded=(status in {"RUNNING", "FAILED"})):
        st.code(prog["tail"] or "(Log is empty so far…)", language="text")

    if len(runs) > 1:
        with st.expander("Recent UI Run History", expanded=False):
            hist_rows = [
                {
                    "Run": r.get("run_name"),
                    "Status": str(r.get("status", "")).upper(),
                    "Cores": r.get("cores"),
                    "Started (UTC)": (r.get("started_at") or "")[:19].replace("T", " "),
                    "Duration": _format_elapsed(r.get("started_at"), r.get("finished_at")),
                    "Output Dir": r.get("res_dir"),
                }
                for r in runs[:15]
            ]
            st.dataframe(pd.DataFrame(hist_rows), hide_index=True, use_container_width=True)


def _render_run_tab() -> None:
    st.header("2. Dry-Run, Start & Monitor")

    cfg = read_config_yaml()
    sheet_path = Path(str(cfg.get("sample_sheet", "")))
    res_dir = Path(str(cfg.get("res_dir", "")))
    run_name = res_dir.name if res_dir.name else "amplicon_run"

    sample_count = 0
    if sheet_path.is_file():
        try:
            sample_count = len(pd.read_csv(sheet_path))
        except Exception:
            sample_count = 0

    c1, c2, c3 = st.columns(3)
    c1.metric("Configured Run", run_name)
    c2.metric("Samples in Sheet", sample_count)
    c3.metric("Sheet File", sheet_path.name if sheet_path.name else "Missing")
    st.caption(f"Sample sheet: `{sheet_path}`")
    st.caption(f"Results dir: `{res_dir}`")

    if not sheet_path.is_file():
        st.error("Configured sample sheet does not exist yet. Save your configuration in Tab 1 first.")
        return

    cores = st.slider(
        "CPU cores to use (`--cores`)",
        min_value=1,
        max_value=45,
        value=45,
        help="Default is 45 cores (maximum recommended for this server).",
    )

    preview_cmd = " ".join(build_snakemake_command(cores=cores, dry_run=False))
    with st.expander("Show exact Snakemake command", expanded=False):
        st.code(preview_cmd, language="bash")

    active = get_active_run()

    col_dry, col_run = st.columns(2)
    with col_dry:
        if st.button("Step A: Dry-Run Check (`snakemake -n`)", use_container_width=True, disabled=bool(active)):
            with st.spinner("Running Snakemake dry-run…"):
                rc, output, summary = run_snakemake_sync(cores=cores, dry_run=True)
            st.session_state["dry_run_result"] = {"rc": rc, "output": output, "summary": summary}

    with col_run:
        start_disabled = bool(active)
        if st.button(
            "Step B: Start Full Pipeline Run",
            type="primary",
            use_container_width=True,
            disabled=start_disabled,
        ):
            try:
                started = start_full_run(
                    run_name=run_name,
                    sample_sheet_path=sheet_path,
                    res_dir=res_dir,
                    cores=cores,
                )
                # Keep a provenance copy of config & sample sheet in the UI run metadata directory.
                run_meta_dir = Path(started["log_file"]).parent
                if sheet_path.is_file():
                    shutil.copy2(sheet_path, run_meta_dir / sheet_path.name)
                cfg_abs = WORKSPACE_ROOT / CONFIG_REL
                if cfg_abs.is_file():
                    shutil.copy2(cfg_abs, run_meta_dir / "config.yaml")
                st.success(f"Launched Snakemake run **{run_name}** in the background (PID {started['wrapper_pid']}).")
                st.rerun()
            except Exception as exc:
                st.error(f"Could not start run: {exc}")

    if active:
        st.info("Dry-run and new launches are paused while a Snakemake run is active.")

    dry_res = st.session_state.get("dry_run_result")
    if dry_res:
        rc = dry_res["rc"]
        summary = dry_res["summary"]
        if rc == 0:
            if summary.get("nothing_to_do"):
                st.info("Dry-run passed: **Nothing to be done** (all target outputs already exist).")
            else:
                total_jobs = summary.get("total_jobs")
                jobs_msg = f" (**{total_jobs} jobs planned**)" if total_jobs is not None else ""
                st.success(f"Dry-run passed{jobs_msg}. Ready to launch the full run.")
        else:
            st.error(f"Dry-run failed (exit code {rc}). Check the output below.")
        with st.expander("Dry-run output", expanded=(rc != 0)):
            st.code(dry_res["output"], language="text")

    st.divider()
    _render_live_monitor()

    if not active:
        with st.expander("Troubleshooting: unlock Snakemake directory", expanded=False):
            st.caption(
                "Only use this if a previous Snakemake run crashed unexpectedly and reports a locked working directory."
            )
            if st.button("Run `snakemake --unlock`"):
                with st.spinner("Unlocking…"):
                    rc, out, _ = run_snakemake_sync(cores=1, dry_run=False, unlock=True)
                if rc == 0:
                    st.success("Directory unlocked.")
                else:
                    st.error(f"Unlock failed (exit code {rc}).")
                st.code(out, language="text")


def _render_results_tab() -> None:
    st.header("3. Results & Download")

    result_dirs = discover_result_directories()
    if not result_dirs:
        st.info("No pipeline results found under `results/amplicon_flow/` yet.")
        return

    selected = st.selectbox(
        "Select a completed run",
        options=result_dirs,
        format_func=lambda item: (
            f"{item['label']}  —  {item['sample_count']} sample(s)"
            + ("  [Report ready]" if item["has_report"] else "  [In progress / no summary]")
        ),
    )

    res_dir: Path = selected["path"]
    deliverables = list_run_deliverables(res_dir)
    respro_count = sum(1 for d in deliverables if d["respro"] is not None)

    c1, c2, c3 = st.columns(3)
    c1.metric("Samples with outputs", len(deliverables))
    c2.metric("ResPro reports", respro_count)
    c3.metric("Summary HTML", "Ready" if selected["has_report"] else "Not yet generated")
    st.caption(f"Folder: `{res_dir}`")

    dl_col1, dl_col2 = st.columns(2)
    with dl_col1:
        report_path: Path | None = selected.get("report_path")
        if report_path and report_path.is_file():
            st.download_button(
                "Download `report_summary.html`",
                data=report_path.read_bytes(),
                file_name=f"{res_dir.name}_report_summary.html",
                mime="text/html",
                type="primary",
                use_container_width=True,
            )

    with dl_col2:
        include_bams = st.checkbox("Include `.bam` / `.bai` files in ZIP (much larger)", value=False)
        if st.button("Prepare Curated Results ZIP", use_container_width=True):
            with st.spinner("Packaging results…"):
                zip_bytes = build_curated_results_zip(res_dir, include_bams=include_bams)
            st.session_state["prepared_zip"] = {
                "run_name": res_dir.name,
                "bytes": zip_bytes,
                "include_bams": include_bams,
            }

        prepared = st.session_state.get("prepared_zip")
        if prepared and prepared["run_name"] == res_dir.name:
            size_mb = len(prepared["bytes"]) / (1024 * 1024)
            st.download_button(
                f"Download `{res_dir.name}_results.zip` ({size_mb:.1f} MB)",
                data=prepared["bytes"],
                file_name=f"{res_dir.name}_results.zip",
                mime="application/zip",
                use_container_width=True,
            )

    if selected.get("report_path") and Path(selected["report_path"]).is_file():
        if st.checkbox("Preview `report_summary.html` inline", value=False):
            html_content = Path(selected["report_path"]).read_text(encoding="utf-8", errors="replace")
            components.html(html_content, height=850, scrolling=True)

    if deliverables:
        st.subheader("Per-Sample Outputs")
        summary_df = pd.DataFrame(
            [
                {
                    "Sample": d["sample"],
                    "Consensus": "✓" if d["consensus"] else "",
                    "VCF": "✓" if d["vcf"] else "",
                    "Variants TSV": "✓" if d["variants"] else "",
                    "BAMdash Plot": "✓" if d["plot"] else "",
                    "ResPro Report": "✓" if d["respro"] else "",
                }
                for d in deliverables
            ]
        )
        st.dataframe(summary_df, hide_index=True, use_container_width=True)

        chosen_sample = st.selectbox(
            "Download individual files for sample",
            options=deliverables,
            format_func=lambda d: d["sample"],
        )
        file_cols = st.columns(5)
        items = [
            ("Consensus FASTA", chosen_sample["consensus"], "text/plain"),
            ("VCF", chosen_sample["vcf"], "text/plain"),
            ("Variants TSV", chosen_sample["variants"], "text/tab-separated-values"),
            ("BAMdash HTML", chosen_sample["plot"], "text/html"),
            ("ResPro HTML", chosen_sample["respro"], "text/html"),
        ]
        for col, (label, path_obj, mime) in zip(file_cols, items):
            with col:
                if path_obj and path_obj.is_file():
                    st.download_button(
                        label,
                        data=path_obj.read_bytes(),
                        file_name=path_obj.name,
                        mime=mime,
                        use_container_width=True,
                    )
                else:
                    st.caption(f"{label}: —")


def main() -> None:
    _render_sidebar()
    tab1, tab2, tab3 = st.tabs(
        [
            "1. Sample Sheet & Setup",
            "2. Dry-Run, Start & Monitor",
            "3. Results & Download",
        ]
    )
    with tab1:
        _render_setup_tab()
    with tab2:
        _render_run_tab()
    with tab3:
        _render_results_tab()


if __name__ == "__main__":
    main()
