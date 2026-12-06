"""Page d'accueil : présentation de PEA Radar et points de départ."""

from __future__ import annotations

import streamlit as st

from market_screener import llm
from market_screener.branding import (
    ABOUT_BG_PATH,
    APP_TAGLINE,
    APP_TITLE,
    HOME_BG_PATH,
    LOGO_PATH,
)
from market_screener.navigation import (
    VIEW_ADVANCED,
    VIEW_ALERTS,
    VIEW_IDEAS,
    VIEW_PERFORMANCE,
    VIEW_PORTFOLIO,
    go_to,
)
from market_screener.section_bg import section_background_css

# Fond : la maille « réseaux de neurones » (même image que la barre
# latérale). La texture est uniforme, la position n'a pas d'importance ;
# le contenu reste aligné à gauche.
_BG_POSITION = "center"


def render_home_page() -> None:
    """Accueil : ce que fait l'application, par où commencer, navigation."""
    css = section_background_css(_BG_POSITION, image_path=HOME_BG_PATH)
    if css is not None:
        st.markdown(css, unsafe_allow_html=True)

    st.image(str(LOGO_PATH), width="stretch")
    st.caption(f"{APP_TITLE} · {APP_TAGLINE}")

    content, _ = st.columns([2, 1], gap="large")
    with content:
        st.subheader(f"Qu'est-ce que {APP_TITLE} ?")
        st.markdown(
            "\n".join(
                (
                    "- **Idées** — classement de l'univers PEA par perspectives "
                    "et prix justifié, calculé en une trentaine de secondes.",
                    "- **Alertes** — signaux forts repérés 3 fois par jour "
                    "(08:00, 12:00, 16:00) sur les titres que vous suivez.",
                    "- **Portefeuille** — positions réelles ou virtuelles, PRU, "
                    "répartition par domaine, thèmes et allocation suggérée.",
                    "- **Performance** — compare vos portefeuilles aux indices, "
                    "aux ETF, à l'or et aux cryptos, avec une note sur 20 "
                    "calculée sur la période choisie.",
                    "- **Screener** — recherche, cours, historique, analyse et "
                    "actualités de toute valeur admissible au PEA.",
                    "- **Univers PEA** — la liste des valeurs éligibles, "
                    "construite automatiquement chaque jour.",
                    "- **Advanced** — analyse IA de votre portefeuille : un "
                    "assistant conversationnel qui s'appuie sur les outils "
                    "de l'application (note /20, références, fondamentaux, "
                    "actualités, simulation d'arbitrage) et n'invente aucun "
                    "chiffre ; le modèle se règle dans ⚙️ Réglages (Gemini "
                    "free tier ou compatible OpenAI) et la conversation est "
                    "conservée sur votre machine.",
                )
            )
        )
        st.caption(
            "100 % gratuit, sans clé API par défaut : données publiques, "
            "mises en cache."
        )

        st.subheader("🚀 Par quoi commencer ?")
        st.markdown(
            "1. **Idées** : cliquez sur « 📊 Calculer le classement » (~30 s) pour "
            "voir les valeurs les plus prometteuses.\n"
            "2. **Portefeuille** : saisissez vos positions (réelles ou "
            "virtuelles) pour suivre votre répartition.\n"
            "3. **Performance** : relisez la note /20 de votre portefeuille et "
            "sa comparaison aux marchés (indices, ETF PEA, or, cryptos).\n"
            "4. **Alertes** : ajoutez des titres à suivre (⭐) et laissez le "
            "radar sonner."
        )

        st.subheader("🧭 La navigation en 30 secondes")
        st.markdown(
            "- Tout se pilote depuis la **barre latérale gauche** : navigation, "
            "portefeuille, suivis et réglages.\n"
            "- Dans **Screener**, cherchez une valeur (ex. « LVMH », « SAP », "
            "« Apple ») pour ouvrir sa fiche complète.\n"
            "- Le bouton ⭐ **Suivre** ajoute un titre à votre radar : c'est "
            "lui qui déclenche les alertes."
        )

    columns = st.columns(5 if llm.is_configured() else 4)
    ideas_col, portfolio_col, performance_col, alerts_col = columns[:4]
    with ideas_col:
        if st.button("📊 Idées", type="primary", key="home-go-ideas", width="stretch"):
            go_to(VIEW_IDEAS)
            st.rerun()
    with portfolio_col:
        if st.button("💼 Portefeuille", key="home-go-portfolio", width="stretch"):
            go_to(VIEW_PORTFOLIO)
            st.rerun()
    with performance_col:
        if st.button("📈 Performance", key="home-go-performance", width="stretch"):
            go_to(VIEW_PERFORMANCE)
            st.rerun()
    with alerts_col:
        if st.button("🔔 Alertes", key="home-go-alerts", width="stretch"):
            go_to(VIEW_ALERTS)
            st.rerun()
    if llm.is_configured():
        with columns[4]:
            if st.button("🧠 Advanced", key="home-go-advanced", width="stretch"):
                go_to(VIEW_ADVANCED)
                st.rerun()

    # L'art (cristaux + parapente) clôt la page ; il n'est plus en fond.
    st.image(str(ABOUT_BG_PATH), width="stretch")
