"""View 4: Pipeline Settings driven dynamically by the workflow's base config.yaml."""

from __future__ import annotations

from typing import Any

import pandas as pd
import streamlit as st

from WorkflowHub.apps.amplicon_flow.core.config_io import (
    PATH_KEYS,
    diff_configs,
    parse_workflow_config_schema,
    read_config_yaml,
    sync_config_with_workflow_defaults,
    update_config_yaml_in_place,
)
from WorkflowHub.apps.amplicon_flow.core.paths import get_paths
from WorkflowHub.apps.amplicon_flow.core.runner import get_active_run
from WorkflowHub.apps.amplicon_flow.views.ui_helpers import render_page_header


def _render_config_widget(key: str, label: str, help_text: str, value: Any, default_val: Any = None) -> Any:
    widget_key = f"cfg_input_{key}"
    ref_val = default_val if value is None else value

    if isinstance(ref_val, bool):
        return st.checkbox(label, value=bool(value), help=help_text, key=widget_key)
    if isinstance(ref_val, int):
        return int(st.number_input(label, value=int(value), step=1, help=help_text, key=widget_key))
    if isinstance(ref_val, float):
        step = 0.01 if abs(float(value)) < 1.0 else 0.1
        return float(
            st.number_input(
                label,
                value=float(value),
                step=step,
                format="%.4g",
                help=help_text,
                key=widget_key,
            )
        )
    if isinstance(ref_val, list):
        cur_items = value if isinstance(value, list) else []
        joined = ", ".join(str(x) for x in cur_items)
        raw = st.text_input(
            label,
            value=joined,
            help=(help_text + " " if help_text else "") + "(Comma-separated list)",
            key=widget_key,
        )
        return [item.strip() for item in raw.split(",") if item.strip()]
    return st.text_input(label, value="" if value is None else str(value), help=help_text, key=widget_key)


def _render_diff_card(diff: dict[str, Any], active_run: bool) -> None:
    modified = diff["modified"]
    missing = diff["missing_in_active"]
    only_active = diff["only_in_active"]
    if not (modified or missing or only_active):
        st.caption("✓ Active config is in sync with the workflow's base `config.yaml`.")
        return

    rows: list[dict[str, str]] = []
    for k, val in missing.items():
        rows.append(
            {"Parameter": k, "Status": "New in workflow", "Workflow default": repr(val), "Active value": "—"}
        )
    for k, vals in modified.items():
        rows.append(
            {
                "Parameter": k,
                "Status": "Modified",
                "Workflow default": repr(vals["default"]),
                "Active value": repr(vals["active"]),
            }
        )
    for k, val in only_active.items():
        rows.append(
            {"Parameter": k, "Status": "Only in active config", "Workflow default": "—", "Active value": repr(val)}
        )

    total_changes = len(rows)
    with st.expander(
        f"Diff vs workflow default config ({total_changes} difference(s))",
        expanded=False,
    ):
        st.dataframe(pd.DataFrame(rows), hide_index=True, use_container_width=True)
        c1, c2 = st.columns(2)
        with c1:
            if st.button(
                "Sync missing defaults & prune obsolete keys",
                use_container_width=True,
                disabled=active_run or (not missing and not only_active),
                help="Adds keys introduced in the workflow config and removes obsolete keys while keeping your customized values.",
            ):
                res = sync_config_with_workflow_defaults(reset_all=False, prune_removed=True)
                for k in [*missing.keys(), *only_active.keys()]:
                    st.session_state.pop(f"cfg_input_{k}", None)
                st.toast(f"Synced {res['updated']} new key(s), pruned {res['removed']} obsolete key(s)")
                st.rerun()
        with c2:
            if st.button(
                "Reset all parameters to workflow defaults",
                use_container_width=True,
                disabled=active_run,
                help="Resets all tool parameters to match the workflow's base config.yaml (keeps sample_sheet and res_dir).",
            ):
                res = sync_config_with_workflow_defaults(reset_all=True, prune_removed=True)
                for k in list(st.session_state.keys()):
                    if k.startswith("cfg_input_"):
                        st.session_state.pop(k, None)
                st.toast(f"Reset {res['updated']} parameter(s) to workflow defaults")
                st.rerun()


