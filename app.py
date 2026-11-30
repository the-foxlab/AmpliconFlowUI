"""Clean Streamlit web UI for CVG_Amplicon_Flow."""

from __future__ import annotations

import html
import json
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
    build_snakemake_command,
    cancel_run,
    clear_all_results,
    delete_cleanable_runs,
    discover_all_beds,
    discover_existing_sample_sheets,
    discover_illumina_sheets,
    discover_reference_panels,
    discover_respro_dbs,
    discover_result_directories,
    discover_run_folders,
    display_run_name,
    ensure_static_results_link,
    export_curated_results_zip,
    extract_snakemake_rule_errors,
    get_active_run,
    get_results_storage_summary,
    get_static_report_url,
    list_cleanable_runs,
    list_run_deliverables,
    list_ui_runs,
    load_existing_sheet_as_rows,
    make_run_id,
    parse_snakemake_progress,
    prefill_sample_rows,
    read_config_yaml,
    resolve_fastq_dir,
    resolve_rows_to_sheet_records,
    run_snakemake_sync,
    sanitize_run_name,
    start_full_run,
    update_config_yaml_in_place,
    validate_fasta_bed_pair,
    write_sample_sheet,
)

st.set_page_config(
    page_title="CVG Amplicon Flow",
    page_icon="🧬",
    layout="wide",
    initial_sidebar_state="expanded",
)

ensure_static_results_link()

STYLES_PATH = Path(__file__).resolve().parent / "styles" / "main.css"
SAVE_AS_TEMPLATE_PATH = Path(__file__).resolve().parent / "styles" / "save_as_button.html"


def _load_styles() -> None:
    if STYLES_PATH.is_file():
        css = STYLES_PATH.read_text(encoding="utf-8")
        st.markdown(f"<style>{css}</style>", unsafe_allow_html=True)


def _render_save_as_button(zip_url: str, file_name: str, label: str) -> None:
    template = SAVE_AS_TEMPLATE_PATH.read_text(encoding="utf-8")
    rendered = (
        template.replace("__ZIP_URL_JSON__", json.dumps(zip_url))
        .replace("__FILE_NAME_JSON__", json.dumps(file_name))
        .replace("__LABEL__", html.escape(label))
    )
    components.html(rendered, height=78, scrolling=False)


_load_styles()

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


def _format_mtime(mtime: float) -> str:
    if not mtime:
        return ""
    try:
        return datetime.fromtimestamp(mtime).strftime("%b %d, %H:%M")
    except Exception:
        return ""


def _format_size(num_bytes: int) -> str:
    size = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024.0 or unit == "TB":
            return f"{size:.1f} {unit}" if unit != "B" else f"{int(size)} B"
        size /= 1024.0
    return f"{num_bytes} B"


def _status_pill_html(status: str) -> str:
    s = status.lower()
    cls = {
        "running": "pill-running",
        "cancelling": "pill-cancelling",
        "completed": "pill-completed",
        "failed": "pill-failed",
        "cancelled": "pill-cancelled",
        "interrupted": "pill-failed",
    }.get(s, "pill-idle")
    return f'<span class="status-pill {cls}">{html.escape(status.upper())}</span>'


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


