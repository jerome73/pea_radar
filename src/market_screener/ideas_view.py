"""Vue « Idées PEA » : classement et renforcements possibles."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from market_screener import portfolio_store
from market_screener.analysis import ACTION_STRENGTHEN, MAX_WEIGHT, Recommendation
from market_screener.formatting import format_number, format_percent
from market_screener.navigation import open_in_screener
from market_screener.pea import (
    EEA_COUNTRIES,
    THEME_COLORS,
    THEME_DEFINITIONS,
    THEMES,
    eligible_universe,
)
from market_screener.portfolio_view import compute
from market_screener.refresh import data_stamp, render_refresh_button
from market_screener.screening import (
    Idea,
    headroom,
    rank_universe,
    split_ideas,
)
from market_screener.watchlist import (
    QUERY_PARAM,
    parse_watchlist,
    serialize_watchlist,
    set_followed,
)

READY_KEY = "ideas-ready"
RANKING_TTL = 24 * 3600

_MEDALS = ("🥇", "🥈", "🥉")


@st.cache_data(ttl=RANKING_TTL, show_spinner=False)
def _rank_cached(version: int) -> list[Idea]:
    """Calcule le classement une fois par jour (et sur rafraîchissement manuel)."""
    bar = st.progress(0.0, text="Notation des valeurs PEA…")

    def update(done: int, total: int) -> None:
        bar.progress(done / total, text=f"Notation des valeurs PEA… {done}/{total}")

    ideas = rank_universe(update)
    bar.empty()
    return ideas


def load_ranking() -> list[Idea]:
    return _rank_cached(0)


def render_ideas_page() -> None:
    """Classement PEA, séparé entre renforcements possibles et découvertes."""
    header, actions = st.columns([3, 2], vertical_alignment="center")
    header.header("💡 Idées PEA")
    with actions:
        st.write("")
        render_refresh_button("refresh::ideas")

    st.caption(
        f"Univers de {len(eligible_universe())} valeurs dont le siège est dans "
        "l'UE/EEE — l'éligibilité PEA dépend du siège, pas de la place de cotation. "
        "Les ETF restent exclus sauf liste blanche. Score indicatif, pas un conseil "
        "en investissement."
    )

    if not st.session_state.get(READY_KEY):
        _render_intro()
        return

    ideas = load_ranking()
    if not ideas:
        st.warning(
            "Aucune valeur n'a pu être notée : les sources de données sont "
            "indisponibles. Réessayez avec le bouton Rafraîchir."
        )
        return

    weights = _held_weights()
    reinforce, discover = split_ideas(ideas, weights)

    _render_reinforcements(reinforce)

    st.subheader("🎯 À découvrir")
    st.caption(
        "Valeurs non détenues, triées par score composite. Une valeur déjà en "
        "portefeuille n'apparaît ici que si son poids permet encore un renforcement."
    )
    theme = st.pills(
        "Thème",
        list(THEMES),
        default="Toutes",
        key="ideas-theme",
        label_visibility="collapsed",
    )
    filtered = [
        idea
        for idea in discover
        if theme in (None, "Toutes") or idea.candidate.theme == theme
    ]
    for index, idea in enumerate(filtered):
        _render_card(idea, medal=_MEDALS[index] if index < len(_MEDALS) else None)

    not_scored = len(eligible_universe()) - len(ideas)
    excluded = sum(1 for idea in ideas if idea.candidate.symbol in weights)
    footer = []
    if excluded:
        footer.append(f"{excluded} valeur(s) détenue(s) exclue(s) du classement")
    if not_scored:
        footer.append(f"{not_scored} valeur(s) non notée(s) faute de données")
    if footer:
        st.caption(" · ".join(footer) + ".")


def _render_intro() -> None:
    """État initial : aucun appel réseau tant que l'utilisateur ne clique pas."""
    st.info(
        "Le classement n'est pas encore calculé. Il nécessite un historique et "
        "des fondamentaux par valeur : le calcul est fait une fois, puis mis en "
        "cache 24 h pour ne pas épuiser les quotas des fournisseurs."
    )
    if st.button("📊 Calculer le classement", type="primary"):
        st.session_state[READY_KEY] = True
        st.rerun()

    with st.expander(f"Univers PEA couvert ({len(eligible_universe())} valeurs)"):
        frame = pd.DataFrame(
            [
                {
                    "Nom": candidate.name,
                    "Ticker": candidate.symbol,
                    "Thème": candidate.theme,
                    "Secteur": candidate.sector,
                    "Siège": candidate.country,
                }
                for candidate in eligible_universe()
            ]
        )
        st.dataframe(frame, hide_index=True, width="stretch")
        st.caption(
            "Pays couverts : "
            + ", ".join(sorted(EEA_COUNTRIES))
            + ". La Suisse et le Royaume-Uni sont exclus."
        )


