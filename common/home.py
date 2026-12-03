"""Start home page: CVG Workflow Hub application launcher."""

from __future__ import annotations

import streamlit as st

from WorkflowHub.common.assets import load_svg_icon

RESISTANCE_PROFILER_URL = "https://resistanceprofiler.uniklinik-freiburg.de/"


def _open_app(app_id: str) -> None:
    st.session_state["active_app"] = app_id


def _hide_sidebar_on_home() -> None:
    """Keep the hub start page uncluttered with no sidebar."""
    st.markdown(
        """
        <style>
          [data-testid="stSidebar"],
          [data-testid="stSidebarCollapsedControl"],
          [data-testid="collapsedControl"] {
            display: none !important;
          }
          .block-container {
            max-width: 1040px !important;
            padding-top: 3.75rem !important;
          }
        </style>
        """,
        unsafe_allow_html=True,
    )


def render_home_page() -> None:
    """Render the CVG Workflow Hub start page with minimal app selector tiles."""
    _hide_sidebar_on_home()

    st.markdown(
        """
        <div class="hub-hero">
          <h1 class="hub-title">CVG Workflow Hub</h1>
          <p class="hub-subtitle">Select an application to get started.</p>
        </div>
        """,
        unsafe_allow_html=True,
    )

    col_amp, col_respro, col_sheet = st.columns(3, gap="large")

    with col_amp:
        with st.container(key="hub_tile_amplicon_flow"):
            st.markdown(
                f"""
                <div class="hub-tile-face">
                  <div class="hub-icon hub-icon-teal">{load_svg_icon("amplicon")}</div>
                  <div class="hub-card-title">AmpliconFlow</div>
                </div>
                """,
                unsafe_allow_html=True,
            )
            st.button(
                "AmpliconFlow",
                key="open_app_amplicon_flow",
                use_container_width=True,
                on_click=_open_app,
                args=("amplicon_flow",),
            )
            with st.popover("", icon=":material/info:", type="tertiary", key="info_amplicon_flow"):
                st.markdown("**AmpliconFlow**")
                st.caption(
                    "Scan paired FASTQ sequencing runs, assign target reference panels and ResPro "
                    "databases per sample, launch and monitor Snakemake runs, and browse interactive "
                    "summary reports."
                )

    with col_respro:
        with st.container(key="hub_tile_resistance_profiler"):
            st.markdown(
                f"""
                <a class="hub-tile-link-overlay"
                   href="{RESISTANCE_PROFILER_URL}"
                   target="_blank"
                   rel="noopener noreferrer"
                   aria-label="Open ResistanceProfiler Online in a new tab"></a>
                <div class="hub-tile-face">
                  <div class="hub-icon hub-icon-teal">{load_svg_icon("resistance_profiler")}</div>
                  <div class="hub-card-title">ResistanceProfiler Online <span class="hub-ext-arrow">↗</span></div>
                </div>
                """,
                unsafe_allow_html=True,
            )
            with st.popover(
                "",
                icon=":material/info:",
                type="tertiary",
                key="info_resistance_profiler",
            ):
                st.markdown("**ResistanceProfiler Online**")
                st.caption(
                    "External web portal hosted by Universitätsklinikum Freiburg for viral "
                    "antiviral resistance profiling. Opens in a new browser tab."
                )
                st.caption(RESISTANCE_PROFILER_URL)

    with col_sheet:
        with st.container(key="hub_tile_sample_sheet_generator"):
            st.markdown(
                f"""
                <div class="hub-tile-face hub-tile-face-disabled" aria-disabled="true">
                  <div class="hub-icon hub-icon-muted">{load_svg_icon("sample_sheet")}</div>
                  <div class="hub-card-title hub-card-title-muted">Illumina Sample Sheet Generator</div>
                </div>
                """,
                unsafe_allow_html=True,
            )
            with st.popover(
                "",
                icon=":material/info:",
                type="tertiary",
                key="info_sample_sheet_generator",
            ):
                st.markdown("**Illumina Sample Sheet Generator**")
                st.caption(
                    "Planned helper tool for composing and validating Illumina sequencing sample "
                    "sheets prior to instrument runs. Not yet available."
                )
