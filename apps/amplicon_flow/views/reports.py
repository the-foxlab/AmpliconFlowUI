"""View 3: Reports (interactive rendered reports, Save-As ZIP export, storage cleanup)."""

from __future__ import annotations

from pathlib import Path

import streamlit as st
import streamlit.components.v1 as components

from WorkflowHub.apps.amplicon_flow.core.paths import get_paths, sanitize_run_name
from WorkflowHub.apps.amplicon_flow.core.results import (
    clear_all_results,
    delete_cleanable_runs,
    discover_result_directories,
    export_curated_results_zip,
    get_results_storage_summary,
    get_static_report_url,
    list_cleanable_runs,
    list_run_deliverables,
)
from WorkflowHub.apps.amplicon_flow.core.runner import get_active_run
from WorkflowHub.apps.amplicon_flow.views.ui_helpers import render_page_header, render_save_as_button
from WorkflowHub.common.formatters import format_mtime, format_size


def _render_storage_cleanup() -> None:
    storage = get_results_storage_summary()
    cleanable = list_cleanable_runs()
    if storage["entry_count"] == 0 and not cleanable:
        return

    paths = get_paths()
    res_label = paths.display_rel(paths.results_dir)
    active = get_active_run()
    st.markdown("")
    with st.expander(
        f"Storage & Cleanup ({len(cleanable)} run(s) · {format_size(storage['total_bytes'])})",
        expanded=False,
    ):
        st.caption(
            f"Deleting a run removes both its results folder under `{res_label}/` "
            "and its matching app logs (`WorkflowHub/.runs/`). "
            "Inputs, sample sheets, Snakemake logs, and `config.yaml` are not affected."
        )
        if active:
            st.warning("Cleanup is disabled while a pipeline run is active (or stopping). Check **Monitor**.")
            return

        if cleanable:
            options_by_key = {item["key"]: item for item in cleanable}
            selected_keys = st.multiselect(
                "Select run(s) to delete",
                options=[item["key"] for item in cleanable],
                format_func=lambda k: (
                    f"{options_by_key[k]['display_name']}  ·  "
                    f"{format_mtime(options_by_key[k]['mtime'])}  ·  "
                    f"{format_size(options_by_key[k]['size_bytes'])}"
                    + ("  [Report]" if options_by_key[k]["has_report"] else "  [No report]")
                ),
            )
            if selected_keys:
                sel_bytes = sum(options_by_key[k]["size_bytes"] for k in selected_keys)
                confirm_sel = st.checkbox(
                    f"Confirm deletion of {len(selected_keys)} selected run(s) ({format_size(sel_bytes)}) and matching app logs",
                    value=False,
                )
                if st.button("Delete Selected Run(s)", type="primary", disabled=not confirm_sel):
                    try:
                        res = delete_cleanable_runs(selected_keys)
                        st.session_state.pop("prepared_zip", None)
                        st.toast(
                            f"Deleted {res['results_removed']} result item(s) and {res['app_logs_removed']} matching app log(s)"
                        )
                        st.rerun()
                    except Exception as exc:
                        st.error(f"Could not delete selected runs: {exc}")

        st.divider()
        confirm_all = st.checkbox(
            "I understand this permanently deletes ALL runs in `results/amplicon_flow` and matching app logs",
            value=False,
        )
        if st.button("Clear All Results", type="secondary", disabled=not confirm_all):
            try:
                res = clear_all_results()
                st.session_state.pop("prepared_zip", None)
                st.toast(
                    f"Cleared {res['results_removed']} result item(s) and {res['app_logs_removed']} matching app log(s)"
                )
                st.rerun()
            except Exception as exc:
                st.error(f"Could not clear results: {exc}")


def render_reports_page() -> None:
    render_page_header(
        "Reports",
        "Interactive run reports — click any sample or ResPro link directly inside the report, or open fullscreen.",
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
                    f"{item['label']}  ·  {format_mtime(item['mtime'])}  "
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
                    render_save_as_button(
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
