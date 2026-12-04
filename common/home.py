"""Start home page: CVG Workflow Hub application launcher."""

from __future__ import annotations

import streamlit as st

RESISTANCE_PROFILER_URL = "https://resistanceprofiler.uniklinik-freiburg.de/"


def _open_app(app_id: str) -> None:
    st.session_state["active_app"] = app_id


def _apply_home_canvas() -> None:
    """Hide sidebar and apply a soft ambient backdrop for the frosted-glass hub tiles."""
    st.markdown(
        """
        <style>
          [data-testid="stSidebar"],
          [data-testid="stSidebarCollapsedControl"],
          [data-testid="collapsedControl"] {
            display: none !important;
          }
          .stApp,
          [data-testid="stAppViewContainer"] {
            background:
              radial-gradient(ellipse 60% 50% at 15% 15%, rgba(15, 118, 110, 0.14) 0%, transparent 65%),
              radial-gradient(ellipse 55% 50% at 85% 20%, rgba(14, 165, 233, 0.13) 0%, transparent 65%),
              radial-gradient(ellipse 65% 50% at 50% 92%, rgba(20, 184, 166, 0.10) 0%, transparent 65%),
              linear-gradient(160deg, #EBF1F6 0%, #E4ECF3 50%, #E9F2F2 100%) !important;
          }
          [data-testid="stMain"],
          [data-testid="stHeader"] {
            background: transparent !important;
          }
          .block-container {
            max-width: 1060px !important;
            padding-top: 6rem !important;
            padding-bottom: 4rem !important;
          }
        </style>
        """,
        unsafe_allow_html=True,
    )


def render_home_page() -> None:
    """Render the CVG Workflow Hub start page with centered frosted-glass tiles."""
    _apply_home_canvas()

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
                """
                <div class="hub-tile-face">
                  <div class="hub-card-title">AMPLICONFLOW</div>
                </div>
                """,
                unsafe_allow_html=True,
            )
            st.button(
                "AmpliconFlow",
                key="open_app_amplicon_flow",
                width="stretch",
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
                  <div class="hub-card-title">RESISTANCEPROFILER<br>ONLINE <span class="hub-ext-arrow">↗</span></div>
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
                """
                <div class="hub-tile-face">
                  <div class="hub-card-title">ILLUMINA SAMPLE<br>SHEET GENERATOR</div>
                </div>
                """,
                unsafe_allow_html=True,
            )
            st.button(
                "Illumina Sample Sheet Generator",
                key="open_app_sample_sheet_generator",
                width="stretch",
                on_click=_open_app,
                args=("sample_sheet_generator",),
            )
            with st.popover(
                "",
                icon=":material/info:",
                type="tertiary",
                key="info_sample_sheet_generator",
            ):
                st.markdown("**Illumina Sample Sheet Generator**")
                st.caption(
                    "Build, validate, and export Illumina MiSeq i100 Series Sample Sheet v2 files "
                    "using an interactive 96-well index plate selector, bulk sample-name paste, "
                    "and auto-synced BCL Convert settings."
                )
