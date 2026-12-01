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
from market_screener.data_reset import reset_data
from market_screener.navigation import VIEW_SCREENER, go_to
from market_screener.paths import data_dir
from market_screener.section_bg import section_background_css

# L'art (cristaux + parapente) est en bas à droite de l'image : on ancre le
# fond là-bas pour le laisser visible.
_BG_POSITION = "bottom right"

RESET_OPEN_KEY = "about-reset-open"
RESET_CONFIRM_KEY = "about-reset-confirm"
RESET_CANCEL_KEY = "about-reset-cancel"
RESET_DONE_KEY = "about-reset-done"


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
    st.divider()
    _render_data_section()


def _render_data_section() -> None:
    """Données locales : dossier effectif + réinitialisation sécurisée."""
    st.subheader("🗄️ Données locales")
    st.caption(f"Dossier de données : `{data_dir()}`")

    if st.session_state.pop(RESET_DONE_KEY, False):
        st.success(
            "✅ Données réinitialisées : portefeuilles, alertes et caches "
            "effacés, univers PEA en cours de reconstruction."
        )
    if st.button(
        "🧹 Réinitialiser les données",
        key=RESET_OPEN_KEY,
        help=(
            "Efface définitivement les données locales de cette application "
            "(portefeuilles, alertes, caches, univers PEA)."
        ),
    ):
        _reset_dialog()


@st.dialog("🧹 Réinitialiser les données ?", width="medium")
def _reset_dialog() -> None:
    st.write("Cette action est **définitive** et irréversible.")
    st.caption(
        "Effacé dans le dossier de données :\n"
        "• tous les portefeuilles créés ou importés ici (et leurs lignes)\n"
        "• l'historique des alertes et l'état des scans automatiques\n"
        "• le cache des cotes et le budget des fournisseurs\n"
        "• l'univers PEA et son cache pipeline (reconstruits "
        "automatiquement)\n"
        "• le ``portefeuille.json`` legacy et sa sauvegarde"
    )
    st.caption(
        "Non touché : les données de l'autre version de l'application, les "
        "clés API (``~/.streamlit/secrets.toml``) et l'application "
        "elle-même."
    )
    left, right = st.columns(2)
    left.button(
        "🗑️ Confirmer — effacer définitivement",
        key=RESET_CONFIRM_KEY,
        on_click=_confirm_reset,
        type="primary",
    )
    right.button("Annuler", key=RESET_CANCEL_KEY, on_click=_cancel_reset)


def _confirm_reset() -> None:
    reset_data()
    st.session_state[RESET_DONE_KEY] = True


def _cancel_reset() -> None:
    st.session_state.pop(RESET_DONE_KEY, None)
