"""Vue « Performance » : comparaison des portefeuilles, références, note /20."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from market_screener import portfolio as pf
from market_screener import portfolio_store as store
from market_screener.data import Sourced
from market_screener.performance import (
    BENCHMARK_BY_NAME,
    BENCHMARK_GROUPS,
    EVOLUTION_BENCHMARK_DEFAULTS,
    EVOLUTION_PERIODS,
    PortfolioScore,
    _comparison_chart,
    _currency_code,
    benchmark_names,
    benchmark_symbols,
    build_evolution_series,
    curve_return,
    has_enough_history,
    performance_table,
    score_portfolio,
)
from market_screener.portfolio_view import (
    compute,
    load_fx,
    load_fx_history,
    load_history,
)


def _reference_frame(entry: Sourced[pd.DataFrame] | None) -> pd.DataFrame | None:
    """Historique d'une référence exploitable pour tracer une courbe, sinon None."""
    if entry is None:
        return None
    frame = entry.value
    if frame is None or frame.empty or "Close" not in frame:
        return None
    if not has_enough_history(frame["Close"]):
        return None
    return frame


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


def _score_frame(scores: dict[str, PortfolioScore]) -> pd.DataFrame:
    """Tableau des notes : critères + Global en lignes, portefeuilles en colonnes.

    Toutes les cellules sont des libellés (« 14,5 » / « N/A ») : une colonne
    mélangeant str et float est illisible en Arrow.
    """
    names = list(scores)
    criterion_names = [item.name for item in scores[names[0]].items]
    records: list[dict] = []
    for criterion in criterion_names:
        record: dict = {"Critère": criterion}
        for name in names:
            item = next(item for item in scores[name].items if item.name == criterion)
            record[name] = f"{item.score:.1f}" if item.score is not None else "N/A"
        records.append(record)
    record = {"Critère": "Global"}
    for name in names:
        overall = scores[name].overall
        record[name] = f"{overall:.1f}" if overall is not None else "N/A"
    records.append(record)
    return pd.DataFrame(records)


def _render_score(
    selected: list[pf.Portfolio],
    rows_by_name: dict[str, list[pf.HoldingValuation]],
    curves: dict[str, pd.Series],
    selected_benchmarks: list[str],
) -> None:
    """Note globale /20 de chaque portefeuille, avec explication des critères."""
    st.subheader("🎯 Note du portefeuille sur 20")
    reference_name = selected_benchmarks[0] if selected_benchmarks else "CAC 40"
    reference_series = curves.get(reference_name)
    reference_change = (
        curve_return(reference_series) if reference_series is not None else None
    )
    if reference_series is None:
        reference_name = None
    scores: dict[str, PortfolioScore] = {
        portfolio.name: score_portfolio(
            rows_by_name[portfolio.name],
            curves.get(portfolio.name),
            reference_name,
            reference_change,
        )
        for portfolio in selected
    }
    st.dataframe(_score_frame(scores), hide_index=True, width="stretch")
    for name, score in scores.items():
        with st.expander(f"🔍 {name} : explication de la note"):
            for item in score.items:
                status = f"{item.score:.1f}/20" if item.score is not None else "N/A"
                st.write(f"- **{item.name}** — {status} : {item.detail}")
    st.caption(
        "Note /20 calculée sur la période sélectionnée : moyenne des critères "
        "disponibles ; un critère N/A (fenêtre trop courte, données "
        "insuffisantes) est exclu de la moyenne."
    )


def render_performance_page() -> None:
    """Analyse et comparaison des performances : portefeuilles, références, note."""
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
    # Disponibilité des références : un seul fetch groupé (mis en cache),
    # réutilisé par les courbes. Une référence sans historique exploitable
    # sur la période choisie n'est pas proposée.
    benchmark_histories = load_history(benchmark_symbols(), period)
    available = {
        name
        for name, symbol in BENCHMARK_BY_NAME.items()
        if _reference_frame(benchmark_histories.get(symbol)) is not None
    }
    reference_cols = st.columns(2)
    selected_by_group: dict[str, list[str]] = {}
    for index, group in enumerate(BENCHMARK_GROUPS):
        options = [name for name in benchmark_names(group) if name in available]
        with reference_cols[index % 2]:
            selected_by_group[group] = st.multiselect(
                group,
                options,
                default=[
                    name for name in EVOLUTION_BENCHMARK_DEFAULTS if name in options
                ],
                key=f"performance-benchmarks-{group}",
            )
    selected_benchmarks = [
        name
        for group in BENCHMARK_GROUPS
        for name in selected_by_group[group]
        if name in available
    ]
    curves: dict[str, pd.Series] = {}
    missing: list[str] = []
    rows_by_name: dict[str, list[pf.HoldingValuation]] = {}
    for portfolio in selected:
        rows = _portfolio_rows(portfolio)
        rows_by_name[portfolio.name] = rows
        value, _ = _portfolio_curve(rows, period)
        if value is None:
            missing.append(portfolio.name)
            continue
        curves[portfolio.name] = value
    for name in selected_benchmarks:
        frame = _reference_frame(benchmark_histories.get(BENCHMARK_BY_NAME[name]))
        if frame is None:
            missing.append(name)
            continue
        curves[name] = frame["Close"]
    if not curves:
        st.info("N/A — aucun historique exploitable sur cette période.")
        if missing:
            st.caption("Sans historique : " + ", ".join(missing) + ".")
        return
    st.altair_chart(_comparison_chart(curves))
    st.dataframe(
        performance_table(curves, selected_benchmarks), hide_index=True, width="stretch"
    )
    _render_score(selected, rows_by_name, curves, selected_benchmarks)
    if missing:
        st.caption("Sans historique : " + ", ".join(missing) + ".")
    st.caption(
        "Méthode : reconstruction quantités actuelles × cours de clôture, "
        "base 100 ; les mouvements (achats, ventes, liquidités) ne sont pas "
        "pris en compte."
    )
