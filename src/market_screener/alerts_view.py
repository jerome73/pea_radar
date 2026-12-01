"""Vue « 🔔 Alertes PEA » : news à fort impact sur les titres détenus."""

from __future__ import annotations

from datetime import datetime, timezone

import streamlit as st

from market_screener import alerts as alerts_logic
from market_screener import db, portfolio_store
from market_screener.branding import ALERTS_HEADING
from market_screener.navigation import VIEW_IMPORT, go_to, open_in_screener
from market_screener.refresh import data_stamp

MODERATE_KEY = "alerts-include-moderate"

_BADGES = {
    alerts_logic.STRONG_NEGATIVE: ("red", "🔴 Négatif fort"),
    alerts_logic.NEGATIVE: ("orange", "🟠 Négatif"),
    alerts_logic.STRONG_POSITIVE: ("green", "🟢 Positif fort"),
    alerts_logic.POSITIVE: ("green", "🟡 Positif"),
}


def render_alerts_page() -> None:
    """Liste des alertes, état de lecture et actions manuelles."""
    portfolio = portfolio_store.default()
    holdings = list(portfolio.holdings) if portfolio else []
    symbols = sorted({h.symbol for h in holdings if h.symbol})
    names = {h.symbol: h.name for h in holdings if h.symbol}

    head, actions = st.columns([3, 2], vertical_alignment="center")
    head.header(ALERTS_HEADING)
    head.caption(
        "Veille sur les titres du portefeuille par défaut"
        + (f" (⭐ {portfolio.name})" if portfolio else "")
        + " — quel que soit son type."
    )
    with actions:
        st.write("")
        if st.button(
            "🔄 Actualiser",
            key="alerts::refresh",
            help="Le radar repasse immédiatement sur tous les titres du portefeuille.",
            width="stretch",
        ):
            with st.spinner("Analyse des actualités…"):
                result = _scan(symbols, names, force=True)
            _report(result)
            st.rerun()

    counts = db.alert_unread_counts()
    st.caption(
        f"**{counts['total']}** alerte(s) non lue(s) · "
        f"🔴 {counts['negative']} négative(s) · 🟢 {counts['positive']} positive(s)"
    )

    controls = st.columns([3, 2], vertical_alignment="center")
    controls[0].toggle(
        "Inclure les signaux modérés",
        key=MODERATE_KEY,
        value=False,
        help=(
            "Par défaut, seuls les signaux forts déclenchent une alerte. "
            "Ce réglage s'applique au prochain scan (bouton Actualiser)."
        ),
    )
    if controls[1].button(
        "✅ Tout marquer lu",
        key="alerts::read-all",
        disabled=counts["total"] == 0,
        width="stretch",
    ):
        marked = db.alert_mark_all_read()
        if marked:
            st.success(f"{marked} alerte(s) marquée(s) comme lue(s).")
            st.rerun()

    last = alerts_logic.last_scan()
    next_time = alerts_logic.next_slot(datetime.now(timezone.utc))
    stats = alerts_logic.last_scan_stats()
    seen = f" · {stats['articles']} article(s) analysés" if stats else ""
    sources = (
        f" · sources : {', '.join(stats['sources'])}"
        if stats and stats.get("sources")
        else ""
    )
    st.caption(
        f"Dernier scan : {data_stamp(last) if last else 'jamais'}{seen}{sources} · "
        f"prochain créneau : {data_stamp(next_time)} · "
        "scans automatiques à 08:00, 12:00 et 16:00 (heure locale), "
        "uniquement lorsque l'application est ouverte."
    )
    for error in (stats or {}).get("errors", ()):
        st.caption(f"⚠️ {error}")

    rows = db.alert_list()
    if not symbols and not rows:
        st.info(
            "Importez d'abord votre portefeuille : les alertes suivent les "
            "actualités de vos titres détenus."
        )
        st.button(
            "📥 Importer mon portefeuille",
            on_click=go_to,
            args=(VIEW_IMPORT,),
            width="stretch",
        )
        return
    if not rows:
        st.success(
            "Rien à signaler 👌 — les actualités à fort impact sur vos titres "
            "apparaîtront ici après le prochain scan."
        )
        return
    st.subheader(f"Alertes ({len(rows)})")
    for row in rows:
        _render_alert(row)


def _scan(symbols: list[str], names: dict[str, str], *, force: bool) -> object:
    """Lance le scan avec le réglage courant et la fenêtre de chevauchement."""
    return alerts_logic.run_scan(
        symbols,
        names=names,
        include_moderate=bool(st.session_state.get(MODERATE_KEY)),
        previous_scan=alerts_logic.last_scan(),
        force=force,
    )


def _report(result: object) -> None:
    """Petit bilan du scan manuel (jamais bloquant)."""
    inserted = getattr(result, "inserted", 0)
    seen = getattr(result, "articles", 0)
    sources = getattr(result, "sources", ())
    errors = getattr(result, "errors", ())
    if inserted:
        st.success(
            f"{inserted} nouvelle(s) alerte(s) sur {seen} article(s) analysé(s) · "
            f"sources : {', '.join(sources) or 'aucune'}"
        )
    else:
        st.info(
            f"Aucune nouvelle alerte sur {seen} article(s) de cette fenêtre de "
            "recherche."
        )
    for error in errors:
        st.caption(f"⚠️ {error}")


def _render_alert(row: dict) -> None:
    """Carte d'une alerte : gravité, motif, article et bouton « Lu »."""
    read = row["read_at"] is not None
    colour, icon, label = _BADGES.get(row["severity"], ("gray", "⚪", row["severity"]))
    with st.container(border=True):
        badge_col, action_col = st.columns([4, 1], vertical_alignment="center")
        badge_col.badge(f"{icon} {label}", color=colour)
        if read:
            action_col.caption(f"✅ lue à {data_stamp(row['read_at'])}")
        elif action_col.button(
            "Lu",
            key=f"alerts::read::{row['key']}",
            on_click=db.alert_mark_read,
            args=(row["key"],),
            width="stretch",
        ):
            st.rerun()

        title = _escape_markdown(str(row["title"]))
        markdown = f"**[{title}]({row['url']})**" if row["url"] else f"**{title}**"
        st.markdown(f":gray[{markdown}]" if read else markdown)

        meta = [
            row["symbol"],
            row["name"],
            row["publisher"],
            data_stamp(row["published_at"]),
            row["source"],
        ]
        st.caption(" · ".join(str(part) for part in meta if part))
        if row["keywords"]:
            st.caption("Pourquoi : " + ", ".join(f"*{kw}*" for kw in row["keywords"]))

        if row["symbol"] and st.button(
            "📈 Ouvrir la fiche",
            key=f"alerts::open::{row['key']}",
            width="stretch",
        ):
            open_in_screener(row["symbol"], row["name"])
            st.rerun()


def _escape_markdown(text: str) -> str:
    """Échappe les caractères interprétés par Markdown dans un titre."""
    for char in ("\\", "[", "]", "*", "_", "`"):
        text = text.replace(char, "\\" + char)
    return text
