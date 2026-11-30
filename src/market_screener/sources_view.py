"""Panneau « Sources & quotas » : état des fournisseurs et actions manuelles."""

from __future__ import annotations

from datetime import datetime, timezone

import streamlit as st

from market_screener.providers import registry
from market_screener.refresh import refresh_all

RESULTS_KEY = "provider-test-results"

_DISPLAY = {
    "yfinance": "yfinance",
    "finnhub": "Finnhub",
    "twelvedata": "Twelve Data",
    "frankfurter": "Frankfurter",
    "googlenews": "Google News RSS",
}


def render_sources_settings() -> None:
    """Section des réglages : aucune clé n'est jamais affichée."""
    with st.expander("🔌 Sources & quotas"):
        st.caption(
            "yfinance reste la source par défaut et gratuite. Les fournisseurs "
            "à clé ne sont appelés qu'en cas d'échec, avec un cache et un budget "
            "journalier. Une source en échec n'est jamais bloquante."
        )
        for name, info in registry.status().items():
            _render_provider(name, info)

        report = st.session_state.get(RESULTS_KEY)
        if report:
            for name, (success, message) in report.items():
                label = _DISPLAY.get(name, name)
                if success:
                    st.success(f"{label} : {message}")
                else:
                    st.warning(f"{label} : {message}")

        test_col, cache_col = st.columns(2)
        if test_col.button("🧪 Tester les sources", width="stretch"):
            st.session_state[RESULTS_KEY] = _test_sources()
            st.rerun()
        if cache_col.button("🧹 Vider le cache", width="stretch"):
            refresh_all()
            st.session_state[RESULTS_KEY] = None
            st.success(
                "Cache vidé : les données seront relues à la prochaine ouverture."
            )


def _render_provider(name: str, info: dict) -> None:
    label = _DISPLAY.get(name, name)
    colour, state = _state(info)
    title, quota = st.columns([3, 2], vertical_alignment="center")
    title.markdown(f"**{label}**")
    title.badge(state, color=colour)
    if info["limit"]:
        quota.caption(f"{info['used']} / {info['limit']} requêtes aujourd'hui")
    elif info["free"]:
        quota.caption("gratuit, sans clé")
    if info["last_error"] and not info["last_success"]:
        st.caption(f"⚠️ {info['last_error'][:160]}")


def _state(info: dict) -> tuple[str, str]:
    if not info["configured"]:
        return "gray", "sans clé"
    disabled_until = info.get("disabled_until")
    if disabled_until and disabled_until > datetime.now(timezone.utc):
        return "orange", f"en pause jusqu'à {disabled_until.astimezone():%H:%M}"
    if info["last_error"] and not info["last_success"]:
        return "orange", "en échec"
    return "green", "prêt"


def _test_sources() -> dict[str, tuple[bool, str]]:
    """Test réel, déclenché uniquement par un clic (jamais en arrière-plan)."""
    results: dict[str, tuple[bool, str]] = {}
    with st.spinner("Test des fournisseurs…"):
        for name, info in registry.status().items():
            if not info["configured"]:
                continue
            results[name] = registry.test_provider(name)
    return results
