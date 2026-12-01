"""Page pleine écran consacrée à l'auteur de PEA Radar."""

from __future__ import annotations

import streamlit as st

from market_screener.branding import (
    ABOUT_LABEL,
    APP_AUTHOR,
    APP_TAGLINE,
    APP_TITLE,
    AUTHOR_BIO,
)
from market_screener.navigation import VIEW_SCREENER, go_to
from market_screener.section_bg import section_background_css

# L'art (cristaux + parapente) est en bas à droite de l'image : on ancre le
# fond là-bas pour le laisser visible.
_BG_POSITION = "bottom right"


def render_about_page() -> None:
    """Affiche la biographie sans dupliquer le mode d'emploi."""
    css = section_background_css(_BG_POSITION)
    if css is not None:
        st.markdown(css, unsafe_allow_html=True)

    back, _ = st.columns([1, 3])
    if back.button("← Retour", key="about::back", width="stretch"):
        go_to(VIEW_SCREENER)
        st.rerun()

    st.header(ABOUT_LABEL)
    st.caption(f"{APP_TITLE} · {APP_TAGLINE}")
    st.markdown(AUTHOR_BIO)
    st.divider()
    st.caption(f"par {APP_AUTHOR}")