def _held_weights() -> dict[str, float]:
    """Poids agrégé par ticker détenu (plusieurs lignes possibles)."""
    rows, _ = compute(portfolio_store.get_default_holdings())
    weights: dict[str, float] = {}
    for row in rows:
        symbol = row.holding.symbol
        if symbol and row.weight is not None:
            weights[symbol] = weights.get(symbol, 0.0) + row.weight
    return weights


def _render_reinforcements(items) -> None:
    """Titres détenus qui peuvent encore être renforcés (poids < plafond)."""
    if not items:
        return
    st.subheader("💼 Renforcement possible")
    st.caption(
        f"Titres déjà en portefeuille, dont le poids reste sous le plafond de "
        f"{format_percent(MAX_WEIGHT, signed=False)} et dont l'avis est "
        f"« {ACTION_STRENGTHEN} »."
    )
    for item in items:
        _render_card(
            item.idea,
            weight=item.weight,
            recommendation=item.recommendation,
        )


def _theme_badge(theme: str) -> str:
    """Tag HTML du thème PEA, avec sa définition en infobulle au survol."""
    definition = THEME_DEFINITIONS.get(theme, "")
    color = THEME_COLORS.get(theme, "#8c8c8c")
    return (
        f'<span title="{definition}" '
        f'style="background:{color}1f;color:{color};border:1px solid {color}55;'
        'border-radius:999px;padding:0 8px;font-size:0.9em;white-space:nowrap;">'
        f"{theme}</span>"
    )


def _render_card(
    idea: Idea,
    *,
    medal: str | None = None,
    weight: float | None = None,
    recommendation: Recommendation | None = None,
) -> None:
    candidate = idea.candidate
    with st.container(border=True):
        title, score = st.columns([3, 1], vertical_alignment="center")
        prefix = f"{medal} " if medal else ""
        title.markdown(
            f"**{prefix}{candidate.name}** · `{candidate.symbol}`  \n"
            f"{_theme_badge(candidate.theme)} · {candidate.sector} · "
            f"siège {candidate.country}",
            unsafe_allow_html=True,
        )
        if idea.composite is not None:
            score.metric("Score", f"{idea.composite:.0f}/100")
            st.progress(
                idea.composite / 100,
                text=_scores_line(idea),
            )
        else:
            score.metric("Score", "—")
            st.caption("Score indisponible : données insuffisantes.")

        price = (
            f"{format_number(idea.price)} {idea.currency}"
            if idea.price is not None
            else "cours indisponible"
        )
        caption = f"{price} · " + " · ".join(
            f"{label} : {source}" for label, source in idea.sources.items()
        )
        caption += f" · actualisé à {data_stamp(idea.fetched_at)}"
        if idea.stale:
            caption += " · ⚠️ donnée périmée"
        st.caption(caption)

        if weight is not None and recommendation is not None:
            st.markdown(
                f"Poids actuel **{format_percent(weight, signed=False)}** · "
                f"marge avant plafond **{headroom(weight, MAX_WEIGHT) * 100:.1f} pts**"
            )
            st.write(recommendation.reasoning)

        open_col, follow_col = st.columns(2)
        if open_col.button(
            "📈 Ouvrir la fiche",
            key=f"idea-open::{candidate.symbol}",
            width="stretch",
        ):
            open_in_screener(candidate.symbol, candidate.name)
            st.rerun()
        if follow_col.button(
            "⭐ Suivre",
            key=f"idea-follow::{candidate.symbol}",
            width="stretch",
        ):
            _follow(candidate.symbol)
            st.rerun()


def _scores_line(idea: Idea) -> str:
    parts = []
    for label, value in idea.scores.items():
        if value is None:
            continue
        parts.append(f"{label} {value:.0f}")
    return " · ".join(parts) if parts else "Sous-scores indisponibles"


def _follow(symbol: str) -> None:
    current = parse_watchlist(st.query_params.get(QUERY_PARAM))
    updated = set_followed(current, symbol, True)
    st.query_params[QUERY_PARAM] = serialize_watchlist(updated)