def render_settings_page() -> None:
    paths = get_paths()
    render_page_header(
        "Pipeline Settings",
        (
            f"Schema loaded from <code>{paths.display_rel(paths.workflow_config)}</code>; "
            f"saves to <code>{paths.display_rel(paths.config_file)}</code>."
        ),
        subtitle_is_html=True,
    )

    active = get_active_run()
    if active:
        st.info("Saving settings is paused while a pipeline run is active.")

    sections, wf_defaults = parse_workflow_config_schema()
    active_cfg = read_config_yaml()
    diff = diff_configs(wf_defaults, active_cfg)

    _render_diff_card(diff, active_run=bool(active))

    edited_values: dict[str, Any] = {}
    rendered_keys: set[str] = set(PATH_KEYS)

    with st.form("full_config_form"):
        with st.expander("Paths (`sample_sheet` & `res_dir`)", expanded=False):
            p1, p2 = st.columns(2)
            with p1:
                edited_values["sample_sheet"] = st.text_input(
                    "Sample sheet path",
                    value=str(active_cfg.get("sample_sheet", wf_defaults.get("sample_sheet", ""))),
                    help="Normally updated automatically when launching a run.",
                )
            with p2:
                edited_values["res_dir"] = st.text_input(
                    "Results directory (`res_dir`)",
                    value=str(active_cfg.get("res_dir", wf_defaults.get("res_dir", ""))),
                    help="Normally updated automatically when launching a run.",
                )

        # Dynamically render every section discovered in the workflow's base config.yaml (all collapsed).
        for section in sections:
            badges: list[str] = []
            sec_new = sum(1 for f in section.fields if f.key in diff["missing_in_active"])
            sec_mod = sum(1 for f in section.fields if f.key in diff["modified"])
            if sec_new:
                badges.append(f"{sec_new} new")
            if sec_mod:
                badges.append(f"{sec_mod} modified")
            title = f"{section.title}  ({', '.join(badges)})" if badges else section.title

            with st.expander(title, expanded=False):
                cols = st.columns(2)
                for f_idx, field in enumerate(section.fields):
                    rendered_keys.add(field.key)
                    cur_val = active_cfg.get(field.key, field.default)
                    help_parts: list[str] = []
                    if field.help_text:
                        help_parts.append(field.help_text)
                    if field.key in diff["missing_in_active"]:
                        help_parts.append(f"New in workflow config (default: {field.default!r}).")
                    elif field.key in diff["modified"]:
                        help_parts.append(f"Workflow default: {field.default!r}.")
                    with cols[f_idx % 2]:
                        edited_values[field.key] = _render_config_widget(
                            key=field.key,
                            label=f"`{field.key}`",
                            help_text=" ".join(help_parts),
                            value=cur_val,
                            default_val=field.default,
                        )

        only_in_active = [k for k in active_cfg.keys() if k not in rendered_keys]
        if only_in_active:
            with st.expander(
                f"Active-only parameters not in workflow config ({len(only_in_active)})",
                expanded=False,
            ):
                cols = st.columns(2)
                for f_idx, key in enumerate(only_in_active):
                    with cols[f_idx % 2]:
                        edited_values[key] = _render_config_widget(
                            key=key,
                            label=f"`{key}`",
                            help_text="Present in active config.yaml but not in workflow base config.yaml.",
                            value=active_cfg[key],
                        )

        st.markdown("")
        save_cfg = st.form_submit_button("Save `config.yaml`", type="primary", disabled=bool(active))
        if save_cfg:
            update_config_yaml_in_place(edited_values)
            st.success(f"Saved {len(edited_values)} settings to `{paths.display_rel(paths.config_file)}`.")

    st.markdown("")
    with st.expander("Project structure (startup paths)", expanded=False):
        path_rows = [
            {"Setting": "Workspace root", "Path": str(paths.workspace_root)},
            {"Setting": "Snakefile", "Path": str(paths.snakefile)},
            {"Setting": "Workflow base config", "Path": str(paths.workflow_config)},
            {"Setting": "Active config.yaml", "Path": str(paths.config_file)},
            {"Setting": "Input directory", "Path": str(paths.input_dir)},
            {"Setting": "FASTQ directory", "Path": str(paths.fastq_dir)},
            {"Setting": "Reference FASTA dir", "Path": str(paths.ref_dir)},
            {"Setting": "BED directory", "Path": str(paths.bed_dir)},
            {"Setting": "ResPro DB dir", "Path": str(paths.respro_dir)},
            {"Setting": "Sample sheets dir", "Path": str(paths.sample_sheets_dir)},
            {"Setting": "Results directory", "Path": str(paths.results_dir)},
            {"Setting": "Snakemake Conda env", "Path": paths.snakemake_conda_env or "(active PATH)"},
        ]
        st.dataframe(pd.DataFrame(path_rows), hide_index=True, use_container_width=True)
