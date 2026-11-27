"""Clean Streamlit web UI for CVG_Amplicon_Flow."""

from __future__ import annotations

import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

_WORKSPACE_ROOT = Path(__file__).resolve().parent.parent
if str(_WORKSPACE_ROOT) not in sys.path:
    sys.path.insert(0, str(_WORKSPACE_ROOT))

from workflow_ui.backend import (
    CONFIG_REL,
    CONFIG_SECTIONS,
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
    ensure_static_results_link,
    extract_snakemake_rule_errors,
    get_active_run,
    get_static_report_url,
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
    initial_sidebar_state="expanded",
)

ensure_static_results_link()

CUSTOM_CSS = """
<style>
  /* Clean clinical/lab layout with generous breathing room */
  #MainMenu, footer, [data-testid="stDeployButton"] { visibility: hidden; }
  .block-container {
    padding-top: 2rem;
    padding-bottom: 3rem;
    max-width: 1220px;
  }
  [data-testid="stSidebar"] {
    background-color: #FFFFFF;
    border-right: 1px solid #E2E8F0;
  }
  [data-testid="stSidebar"] .block-container {
    padding-top: 1.5rem;
  }
  h1 {
    font-size: 1.75rem !important;
    font-weight: 650 !important;
    letter-spacing: -0.02em;
    color: #0F172A;
    margin-bottom: 0.25rem !important;
  }
  h2, h3 {
    font-weight: 600 !important;
    letter-spacing: -0.01em;
    color: #1E293B;
  }
  .page-subtitle {
    color: #64748B;
    font-size: 0.95rem;
    margin-bottom: 1.5rem;
  }
  .step-label {
    font-size: 0.72rem;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.08em;
    color: #0F766E;
    margin-bottom: 0.15rem;
  }
  .status-pill {
    display: inline-block;
    padding: 0.2rem 0.65rem;
    border-radius: 999px;
    font-size: 0.75rem;
    font-weight: 650;
    letter-spacing: 0.04em;
  }
  .pill-running   { background: #FEF3C7; color: #92400E; }
  .pill-completed { background: #DCFCE7; color: #166534; }
  .pill-failed    { background: #FEE2E2; color: #991B1B; }
  .pill-cancelled { background: #E2E8F0; color: #334155; }
  .pill-idle      { background: #F1F5F9; color: #475569; }
  div[data-testid="stVerticalBlockBorderWrapper"] {
    background-color: #FFFFFF;
    border: 1px solid #E2E8F0 !important;
    border-radius: 12px !important;
    padding: 0.25rem 0.5rem;
    box-shadow: 0 1px 2px rgba(15, 23, 42, 0.03);
  }
  .stButton > button, .stLinkButton > a, .stDownloadButton > button {
    border-radius: 8px !important;
    font-weight: 500 !important;
  }
  .report-frame-wrap {
    border: 1px solid #E2E8F0;
    border-radius: 12px;
    overflow: hidden;
    background: #FFFFFF;
  }
  /* Replace Streamlit's running stick-figure with a clean rotating spinner */
  @keyframes cvg-spin {
    to { transform: rotate(360deg); }
  }
  [data-testid="stStatusWidgetRunningIcon"] svg,
  [data-testid="stStatusWidgetRunningIcon"] img {
    display: none !important;
  }
  [data-testid="stStatusWidgetRunningIcon"] {
    display: inline-flex !important;
    align-items: center;
    justify-content: center;
  }
  [data-testid="stStatusWidgetRunningIcon"]::after {
    content: "";
    display: inline-block;
    width: 15px;
    height: 15px;
    border: 2.5px solid #CBD5E1;
    border-top-color: #0F766E;
    border-radius: 50%;
    animation: cvg-spin 0.75s linear infinite;
  }
</style>
"""
st.markdown(CUSTOM_CSS, unsafe_allow_html=True)

NAV_ITEMS = ["New Run", "Monitor", "Reports", "Settings"]


