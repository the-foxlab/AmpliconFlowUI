"""Shared Streamlit UI helpers: style loading, formatters, DataFrame sync, Save-As button."""

from __future__ import annotations

import html
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

from workflow_ui.core.paths import display_run_name, get_paths, make_run_id, sanitize_run_name

UI_DIR = Path(__file__).resolve().parent.parent
STYLES_PATH = UI_DIR / "styles" / "main.css"
SAVE_AS_TEMPLATE_PATH = UI_DIR / "styles" / "save_as_button.html"

NAV_ITEMS = ["New Run", "Monitor", "Reports", "Settings"]


def load_styles() -> None:
    """Inject external CSS stylesheet from styles/main.css."""
    if STYLES_PATH.is_file():
        css = STYLES_PATH.read_text(encoding="utf-8")
        st.markdown(f"<style>{css}</style>", unsafe_allow_html=True)


def render_save_as_button(zip_url: str, file_name: str, label: str) -> None:
    """Render the Save-As picker button from styles/save_as_button.html."""
    template = SAVE_AS_TEMPLATE_PATH.read_text(encoding="utf-8")
    rendered = (
        template.replace("__ZIP_URL_JSON__", json.dumps(zip_url))
        .replace("__FILE_NAME_JSON__", json.dumps(file_name))
        .replace("__LABEL__", html.escape(label))
    )
    components.html(rendered, height=78, scrolling=False)


def format_elapsed(started_iso: str | None, finished_iso: str | None = None) -> str:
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


def format_mtime(mtime: float) -> str:
    if not mtime:
        return ""
    try:
        return datetime.fromtimestamp(mtime).strftime("%b %d, %H:%M")
    except Exception:
        return ""


def format_size(num_bytes: int) -> str:
    size = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024.0 or unit == "TB":
            return f"{size:.1f} {unit}" if unit != "B" else f"{int(size)} B"
        size /= 1024.0
    return f"{num_bytes} B"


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
