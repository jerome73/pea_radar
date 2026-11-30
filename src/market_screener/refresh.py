"""Rafraîchissement manuel et affichage de la provenance des données."""

from __future__ import annotations

from datetime import datetime

import streamlit as st

from market_screener.providers import registry
from market_screener.providers.base import Sourced

_LABELS = {
    "quote": "Cours",
    "history": "Historique",
    "fundamentals": "Fondamentaux",
    "news": "News",
    "fx": "Change",
}


def refresh_all() -> None:
    """Vide les caches (mémoire et persistant) pour forcer une nouvelle lecture.

    Le budget journalier n'est pas remis à zéro : seul le cache de données
    l'est. Les fournisseurs payants redeviennent sollicitables immédiatement.
    """
    registry.invalidate()
    st.cache_data.clear()


def render_refresh_button(key: str, *, label: str = "🔄 Rafraîchir") -> bool:
    """Bouton de rafraîchissement explicite (jamais déclenché automatiquement)."""
    return st.button(
        label,
        key=key,
        on_click=refresh_all,
        type="tertiary",
        help=(
            "Force la mise à jour des données de cette page. Les actualités ne "
            "sont pas rechargées : elles ont leur propre bouton."
        ),
    )


def data_stamp(moment: datetime | None) -> str:
    """Horodatage court d'une donnée : ``17:42`` aujourd'hui, ``27/11 17:42`` sinon."""
    if moment is None:
        return "—"
    try:
        local = moment.astimezone()
    except (ValueError, OSError):
        local = moment
    today = datetime.now().astimezone().date()
    if local.date() == today:
        return f"{local:%H:%M}"
    return f"{local:%d/%m %H:%M}"


def source_caption(entry: Sourced | None, *, prefix: str = "Source") -> str | None:
    """Ligne lisible : ``Source : yfinance · 17:42`` (+ mention périmée)."""
    if entry is None:
        return None
    text = f"{prefix} : {entry.label} · {data_stamp(entry.fetched_at)}"
    if entry.stale:
        text += " · ⚠️ donnée périmée, dernière valeur connue"
    return text


def render_source(entry: Sourced | None, *, prefix: str = "Source") -> None:
    text = source_caption(entry, prefix=prefix)
    if text:
        st.caption(text)


def sources_line(**entries: Sourced | None) -> str | None:
    """Combine plusieurs provenances : ``Cours : yfinance · Fondamentaux : Finnhub``."""
    parts = []
    timestamps = []
    stale = False
    for name, entry in entries.items():
        if entry is None:
            continue
        label = _LABELS.get(name, name)
        parts.append(f"{label} : {entry.label}")
        timestamps.append(entry.fetched_at)
        stale = stale or entry.stale
    if not parts:
        return None
    line = " · ".join(parts)
    if timestamps:
        line += f" · mis à jour à {data_stamp(max(timestamps))}"
    if stale:
        line += " · ⚠️ donnée périmée"
    return line