def _format_elapsed(started_iso: str | None, finished_iso: str | None = None) -> str:
    if not started_iso:
        return "—"
    try:
        start = datetime.fromisoformat(started_iso)
        end = datetime.fromisoformat(finished_iso) if finished_iso else datetime.now(timezone.utc)
        secs = max(0, int((end - start).total_seconds()))
        mins, rem = divmod(secs, 60)
        hrs, mins = divmod(mins, 60)
        return f"{hrs}h {mins:02d}m {rem:02d}s" if hrs else f"{mins}m {rem:02d}s"
    except Exception:
        return "—"


def _status_pill_html(status: str) -> str:
    s = status.lower()
    cls = {
        "running": "pill-running",
        "completed": "pill-completed",
        "failed": "pill-failed",
        "cancelled": "pill-cancelled",
        "interrupted": "pill-failed",
    }.get(s, "pill-idle")
    return f'<span class="status-pill {cls}">{status.upper()}</span>'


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


def _render_sidebar() -> str:
    if "_redirect_page" in st.session_state:
        st.session_state["nav_page"] = st.session_state.pop("_redirect_page")
    elif "nav_page" not in st.session_state:
        st.session_state["nav_page"] = "New Run"

    with st.sidebar:
        st.markdown("### 🧬 CVG Amplicon Flow")
        st.caption("Amplicon sequencing launcher")

        st.markdown("")
        selected = st.radio(
            "Navigation",
            options=NAV_ITEMS,
            key="nav_page",
            label_visibility="collapsed",
        )

        st.divider()

        active = get_active_run()
        if active:
            prog = parse_snakemake_progress(Path(active["log_file"]))
            st.markdown(_status_pill_html("running"), unsafe_allow_html=True)
            st.markdown(f"**{active.get('run_name')}**")
            if prog["total_steps"] > 0:
                st.progress(min(100, prog["percent"]) / 100.0)
                st.caption(
                    f"{prog['completed_steps']}/{prog['total_steps']} steps · "
                    f"{_format_elapsed(active.get('started_at'))}"
                )
            else:
                st.caption(f"Starting… · {_format_elapsed(active.get('started_at'))}")
        else:
            st.markdown(_status_pill_html("idle"), unsafe_allow_html=True)
            st.caption("No active run")

        st.divider()
        if st.button("Refresh files", use_container_width=True):
            st.rerun()

    return st.session_state["nav_page"]


# ---------------------------------------------------------------------------
# View 1: New Run
# ---------------------------------------------------------------------------

