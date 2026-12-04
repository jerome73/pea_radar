"""Navigation entre les vues de l'application (état de session Streamlit)."""

from __future__ import annotations

import streamlit as st

VIEW_KEY = "view"
NAV_KEY = "navigation"
VIEW_HOME = "home"
VIEW_SCREENER = "screener"
VIEW_PORTFOLIO = "portfolio"
VIEW_PERFORMANCE = "performance"
VIEW_ADVANCED = "advanced"
VIEW_IDEAS = "ideas"
VIEW_IMPORT = "import"
VIEW_ALERTS = "alerts"
VIEW_UNIVERSE = "universe"
VIEW_DOCS = "docs"
VIEW_ABOUT = "about"

VIEW_LABELS = {
    VIEW_HOME: "🏠 Accueil",
    VIEW_SCREENER: "🔎 Screener",
    VIEW_PORTFOLIO: "💼 Portefeuille",
    VIEW_PERFORMANCE: "📊 Performance",
    VIEW_ADVANCED: "🧠 Advanced",
    VIEW_IDEAS: "💡 Idées",
    VIEW_IMPORT: "📥 Importer",
    VIEW_ALERTS: "🔔 Alertes",
    VIEW_UNIVERSE: "📡 Univers PEA",
    VIEW_DOCS: "Mode d'emploi",
    VIEW_ABOUT: "À propos de l'auteur",
}

# Documentation et biographie s'ouvrent depuis la sidebar : elles n'encombrent
# pas la navigation de travail.
_HIDDEN_VIEWS = (VIEW_DOCS, VIEW_ABOUT)
VIEW_FROM_LABEL = {label: view for view, label in VIEW_LABELS.items()}


def nav_views() -> tuple[str, ...]:
    """Vues de la navigation de travail.

    « Advanced » n'apparaît que si l'analyse IA est configurée (une clé est
    enregistrée) ; sinon la navigation retombe sur ses vues par défaut.
    """
    views = [view for view in VIEW_LABELS if view not in _HIDDEN_VIEWS]
    if VIEW_ADVANCED in views:
        # Import local : éviter un cycle (ai_tools → portfolio_view → navigation).
        from market_screener import llm

        if not llm.is_configured():
            views.remove(VIEW_ADVANCED)
    return tuple(views)


SEARCH_KEY = "search_query"
FOCUS_KEY = "watchlist_focus"


def current_view() -> str:
    """Vue courante ; au premier lancement, on arrive sur l'accueil."""
    return st.session_state.get(VIEW_KEY, VIEW_HOME)


def go_to(view: str) -> None:
    """À utiliser en callback (``on_click``) ou avant ``st.rerun()``."""
    st.session_state[VIEW_KEY] = view


def open_in_screener(symbol: str, name: str | None = None) -> None:
    """Affiche ``symbol`` en pleine page dans le screener.

    Modifie la valeur du champ de recherche : n'appeler que depuis un callback,
    ou depuis une vue où ce champ n'est pas affiché.
    """
    st.session_state[SEARCH_KEY] = symbol
    st.session_state[FOCUS_KEY] = (symbol, name)
    go_to(VIEW_SCREENER)
