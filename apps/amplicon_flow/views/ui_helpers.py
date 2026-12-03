"""AmpliconFlow UI helpers: header + run status bar, DataFrame sync, Save-As button."""

from __future__ import annotations

import html
import json
from pathlib import Path
from typing import Any

import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

from WorkflowHub.apps.amplicon_flow.core.paths import (
    display_run_name,
    get_paths,
    make_run_id,
    sanitize_run_name,
)
from WorkflowHub.apps.amplicon_flow.core.runner import get_active_run, parse_snakemake_progress
from WorkflowHub.common.assets import SAVE_AS_TEMPLATE_PATH
from WorkflowHub.common.formatters import format_elapsed


def render_save_as_button(zip_url: str, file_name: str, label: str) -> None:
    """Render the Save-As picker button from styles/save_as_button.html."""
    template = SAVE_AS_TEMPLATE_PATH.read_text(encoding="utf-8")
    rendered = (
        template.replace("__ZIP_URL_JSON__", json.dumps(zip_url))
        .replace("__FILE_NAME_JSON__", json.dumps(file_name))
        .replace("__LABEL__", html.escape(label))
    )
    components.html(rendered, height=78, scrolling=False)


def status_pill_html(status: str) -> str:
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


def _render_status_bar_markup(active: dict[str, Any] | None) -> None:
    if not active:
        st.markdown(
            """
            <div class="top-status-wrap">
              <div class="top-status-bar top-status-idle">
                <span class="status-dot dot-idle"></span>
                <span class="top-status-state">IDLE</span>
                <span class="top-status-sep">·</span>
                <span class="top-status-meta">No active run</span>
              </div>
            </div>
            """,
            unsafe_allow_html=True,
        )
        return

    status_str = str(active.get("status", "running")).lower()
    display_name = html.escape(str(active.get("display_name") or "Run"))
    elapsed = html.escape(format_elapsed(active.get("started_at")))
    prog = parse_snakemake_progress(Path(active["log_file"]))
    total = int(prog.get("total_steps") or 0)
    completed = int(prog.get("completed_steps") or 0)
    pct = min(100, max(0, int(prog.get("percent") or 0)))

    if total > 0:
        detail = f"{completed}/{total} steps · {elapsed}"
        bar_html = (
            f'<div class="top-status-progress-track">'
            f'<div class="top-status-progress-fill" style="width: {pct}%;"></div>'
            f"</div>"
        )
    else:
        detail = f"Starting… · {elapsed}"
        bar_html = (
            '<div class="top-status-progress-track">'
            '<div class="top-status-progress-fill top-status-progress-indeterminate"></div>'
            "</div>"
        )

    dot_cls = "dot-cancelling" if status_str == "cancelling" else "dot-running"
    state_cls = "top-status-cancelling" if status_str == "cancelling" else "top-status-running"
    st.markdown(
        f"""
        <div class="top-status-wrap">
          <div class="top-status-bar top-status-active {state_cls}">
            <div class="top-status-row">
              <span class="status-dot {dot_cls}"></span>
              <span class="top-status-state">{html.escape(status_str.upper())}</span>
              <span class="top-status-run" title="{display_name}">{display_name}</span>
              <span class="top-status-sep">·</span>
              <span class="top-status-meta">{detail}</span>
            </div>
            {bar_html}
          </div>
        </div>
        """,
        unsafe_allow_html=True,
    )


@st.fragment(run_every=2)
def _render_top_status_bar_live() -> None:
    active = get_active_run()
    if active is None:
        st.rerun()
    _render_status_bar_markup(active)


def render_top_status_bar() -> None:
    """Render the compact run status bar aligned in the top-right of AmpliconFlow."""
    active = get_active_run()
    if active:
        _render_top_status_bar_live()
    else:
        _render_status_bar_markup(None)


def render_page_header(title: str, subtitle: str, *, subtitle_is_html: bool = False) -> None:
    """Render page title/subtitle on the left and live run status bar on the top right."""
    hdr_l, hdr_r = st.columns([2.8, 2.0], vertical_alignment="top")
    with hdr_l:
        st.title(title)
        sub_html = subtitle if subtitle_is_html else html.escape(subtitle)
        st.markdown(f'<div class="page-subtitle">{sub_html}</div>', unsafe_allow_html=True)
    with hdr_r:
        render_top_status_bar()


def rows_to_dataframe(rows: list[dict[str, Any]]) -> pd.DataFrame:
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


def sync_fastq_lookup(df: pd.DataFrame) -> None:
    lookup = st.session_state.setdefault("fastq_lookup", {})
    for row in df.itertuples(index=False):
        if row.r1_file and row.r1:
            lookup[(row.r1_file, row.r2_file)] = (row.r1, row.r2)


def df_to_rows(df: pd.DataFrame) -> list[dict[str, Any]]:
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


def get_or_create_draft_run_id(base_name: str) -> str:
    """Reuse a draft run_id across Dry-Run -> Start for the same base_name, resetting on launch."""
    results_root = get_paths().results_dir
    clean_base = sanitize_run_name(display_run_name(base_name))
    draft = st.session_state.get("draft_run")
    if (
        isinstance(draft, dict)
        and draft.get("base_name") == clean_base
        and draft.get("run_id")
        and not (results_root / draft["run_id"]).exists()
    ):
        return str(draft["run_id"])
    new_id = make_run_id(clean_base)
    st.session_state["draft_run"] = {"base_name": clean_base, "run_id": new_id}
    return new_id