def _render_new_run_page() -> None:
    st.title("New Run")
    st.markdown(
        '<div class="page-subtitle">Select a sequencing run, assign reference panels and ResPro databases per sample, then validate and launch.</div>',
        unsafe_allow_html=True,
    )

    panels, orphan_beds = discover_reference_panels()
    all_beds = discover_all_beds()
    respro_dbs = discover_respro_dbs()

    if not panels:
        st.error("No reference FASTA files found in `input/reference/`.")
        return

    panel_by_name = {p.name: p for p in panels}
    panel_names = [p.name for p in panels]
    panel_labels = {p.name: p.label for p in panels}
    db_names = [d.name for d in respro_dbs]
    bed_names = [b.name for b in all_beds]

    # --- Step 1 Card: Source ---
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
                st.warning("No run folders found under `input/fastq/`.")
            else:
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

                c3, c4, c5 = st.columns([2.2, 1.8, 1.2])
                with c3:
                    default_panel_name = st.selectbox(
                        "Default target panel (FASTA + BED)",
                        options=panel_names,
                        format_func=lambda n: panel_labels[n],
                    )
                with c4:
                    default_db_name = st.selectbox(
                        "Default ResPro DB",
                        options=["", *db_names],
                        format_func=lambda n: n if n else "(None)",
                    )
                with c5:
                    st.markdown("<div style='height:1.75rem'></div>", unsafe_allow_html=True)
                    load_clicked = st.button("Load Samples", type="primary", use_container_width=True)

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
                        st.session_state["latest_edited_df"] = df
                        st.session_state["editor_version"] = st.session_state.get("editor_version", 0) + 1
                        st.session_state["suggested_run_name"] = sanitize_run_name(selected_run.path.name)
                        st.session_state["load_warnings"] = {"missing": missing, "extra": extra}
                        st.session_state["dry_run_result"] = None
                        if rows:
                            st.toast(f"Loaded {len(rows)} samples from {selected_run.path.name}")
                        else:
                            st.warning("No matching R1/R2 FASTQ pairs were found in this folder.")
                    except Exception as exc:
                        st.error(f"Could not load samples: {exc}")
        else:
            existing_sheets = discover_existing_sample_sheets()
            if not existing_sheets:
                st.warning("No saved sample sheets found in `input/sample_sheets/amplicon_flow/`.")
            else:
                c1, c2 = st.columns([3.5, 1.2])
                with c1:
                    chosen_existing = st.selectbox(
                        "Saved sample sheet",
                        options=existing_sheets,
                        format_func=lambda p: p.name,
                    )
                with c2:
                    st.markdown("<div style='height:1.75rem'></div>", unsafe_allow_html=True)
                    if st.button("Load Sheet", type="primary", use_container_width=True):
                        try:
                            rows = load_existing_sheet_as_rows(chosen_existing, panels, respro_dbs)
                            df = _rows_to_dataframe(rows)
                            _sync_fastq_lookup(df)
                            st.session_state["sample_df"] = df
                            st.session_state["latest_edited_df"] = df
                            st.session_state["editor_version"] = st.session_state.get("editor_version", 0) + 1
                            stem = chosen_existing.stem
                            st.session_state["suggested_run_name"] = (
                                sanitize_run_name(stem) if stem != "sample_sheet" else "amplicon_run"
                            )
                            st.session_state["load_warnings"] = {"missing": [], "extra": []}
                            st.session_state["dry_run_result"] = None
                            st.toast(f"Loaded {len(rows)} samples from {chosen_existing.name}")
                        except Exception as exc:
                            st.error(f"Could not load sheet: {exc}")

    if "sample_df" not in st.session_state or st.session_state["sample_df"].empty:
        return

    # --- Step 2 Card: Sample Table ---
    st.markdown("")
    with st.container(border=True):
        hdr_l, hdr_m, hdr_r = st.columns([3, 1.2, 1.2])
        with hdr_l:
            st.markdown('<div class="step-label">Step 2</div>', unsafe_allow_html=True)
            st.markdown("#### Review & Assign Targets")
        with hdr_m:
            with st.popover("Bulk assign…", use_container_width=True):
                filter_text = st.text_input(
                    "Sample name contains",
                    placeholder="Blank = all rows (e.g. UL5, CMV, Jena)",
                    key="bulk_filter_text",
                )
                bulk_target = st.selectbox(
                    "Target panel",
                    options=["(No change)", *panel_names],
                    format_func=lambda n: n if n == "(No change)" else panel_labels[n],
                    key="bulk_target",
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
                            pbed = panel_by_name[bulk_target].bed_path
                            cur_df.loc[mask, "bed_override"] = pbed.name if pbed else ""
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
                        st.toast(f"Updated {matched} sample(s)")
                        st.rerun()
        with hdr_r:
            use_bed_override = st.toggle("Custom BED", value=False, help="Override BED independently of FASTA")

        load_warnings = st.session_state.get("load_warnings") or {}
        missing = load_warnings.get("missing") or []
        extra = load_warnings.get("extra") or []
        if missing:
            st.warning(f"{len(missing)} sample(s) in Illumina sheet missing R1/R2 FASTQ: {', '.join(missing)}")
        if extra:
            st.caption(f"{len(extra)} extra FASTQ pair(s) in folder not in Illumina sheet: {', '.join(extra[:8])}" + ("…" if len(extra) > 8 else ""))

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
                    "Target Panel",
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
        st.session_state["latest_edited_df"] = edited_df

        included_count = int(edited_df["include"].sum()) if "include" in edited_df else len(edited_df)
        foot_l, foot_r = st.columns([2, 2])
        with foot_l:
            st.caption(f"**{included_count}** of {len(edited_df)} samples selected")
        with foot_r:
            if orphan_beds:
                st.caption(f"Unpaired BED file(s): {', '.join(b.name for b in orphan_beds)}")

    # --- Step 3 Card: Save, Dry-Run & Launch ---
    st.markdown("")
    with st.container(border=True):
        st.markdown('<div class="step-label">Step 3</div>', unsafe_allow_html=True)
        st.markdown("#### Validate & Launch")

        default_run_name = st.session_state.get("suggested_run_name") or "amplicon_run"
        r1, r2 = st.columns([2.2, 1.5])
        with r1:
            run_name_input = st.text_input(
                "Run output name",
                value=default_run_name,
                help="Creates `results/amplicon_flow/<name>` and `input/sample_sheets/amplicon_flow/<name>.csv`.",
            )
            run_name = sanitize_run_name(run_name_input)
            target_res_dir = (RESULTS_ROOT / run_name).resolve()
            target_sheet_path = (SAMPLE_SHEETS_DIR / f"{run_name}.csv").resolve()
            st.caption(f"Output: `results/amplicon_flow/{run_name}`")
        with r2:
            cores = st.slider("CPU cores", min_value=1, max_value=45, value=45)

        if target_res_dir.exists() and any(target_res_dir.iterdir()):
            st.info(
                f"`results/amplicon_flow/{run_name}` already exists — Snakemake will resume or update changed targets. "
                "Pick a new name if you want a fresh folder."
            )

        active = get_active_run()

        def _validate_and_persist() -> tuple[int, list[str]]:
            rows_to_check = _df_to_rows(edited_df)
            records, errs = resolve_rows_to_sheet_records(
                rows=rows_to_check,
                panels=panels,
                respro_dbs=respro_dbs,
                all_beds=all_beds,
                use_bed_override=use_bed_override,
            )
            if errs:
                return 0, errs
            write_sample_sheet(records, target_sheet_path)
            update_config_yaml_in_place(
                {
                    "sample_sheet": str(target_sheet_path),
                    "res_dir": str(target_res_dir),
                }
            )
            return len(records), []

        b1, b2, b3 = st.columns([1.2, 1.4, 1.6])
        with b1:
            save_only = st.button("Save Sheet Only", use_container_width=True)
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
            st.caption("Dry-run and launch are paused while another run is active. Check **Monitor**.")

        if save_only:
            count, errs = _validate_and_persist()
            if errs:
                for e in errs:
                    st.error(e)
            else:
                st.success(f"Saved {count} validated sample(s) to `{target_sheet_path.name}` and updated `config.yaml`.")

        if dry_clicked:
            count, errs = _validate_and_persist()
            if errs:
                for e in errs:
                    st.error(e)
            else:
                with st.spinner("Running Snakemake dry-run…"):
                    rc, output, summary = run_snakemake_sync(cores=cores, dry_run=True)
                st.session_state["dry_run_result"] = {
                    "rc": rc,
                    "output": output,
                    "summary": summary,
                    "count": count,
                }

        if start_clicked:
            count, errs = _validate_and_persist()
            if errs:
                for e in errs:
                    st.error(e)
            else:
                try:
                    started = start_full_run(
                        run_name=run_name,
                        sample_sheet_path=target_sheet_path,
                        res_dir=target_res_dir,
                        cores=cores,
                    )
                    run_meta_dir = Path(started["log_file"]).parent
                    if target_sheet_path.is_file():
                        shutil.copy2(target_sheet_path, run_meta_dir / target_sheet_path.name)
                    cfg_abs = WORKSPACE_ROOT / CONFIG_REL
                    if cfg_abs.is_file():
                        shutil.copy2(cfg_abs, run_meta_dir / "config.yaml")
                    st.session_state["_redirect_page"] = "Monitor"
                    st.toast(f"Started run {run_name} ({count} samples)")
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


# ---------------------------------------------------------------------------
# View 2: Monitor
# ---------------------------------------------------------------------------

def _render_monitor_body() -> None:
    runs = list_ui_runs()
    if not runs:
        with st.container(border=True):
            st.info("No runs have been launched yet. Start one from **New Run**.")
        return

    active = next((r for r in runs if r.get("status") == "running"), None)

    if len(runs) > 1:
        default_idx = 0
        focus_run = st.selectbox(
            "Inspect run",
            options=runs,
            index=default_idx,
            format_func=lambda r: (
                f"{r.get('run_name')}  ·  {str(r.get('status', '')).upper()}  ·  "
                f"{(r.get('started_at') or '')[:16].replace('T', ' ')} UTC"
            ),
            label_visibility="collapsed",
        )
    else:
        focus_run = active or runs[0]

    status = str(focus_run.get("status", "unknown")).upper()
    log_path = Path(focus_run["log_file"])
    prog = parse_snakemake_progress(log_path)
    res_dir = Path(str(focus_run.get("res_dir", "")))
    report_path = res_dir / "report_summary.html"

    with st.container(border=True):
        top_l, top_r = st.columns([3, 1.4])
        with top_l:
            st.markdown(f"#### {focus_run.get('run_name', 'Run')} &nbsp; {_status_pill_html(status)}", unsafe_allow_html=True)
            st.caption(
                f"Output: `{res_dir}` · Cores: {focus_run.get('cores', '-')} · "
                f"Elapsed: {_format_elapsed(focus_run.get('started_at'), focus_run.get('finished_at'))}"
            )
        with top_r:
            if status == "RUNNING":
                if st.button("Cancel Run", use_container_width=True):
                    if cancel_run(focus_run):
                        st.toast("Sent cancel signal to Snakemake")
            elif status == "COMPLETED" and report_path.is_file():
                report_url = get_static_report_url(report_path)
                if report_url:
                    st.link_button("Open Run Report ↗", report_url, type="primary", use_container_width=True)

        if prog["total_steps"] > 0:
            st.progress(min(100, prog["percent"]) / 100.0)
            st.caption(f"{prog['completed_steps']} of {prog['total_steps']} steps completed ({prog['percent']}%)")
        elif status == "COMPLETED":
            st.progress(1.0)
            st.caption("All workflow steps completed.")
        elif status == "RUNNING":
            st.caption("Preparing DAG and conda environments…")

    # Surface rule-level stderr clearly when a run fails.
    if status in {"FAILED", "INTERRUPTED"}:
        rule_errors = extract_snakemake_rule_errors(log_path)
        if rule_errors:
            st.markdown("")
            with st.container(border=True):
                st.markdown("#### Failure Details")
                for err in rule_errors:
                    label = f"Rule `{err['rule']}`" + (f" — Sample `{err['sample']}`" if err["sample"] else "")
                    st.error(label)
                    if err["hint"]:
                        st.info(err["hint"])
                    if err["stderr_text"]:
                        st.code(err["stderr_text"], language="text")
                    if err["stderr_path"]:
                        st.caption(f"Log file: `{err['stderr_path']}`")

    # If completed, render the clickable report right away if desired!
    if status == "COMPLETED" and report_path.is_file():
        report_url = get_static_report_url(report_path)
        if report_url:
            st.markdown("")
            with st.container(border=True):
                rh1, rh2, rh3 = st.columns([3, 1.2, 1.2])
                with rh1:
                    st.markdown("#### Run Summary Report")
                with rh2:
                    st.link_button("Open Fullscreen ↗", report_url, use_container_width=True)
                with rh3:
                    st.download_button(
                        "Download HTML",
                        data=report_path.read_bytes(),
                        file_name=f"{res_dir.name}_report_summary.html",
                        mime="text/html",
                        use_container_width=True,
                    )
                components.iframe(report_url, height=760, scrolling=True)

    st.markdown("")
    with st.expander("Snakemake log (last 100 lines)", expanded=(status == "RUNNING")):
        if log_path.is_file():
            st.download_button(
                "Download Full Log",
                data=log_path.read_bytes(),
                file_name=f"{focus_run.get('run_id', 'snakemake')}.log",
                mime="text/plain",
            )
        st.code(prog["tail"] or "(Waiting for output…)", language="text")

    if not active:
        with st.expander("Maintenance & CLI command", expanded=False):
            st.code(" ".join(focus_run.get("command") or build_snakemake_command()), language="bash")
            if st.button("Unlock working directory (`snakemake --unlock`)"):
                with st.spinner("Unlocking…"):
                    rc, out, _ = run_snakemake_sync(cores=1, dry_run=False, unlock=True)
                if rc == 0:
                    st.success("Directory unlocked.")
                else:
                    st.error(f"Unlock failed (exit code {rc}).")
                st.code(out, language="text")


@st.fragment(run_every=5)
def _render_monitor_body_live() -> None:
    _render_monitor_body()


def _render_monitor_page() -> None:
    st.title("Monitor")
    st.markdown(
        '<div class="page-subtitle">Live progress, rule-level error diagnostics, and run history (auto-updates while a run is active).</div>',
        unsafe_allow_html=True,
    )
    if get_active_run():
        _render_monitor_body_live()
    else:
        _render_monitor_body()


# ---------------------------------------------------------------------------
# View 3: Reports
# ---------------------------------------------------------------------------

def _render_reports_page() -> None:
    st.title("Reports")
    st.markdown(
        '<div class="page-subtitle">Interactive run reports — click any sample or ResPro link directly inside the report, or open fullscreen.</div>',
        unsafe_allow_html=True,
    )

    result_dirs = discover_result_directories()
    if not result_dirs:
        with st.container(border=True):
            st.info("No completed reports found under `results/amplicon_flow/` yet.")
        return

    with st.container(border=True):
        c_sel, c_open, c_dl = st.columns([3, 1.2, 1.2])
        with c_sel:
            selected = st.selectbox(
                "Run report",
                options=result_dirs,
                format_func=lambda item: (
                    f"{item['label']}  ({item['sample_count']} samples"
                    + (")" if item["has_report"] else " · no summary yet)")
                ),
                label_visibility="collapsed",
            )

        res_dir: Path = selected["path"]
        report_path: Path | None = selected.get("report_path")
        report_url = get_static_report_url(report_path) if report_path else None

        with c_open:
            if report_url:
                st.link_button("Open Fullscreen ↗", report_url, type="primary", use_container_width=True)
            else:
                st.button("Report Not Ready", disabled=True, use_container_width=True)

        with c_dl:
            with st.popover("Download…", use_container_width=True):
                if report_path and report_path.is_file():
                    st.download_button(
                        "Summary HTML",
                        data=report_path.read_bytes(),
                        file_name=f"{res_dir.name}_report_summary.html",
                        mime="text/html",
                        use_container_width=True,
                    )
                st.divider()
                include_bams = st.checkbox("Include BAM/BAI files", value=False)
                if st.button("Build ZIP Archive", use_container_width=True):
                    with st.spinner("Packaging results…"):
                        zbytes = build_curated_results_zip(res_dir, include_bams=include_bams)
                    st.session_state["prepared_zip"] = {
                        "run_name": res_dir.name,
                        "bytes": zbytes,
                    }
                prepared = st.session_state.get("prepared_zip")
                if prepared and prepared["run_name"] == res_dir.name:
                    size_mb = len(prepared["bytes"]) / (1024 * 1024)
                    st.download_button(
                        f"Download ZIP ({size_mb:.1f} MB)",
                        data=prepared["bytes"],
                        file_name=f"{res_dir.name}_results.zip",
                        mime="application/zip",
                        type="primary",
                        use_container_width=True,
                    )

    if report_url:
        st.markdown("")
        components.iframe(report_url, height=860, scrolling=True)
    elif report_path is None:
        st.warning(f"No `report_summary.html` found in `{res_dir}` yet.")

    deliverables = list_run_deliverables(res_dir)
    if deliverables:
        st.markdown("")
        with st.expander(f"Individual sample files ({len(deliverables)} samples)", expanded=False):
            chosen = st.selectbox(
                "Sample",
                options=deliverables,
                format_func=lambda d: d["sample"],
            )
            cols = st.columns(5)
            items = [
                ("Consensus FASTA", chosen["consensus"], "text/plain", False),
                ("VCF", chosen["vcf"], "text/plain", False),
                ("Variants TSV", chosen["variants"], "text/tab-separated-values", False),
                ("BAMdash Plot", chosen["plot"], "text/html", True),
                ("ResPro Report", chosen["respro"], "text/html", True),
            ]
            for col, (label, path_obj, mime, is_html) in zip(cols, items):
                with col:
                    if path_obj and path_obj.is_file():
                        if is_html:
                            url = get_static_report_url(path_obj)
                            if url:
                                st.link_button(f"{label} ↗", url, use_container_width=True)
                        else:
                            st.download_button(
                                label,
                                data=path_obj.read_bytes(),
                                file_name=path_obj.name,
                                mime=mime,
                                use_container_width=True,
                            )
                    else:
                        st.caption(f"{label}: —")


# ---------------------------------------------------------------------------
# View 4: Settings (Complete config.yaml Editor)
# ---------------------------------------------------------------------------

def _render_config_widget(key: str, label: str, help_text: str, value: Any) -> Any:
    widget_key = f"cfg_input_{key}"
    if isinstance(value, bool):
        return st.checkbox(label, value=value, help=help_text, key=widget_key)
    if isinstance(value, int):
        return int(st.number_input(label, value=value, step=1, help=help_text, key=widget_key))
    if isinstance(value, float):
        step = 0.01 if value < 1.0 else 0.1
        return float(
            st.number_input(
                label,
                value=value,
                step=step,
                format="%.4g",
                help=help_text,
                key=widget_key,
            )
        )
    return st.text_input(label, value="" if value is None else str(value), help=help_text, key=widget_key)


def _render_settings_page() -> None:
    st.title("Pipeline Settings")
    st.markdown(
        f'<div class="page-subtitle">All parameters from <code>{CONFIG_REL}</code>. Changes are written in place while preserving file comments.</div>',
        unsafe_allow_html=True,
    )

    cfg = read_config_yaml()
    edited_values: dict[str, Any] = {}
    rendered_keys: set[str] = {"sample_sheet", "res_dir"}

    with st.form("full_config_form"):
        # Paths summary (editable if needed)
        with st.expander("Paths (`sample_sheet` & `res_dir`)", expanded=False):
            p1, p2 = st.columns(2)
            with p1:
                edited_values["sample_sheet"] = st.text_input(
                    "Sample sheet path",
                    value=str(cfg.get("sample_sheet", "")),
                    help="Normally updated automatically when launching a run.",
                )
            with p2:
                edited_values["res_dir"] = st.text_input(
                    "Results directory (`res_dir`)",
                    value=str(cfg.get("res_dir", "")),
                    help="Normally updated automatically when launching a run.",
                )

        # Every structured tool section from config.yaml
        for idx, (section_title, fields) in enumerate(CONFIG_SECTIONS):
            present_fields = [(k, lbl, hlp) for (k, lbl, hlp) in fields if k in cfg]
            if not present_fields:
                continue
            with st.expander(section_title, expanded=(idx in {0, 4, 6, 9})):
                cols = st.columns(2)
                for f_idx, (key, label, help_text) in enumerate(present_fields):
                    rendered_keys.add(key)
                    with cols[f_idx % 2]:
                        edited_values[key] = _render_config_widget(key, f"{label} (`{key}`)", help_text, cfg[key])

        # Catch-all for any extra/future keys in config.yaml
        extra_keys = [k for k in cfg.keys() if k not in rendered_keys]
        if extra_keys:
            with st.expander("Additional `config.yaml` Parameters", expanded=True):
                cols = st.columns(2)
                for f_idx, key in enumerate(extra_keys):
                    with cols[f_idx % 2]:
                        edited_values[key] = _render_config_widget(key, key, "", cfg[key])

        st.markdown("")
        save_cfg = st.form_submit_button("Save `config.yaml`", type="primary")
        if save_cfg:
            update_config_yaml_in_place(edited_values)
            st.success(f"Saved all {len(edited_values)} settings to `{CONFIG_REL}`.")


def main() -> None:
    page = _render_sidebar()
    if page == "New Run":
        _render_new_run_page()
    elif page == "Monitor":
        _render_monitor_page()
    elif page == "Reports":
        _render_reports_page()
    elif page == "Settings":
        _render_settings_page()


if __name__ == "__main__":
    main()