def _get_or_create_draft_run_id(base_name: str) -> str:
    """Reuse a draft run_id across Dry-Run -> Start for the same base_name, resetting on launch."""
    clean_base = sanitize_run_name(display_run_name(base_name))
    draft = st.session_state.get("draft_run")
    if (
        isinstance(draft, dict)
        and draft.get("base_name") == clean_base
        and draft.get("run_id")
        and not (RESULTS_ROOT / draft["run_id"]).exists()
    ):
        return str(draft["run_id"])
    new_id = make_run_id(clean_base)
    st.session_state["draft_run"] = {"base_name": clean_base, "run_id": new_id}
    return new_id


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

        # Preserve unsaved manual table edits whenever leaving New Run.
        prev_page = st.session_state.get("_prev_nav_page")
        if prev_page == "New Run" and selected != "New Run":
            if "latest_edited_df" in st.session_state and not st.session_state["latest_edited_df"].empty:
                st.session_state["sample_df"] = st.session_state["latest_edited_df"].copy()
        st.session_state["_prev_nav_page"] = selected

        st.divider()

        active = get_active_run()
        if active:
            status_str = str(active.get("status", "running"))
            prog = parse_snakemake_progress(Path(active["log_file"]))
            st.markdown(_status_pill_html(status_str), unsafe_allow_html=True)
            st.markdown(f"**{active.get('display_name', 'Run')}**")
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
    bed_by_name = {b.name: b for b in all_beds}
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

                ref_mode = st.segmented_control(
                    "Default reference selection",
                    options=["Paired (FASTA + BED)", "Separate FASTA & BED"],
                    default="Paired (FASTA + BED)",
                ) or "Paired (FASTA + BED)"

                if ref_mode == "Paired (FASTA + BED)":
                    c3, c4, c5 = st.columns([2.2, 1.8, 1.2])
                    with c3:
                        default_panel_name = st.selectbox(
                            "Default target panel (FASTA + BED)",
                            options=panel_names,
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
                    with c5:
                        st.markdown('<div class="btn-spacer"></div>', unsafe_allow_html=True)
                        pair_ok, pair_msg, _, _ = validate_fasta_bed_pair(default_panel.fasta_path, chosen_bed_obj)
                        load_clicked = st.button(
                            "Load Samples",
                            type="primary",
                            use_container_width=True,
                            disabled=not pair_ok,
                        )
                    if not pair_ok:
                        st.error(pair_msg)
                else:
                    c3, c4, c5, c6 = st.columns([1.8, 1.8, 1.4, 1.1])
                    with c3:
                        default_panel_name = st.selectbox(
                            "Default reference FASTA",
                            options=panel_names,
                            format_func=lambda n: panel_by_name[n].fasta_path.name,
                        )
                        default_panel = panel_by_name[default_panel_name]
                    with c4:
                        default_bed_name = st.selectbox(
                            "Default BED file",
                            options=["", *bed_names],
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
                            "Load Samples",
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
                        df = _rows_to_dataframe(rows)
                        _sync_fastq_lookup(df)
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
                            st.toast(f"Loaded {len(rows)} samples from {selected_run.path.name}")
                            st.rerun()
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
                        format_func=lambda p: (
                            f"{display_run_name(p.stem)}  ·  {_format_mtime(p.stat().st_mtime)}"
                        ),
                    )
                with c2:
                    st.markdown('<div class="btn-spacer"></div>', unsafe_allow_html=True)
                    if st.button("Load Sheet", type="primary", use_container_width=True):
                        try:
                            rows = load_existing_sheet_as_rows(chosen_existing, panels, respro_dbs)
                            df = _rows_to_dataframe(rows)
                            _sync_fastq_lookup(df)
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
                            # Enable Custom BED automatically if any row's BED differs from its paired panel.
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

    if "sample_df" not in st.session_state or st.session_state["sample_df"].empty:
        return

    # Apply pending Custom BED state before rendering toggle widget.
    if "_pending_custom_bed" in st.session_state:
        pending_val = bool(st.session_state.pop("_pending_custom_bed"))
        st.session_state["custom_bed_toggle"] = pending_val
        st.session_state["_prev_custom_bed"] = pending_val

    # --- Step 2 Card: Sample Table ---
    st.markdown("")
    with st.container(border=True):
        hdr_l, hdr_sel, hdr_m, hdr_r = st.columns([2.6, 1.1, 1.1, 1.1])
        with hdr_l:
            st.markdown('<div class="step-label">Step 2</div>', unsafe_allow_html=True)
            st.markdown("#### Review & Assign Targets")

        cur_snapshot = st.session_state.get("latest_edited_df", st.session_state["sample_df"])
        all_selected = bool(cur_snapshot["include"].all()) if "include" in cur_snapshot else True

        with hdr_sel:
            toggle_all_label = "Unselect all" if all_selected else "Select all"
            if st.button(toggle_all_label, use_container_width=True):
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
                bulk_target = st.selectbox(
                    "Target panel / FASTA",
                    options=["(No change)", *panel_names],
                    format_func=lambda n: n if n == "(No change)" else panel_labels[n],
                    key="bulk_target",
                )
                bulk_bed = st.selectbox(
                    "BED file",
                    options=["(Auto from target)", "(No change)", "(None)", *bed_names],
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

        # Synchronize bed_override when toggling Custom BED from OFF -> ON so user-edited
        # Target Panels never reveal stale prefilled BED files.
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

        # When Custom BED is ON and a user changes a row's FASTA/Target, auto-sync that row's
        # BED to the matching panel BED (if it wasn't simultaneously edited) to prevent mismatches.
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
        live_pair_errors: list[str] = []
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
                live_pair_errors.append(msg)

        if live_pair_errors:
            for err_msg in live_pair_errors:
                st.error(f"BED/FASTA mismatch: {err_msg}")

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
                "Run name",
                value=default_run_name,
                help="Each launch creates its own isolated output folder and matching log directory.",
            )
            base_run_name = sanitize_run_name(display_run_name(run_name_input))
            st.caption(f"Output base name: `{base_run_name}` (stored in a dedicated run folder)")
        with r2:
            cores = st.slider("CPU cores", min_value=1, max_value=45, value=45)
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
            rows_to_check = _df_to_rows(edited_df)
            records, errs = resolve_rows_to_sheet_records(
                rows=rows_to_check,
                panels=panels,
                respro_dbs=respro_dbs,
                all_beds=all_beds,
                use_bed_override=use_bed_override,
            )
            if errs:
                return 0, "", Path(), Path(), errs

            run_id = _get_or_create_draft_run_id(base_run_name)
            target_res_dir = (RESULTS_ROOT / run_id).resolve()
            target_sheet_path = (SAMPLE_SHEETS_DIR / f"{run_id}.csv").resolve()
            write_sample_sheet(records, target_sheet_path)
            update_config_yaml_in_place(
                {
                    "sample_sheet": str(target_sheet_path),
                    "res_dir": str(target_res_dir),
                }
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
                    cfg_abs = WORKSPACE_ROOT / CONFIG_REL
                    if cfg_abs.is_file():
                        shutil.copy2(cfg_abs, run_meta_dir / "config.yaml")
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


# ---------------------------------------------------------------------------
# View 2: Monitor
# ---------------------------------------------------------------------------

def _render_monitor_body() -> None:
    runs = list_ui_runs()
    if not runs:
        with st.container(border=True):
            st.info("No runs have been launched yet. Start one from **New Run**.")
        return

    active = next((r for r in runs if r.get("status") in {"running", "cancelling"}), None)

    if len(runs) > 1:
        focus_run = st.selectbox(
            "Inspect run",
            options=runs,
            index=0,
            format_func=lambda r: (
                f"{r.get('display_name', 'Run')}  ·  {str(r.get('status', '')).upper()}  ·  "
                f"{(r.get('started_at') or '')[:16].replace('T', ' ')} UTC"
            ),
            label_visibility="collapsed",
        )
    else:
        focus_run = active or runs[0]

    status = str(focus_run.get("status", "unknown")).upper()
    display_name = str(focus_run.get("display_name") or display_run_name(str(focus_run.get("run_name", "Run"))))
    log_path = Path(focus_run["log_file"])
    prog = parse_snakemake_progress(log_path)
    res_dir = Path(str(focus_run.get("res_dir", "")))
    report_path = res_dir / "report_summary.html"

    with st.container(border=True):
        top_l, top_r = st.columns([3, 1.4])
        with top_l:
            st.markdown(
                f"#### {html.escape(display_name)} &nbsp; {_status_pill_html(status)}",
                unsafe_allow_html=True,
            )
            notemp_flag = " · `--notemp`" if focus_run.get("notemp") else ""
            st.caption(
                f"Cores: {focus_run.get('cores', '-')}{notemp_flag} · "
                f"Started: {(focus_run.get('started_at') or '')[:16].replace('T', ' ')} UTC · "
                f"Elapsed: {_format_elapsed(focus_run.get('started_at'), focus_run.get('finished_at'))}"
            )
        with top_r:
            if status == "RUNNING":
                if st.button("Cancel Run", use_container_width=True):
                    if cancel_run(focus_run):
                        st.toast("Sent cancel signal to Snakemake — waiting for clean shutdown")
                        st.rerun()
            elif status == "CANCELLING":
                st.button("Cancelling…", disabled=True, use_container_width=True)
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
        elif status in {"RUNNING", "CANCELLING"}:
            st.caption(
                "Shutting down active jobs cleanly…"
                if status == "CANCELLING"
                else "Preparing DAG and conda environments…"
            )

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

    # Render the clickable report right away once completed.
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
                        file_name=f"{sanitize_run_name(display_name)}_report_summary.html",
                        mime="text/html",
                        use_container_width=True,
                    )
                components.iframe(report_url, height=760, scrolling=True)

    st.markdown("")
    with st.expander("Snakemake log (last 100 lines)", expanded=(status in {"RUNNING", "CANCELLING"})):
        if log_path.is_file():
            st.download_button(
                "Download Full Log",
                data=log_path.read_bytes(),
                file_name=f"{sanitize_run_name(display_name)}_snakemake.log",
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
    if get_active_run() is None:
        # Trigger one full rerun so sidebar pill updates to IDLE and polling stops cleanly.
        st.rerun()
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

def _render_storage_cleanup() -> None:
    storage = get_results_storage_summary()
    cleanable = list_cleanable_runs()
    if storage["entry_count"] == 0 and not cleanable:
        return

    active = get_active_run()
    st.markdown("")
    with st.expander(
        f"Storage & Cleanup ({len(cleanable)} run(s) · {_format_size(storage['total_bytes'])})",
        expanded=False,
    ):
        st.caption(
            "Deleting a run removes both its results folder under `results/amplicon_flow/` "
            "and its corresponding log directory under `workflow_ui/.runs/`. "
            "Inputs, sample sheets, and `config.yaml` are never deleted."
        )
        if active:
            st.warning("Cleanup is disabled while a pipeline run is active.")
            return

        if cleanable:
            options_by_key = {item["key"]: item for item in cleanable}
            selected_keys = st.multiselect(
                "Select run(s) to delete",
                options=[item["key"] for item in cleanable],
                format_func=lambda k: (
                    f"{options_by_key[k]['display_name']}  ·  "
                    f"{_format_mtime(options_by_key[k]['mtime'])}  ·  "
                    f"{_format_size(options_by_key[k]['size_bytes'])}"
                    + ("  [Report]" if options_by_key[k]["has_report"] else "  [No report]")
                ),
            )
            if selected_keys:
                sel_bytes = sum(options_by_key[k]["size_bytes"] for k in selected_keys)
                confirm_sel = st.checkbox(
                    f"Confirm deletion of {len(selected_keys)} selected run(s) ({_format_size(sel_bytes)}) and matching logs",
                    value=False,
                )
                if st.button("Delete Selected Run(s)", type="primary", disabled=not confirm_sel):
                    try:
                        res = delete_cleanable_runs(selected_keys)
                        st.session_state.pop("prepared_zip", None)
                        st.toast(
                            f"Deleted {res['results_removed']} result item(s) and {res['runs_removed']} run log(s)"
                        )
                        st.rerun()
                    except Exception as exc:
                        st.error(f"Could not delete selected runs: {exc}")

        st.divider()
        confirm_all = st.checkbox(
            "I understand this permanently deletes ALL runs in `results/amplicon_flow` and matching `.runs` logs",
            value=False,
        )
        if st.button("Clear All Results", type="secondary", disabled=not confirm_all):
            try:
                res = clear_all_results()
                st.session_state.pop("prepared_zip", None)
                st.toast(
                    f"Cleared {res['results_removed']} result item(s) and {res['runs_removed']} run log(s)"
                )
                st.rerun()
            except Exception as exc:
                st.error(f"Could not clear results: {exc}")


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
        _render_storage_cleanup()
        return

    with st.container(border=True):
        c_sel, c_open, c_dl = st.columns([3, 1.2, 1.2])
        with c_sel:
            selected = st.selectbox(
                "Run report",
                options=result_dirs,
                format_func=lambda item: (
                    f"{item['label']}  ·  {_format_mtime(item['mtime'])}  "
                    f"({item['sample_count']} samples"
                    + (")" if item["has_report"] else " · no summary yet)")
                ),
                label_visibility="collapsed",
            )

        res_dir: Path = selected["path"]
        clean_label = sanitize_run_name(selected["label"])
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
                        file_name=f"{clean_label}_report_summary.html",
                        mime="text/html",
                        use_container_width=True,
                    )
                st.divider()
                include_bams = st.checkbox("Include BAM/BAI files", value=False)
                if st.button("Build ZIP Archive", use_container_width=True):
                    with st.spinner("Packaging results…"):
                        zip_path, zip_url, size_bytes = export_curated_results_zip(
                            res_dir, include_bams=include_bams
                        )
                    st.session_state["prepared_zip"] = {
                        "folder_name": selected["folder_name"],
                        "zip_path": str(zip_path),
                        "file_name": zip_path.name,
                        "zip_url": zip_url,
                        "size_bytes": size_bytes,
                    }
                prepared = st.session_state.get("prepared_zip")
                if (
                    prepared
                    and prepared.get("folder_name") == selected["folder_name"]
                    and prepared.get("zip_url")
                    and prepared.get("zip_path")
                    and Path(prepared["zip_path"]).is_file()
                ):
                    size_mb = prepared["size_bytes"] / (1024 * 1024)
                    _render_save_as_button(
                        zip_url=prepared["zip_url"],
                        file_name=prepared["file_name"],
                        label=f"Save ZIP As… ({size_mb:.1f} MB)",
                    )

    if report_url:
        st.markdown("")
        components.iframe(report_url, height=860, scrolling=True)
    elif report_path is None:
        st.warning("No `report_summary.html` found for this run yet.")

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

    _render_storage_cleanup()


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

    active = get_active_run()
    if active:
        st.info("Saving settings is paused while a pipeline run is active.")

    cfg = read_config_yaml()
    edited_values: dict[str, Any] = {}
    rendered_keys: set[str] = {"sample_sheet", "res_dir"}

    with st.form("full_config_form"):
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

        # Every structured tool section starts collapsed.
        for section_title, fields in CONFIG_SECTIONS:
            present_fields = [(k, lbl, hlp) for (k, lbl, hlp) in fields if k in cfg]
            if not present_fields:
                continue
            with st.expander(section_title, expanded=False):
                cols = st.columns(2)
                for f_idx, (key, label, help_text) in enumerate(present_fields):
                    rendered_keys.add(key)
                    with cols[f_idx % 2]:
                        edited_values[key] = _render_config_widget(key, f"{label} (`{key}`)", help_text, cfg[key])

        extra_keys = [k for k in cfg.keys() if k not in rendered_keys]
        if extra_keys:
            with st.expander("Additional `config.yaml` Parameters", expanded=False):
                cols = st.columns(2)
                for f_idx, key in enumerate(extra_keys):
                    with cols[f_idx % 2]:
                        edited_values[key] = _render_config_widget(key, key, "", cfg[key])

        st.markdown("")
        save_cfg = st.form_submit_button("Save `config.yaml`", type="primary", disabled=bool(active))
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
