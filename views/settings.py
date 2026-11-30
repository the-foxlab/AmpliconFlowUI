"""View 4: Pipeline Settings (complete config.yaml editor, all sections collapsed by default)."""

from __future__ import annotations

from typing import Any

import streamlit as st

from workflow_ui.core.config_io import CONFIG_SECTIONS, read_config_yaml, update_config_yaml_in_place
from workflow_ui.core.paths import CONFIG_REL
from workflow_ui.core.runner import get_active_run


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


def render_settings_page() -> None:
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

        for section_title, fields in CONFIG_SECTIONS:
            present_fields = [(k, lbl, hlp) for (k, lbl, hlp) in fields if k in cfg]
            if not present_fields:
                continue
            with st.expander(section_title, expanded=False):
                cols = st.columns(2)
                for f_idx, (key, label, help_text) in enumerate(present_fields):
                    rendered_keys.add(key)
                    with cols[f_idx % 2]:
                        edited_values[key] = _render_config_widget(
                            key, f"{label} (`{key}`)", help_text, cfg[key]
                        )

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
