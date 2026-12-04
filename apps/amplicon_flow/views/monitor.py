"""View 2: Monitor (live progress, rule-level error diagnostics, cancel/force-stop)."""

from __future__ import annotations

import html
from pathlib import Path

import streamlit as st
import streamlit.components.v1 as components

from WorkflowHub.apps.amplicon_flow.core.paths import display_run_name, sanitize_run_name
from WorkflowHub.apps.amplicon_flow.core.results import get_static_report_url
from WorkflowHub.apps.amplicon_flow.core.runner import (
    build_snakemake_command,
    cancel_run,
    extract_snakemake_rule_errors,
    get_active_run,
    list_ui_runs,
    parse_snakemake_progress,
    run_snakemake_sync,
)
from WorkflowHub.apps.amplicon_flow.views.ui_helpers import render_page_header, status_pill_html
from WorkflowHub.common.formatters import format_elapsed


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
    display_name = str(
        focus_run.get("display_name") or display_run_name(str(focus_run.get("run_name", "Run")))
    )
    log_path = Path(focus_run["log_file"])
    prog = parse_snakemake_progress(log_path)
    res_dir = Path(str(focus_run.get("res_dir", "")))
    report_path = res_dir / "report_summary.html"

    with st.container(border=True):
        top_l, top_r = st.columns([3, 1.4])
        with top_l:
            st.markdown(
                f"#### {html.escape(display_name)} &nbsp; {status_pill_html(status)}",
                unsafe_allow_html=True,
            )
            notemp_flag = " · `--notemp`" if focus_run.get("notemp") else ""
            st.caption(
                f"Cores: {focus_run.get('cores', '-')}{notemp_flag} · "
                f"Started: {(focus_run.get('started_at') or '')[:16].replace('T', ' ')} UTC · "
                f"Elapsed: {format_elapsed(focus_run.get('started_at'), focus_run.get('finished_at'))}"
            )
        with top_r:
            if status == "RUNNING":
                if st.button("Cancel Run", width="stretch"):
                    if cancel_run(focus_run, force=False):
                        st.toast("Cancel signal sent — stopping gracefully (auto-escalates after 20s)")
                        st.rerun()
            elif status == "CANCELLING":
                if st.button("Force Stop Now", type="primary", width="stretch"):
                    cancel_run(focus_run, force=True)
                    st.toast("Force-stopped run and unlocking working directory…")
                    st.rerun()
            elif status == "COMPLETED" and report_path.is_file():
                report_url = get_static_report_url(report_path)
                if report_url:
                    st.link_button("Open Run Report ↗", report_url, type="primary", width="stretch")

        if prog["total_steps"] > 0:
            st.progress(min(100, prog["percent"]) / 100.0)
            st.caption(f"{prog['completed_steps']} of {prog['total_steps']} steps completed ({prog['percent']}%)")
        elif status == "COMPLETED":
            st.progress(1.0)
            st.caption("All workflow steps completed.")
        elif status in {"RUNNING", "CANCELLING"}:
            st.caption(
                "Stopping active jobs (auto-escalates after 20s, or click Force Stop Now)…"
                if status == "CANCELLING"
                else "Preparing DAG and conda environments…"
            )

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

    if status == "COMPLETED" and report_path.is_file():
        report_url = get_static_report_url(report_path)
        if report_url:
            st.markdown("")
            with st.container(border=True):
                rh1, rh2, rh3 = st.columns([3, 1.2, 1.2])
                with rh1:
                    st.markdown("#### Run Summary Report")
                with rh2:
                    st.link_button("Open Fullscreen ↗", report_url, width="stretch")
                with rh3:
                    st.download_button(
                        "Download HTML",
                        data=report_path.read_bytes,
                        file_name=f"{sanitize_run_name(display_name)}_report_summary.html",
                        mime="text/html",
                        width="stretch",
                    )
                components.iframe(report_url, height=760, scrolling=True)

    st.markdown("")
    with st.expander("App run log (last 100 lines)", expanded=(status in {"RUNNING", "CANCELLING"})):
        if log_path.is_file():
            st.download_button(
                "Download Full Log",
                data=log_path.read_bytes,
                file_name=f"{sanitize_run_name(display_name)}_app.log",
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


@st.fragment(run_every=1)
def _render_monitor_body_live() -> None:
    if get_active_run() is None:
        st.rerun()
    _render_monitor_body()


def render_monitor_page() -> None:
    is_active = get_active_run() is not None
    # Skip the redundant 2s header polling fragment while Monitor's 1s live fragment is active.
    render_page_header(
        "Monitor",
        "Live progress, rule-level error diagnostics, and run history (auto-updates every second while a run is active).",
        show_status_bar=not is_active,
    )
    if is_active:
        _render_monitor_body_live()
    else:
        _render_monitor_body()
