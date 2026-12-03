"""Vue « Performance » : comparaison des portefeuilles, références et périmètres."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from market_screener import portfolio as pf
from market_screener import portfolio_store as store
from market_screener.performance import (
    EVOLUTION_BENCHMARK_DEFAULTS,
    EVOLUTION_BENCHMARKS,
    EVOLUTION_PERIODS,
    _comparison_chart,
    _currency_code,
    _evolution_facet_options,
    build_evolution_series,
    filter_evolution_rows,
    has_enough_history,
    performance_table,
)
from market_screener.portfolio_view import (
    compute,
    load_fx,
    load_fx_history,
    load_history,
)

_BENCHMARK_BY_NAME = dict(EVOLUTION_BENCHMARKS)


def _portfolio_curve(
    rows: list[pf.HoldingValuation], period: str
) -> tuple[pd.Series | None, list[str]]:
    """Courbe de valeur d'un périmètre de lignes, en euros.

    Retourne ``None`` si l'historique manque ou est insuffisant ; les lignes
    inutilisables sont listées.
    """
    symbols = tuple(sorted({row.holding.symbol for row in rows if row.holding.symbol}))
    if not symbols:
        return None, []
    histories = load_history(symbols, period)
    currencies = tuple(
        sorted(
            {
                _currency_code(row.currency)
                for row in rows
                if row.currency
                and _currency_code(row.currency) != pf.BASE_CURRENCY
                and row.holding.symbol in histories
            }
        )
    )
    fx_histories = load_fx_history(currencies, period) if currencies else {}
    fx_spot = load_fx(currencies).value if currencies else {}
    series, excluded = build_evolution_series(rows, histories, fx_histories, fx_spot)
    if series.empty:
        return None, excluded
    # ``build_evolution_series`` renvoie la date en colonne : on la rétablit
    # en index pour que la courbe s'aligne sur l'axe temporel partagé.
    value = series.set_index("Date")["Valeur (€)"]
    if not has_enough_history(value):
        return None, excluded
    return value, excluded


def _portfolio_rows(portfolio: pf.Portfolio) -> list[pf.HoldingValuation]:
    rows, _ = compute(list(portfolio.holdings), portfolio.cash)
    return rows


def render_performance_page() -> None:
    """Analyse et comparaison des performances : portefeuilles, indices, périmètre."""
    st.subheader("📊 Performance")
    portfolios = store.portfolios()
    if not portfolios:
        st.info("Aucun portefeuille : créez-en d'abord un dans « Portefeuille ».")
        return
    periods = [item[0] for item in EVOLUTION_PERIODS]
    label = st.radio(
        "Période",
        periods,
        index=periods.index("1 an"),
        horizontal=True,
        key="performance-period",
        label_visibility="collapsed",
    )
    period = dict(EVOLUTION_PERIODS)[label or "1 an"]
    active_names = [
        portfolio.name for portfolio in portfolios if portfolio.id == store.active_id()
    ]
    selected_names = st.multiselect(
        "Portefeuilles",
        [portfolio.name for portfolio in portfolios],
        default=active_names,
        key="performance-portfolios",
    )
    by_name: dict[str, pf.Portfolio] = {}
    for portfolio in portfolios:
        by_name.setdefault(portfolio.name, portfolio)
    selected = [by_name[name] for name in selected_names if name in by_name]
    if not selected:
        st.info("Sélectionnez au moins un portefeuille à comparer.")
        return
    selected_benchmarks = st.multiselect(
        "Indices & ETFs de référence",
        [name for name, _ in EVOLUTION_BENCHMARKS],
        default=list(EVOLUTION_BENCHMARK_DEFAULTS),
        key="performance-benchmarks",
    )
    # Facettes en union (même logique que « Portefeuille ») : options sur
    # l'union des portefeuilles sélectionnés ; périmètre appliqué à chacun.
    rows_by_id: dict[str, list[pf.HoldingValuation]] = {
        portfolio.id: _portfolio_rows(portfolio) for portfolio in selected
    }
    combined_rows = [row for rows in rows_by_id.values() for row in rows]
    domain_options, theme_options, symbol_options, symbol_by_display = (
        _evolution_facet_options(combined_rows)
    )
    facet_domain_col, facet_theme_col, facet_symbol_col = st.columns([1.1, 0.9, 1.3])
    with facet_domain_col:
        selected_domains = st.multiselect(
            "Domaines", domain_options, key="performance-facet-domains"
        )
    with facet_theme_col:
        selected_themes = st.multiselect(
            "Thèmes PEA", theme_options, key="performance-facet-themes"
        )
    with facet_symbol_col:
        selected_symbol_displays = st.multiselect(
            "Titres", symbol_options, key="performance-facet-symbols"
        )
    selected_symbols = [
        symbol_by_display[display] for display in selected_symbol_displays
    ]
    scope_active = bool(selected_domains or selected_themes or selected_symbols)
    curves: dict[str, pd.Series] = {}
    scope_notes: list[str] = []
    out_of_scope: list[str] = []
    missing: list[str] = []
    for portfolio in selected:
        rows = rows_by_id[portfolio.id]
        selection = filter_evolution_rows(
            rows, selected_domains, selected_themes, selected_symbols
        )
        chart_rows = list(selection.rows) if scope_active else rows
        if scope_active and not selection.rows:
            out_of_scope.append(portfolio.name)
            continue
        if scope_active:
            weight = (
                f" — {selection.weight_percent:.0f} % de la valeur"
                if selection.weight_percent is not None
                else ""
            )
            scope = (
                f"🎯 {portfolio.name} : {len(selection.rows)} lignes sur "
                f"{len(rows)} retenues{weight} : "
                + " · ".join(selection.covered_labels)
            )
            if selection.outside_labels:
                scope += " — hors périmètre : " + ", ".join(selection.outside_labels)
            scope_notes.append(scope)
        value, _ = _portfolio_curve(chart_rows, period)
        if value is None:
            missing.append(portfolio.name)
            continue
        curves[portfolio.name] = value
    benchmark_names = [
        name for name, _ in EVOLUTION_BENCHMARKS if name in selected_benchmarks
    ]
    if benchmark_names:
        benchmark_symbols = tuple(
            sorted(_BENCHMARK_BY_NAME[name] for name in benchmark_names)
        )
        benchmark_histories = load_history(benchmark_symbols, period)
        for name in benchmark_names:
            entry = benchmark_histories.get(_BENCHMARK_BY_NAME[name])
            frame = entry.value if entry is not None else None
            if frame is None or frame.empty or "Close" not in frame:
                missing.append(name)
                continue
            value = frame["Close"]
            if not has_enough_history(value):
                missing.append(name)
                continue
            curves[name] = value
    if not curves:
        st.info("N/A — aucun historique exploitable sur cette période.")
        if missing:
            st.caption("Sans historique : " + ", ".join(missing) + ".")
        return
    for note in scope_notes:
        st.caption(note)
    st.altair_chart(_comparison_chart(curves))
    st.dataframe(
        performance_table(curves, benchmark_names), hide_index=True, width="stretch"
    )
    if out_of_scope:
        st.caption(
            "Hors périmètre (aucune ligne couverte) : " + ", ".join(out_of_scope) + "."
        )
    if missing:
        st.caption("Sans historique : " + ", ".join(missing) + ".")
    st.caption(
        "Méthode : reconstruction quantités actuelles × cours de clôture, "
        "base 100 ; les mouvements (achats, ventes, liquidités) ne sont pas "
        "pris en compte."
    )
