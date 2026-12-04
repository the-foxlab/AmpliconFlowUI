"""Shared Streamlit UI chrome reused across all CVG Workflow Hub apps."""

from __future__ import annotations

import html
from dataclasses import dataclass
from typing import Callable, Sequence

import streamlit as st

from WorkflowHub.common.assets import load_svg_icon


@dataclass(frozen=True)
class NavItem:
    """Single navigation button in the static left rail."""

    id: str
    label: str
    icon: str
    slug: str = ""

    @property
    def key_slug(self) -> str:
        return self.slug or self.id


def render_app_sidebar(
    *,
    title: str,
    subtitle: str,
    icon_name: str,
    section_label: str,
    items: Sequence[NavItem],
    active_id: str,
    on_select: Callable[[str], None],
    on_home: Callable[[], None],
    footer: Callable[[], None] | None = None,
) -> None:
    """Render the shared static left navigation rail with optional app-specific footer."""
    with st.sidebar:
        st.button(
            "All Apps",
            key="nav_back_home",
            icon=":material/arrow_back:",
            width="stretch",
            on_click=on_home,
        )

        st.markdown(
            f"""
            <div class="rail-brand">
              <div class="rail-brand-icon">{load_svg_icon(icon_name)}</div>
              <div class="rail-brand-text">
                <div class="rail-brand-title">{html.escape(title)}</div>
                <div class="rail-brand-sub">{html.escape(subtitle)}</div>
              </div>
            </div>
            <div class="rail-divider"></div>
            <div class="rail-section-label">{html.escape(section_label)}</div>
            """,
            unsafe_allow_html=True,
        )

        for item in items:
            st.button(
                item.label,
                key=f"nav_tile_{item.key_slug}",
                icon=item.icon,
                type="primary" if active_id == item.id else "secondary",
                width="stretch",
                on_click=on_select,
                args=(item.id,),
            )

        if footer is not None:
            footer()


def render_page_header(
    title: str,
    subtitle: str,
    *,
    subtitle_is_html: bool = False,
    right_slot: Callable[[], None] | None = None,
) -> None:
    """Render standard page title/subtitle with an optional top-right slot."""
    sub_html = subtitle if subtitle_is_html else html.escape(subtitle)
    subtitle_markup = f'<div class="page-subtitle">{sub_html}</div>'

    if right_slot is None:
        st.title(title)
        st.markdown(subtitle_markup, unsafe_allow_html=True)
        return

    hdr_l, hdr_r = st.columns([2.8, 2.0], vertical_alignment="top")
    with hdr_l:
        st.title(title)
        st.markdown(subtitle_markup, unsafe_allow_html=True)
    with hdr_r:
        right_slot()


def render_step_header(step_label: str, heading: str = "") -> None:
    """Render the standard uppercase step eyebrow label and optional section heading."""
    st.markdown(f'<div class="step-label">{html.escape(step_label)}</div>', unsafe_allow_html=True)
    if heading:
        st.markdown(f"#### {heading}")


def data_editor_height(num_rows: int, *, min_height: int = 120, max_height: int = 480) -> int:
    """Compute a consistent pixel height for ``st.data_editor`` tables."""
    return min(max_height, max(min_height, 42 + 35 * max(0, num_rows)))


def bump_state_version(key: str) -> int:
    """Increment and return an integer widget-version counter in ``st.session_state``."""
    new_ver = int(st.session_state.get(key, 0)) + 1
    st.session_state[key] = new_ver
    return new_ver
