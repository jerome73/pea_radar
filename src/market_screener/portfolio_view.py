"""Vues Streamlit du portefeuille : synthèse (barre latérale), détail, import."""

from __future__ import annotations

import math
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

from market_screener import allocation, db, pea
from market_screener import portfolio as pf
from market_screener import portfolio_store as store
from market_screener.analysis import (
    ACTION_KEEP,
    ACTION_SELL,
    ACTION_STRENGTHEN,
    MAX_WEIGHT,
    HorizonAssessment,
    Recommendation,
    assess,
    recommend,
)
from market_screener.cache_policy import (
    ASSESSMENT_SECONDS,
    FX_SECONDS,
    HISTORY_SECONDS,
    QUOTE_SECONDS,
)
from market_screener.data import (
    FundamentalsUnavailableError,
    Quote,
    SearchResult,
    SearchUnavailableError,
    Sourced,
    fetch_fundamentals_sourced,
    fetch_fx_sourced,
    fetch_history_sourced,
    fetch_quotes_sourced,
    search_tickers_sourced,
)
from market_screener.formatting import (
    format_euros,
    format_number,
    format_percent,
    format_price,
    format_signed,
)
from market_screener.navigation import (
    VIEW_IDEAS,
    VIEW_IMPORT,
    VIEW_PORTFOLIO,
    go_to,
    open_in_screener,
)
from market_screener.refresh import data_stamp, render_refresh_button, sources_line
from market_screener.watchlist import normalise_symbol

TABLE_KEY = "portfolio_table_generation"
VALUATION_GENERATION_KEY = "portfolio::valuation::generation"
DRAFT_KEY = "portfolio::draft"
DRAFT_SOURCE_KEY = "portfolio::draft::source"
DRAFT_VERSION_KEY = "portfolio::draft::version"
PENDING_KEY = "portfolio::pending"
CASH_DRAFT_KEY = "portfolio::cash::draft"
CASH_SOURCE_KEY = "portfolio::cash::source"
CASH_VERSION_KEY = "portfolio::cash::version"
CASH_PENDING_KEY = "portfolio::cash::pending"
DEFAULT_DIALOG_KEY = "portfolio::default::dialog"
REFRESH_SECONDS = QUOTE_SECONDS
ANALYSIS_PERIOD = "1y"  # la tendance MM50/MM200 exige au moins 200 séances
EMPTY_OPTION = "—"
_DOMAIN_OPTIONS = (pf.AUTO_DOMAIN,) + tuple(item.label for item in allocation.DOMAINS)

# Couleur du camembert de ventilation, stable d'un portefeuille à l'autre ;
# « Non classé » reste gris pour pointer vers l'avertissement de classification.
DOMAIN_COLORS: dict[str, str] = {
    "Santé": "#66bb6a",
    allocation.BIOTECH: "#8e24aa",
    "Tech & Numérique": "#1e88e5",
    "Énergie & Utilities": "#f9a825",
    "Finance": "#8d6e63",
    "Industrie & Matériaux": "#546e7a",
    "Consommation & Luxe": "#d81b60",
    "Défense & Aéronautique": "#e53935",
    "Auto & Mobilité": "#fb8c00",
    "Médias & Télécom": "#00acc1",
    allocation.DIVERSIFIED: "#90a4ae",
    allocation.UNCLASSIFIED: "#9e9e9e",
}


def _bump_valuation_generation() -> None:
    """Force la rejouée du fragment de valorisation au prochain run."""
    st.session_state[VALUATION_GENERATION_KEY] = (
        st.session_state.get(VALUATION_GENERATION_KEY, 0) + 1
    )


# --- Données (mises en cache) -------------------------------------------------


@st.cache_data(ttl=QUOTE_SECONDS)
def load_quotes(symbols: tuple[str, ...]) -> Sourced[dict[str, Quote | None]]:
    """Cours de plusieurs tickers en un seul appel groupé, et provenance."""
    return fetch_quotes_sourced(symbols)


@st.cache_data(ttl=FX_SECONDS)
def load_fx(currencies: tuple[str, ...]) -> Sourced[dict[str, float]]:
    """Taux de conversion vers l'euro (yfinance, puis Frankfurter)."""
    rates: dict[str, float] = {}
    sources: set[str] = set()
    stamps: list[datetime] = []
    stale = False
    for currency in currencies:
        entry = fetch_fx_sourced(currency)
        if entry is None:
            continue
        code = "GBP" if currency in ("GBp", "GBX") else currency.upper()
        rates[code] = entry.value
        sources.add(entry.source)
        stamps.append(entry.fetched_at)
        stale = stale or entry.stale
    label = " + ".join(sorted(sources)) if sources else "indisponible"
    latest = max(stamps) if stamps else datetime.now(timezone.utc)
    return Sourced(rates, label, latest, stale)


@st.cache_data(ttl=HISTORY_SECONDS)
def load_history(
    symbols: tuple[str, ...], period: str
) -> dict[str, Sourced[pd.DataFrame]]:
    """Historiques par ticker sur la période ; les échecs sont ignorés."""
    histories: dict[str, Sourced[pd.DataFrame]] = {}
    for symbol in symbols:
        try:
            histories[symbol] = fetch_history_sourced(symbol, period)
        except Exception:  # toutes les sources ont échoué pour ce ticker
            continue
    return histories


@st.cache_data(ttl=HISTORY_SECONDS)
def load_fx_history(
    currencies: tuple[str, ...], period: str
) -> dict[str, pd.DataFrame]:
    """Historiques de change vers l'euro (ex. ``USDEUR=X``), par devise."""
    histories: dict[str, pd.DataFrame] = {}
    for currency in currencies:
        code = "GBP" if currency in ("GBp", "GBX") else currency.upper()
        try:
            entry = fetch_history_sourced(pf.fx_symbol(currency), period)
        except Exception:  # la paire de change n'est pas disponible
            continue
        history = entry.value
        if history is not None and not history.empty and "Close" in history:
            histories[code] = history
    return histories


@dataclass(frozen=True)
class Assessment:
    """Verdicts par horizon et provenance des données utilisées."""

    horizons: list[HorizonAssessment]
    sources: dict[str, Sourced | None]


@st.cache_data(ttl=ASSESSMENT_SECONDS)
def load_assessments(
    symbols: tuple[str, ...],
) -> dict[str, Assessment | None]:
    """Analyse par horizon de plusieurs tickers, récupérée en parallèle.

    Mise en cache 15 min : les avis ne sont pas recalculés à chaque
    rafraîchissement du portefeuille (60 s).
    """
    if not symbols:
        return {}
    with ThreadPoolExecutor(max_workers=6) as executor:
        return dict(zip(symbols, executor.map(_assess_or_none, symbols)))


def _assess_or_none(symbol: str) -> Assessment | None:
    """Analyse d'un ticker ; ``None`` si l'historique est indisponible."""
    try:
        history_entry = fetch_history_sourced(symbol, ANALYSIS_PERIOD)
    except Exception:  # toutes les sources ont échoué
        return None
    history = history_entry.value
    if history is None or history.empty or "Close" not in history:
        return None
    fundamentals_entry: Sourced | None
    try:
        fundamentals_entry = fetch_fundamentals_sourced(symbol)
        fundamentals = fundamentals_entry.value
    except FundamentalsUnavailableError:
        fundamentals_entry = None
        fundamentals = {}
    return Assessment(
        horizons=assess(history["Close"], fundamentals),
        sources={"history": history_entry, "fundamentals": fundamentals_entry},
    )


def _horizons(assessment: Assessment | None) -> list[HorizonAssessment]:
    return assessment.horizons if assessment else []


def recommendations_for(
    rows: list[pf.HoldingValuation],
) -> dict[str, Recommendation]:
    """Avis par ticker, fondés sur les verdicts long terme et moyen terme."""
    symbols = tuple(sorted({r.holding.symbol for r in rows if r.holding.symbol}))
    assessments = load_assessments(symbols)
    weights: dict[str, float] = {}
    for row in rows:
        symbol = row.holding.symbol
        if symbol and row.weight is not None:
            weights[symbol] = weights.get(symbol, 0.0) + row.weight
    return {
        symbol: recommend(_horizons(assessments.get(symbol)), weights.get(symbol))
        for symbol in symbols
    }


@st.cache_data(ttl=24 * 3600)
def load_candidates(query: str) -> list[SearchResult] | None:
    """Tickers candidats pour un ISIN ou un libellé ; ``None`` si erreur."""
    try:
        return search_tickers_sourced(query, max_results=5).value
    except SearchUnavailableError:
        return None


def get_holdings() -> list[pf.Holding]:
    """Lignes du portefeuille actif (compatibilité avec les autres vues)."""
    return store.get_holdings()


def compute(
    holdings: list[pf.Holding], cash: float = 0.0
) -> tuple[list[pf.HoldingValuation], pf.PortfolioSummary]:
    symbols = tuple(sorted({h.symbol for h in holdings if h.symbol}))
    quotes = load_quotes(symbols).value
    currencies = tuple(
        sorted(
            {
                q.currency
                for q in quotes.values()
                if q and q.currency and q.currency.upper() != pf.BASE_CURRENCY
            }
        )
    )
    return pf.value_portfolio(holdings, quotes, load_fx(currencies).value, cash)


# --- Évolution du portefeuille -------------------------------------------------

EVOLUTION_PERIODS = (
    ("1 j", "1d"),
    ("5 j", "5d"),
    ("1 mois", "1mo"),
    ("6 mois", "6mo"),
    ("1 an", "1y"),
)

#: Courbes de référence du panneau de comparaison (libellé → symbole Yahoo).
EVOLUTION_BENCHMARKS: tuple[tuple[str, str], ...] = (
    ("CAC 40", "^FCHI"),
    ("S&P 500", "^GSPC"),
    ("DAX", "^GDAXI"),
    ("Euro Stoxx 50", "^STOXX50E"),
    ("ETF CAC 40 (PEA)", "CW8.PA"),
    ("ETF S&P 500 (PEA)", "PSP5.PA"),
    ("ETF Nasdaq-100 (PEA)", "PANX.PA"),
    ("ETF MSCI Emerging (PEA)", "PAEEM.PA"),
)

#: Références cochées par défaut dans le panneau de comparaison.
EVOLUTION_BENCHMARK_DEFAULTS = ("CAC 40", "S&P 500")


def _currency_code(currency: str | None) -> str:
    return "GBP" if currency in ("GBp", "GBX") else (currency or "").upper()


@dataclass(frozen=True)
class EvolutionSelection:
    """Résultat du filtrage par facettes de l'évolution (union)."""

    active: bool
    rows: tuple[pf.HoldingValuation, ...]
    element_of: dict[str, str]  # ticker → élément le plus spécifique qui le couvre
    covered_labels: tuple[str, ...]
    outside_labels: tuple[str, ...]
    weight_percent: float | None


def _row_domain_theme(row: pf.HoldingValuation) -> tuple[str, str | None]:
    """Domaine (même logique que la ventilation) et thème PEA d'une ligne."""
    holding = row.holding
    domain = allocation.classify(
        holding.symbol, holding.name, holding.isin, holding.domain
    )
    candidate = pea.find(holding.symbol) if holding.symbol else None
    return domain, (candidate.theme if candidate is not None else None)


def filter_evolution_rows(
    rows: list[pf.HoldingValuation],
    domains: Iterable[str] = (),
    themes: Iterable[str] = (),
    symbols: Iterable[str] = (),
) -> EvolutionSelection:
    """Filtre les lignes de l'évolution par facettes, en **union**.

    Comme les facettes d'un moteur de recherche : une ligne est retenue si
    elle correspond à **au moins un** élément sélectionné (son domaine,
    son thème PEA ou son ticker). Chaque ligne retenue est rattachée à
    l'élément le plus spécifique qui la couvre (titre > domaine > thème),
    pour l'empilement du graphique. Sans sélection, tout est retenu.
    """
    domain_set = set(domains)
    theme_set = set(themes)
    symbol_set = {
        symbol.strip().upper() for symbol in symbols if symbol and symbol.strip()
    }
    active = bool(domain_set or theme_set or symbol_set)
    kept: list[pf.HoldingValuation] = []
    element_of: dict[str, str] = {}
    covered: list[str] = []
    outside: list[str] = []
    for row in rows:
        holding = row.holding
        symbol = holding.symbol.strip().upper() if holding.symbol else None
        label = holding.name or symbol or "ligne sans nom"
        if not active:
            kept.append(row)
            continue
        domain, theme = _row_domain_theme(row)
        element = None
        if symbol is not None and symbol in symbol_set:
            element = label
        elif domain in domain_set:
            element = domain
        elif theme is not None and theme in theme_set:
            element = theme
        if element is None:
            outside.append(label)
            continue
        kept.append(row)
        if symbol is not None:
            element_of[symbol] = element
        covered.append(
            f"{label} ({domain}" + (f" · {theme}" if theme is not None else "") + ")"
        )
    kept_value = sum(row.value or 0.0 for row in kept)
    total_value = sum(row.value or 0.0 for row in rows)
    weight = (kept_value / total_value * 100.0) if total_value else None
    return EvolutionSelection(
        active, tuple(kept), element_of, tuple(covered), tuple(outside), weight
    )


def _evolution_facet_options(
    rows: list[pf.HoldingValuation],
) -> tuple[list[str], list[str], list[str], dict[str, str]]:
    """Options des facettes : domaines, thèmes PEA et titres présents.

    Les titres sont affichés « Nom (TICKER) » ; la dernière valeur mappe
    l'affichage vers le ticker pour le filtrage.
    """
    domains: set[str] = set()
    themes: set[str] = set()
    names: dict[str, str] = {}
    for row in rows:
        holding = row.holding
        domain, theme = _row_domain_theme(row)
        domains.add(domain)
        if theme is not None:
            themes.add(theme)
        if holding.symbol:
            names.setdefault(
                holding.symbol.strip().upper(), holding.name or holding.symbol
            )
    options: list[str] = []
    display_to_symbol: dict[str, str] = {}
    for symbol in sorted(names):
        name = names[symbol]
        display = f"{name} ({symbol})" if name != symbol else symbol
        options.append(display)
        display_to_symbol[display] = symbol
    return sorted(domains), sorted(themes), options, display_to_symbol


def _row_evolution_series(
    rows: list[pf.HoldingValuation],
    histories: dict[str, Sourced[pd.DataFrame]],
    fx_histories: dict[str, pd.DataFrame],
    fx_spot: dict[str, float],
) -> tuple[dict[str, pd.Series], list[str]]:
    """Séries de valeur (clôtures × quantité, en euros) par ticker.

    Les devises étrangères sont converties au historique de change, au taux
    spot si l'historique manque. Les lignes inutilisables sont listées.
    """
    values: dict[str, pd.Series] = {}
    excluded: list[str] = []
    for row in rows:
        holding = row.holding
        label = holding.name or holding.symbol or "ligne sans nom"
        symbol = holding.symbol
        history = histories.get(symbol)
        if not symbol or history is None:
            excluded.append(label)
            continue
        frame = history.value
        if frame is None or frame.empty or "Close" not in frame:
            excluded.append(label)
            continue
        close = frame["Close"]
        code = _currency_code(row.currency)
        if code and code != pf.BASE_CURRENCY:
            fx_frame = fx_histories.get(code)
            if fx_frame is not None:
                close = close * fx_frame["Close"].reindex(close.index)
            else:
                spot = fx_spot.get(code)
                if not spot:
                    excluded.append(label)
                    continue
                close = close * spot
        values[symbol] = close * holding.quantity
    return values, excluded


def build_evolution_series(
    rows: list[pf.HoldingValuation],
    histories: dict[str, Sourced[pd.DataFrame]],
    fx_histories: dict[str, pd.DataFrame],
    fx_spot: dict[str, float],
) -> tuple[pd.DataFrame, list[str]]:
    """Reconstitue la valeur des titres à chaque date, en euros.

    Quantités actuelles × cours de clôture ; les devises étrangères sont
    converties au historique de change, au taux spot si l'historique manque.
    Retourne la série (colonnes ``Date`` / ``Valeur (€)``) et les libellés
    des lignes inutilisables (pas de ticker, pas d'historique, pas de taux).
    """
    values, excluded = _row_evolution_series(rows, histories, fx_histories, fx_spot)
    if not values:
        empty = pd.DataFrame(
            {
                "Date": pd.Series(dtype="datetime64[ns]"),
                "Valeur (€)": pd.Series(dtype="float64"),
            }
        )
        return empty, excluded
    frame = pd.DataFrame(values).ffill().sum(axis=1).sort_index()
    return (
        pd.DataFrame({"Date": frame.index, "Valeur (€)": frame.round(2).values}),
        excluded,
    )


def build_evolution_groups(
    rows: list[pf.HoldingValuation],
    histories: dict[str, Sourced[pd.DataFrame]],
    fx_histories: dict[str, pd.DataFrame],
    fx_spot: dict[str, float],
    element_of: dict[str, str],
) -> tuple[pd.DataFrame, pd.Series, list[str]]:
    """Valeur par élément de l'union (une colonne) + série totale.

    ``element_of`` mappe chaque ticker à l'élément qui le couvre (titre >
    domaine > thème) ; un ticker inattendu forme sa propre colonne.
    """
    values, excluded = _row_evolution_series(rows, histories, fx_histories, fx_spot)
    if not values:
        empty = pd.DataFrame({"Date": pd.Series(dtype="datetime64[ns]")})
        return empty, pd.Series(dtype="float64"), excluded
    grouped: dict[str, list[pd.Series]] = {}
    for symbol, series in values.items():
        grouped.setdefault(element_of.get(symbol, symbol), []).append(series)
    frame = (
        pd.DataFrame({label: sum(parts) for label, parts in grouped.items()})
        .ffill()
        .sort_index()
    )
    return frame, frame.sum(axis=1), excluded


def _evolution_chart(series: pd.DataFrame) -> alt.Chart:
    """Aire + ligne pour la valeur des titres dans le temps."""
    base = alt.Chart(series).encode(
        x=alt.X("Date:T", title=None),
        y=alt.Y("Valeur (€):Q", title=None),
        tooltip=["Date", "Valeur (€)"],
    )
    return (
        base.mark_area(color="#1e88e5", opacity=0.15)
        + base.mark_line(color="#1e88e5", strokeWidth=2)
    ).properties(height=280)


def _evolution_stacked_chart(frame: pd.DataFrame, total: pd.Series) -> alt.Chart:
    """Aires empilées par élément de l'union, total en ligne émeraude.

    ``frame`` : index ``Date``, une colonne par élément (le libellé colonne
    porte le poids actuel de l'élément, affiché en légende).
    """
    long = (
        frame.rename_axis("Date")
        .reset_index()
        .melt(id_vars="Date", var_name="Élément", value_name="Valeur (€)")
    )
    areas = (
        alt.Chart(long)
        .encode(
            x=alt.X("Date:T", title=None),
            y=alt.Y("Valeur (€):Q", title=None),
            color=alt.Color(
                "Élément:N", legend=alt.Legend(orient="bottom", title=None)
            ),
            tooltip=["Date", "Élément", "Valeur (€)"],
        )
        .mark_area()
    )
    total_line = (
        alt.Chart(
            pd.DataFrame({"Date": total.index, "Total (€)": total.round(2).values})
        )
        .encode(x=alt.X("Date:T", title=None), y=alt.Y("Total (€):Q"))
        .mark_line(color="#34D399", strokeWidth=2)
    )
    return (areas + total_line).properties(height=280)


def _base_100(series: pd.Series) -> pd.Series:
    """Réinitialise la série à 100 sur sa première valeur non nulle."""
    first = series.dropna()
    if first.empty or not first.iloc[0]:
        return pd.Series(dtype="float64")
    return series / float(first.iloc[0]) * 100.0


def _comparison_chart(curves: dict[str, pd.Series]) -> alt.Chart:
    """Courbes de comparaison, toutes réinitialisées à 100 au départ."""
    frame = pd.DataFrame({label: _base_100(series) for label, series in curves.items()})
    long = (
        frame.rename_axis("Date")
        .reset_index()
        .melt(id_vars="Date", var_name="Série", value_name="Niveau (100 = début)")
    )
    return (
        alt.Chart(long)
        .encode(
            x=alt.X("Date:T", title=None),
            y=alt.Y("Niveau (100 = début):Q", title=None),
            color=alt.Color("Série:N", legend=alt.Legend(orient="bottom", title=None)),
            tooltip=["Date", "Série", "Niveau (100 = début)"],
        )
        .mark_line(strokeWidth=1.5)
        .properties(height=220)
    )


def _render_evolution(portfolio: pf.Portfolio) -> None:
    """Valeur des titres dans le temps : période, facettes en union, comparaison."""
    st.subheader("📈 Évolution du portefeuille")
    rows, _ = compute(list(portfolio.holdings), portfolio.cash)
    symbols = tuple(sorted({r.holding.symbol for r in rows if r.holding.symbol}))
    if not symbols:
        st.info(
            "N/A — aucune ligne avec un ticker : impossible de reconstituer "
            "une évolution. Corrigez les tickers dans « ✏️ Ajuster les lignes »."
        )
        return
    periods = [item[0] for item in EVOLUTION_PERIODS]
    label = st.radio(
        "Période",
        periods,
        index=periods.index("1 an"),
        horizontal=True,
        key="evolution-period",
        label_visibility="collapsed",
    )
    period = dict(EVOLUTION_PERIODS)[label or "1 an"]
    # Facettes en union (façon moteur de recherche) : une ligne est retenue si
    # elle correspond à au moins un élément sélectionné. Les contrôles sont
    # rendus avant tout fetch pour éviter le décalage d'un run Streamlit.
    domain_options, theme_options, symbol_options, symbol_by_display = (
        _evolution_facet_options(rows)
    )
    facet_domain_col, facet_theme_col, facet_symbol_col = st.columns([1.1, 0.9, 1.3])
    with facet_domain_col:
        selected_domains = st.multiselect(
            "Domaines", domain_options, key="evolution-facet-domains"
        )
    with facet_theme_col:
        selected_themes = st.multiselect(
            "Thèmes PEA", theme_options, key="evolution-facet-themes"
        )
    with facet_symbol_col:
        selected_symbol_displays = st.multiselect(
            "Titres", symbol_options, key="evolution-facet-symbols"
        )
    selected_symbols = [
        symbol_by_display[display] for display in selected_symbol_displays
    ]
    compare_domain_col, compare_benchmark_col = st.columns([1.0, 1.4])
    with compare_domain_col:
        compare_domain = st.selectbox(
            "Domaine à comparer",
            ("Aucun", *domain_options),
            key="evolution-compare-domain",
        )
    with compare_benchmark_col:
        selected_benchmarks = st.multiselect(
            "Indices & ETFs de référence",
            [item[0] for item in EVOLUTION_BENCHMARKS],
            default=list(EVOLUTION_BENCHMARK_DEFAULTS),
            key="evolution-benchmarks",
        )
    selection = filter_evolution_rows(
        rows, selected_domains, selected_themes, selected_symbols
    )
    if selection.active:
        weight = (
            f" — {selection.weight_percent:.0f} % de la valeur"
            if selection.weight_percent is not None
            else ""
        )
        scope = (
            f"🎯 {len(selection.rows)} lignes sur {len(rows)} retenues{weight} : "
            + " · ".join(selection.covered_labels)
        )
        if selection.outside_labels:
            scope += " — hors filtre : " + ", ".join(selection.outside_labels)
        st.caption(scope)
    chart_rows = list(selection.rows) if selection.active else rows
    covered_symbols = {r.holding.symbol for r in chart_rows if r.holding.symbol}
    domain_rows = (
        [r for r in rows if _row_domain_theme(r)[0] == compare_domain]
        if compare_domain != "Aucun"
        else []
    )
    domain_symbols = {r.holding.symbol for r in domain_rows if r.holding.symbol}
    benchmark_symbols = {
        symbol for name, symbol in EVOLUTION_BENCHMARKS if name in selected_benchmarks
    }
    histories = load_history(
        tuple(sorted(covered_symbols | domain_symbols | benchmark_symbols)), period
    )
    currencies = tuple(
        sorted(
            {
                _currency_code(r.currency)
                for r in rows
                if r.currency
                and _currency_code(r.currency) != pf.BASE_CURRENCY
                and r.holding.symbol in histories
            }
        )
    )
    fx_histories = load_fx_history(currencies, period) if currencies else {}
    fx_spot = load_fx(currencies).value if currencies else {}
    reference_total: pd.Series | None = None
    if selection.active:
        groups, total, excluded = build_evolution_groups(
            chart_rows, histories, fx_histories, fx_spot, selection.element_of
        )
        if groups.empty:
            st.info(
                "N/A — aucun historique disponible pour cette sélection sur cette "
                "période."
            )
            if excluded:
                st.caption("Lignes sans historique : " + ", ".join(excluded) + ".")
            return
        reference_total = total
        metric_title = "Valeur de la sélection"
        priced = total.dropna()
        if priced.empty:
            st.info(
                "N/A — aucun historique exploitable pour cette sélection sur "
                "cette période."
            )
            if excluded:
                st.caption("Lignes sans historique : " + ", ".join(excluded) + ".")
            return
        grand_value = float(priced.iloc[-1])
        if grand_value:
            shares = {
                item: float(groups[item].dropna().iloc[-1]) / grand_value * 100.0
                for item in groups.columns
            }
            groups = groups.rename(
                columns={
                    item: f"{item} ({share:.0f} %)" for item, share in shares.items()
                }
            )
        first = float(priced.iloc[0])
        last = grand_value
        chart = _evolution_stacked_chart(groups, total)
    else:
        series, excluded = build_evolution_series(
            rows, histories, fx_histories, fx_spot
        )
        if series.empty:
            st.info(
                "N/A — aucun historique disponible pour ce portefeuille "
                "sur cette période."
            )
            if excluded:
                st.caption("Lignes sans historique : " + ", ".join(excluded) + ".")
            return
        reference_total = series["Valeur (€)"]
        metric_title = "Valeur des titres"
        first = float(series["Valeur (€)"].iloc[0])
        last = float(series["Valeur (€)"].iloc[-1])
        chart = _evolution_chart(series)
    change = (last - first) / first if first else None
    value_col, start_col = st.columns([2, 1], vertical_alignment="center")
    value_col.metric(
        f"{metric_title} · {label}",
        format_euros(last),
        delta=format_percent(change) if change is not None else None,
    )
    start_col.metric("Début de période", format_euros(first))
    st.altair_chart(chart)
    notes = [
        f"Reconstruction à partir des quantités actuelles et des cours de "
        f"clôture ; espèces ({format_euros(portfolio.cash)}) non incluses."
    ]
    if excluded:
        notes.append("Lignes sans historique exclues : " + ", ".join(excluded) + ".")
    st.caption(" ".join(notes))
    _render_evolution_comparison(
        selection,
        compare_domain,
        domain_rows,
        selected_benchmarks,
        histories,
        fx_histories,
        fx_spot,
        reference_total,
    )


def _render_evolution_comparison(
    selection: EvolutionSelection,
    compare_domain: str,
    domain_rows: list[pf.HoldingValuation],
    selected_benchmarks: list[str],
    histories: dict[str, Sourced[pd.DataFrame]],
    fx_histories: dict[str, pd.DataFrame],
    fx_spot: dict[str, float],
    reference_total: pd.Series | None,
) -> None:
    """Panneau de comparaison (base 100) : indices/ETFs, référence, domaine."""
    curves: dict[str, pd.Series] = {}
    missing: list[str] = []
    for name, symbol in EVOLUTION_BENCHMARKS:
        if name not in selected_benchmarks:
            continue
        entry = histories.get(symbol)
        frame = entry.value if entry is not None else None
        if frame is None or frame.empty or "Close" not in frame:
            missing.append(name)
            continue
        curves[name] = frame["Close"]
    if reference_total is not None and not reference_total.empty:
        curves["Sélection" if selection.active else "Portefeuille"] = reference_total
    if compare_domain != "Aucun" and domain_rows:
        domain_series, _ = build_evolution_series(
            domain_rows, histories, fx_histories, fx_spot
        )
        if domain_series.empty:
            missing.append(compare_domain)
        else:
            curves[compare_domain] = domain_series["Valeur (€)"]
    if not curves:
        return
    st.markdown("**📊 Comparaison (base 100)**")
    st.altair_chart(_comparison_chart(curves))
    notes = []
    if compare_domain != "Aucun" and domain_rows:
        members = []
        for row in domain_rows:
            holding = row.holding
            if holding.symbol and holding.name:
                members.append(f"{holding.name} ({holding.symbol})")
            else:
                members.append(holding.name or holding.symbol or "?")
        notes.append(f"{compare_domain} : " + " · ".join(members) + ".")
    if missing:
        notes.append("Sans historique : " + ", ".join(missing) + ".")
    if notes:
        st.caption(" ".join(notes))


# --- Tableaux -----------------------------------------------------------------


TABLE_COLUMNS = [
    "Titre",
    "Ticker",
    "Avis",
    "Quantité",
    "PRU (€)",
    "Cours",
    "Devise",
    "Valeur (€)",
    "Var. jour (%)",
    "Var. jour (€)",
    "+/- value (€)",
    "+/- value (%)",
    "Poids (%)",
    "Pourquoi",
]
TEXT_COLUMNS = ("Titre", "Ticker", "Devise", "Avis", "Pourquoi")
NUMERIC_COLUMNS = [c for c in TABLE_COLUMNS if c not in TEXT_COLUMNS]

ACTION_ICONS = {
    ACTION_STRENGTHEN: "🟢",
    ACTION_KEEP: "🟡",
    ACTION_SELL: "🔴",
}
ACTION_BADGE_COLOURS = {
    ACTION_STRENGTHEN: "green",
    ACTION_KEEP: "orange",
    ACTION_SELL: "red",
}


def action_label(action: str) -> str:
    """Libellé affiché dans la colonne « Avis »."""
    return f"{ACTION_ICONS.get(action, '')} {action}".strip()


ADVICE_FILTERS = (
    "Tous",
    action_label(ACTION_STRENGTHEN),
    action_label(ACTION_KEEP),
    action_label(ACTION_SELL),
)


def holdings_dataframe(
    rows: list[pf.HoldingValuation],
    recommendations: dict[str, Recommendation] | None = None,
) -> pd.DataFrame:
    """Une ligne par titre ; valeurs numériques brutes (le style formate).

    ``recommendations`` associe un avis à chaque ticker. Sans avis (ticker
    absent ou analyse indisponible), la ligne est conservée avec « À garder ».
    """
    records = []
    for row in rows:
        if recommendations is None:
            advice = None
        else:
            advice = recommendations.get(row.holding.symbol) or recommend([])
        records.append(
            {
                "Titre": row.holding.name,
                "Ticker": row.holding.symbol or "",
                "Avis": action_label(advice.action) if advice else "—",
                "Quantité": row.holding.quantity,
                "PRU (€)": row.holding.unit_cost,
                "Cours": row.price,
                "Devise": row.currency or "",
                "Valeur (€)": row.value,
                "Var. jour (%)": row.day_change_percent,
                "Var. jour (€)": row.day_change,
                "+/- value (€)": row.gain,
                "+/- value (%)": row.gain_percent,
                "Poids (%)": row.weight,
                "Pourquoi": advice.reasoning if advice else "—",
            }
        )
    return pd.DataFrame(records, columns=TABLE_COLUMNS).astype(
        {c: "float64" for c in NUMERIC_COLUMNS}
    )


def _fmt(formatter):
    def apply(value):
        if value is None or (isinstance(value, float) and pd.isna(value)):
            return "—"
        return formatter(value)

    return apply


def _colour(value) -> str:
    if value is None or pd.isna(value) or value == 0:
        return ""
    return "color: #1a7f37" if value > 0 else "color: #cf222e"


def _action_colour(value) -> str:
    text = str(value)
    if ACTION_STRENGTHEN in text:
        return "color: #1a7f37"
    if ACTION_SELL in text:
        return "color: #cf222e"
    return ""


def style_holdings(df: pd.DataFrame):
    quantity = _fmt(
        lambda v: format_number(v, 0) if float(v).is_integer() else format_number(v, 4)
    )
    return (
        df.style.format(
            {
                "Quantité": quantity,
                "PRU (€)": _fmt(format_price),
                "Cours": _fmt(format_price),
                "Valeur (€)": _fmt(format_number),
                "Var. jour (%)": _fmt(format_percent),
                "Var. jour (€)": _fmt(lambda v: format_signed(v)),
                "+/- value (€)": _fmt(lambda v: format_signed(v)),
                "+/- value (%)": _fmt(format_percent),
                "Poids (%)": _fmt(lambda v: format_percent(v, signed=False)),
            },
            na_rep="—",
        )
        .map(
            _colour,
            subset=[
                "Var. jour (%)",
                "Var. jour (€)",
                "+/- value (€)",
                "+/- value (%)",
            ],
        )
        .map(_action_colour, subset=["Avis"])
    )


def filter_holdings(
    rows: list[pf.HoldingValuation],
    df: pd.DataFrame,
    query: str,
    advice: str,
) -> tuple[list[pf.HoldingValuation], pd.DataFrame]:
    """Filtre les lignes affichées par recherche texte et par avis.

    Renvoie les lignes correspondantes (même ordre que ``df``) : elles servent
    à retrouver le ticker d'une cellule sélectionnée dans le tableau filtré.
    """
    mask = pd.Series(True, index=df.index)
    text = query.strip().lower()
    if text:
        haystack = (df["Titre"].fillna("") + " " + df["Ticker"].fillna("")).str.lower()
        mask &= haystack.str.contains(text, regex=False)
    if advice and advice != "Tous":
        mask &= df["Avis"] == advice
    return [row for row, keep in zip(rows, mask) if keep], df[mask]


# --- Barre latérale -----------------------------------------------------------


def _sidebar_context(portfolio: pf.Portfolio) -> str:
    """Nom affiché et rappel du défaut, qui pilote alertes et avis."""
    if portfolio.is_default:
        return f"⭐ {portfolio.name}"
    default = store.default()
    return (
        f"{portfolio.name} · ⭐ {default.name if default else 'défaut'} "
        "pour les alertes et avis"
    )


@st.fragment(run_every=REFRESH_SECONDS)
def render_sidebar_summary() -> None:
    """Résumé du portefeuille affiché, rafraîchi automatiquement."""
    portfolio = store.active()
    holdings = list(portfolio.holdings)
    if not holdings:
        st.caption(
            f"**{_sidebar_context(portfolio)}** — aucun titre. Importez un export "
            "de courtier ou créez un portefeuille virtuel avec le bouton ➕."
        )
        if portfolio.cash:
            st.caption(f"Espèces disponibles : {format_euros(portfolio.cash)}")
        if st.button(
            "📥 Importer mon portefeuille",
            on_click=go_to,
            args=(VIEW_IMPORT,),
            width="stretch",
        ):
            st.rerun()
        return

    rows, summary = compute(holdings, portfolio.cash)
    day = None
    if summary.day_change is not None and summary.day_change_percent is not None:
        day = (
            f"{format_euros(summary.day_change, signed=True)} "
            f"({format_percent(summary.day_change_percent)})"
        )
    st.metric(
        f"Valeur · {portfolio.name}",
        format_euros(summary.total_value),
        delta=day,
        border=True,
    )
    if summary.gain is not None and summary.gain_percent is not None:
        st.caption(
            "Plus-value latente : "
            f"{format_euros(summary.gain, signed=True)} "
            f"({format_percent(summary.gain_percent)})"
        )
    details = [
        _sidebar_context(portfolio),
        f"Valeur des titres : {format_euros(summary.holdings_value)} · "
        f"espèces : {format_euros(portfolio.cash)}",
        f"{summary.priced_count}/{summary.holdings_count} lignes valorisées",
    ]
    symbols = tuple(sorted({h.symbol for h in holdings if h.symbol}))
    quotes_entry = load_quotes(symbols)
    details.append(f"Cours actualisés à {data_stamp(quotes_entry.fetched_at)}")
    if summary.best and summary.worst and summary.best is not summary.worst:
        details.append(
            f"▲ {summary.best.holding.name} "
            f"{format_percent(summary.best.day_change_percent)}"
        )
        details.append(
            f"▼ {summary.worst.holding.name} "
            f"{format_percent(summary.worst.day_change_percent)}"
        )
    st.caption("  \n".join(details))
    _render_sidebar_holdings(rows)


def _holding_label(row: pf.HoldingValuation) -> str:
    """Libellé Markdown d'un titre du portefeuille (cours du jour coloré)."""
    symbol = row.holding.symbol or "—"
    label = f"**{symbol}** · {row.holding.name}"
    if row.day_change_percent is not None:
        colour = "green" if row.day_change_percent >= 0 else "red"
        change = format_signed(row.day_change_percent * 100, suffix=" %")
        label += f" · :{colour}[{change}]"
    return label


def _render_sidebar_holdings(rows: list[pf.HoldingValuation]) -> None:
    """Chaque titre détenu, cliquable pour ouvrir sa fiche."""
    seen: set[str] = set()
    if not any(row.holding.symbol for row in rows):
        return
    st.caption("Titres du portefeuille affiché — cliquez pour ouvrir la fiche.")
    for row in rows:
        symbol = row.holding.symbol
        if not symbol or symbol in seen:
            continue
        seen.add(symbol)
        if st.button(
            _holding_label(row),
            key=f"portfolio-open::{symbol}",
            help=f"Ouvrir la fiche de {row.holding.name}",
            width="stretch",
        ):
            open_in_screener(symbol, row.holding.name)
            st.rerun()


# --- Portefeuilles multiples ---------------------------------------------------

_KIND_LABELS = {
    pf.PortfolioKind.REAL: "💼 Réel",
    pf.PortfolioKind.VIRTUAL: "🧪 Virtuel",
    pf.PortfolioKind.RANDOM: "🎲 Aléatoire",
}


def _portfolio_option(portfolio_id: str) -> str:
    portfolio = store.get(portfolio_id)
    if portfolio is None:
        return "—"
    star = " ⭐" if portfolio.is_default else ""
    return f"{_KIND_LABELS[portfolio.kind]} {portfolio.name}{star}"


def _idea_candidates() -> list[pf.CandidatePrice]:
    """Idées PEA notées, avec un prix converti en euros."""
    from market_screener import ideas_view  # import différé : cycle d'imports

    ideas = ideas_view.load_ranking()
    if not ideas:
        return []
    currencies = tuple(
        sorted({(idea.currency or "EUR").upper() for idea in ideas if idea.price})
    )
    fx = load_fx(currencies).value if currencies else {}
    candidates = []
    for idea in ideas:
        if not idea.price:
            continue
        price = pf.to_eur(idea.price, idea.currency, fx)
        if price and price > 0:
            candidates.append(
                pf.CandidatePrice(
                    symbol=idea.candidate.symbol,
                    name=idea.candidate.name,
                    price=round(price, 2),
                    score=idea.composite,
                    theme=idea.candidate.theme,
                )
            )
    return candidates


def _purchase_candidates(portfolio: pf.Portfolio) -> list[pf.CandidatePrice]:
    """Idées PEA éligibles à un achat : renforcements possibles + découvertes."""
    from market_screener import (  # import différé : cycle d'imports
        ideas_view,
        screening,
    )

    ideas = ideas_view.load_ranking()
    if not ideas:
        return []
    rows, _ = compute(list(portfolio.holdings), portfolio.cash)
    weights: dict[str, float] = {}
    for row in rows:
        symbol = row.holding.symbol
        if symbol and row.weight is not None:
            weights[symbol] = weights.get(symbol, 0.0) + row.weight
    reinforce, discover = screening.split_ideas(ideas, weights)
    merged = [item.idea for item in reinforce] + discover
    merged.sort(key=lambda idea: -(idea.composite or 0.0))
    currencies = tuple(
        sorted({(idea.currency or "EUR").upper() for idea in merged if idea.price})
    )
    fx = load_fx(currencies).value if currencies else {}
    candidates: list[pf.CandidatePrice] = []
    for idea in merged:
        if not idea.price:
            continue
        price = pf.to_eur(idea.price, idea.currency, fx)
        if price and price > 0:
            candidates.append(
                pf.CandidatePrice(
                    symbol=idea.candidate.symbol,
                    name=idea.candidate.name,
                    price=round(price, 2),
                    score=idea.composite,
                    theme=idea.candidate.theme,
                )
            )
    return candidates


@st.dialog("➕ Nouveau portefeuille")
def _create_portfolio_dialog() -> None:
    name = st.text_input("Nom du portefeuille", value="Nouveau portefeuille")
    choice = st.radio(
        "Type de portefeuille",
        ["🧪 Virtuel vide", "🎲 Aléatoire (budget)"],
        help="Le portefeuille réel provient de l'import d'un fichier.",
    )
    random_kind = choice.startswith("🎲")
    budget = (
        st.number_input(
            "Montant maximum (€)", min_value=100.0, step=100.0, value=1000.0
        )
        if random_kind
        else None
    )
    is_default = st.checkbox("Portefeuille par défaut", value=store.default() is None)
    if st.button("Créer le portefeuille", type="primary"):
        kind = pf.PortfolioKind.RANDOM if random_kind else pf.PortfolioKind.VIRTUAL
        holdings: tuple[pf.Holding, ...] = ()
        seed = None
        cash = 0.0
        if random_kind and budget:
            candidates = _idea_candidates()
            if not candidates:
                st.warning(
                    "Calculez d'abord le classement dans la page Idées PEA : le "
                    "tirage utilise ces valeurs."
                )
                return
            holdings, cash, seed = pf.draw_portfolio(candidates, budget)
        store.create(
            name,
            kind,
            budget=budget,
            cash=cash,
            seed=seed,
            holdings=holdings,
            is_default=is_default,
        )
        st.rerun()


@st.dialog("⭐ Changer le portefeuille par défaut")
def _confirm_default_dialog(portfolio_id: str) -> None:
    target = store.get(portfolio_id)
    previous = store.default()
    if target is None or previous is None or previous.id == portfolio_id:
        st.session_state.pop(DEFAULT_DIALOG_KEY, None)
        return
    demo_note = (
        ", même s'il s'agit d'un portefeuille de démonstration"
        if target.kind is not pf.PortfolioKind.REAL
        else ""
    )
    st.write(
        "Les alertes, les Idées PEA et les avis « détenu » suivront désormais "
        f"« {target.name} »{demo_note} ; « {previous.name} » redevient ordinaire."
    )
    cols = st.columns([1, 1])
    if cols[0].button(
        "Confirmer",
        key=f"default-confirm::{portfolio_id}",
        type="primary",
        width="stretch",
    ):
        store.set_default(portfolio_id)
        st.session_state.pop(DEFAULT_DIALOG_KEY, None)
        st.rerun()
    if cols[1].button(
        "Annuler",
        key=f"default-cancel::{portfolio_id}",
        width="stretch",
    ):
        st.session_state.pop(DEFAULT_DIALOG_KEY, None)
        st.rerun()


def _render_picker() -> str:
    """Sélecteur en deux catégories : portefeuilles réels puis démo."""
    portfolios = store.portfolios()
    current = store.active_id()
    left, right = st.columns([5, 1], vertical_alignment="bottom")
    with left.popover(f"{_portfolio_option(current)} ▾", width="stretch"):
        groups = (
            (
                "💼 Portefeuilles importés (réels)",
                [item for item in portfolios if item.kind is pf.PortfolioKind.REAL],
                "Aucun portefeuille importé.",
            ),
            (
                "🧪 Portefeuilles de démo (virtuels et aléatoires)",
                [item for item in portfolios if item.kind is not pf.PortfolioKind.REAL],
                "Aucun portefeuille de démo.",
            ),
        )
        for label, items, empty in groups:
            st.caption(label)
            if not items:
                st.caption(empty)
                continue
            for item in items:
                if st.button(
                    _portfolio_option(item.id),
                    key=f"pick::{item.id}",
                    width="stretch",
                ):
                    store.set_active(item.id)
                    st.rerun()
    if right.button("➕", help="Créer un portefeuille", width="stretch"):
        _create_portfolio_dialog()
    return current


def _render_budget(portfolio: pf.Portfolio) -> None:
    if portfolio.kind is not pf.PortfolioKind.RANDOM or not portfolio.budget:
        return
    invested = portfolio.invested
    st.progress(min(invested / portfolio.budget, 1.0))
    st.caption(
        f"{format_euros(invested)} investis / {format_euros(portfolio.budget)} · "
        f"{format_euros(portfolio.remaining or 0)} reste à investir"
    )
    if portfolio.seed is not None:
        st.caption(f"Graine du tirage : `{portfolio.seed}`")


def _render_management() -> None:
    """Liste des portefeuilles et actions (défaut, visualiser, supprimer…)."""
    st.subheader("⚙️ Gestion des portefeuilles")
    for portfolio in store.portfolios():
        cols = st.columns([3, 0.7, 0.9, 1.6], vertical_alignment="center")
        cols[0].markdown(
            f"{_KIND_LABELS[portfolio.kind]} **{portfolio.name}**"
            + (" · ⭐ défaut" if portfolio.is_default else "")
        )
        if cols[1].button(
            "👁️",
            key=f"show::{portfolio.id}",
            help=f"Afficher {portfolio.name} dans toute l'application",
        ):
            store.set_active(portfolio.id)
            st.rerun()
        if cols[2].button(
            "⭐ Définir par défaut",
            key=f"default::{portfolio.id}",
            disabled=portfolio.is_default,
            help="Soumis à confirmation : les alertes et avis changeront de source",
            width="stretch",
        ):
            st.session_state[DEFAULT_DIALOG_KEY] = portfolio.id
        with cols[3].popover("Actions", width="stretch"):
            new_name = st.text_input(
                "Nom", value=portfolio.name, key=f"rename::{portfolio.id}"
            )
            if st.button("✏️ Renommer", key=f"rename-save::{portfolio.id}"):
                store.rename(portfolio.id, new_name)
                st.rerun()
            if portfolio.kind is pf.PortfolioKind.RANDOM:
                budget = st.number_input(
                    "Budget (€)",
                    min_value=100.0,
                    step=100.0,
                    value=float(portfolio.budget or 1000.0),
                    key=f"budget::{portfolio.id}",
                )
                if st.button(
                    "Enregistrer le budget", key=f"budget-save::{portfolio.id}"
                ):
                    try:
                        store.set_budget(portfolio.id, budget)
                    except pf.PortfolioBudgetError as exc:
                        st.error(str(exc))
                    else:
                        st.rerun()
            if st.button("⧉ Dupliquer", key=f"duplicate::{portfolio.id}"):
                store.create(
                    f"{portfolio.name} (copie)",
                    portfolio.kind,
                    budget=portfolio.budget,
                    cash=portfolio.cash,
                    seed=portfolio.seed,
                    holdings=portfolio.holdings,
                    activate=False,
                )
                st.rerun()
            if portfolio.is_default:
                st.caption("Le portefeuille par défaut ne peut pas être supprimé.")
            elif st.button("🗑️ Supprimer", key=f"delete::{portfolio.id}"):
                store.delete(portfolio.id)
                st.rerun()
    pending_default = st.session_state.get(DEFAULT_DIALOG_KEY)
    current_default = store.default()
    if pending_default and current_default and pending_default != current_default.id:
        _confirm_default_dialog(pending_default)
    st.button(
        "📥 Importer un nouveau fichier",
        on_click=go_to,
        args=(VIEW_IMPORT,),
        width="stretch",
    )


def _draft_snapshot(holdings: tuple[pf.Holding, ...] | list[pf.Holding]) -> tuple:
    """Empreinte hashable de l'état enregistré, pour détecter un changement externe."""
    return tuple(
        (
            item.name,
            item.quantity,
            item.symbol,
            item.unit_cost,
            item.cost_at,
            item.domain,
        )
        for item in holdings
    )


def _draft_row(holding: pf.Holding) -> dict:
    return {
        "key": pf.holding_key(holding),
        "name": holding.name,
        "ticker": holding.symbol or "",
        "isin": holding.isin,
        "quantity": holding.quantity,
        "cost": holding.unit_cost or 0.0,
        "cost_at": holding.cost_at,
        "domain": holding.domain or pf.AUTO_DOMAIN,
        "delete": False,
    }


def _draft_rows(portfolio: pf.Portfolio) -> list[dict]:
    """Panier de lignes, initialisé depuis l'état enregistré puis éditable."""
    drafts = st.session_state.setdefault(DRAFT_KEY, {})
    sources = st.session_state.setdefault(DRAFT_SOURCE_KEY, {})
    versions = st.session_state.setdefault(DRAFT_VERSION_KEY, {})
    snapshot = _draft_snapshot(portfolio.holdings)
    if sources.get(portfolio.id) != snapshot:
        drafts[portfolio.id] = [_draft_row(item) for item in portfolio.holdings]
        sources[portfolio.id] = snapshot
        versions[portfolio.id] = versions.get(portfolio.id, 0) + 1
        st.session_state[DRAFT_KEY] = drafts
        st.session_state[DRAFT_SOURCE_KEY] = sources
        st.session_state[DRAFT_VERSION_KEY] = versions
    return drafts[portfolio.id]


def _bump_draft(portfolio_id: str, rows: list[dict]) -> None:
    drafts = st.session_state.setdefault(DRAFT_KEY, {})
    versions = st.session_state.setdefault(DRAFT_VERSION_KEY, {})
    drafts[portfolio_id] = rows
    versions[portfolio_id] = versions.get(portfolio_id, 0) + 1
    st.session_state[DRAFT_KEY] = drafts
    st.session_state[DRAFT_VERSION_KEY] = versions


def _reset_draft(portfolio_id: str, holdings: tuple[pf.Holding, ...]) -> None:
    sources = st.session_state.setdefault(DRAFT_SOURCE_KEY, {})
    sources[portfolio_id] = _draft_snapshot(holdings)
    st.session_state[DRAFT_SOURCE_KEY] = sources
    _bump_draft(portfolio_id, [_draft_row(item) for item in holdings])


def _row_holding(row: dict) -> pf.Holding:
    return pf.Holding(
        name=row["name"],
        quantity=row["quantity"],
        isin=row["isin"],
        symbol=row["ticker"] or None,
        unit_cost=row["cost"] or None,
        cost_at=row["cost_at"],
        domain=None
        if row.get("domain", pf.AUTO_DOMAIN) == pf.AUTO_DOMAIN
        else row["domain"],
    )


def _holdings_from_rows(rows: list[dict]) -> tuple[pf.Holding, ...]:
    return tuple(
        _row_holding(row) for row in rows if not row["delete"] and row["quantity"] > 0
    )


def _editor_frame(rows: list[dict]) -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "Titre": row["name"],
                "Ticker": row["ticker"] or "—",
                "Domaine": row.get("domain", pf.AUTO_DOMAIN),
                "Quantité": row["quantity"],
                "PRU (€)": row["cost"],
                "Investi (€)": round(row["quantity"] * row["cost"], 2),
                "Supprimer": bool(row["delete"]),
            }
            for row in rows
        ],
        columns=[
            "Titre",
            "Ticker",
            "Domaine",
            "Quantité",
            "PRU (€)",
            "Investi (€)",
            "Supprimer",
        ],
    )


def _rows_from_editor(rows: list[dict], edited: pd.DataFrame) -> list[dict]:
    updates = edited.to_dict("records")
    updated: list[dict] = []
    for row, change in zip(rows, updates):
        cost = float(change["PRU (€)"] or 0)
        cost_at = row["cost_at"] if (row["cost"] or 0) == cost else None
        domain = change.get("Domaine", row.get("domain", pf.AUTO_DOMAIN))
        updated.append(
            {
                **row,
                "quantity": float(change["Quantité"] or 0),
                "cost": cost,
                "cost_at": cost_at,
                "domain": domain if domain in _DOMAIN_OPTIONS else pf.AUTO_DOMAIN,
                "delete": bool(change["Supprimer"]),
            }
        )
    return updated


def _add_to_draft(portfolio_id: str, rows: list[dict], addition: pf.Holding) -> None:
    key = pf.holding_key(addition)
    updated = [dict(row) for row in rows]
    for index, row in enumerate(updated):
        if row["key"] != key:
            continue
        if row["delete"]:
            updated[index] = _draft_row(addition)
            break
        merged = pf.merge_holding((_row_holding(row),), addition)[0]
        replacement = _draft_row(merged)
        replacement["cost_at"] = (
            addition.cost_at if addition.unit_cost is not None else merged.cost_at
        )
        updated[index] = replacement
        break
    else:
        updated.append(_draft_row(addition))
    _bump_draft(portfolio_id, updated)
    st.rerun()


def _live_price(symbol: str) -> float | None:
    normalised = normalise_symbol(symbol)
    if not normalised:
        return None
    quote = load_quotes((normalised,)).value.get(normalised)
    return pf.round_price(quote.price) if quote and quote.price else None


def _render_add_lines(portfolio: pf.Portfolio, rows: list[dict]) -> None:
    """Ajouts au panier, depuis les Idées PEA ou par saisie manuelle."""
    with st.expander("➕ Ajouter une ligne au panier"):
        tabs = st.tabs(["Depuis les Idées PEA", "Saisie manuelle"])
        with tabs[0]:
            candidates = _idea_candidates()
            if not candidates:
                st.info(
                    "Le classement Idées PEA n'est pas calculé. Utilisez la "
                    "saisie manuelle ou ouvrez la page Idées PEA."
                )
                st.button("💡 Ouvrir les Idées PEA", on_click=go_to, args=(VIEW_IDEAS,))
            else:
                labels = [
                    f"{item.name} ({item.symbol}) · "
                    + (f"{item.score:.0f}/100" if item.score is not None else "score —")
                    for item in candidates
                ]
                idea_key = f"add::idea::{portfolio.id}"
                if st.session_state.get(idea_key) not in labels:
                    st.session_state[idea_key] = labels[0]
                choice = st.selectbox("Titre (Idées PEA)", labels, key=idea_key)
                selected = candidates[labels.index(choice)]
                with st.form(f"add-idea::{portfolio.id}"):
                    quantity = st.number_input(
                        "Nombre de titres", min_value=1.0, step=1.0, value=1.0
                    )
                    unit_cost = st.number_input(
                        "PRU (€) — 0 = cours actuel",
                        min_value=0.0,
                        step=0.001,
                        value=0.0,
                        help="Le cours du jour est converti en euros et figé.",
                    )
                    if st.form_submit_button("Ajouter au panier"):
                        auto = unit_cost == 0
                        holding = pf.Holding(
                            name=selected.name,
                            quantity=quantity,
                            symbol=selected.symbol,
                            unit_cost=(
                                pf.round_price(selected.price) if auto else unit_cost
                            ),
                            cost_at=datetime.now(timezone.utc) if auto else None,
                        )
                        _add_to_draft(portfolio.id, rows, holding)
        with tabs[1]:
            with st.form(f"add-manual::{portfolio.id}"):
                name = st.text_input("Nom du titre")
                symbol = st.text_input("Ticker (facultatif)")
                quantity = st.number_input(
                    "Nombre de titres", min_value=1.0, step=1.0, value=1.0
                )
                unit_cost = st.number_input(
                    "PRU (€) — 0 = cours actuel",
                    min_value=0.0,
                    step=0.001,
                    value=0.0,
                )
                if st.form_submit_button("Ajouter au panier"):
                    if not name.strip():
                        st.error("Renseignez le nom du titre.")
                        return
                    auto = unit_cost == 0
                    price = _live_price(symbol) if auto else unit_cost
                    if not price:
                        st.error("Renseignez un PRU ou un ticker avec un cours.")
                        return
                    holding = pf.Holding(
                        name=name.strip(),
                        quantity=quantity,
                        symbol=normalise_symbol(symbol),
                        unit_cost=pf.round_price(price),
                        cost_at=datetime.now(timezone.utc) if auto else None,
                    )
                    _add_to_draft(portfolio.id, rows, holding)


@st.dialog("✅ Confirmer les changements")
def _confirm_holdings_dialog(portfolio_id: str) -> None:
    pending = st.session_state.get(PENDING_KEY)
    if not pending or pending["portfolio_id"] != portfolio_id:
        return
    st.caption(f"Portefeuille : {pending['name']}")
    groups = (
        ("Ajouts", "addition"),
        ("Modifications", "modification"),
        ("Suppressions", "suppression"),
    )
    changes = pending["changes"]
    for label, action in groups:
        items = [change for change in changes if change.action == action]
        if not items:
            continue
        st.markdown(f"**{label}**")
        for change in items:
            st.write(f"- {change.title} — {change.detail}")
    if not changes:
        st.caption("Aucun changement à appliquer.")
    cols = st.columns([1, 1])
    if cols[0].button(
        "Confirmer",
        key="holdings-confirm",
        type="primary",
        disabled=not changes,
        width="stretch",
    ):
        try:
            store.save_holdings(portfolio_id, pending["holdings"])
        except pf.PortfolioBudgetError as exc:
            st.error(str(exc))
            return
        _bump_valuation_generation()
        _reset_draft(portfolio_id, pending["holdings"])
        st.session_state.pop(PENDING_KEY, None)
        st.rerun()
    if cols[1].button("Annuler", key="holdings-cancel", width="stretch"):
        st.session_state.pop(PENDING_KEY, None)
        st.rerun()


def _cash_draft(portfolio: pf.Portfolio) -> float:
    """Brouillon des espèces, réinitialisé si le solde enregistré change."""
    drafts = st.session_state.setdefault(CASH_DRAFT_KEY, {})
    sources = st.session_state.setdefault(CASH_SOURCE_KEY, {})
    key = portfolio.id
    if key not in drafts or sources.get(key) != portfolio.cash:
        drafts[key] = portfolio.cash
        sources[key] = portfolio.cash
        st.session_state[CASH_DRAFT_KEY] = drafts
        st.session_state[CASH_SOURCE_KEY] = sources
    return drafts[key]


def _reset_cash_draft(portfolio_id: str, cash: float) -> None:
    """Aligne le brouillon et force un nouveau champ après confirmation."""
    drafts = st.session_state.setdefault(CASH_DRAFT_KEY, {})
    sources = st.session_state.setdefault(CASH_SOURCE_KEY, {})
    versions = st.session_state.setdefault(CASH_VERSION_KEY, {})
    drafts[portfolio_id] = cash
    sources[portfolio_id] = cash
    versions[portfolio_id] = versions.get(portfolio_id, 0) + 1
    st.session_state[CASH_DRAFT_KEY] = drafts
    st.session_state[CASH_SOURCE_KEY] = sources
    st.session_state[CASH_VERSION_KEY] = versions


def _render_cash_editor(portfolio: pf.Portfolio) -> None:
    """Édition des espèces avec panier et confirmation, comme pour les lignes."""
    st.subheader("💶 Espèces disponibles")
    st.caption(
        "Solde en euros ajouté à la valeur des titres pour donner la valeur du "
        "portefeuille. Aucune écriture avant confirmation."
    )
    versions = st.session_state.setdefault(CASH_VERSION_KEY, {})
    version = versions.get(portfolio.id, 0)
    amount = st.number_input(
        "Espèces disponibles (€)",
        min_value=0.0,
        step=10.0,
        value=float(_cash_draft(portfolio)),
        key=f"cash::{portfolio.id}::{version}",
    )
    drafts = st.session_state.setdefault(CASH_DRAFT_KEY, {})
    drafts[portfolio.id] = round(amount, 2)
    st.session_state[CASH_DRAFT_KEY] = drafts

    if st.button(
        "Appliquer la modification des espèces",
        type="primary",
        key=f"cash-apply::{portfolio.id}",
    ):
        changes = pf.diff_cash(portfolio.cash, drafts[portfolio.id])
        if not changes:
            st.caption("Aucune modification des espèces.")
        else:
            st.session_state[CASH_PENDING_KEY] = {
                "portfolio_id": portfolio.id,
                "name": portfolio.name,
                "cash": drafts[portfolio.id],
                "changes": changes,
            }
            st.session_state.pop(PENDING_KEY, None)

    pending = st.session_state.get(CASH_PENDING_KEY)
    if (
        pending
        and pending["portfolio_id"] == portfolio.id
        and not st.session_state.get(PENDING_KEY)
    ):
        _confirm_cash_dialog(portfolio.id)


@st.dialog("✅ Confirmer les changements")
def _confirm_cash_dialog(portfolio_id: str) -> None:
    pending = st.session_state.get(CASH_PENDING_KEY)
    if not pending or pending["portfolio_id"] != portfolio_id:
        return
    st.caption(f"Portefeuille : {pending['name']}")
    for label, action in (
        ("Ajouts", "addition"),
        ("Modifications", "modification"),
        ("Retraits", "suppression"),
    ):
        items = [change for change in pending["changes"] if change.action == action]
        if not items:
            continue
        st.markdown(f"**{label}**")
        for change in items:
            st.write(f"- {change.title} — {change.detail}")
    cols = st.columns([1, 1])
    if cols[0].button("Confirmer", key="cash-confirm", type="primary", width="stretch"):
        try:
            store.set_cash(portfolio_id, pending["cash"])
        except ValueError as exc:
            st.error(str(exc))
            return
        _bump_valuation_generation()
        _reset_cash_draft(portfolio_id, pending["cash"])
        st.session_state.pop(CASH_PENDING_KEY, None)
        st.rerun()
    if cols[1].button("Annuler", key="cash-cancel", width="stretch"):
        st.session_state.pop(CASH_PENDING_KEY, None)
        st.rerun()


def _render_cash_suggestions(portfolio: pf.Portfolio) -> None:
    """Proposition d'investissement de la trésorerie, depuis le classement PEA."""
    if portfolio.cash <= 0:
        return
    from market_screener import ideas_view  # import différé : cycle d'imports

    st.subheader("🛒 Achat suggéré avec les espèces")
    st.caption(
        f"Trésorerie disponible : {format_euros(portfolio.cash)}. Titres issus "
        "du classement Idées PEA (renforcements possibles + découvertes). "
        "Suggestion indicative, pas un conseil en investissement."
    )
    if not st.session_state.get(ideas_view.READY_KEY):
        st.info(
            "Le classement PEA n'est pas encore calculé : il nécessite "
            "l'historique et les fondamentaux de chaque valeur, puis est mis en "
            "cache 24 h. Aucun appel réseau tant que vous ne cliquez pas."
        )
        if st.button("📊 Calculer le classement", type="primary", key="cash-rank"):
            st.session_state[ideas_view.READY_KEY] = True
            st.rerun()
        return
    candidates = _purchase_candidates(portfolio)
    if not candidates:
        st.warning(
            "Aucune idée notée disponible : relancez le classement depuis la "
            "page Idées PEA, puis revenez ici."
        )
        return

    stops = pf.PURCHASE_PROFILE_STOPS
    stop = st.slider(
        "Profil d'achat",
        0,
        len(stops) - 1,
        2,
        key="purchase-profile",
        help="À quel point le panier proposé doit-il chercher la performance ? "
        "Le cran sélectionné, sa définition et le mix visé s'affichent "
        "juste en dessous ; comparez les 5 crans dans l'encart « ❓ ».",
    )
    profile = stops[stop]
    mix = " · ".join(f"{share:.0f} % {name}" for name, share in profile.mix)
    st.caption(f"**{profile.label}** — {profile.definition} **Mix visé :** {mix}.")
    with st.expander("❓ Comparer les 5 crans"):
        st.dataframe(
            pd.DataFrame(
                [
                    {
                        "Cran": item.label,
                        "Mix dynamique / valeur / sécuritaire": (
                            f"{item.mix[0][1]:.0f} / {item.mix[1][1]:.0f} / "
                            f"{item.mix[2][1]:.0f}"
                        ),
                        "Définition": item.definition,
                    }
                    for item in stops
                ]
            ),
            hide_index=True,
            width="stretch",
        )

    plan = pf.plan_cash_purchase(candidates, portfolio.cash, profile)
    if not plan.lines:
        for note in plan.notes:
            st.caption(note)
        return
    st.dataframe(
        pd.DataFrame(
            [
                {
                    "Nom": line.name,
                    "Ticker": line.symbol,
                    "Thème": line.theme,
                    "PRU (€)": line.price,
                    "Quantité à acheter": line.quantity,
                    "Montant (€)": line.amount,
                }
                for line in plan.lines
            ]
        ),
        hide_index=True,
        width="stretch",
    )
    total_col, rest_col = st.columns(2, vertical_alignment="center")
    total_col.metric(
        "Total de l'investissement", format_euros(plan.invested), border=True
    )
    rest_col.metric("Reste en espèces", format_euros(plan.remaining), border=True)
    ordered_themes = list(dict.fromkeys(line.theme for line in plan.lines))
    counts: dict[str, int] = {}
    for line in plan.lines:
        counts[line.theme] = counts.get(line.theme, 0) + 1
    st.caption(
        "Panier : "
        + " · ".join(f"{counts[theme]} {theme}" for theme in ordered_themes)
        + ". PRU en euros au taux du moment ; quantités entières."
    )
    for note in plan.notes:
        st.caption(note)


def _render_editor(portfolio: pf.Portfolio) -> None:
    _render_budget(portfolio)
    if portfolio.kind is pf.PortfolioKind.REAL:
        st.caption(
            "Les changements restent locaux : un nouvel import créera un autre "
            "portefeuille sans écraser celui-ci."
        )
    if portfolio.kind is pf.PortfolioKind.RANDOM:
        st.info(
            "Le tirage est figé. « Redessiner » remplace le panier par une autre "
            "répartition depuis les Idées PEA, dans la limite du budget."
        )
        if st.button("🎲 Redessiner"):
            candidates = _idea_candidates()
            if not candidates:
                st.warning("Calculez d'abord le classement Idées PEA.")
            else:
                holdings, cash, seed = pf.draw_portfolio(
                    candidates, portfolio.budget or 0
                )
                try:
                    store.save_holdings(portfolio.id, holdings)
                except pf.PortfolioBudgetError as exc:
                    st.error(str(exc))
                else:
                    store.set_seed(portfolio.id, seed)
                    store.set_cash(portfolio.id, cash)
                    _bump_valuation_generation()
                    _reset_draft(portfolio.id, holdings)
                    st.rerun()

    rows = _draft_rows(portfolio)
    version = st.session_state[DRAFT_VERSION_KEY].get(portfolio.id, 0)
    st.subheader("Lignes du portefeuille")
    if rows:
        edited = st.data_editor(
            _editor_frame(rows),
            column_config={
                "Titre": st.column_config.TextColumn("Titre"),
                "Ticker": st.column_config.TextColumn("Ticker"),
                "Domaine": st.column_config.SelectboxColumn(
                    "Domaine",
                    options=list(_DOMAIN_OPTIONS),
                    help=(
                        "« Auto » : détection locale par ticker, nom ou alias. "
                        "Choisissez un domaine pour corriger une ligne durablement."
                    ),
                ),
                "Quantité": st.column_config.NumberColumn(
                    "Nombre de titres", min_value=0.0, step=1.0
                ),
                "PRU (€)": st.column_config.NumberColumn(
                    "PRU (€)", min_value=0.0, step=0.001
                ),
                "Investi (€)": st.column_config.NumberColumn("Investi (€)"),
                "Supprimer": st.column_config.CheckboxColumn("Supprimer"),
            },
            disabled=["Titre", "Ticker", "Investi (€)"],
            hide_index=True,
            width="stretch",
            key=f"rows::{portfolio.id}::{version}",
        )
        rows = _rows_from_editor(rows, edited)
        drafts = st.session_state.setdefault(DRAFT_KEY, {})
        drafts[portfolio.id] = rows
        st.session_state[DRAFT_KEY] = drafts
        for row in rows:
            if row["cost_at"] and not row["delete"]:
                st.caption(
                    f"{row['name']} : PRU figé au cours du "
                    f"{data_stamp(row['cost_at'])}."
                )
    else:
        st.caption("Aucune ligne pour le moment. Ajoutez-en une ci-dessous.")

    if st.button("Appliquer les modifications", type="primary"):
        invalid = [row for row in rows if not row["delete"] and row["quantity"] <= 0]
        if invalid:
            st.error("La quantité doit être positive pour chaque ligne conservée.")
            return
        after = _holdings_from_rows(rows)
        try:
            pf.check_budget(portfolio.kind, portfolio.budget, after)
        except pf.PortfolioBudgetError as exc:
            st.error(str(exc))
            return
        st.session_state[PENDING_KEY] = {
            "portfolio_id": portfolio.id,
            "name": portfolio.name,
            "holdings": after,
            "changes": pf.diff_holdings(portfolio.holdings, after),
        }
        st.session_state.pop(CASH_PENDING_KEY, None)

    st.divider()
    _render_add_lines(portfolio, rows)
    pending = st.session_state.get(PENDING_KEY)
    if pending and pending["portfolio_id"] == portfolio.id:
        _confirm_holdings_dialog(portfolio.id)


def _render_journal(portfolio: pf.Portfolio) -> None:
    if portfolio.kind is pf.PortfolioKind.REAL:
        st.info("Le journal est réservé aux portefeuilles virtuels et aléatoires.")
        return
    if store.snapshot_due(portfolio.id):
        _, summary = compute(list(portfolio.holdings), portfolio.cash)
        store.maybe_snapshot(portfolio.id, summary)
    rows = db.portfolio_snapshots(portfolio.id)
    if not rows:
        st.info("Aucun point de suivi pour le moment.")
        return
    frame = pd.DataFrame(rows)
    frame["Date"] = pd.to_datetime(frame["day"])
    display = frame.rename(
        columns={
            "total_value": "Valeur (€)",
            "invested": "Investi (€)",
            "gain": "Plus-value (€)",
            "gain_percent": "Plus-value (%)",
            "holdings_count": "Lignes",
        }
    )[
        [
            "Date",
            "Valeur (€)",
            "Investi (€)",
            "Plus-value (€)",
            "Plus-value (%)",
            "Lignes",
        ]
    ]
    st.line_chart(display.set_index("Date")[["Valeur (€)", "Investi (€)"]], height=260)
    st.dataframe(display, hide_index=True, width="stretch")


# --- Page détail --------------------------------------------------------------


def render_portfolio_page() -> None:
    store.ensure_portfolios()
    title, actions = st.columns([3, 2], vertical_alignment="center")
    title.header("💼 Portefeuilles")
    with actions:
        st.write("")
        render_refresh_button("refresh::portfolio")
    portfolio_id = _render_picker()

    portfolio = store.get(portfolio_id)
    if portfolio is None:  # pragma: no cover - le sélecteur est validé
        st.error("Portefeuille introuvable.")
        return
    tabs = st.tabs(["📊 Détail du portefeuille", "📈 Journal", "⚙️ Gestion"])
    with tabs[0]:
        if portfolio.kind is pf.PortfolioKind.REAL and not portfolio.holdings:
            st.info(
                "Aucune ligne dans ce portefeuille réel. Importez un export de "
                "votre courtier ou ajoutez une ligne dans la section « ✏️ "
                "Ajuster les lignes » ci-dessous."
            )
            st.button(
                "📥 Importer mon portefeuille", on_click=go_to, args=(VIEW_IMPORT,)
            )
        _render_portfolio_detail(portfolio.id)
    with tabs[1]:
        _render_journal(portfolio)
    with tabs[2]:
        _render_management()


def _domain_pie(domains: pd.DataFrame) -> alt.Chart:
    """Donut de la ventilation, compact, sa hauteur suit le nombre de domaines."""
    order = domains["Domaine"].tolist()
    palette = [DOMAIN_COLORS.get(label, "#9e9e9e") for label in order]
    return (
        alt.Chart(domains)
        .mark_arc(innerRadius=0.55, cornerRadius=3, padAngle=1)
        .encode(
            theta=alt.Y("Poids (%)", title=None),
            color=alt.Color(
                "Domaine:O",
                scale=alt.Scale(domain=order, range=palette),
                legend=alt.Legend(orient="right"),
            ),
            tooltip=["Domaine", "Poids (%)", "Valeur (€)", "Titres", "Note"],
        )
        .properties(height=max(240, min(380, 120 + 28 * len(order))))
    )


def _theme_bar(themes: pd.DataFrame) -> alt.Chart:
    """Barres de la ventilation par thème : étiquette de % et définition au survol."""
    order = themes["Thème"].tolist()
    palette = [pea.THEME_COLORS.get(name, "#8c8c8c") for name in order]
    bars = (
        alt.Chart(themes)
        .mark_bar(cornerRadiusEnd=4)
        .encode(
            x=alt.X("Poids (%)", title="Part des titres valorisés"),
            y=alt.Y("Thème:O", sort=order, title=None),
            color=alt.Color(
                "Thème:O",
                legend=None,
                scale=alt.Scale(domain=order, range=palette),
            ),
            tooltip=["Thème", "Poids (%)", "Définition", "Titres", "Note"],
        )
    )
    labels = (
        alt.Chart(themes)
        .mark_text(baseline="middle", dx=6, fontSize=11, color="#57606a")
        .encode(
            x="Poids (%)",
            y=alt.Y("Thème:O", sort=order),
            text="Libellé",
        )
    )
    return (bars + labels).properties(height=max(160, min(300, 60 * len(order) + 40)))


def _radar_svg(axes: tuple[tuple[str, float], ...]) -> str:
    """SVG d'une toile d'araignée (axes 0–100), sans dépendance graphique."""
    width, height = 460, 320
    cx, cy, radius = 230, 160, 105
    count = len(axes)

    def point(index: int, scale: float) -> tuple[float, float]:
        angle = math.radians(-90 + 360 * index / count)
        return (
            cx + radius * scale * math.cos(angle),
            cy + radius * scale * math.sin(angle),
        )

    def points(scales: list[float]) -> str:
        return " ".join(
            f"{x:.1f},{y:.1f}"
            for x, y in (point(i, scale) for i, scale in enumerate(scales))
        )

    parts = [
        '<div style="display:flex;justify-content:center;">',
        f'<svg width="{width}" height="{height}" viewBox="0 0 {width} {height}" '
        'xmlns="http://www.w3.org/2000/svg" role="img" '
        'aria-label="Toile d\'araignée du profil investisseur">',
    ]
    for level in (25, 50, 75, 100):
        parts.append(
            f'<polygon points="{points([level / 100] * count)}" fill="none" '
            'stroke="#e1e4e8" stroke-width="0.5"/>'
        )
    for index, (name, _) in enumerate(axes):
        x, y = point(index, 1)
        parts.append(
            f'<line x1="{cx}" y1="{cy}" x2="{x:.1f}" y2="{y:.1f}" '
            'stroke="#e1e4e8" stroke-width="0.5"/>'
        )
        angle = math.radians(-90 + 360 * index / count)
        cosine = math.cos(angle)
        anchor = "middle" if abs(cosine) <= 0.3 else ("start" if cosine > 0 else "end")
        label_x, label_y = point(index, 1.25)
        parts.append(
            f'<text x="{label_x:.1f}" y="{label_y:.1f}" text-anchor="{anchor}" '
            'dominant-baseline="middle" font-size="11" fill="#57606a">'
            f"{name}</text>"
        )
    scales = [min(1.0, max(0.0, value / 100)) for _, value in axes]
    parts.append(
        f'<polygon points="{points(scales)}" fill="#1e88e5" fill-opacity="0.18" '
        'stroke="#1e88e5" stroke-width="1.5"/>'
    )
    for _axis, (x, y) in zip(axes, (point(i, scale) for i, scale in enumerate(scales))):
        parts.append(
            f'<circle cx="{x:.1f}" cy="{y:.1f}" r="2.25" fill="#1e88e5" '
            'stroke="#ffffff" stroke-width="1"/>'
        )
    parts.append("</svg>")
    parts.append("</div>")
    return "\n".join(parts)


def _render_allocation(
    by_weight: list[pf.HoldingValuation], generation: int = 0
) -> None:
    """Répartition par titre et par domaine, thèmes, absents et profil.

    Fonction ordinaire (hors fragment) pour rester testable directement avec
    ``AppTest`` ; elle est appelée par le fragment de valorisation.
    """
    if not by_weight:
        return
    with st.expander("📊 Répartition du portefeuille"):
        if st.button(
            "🔄 Rafraîchir",
            key=f"allocation-refresh-{generation}",
            width="stretch",
        ):
            _bump_valuation_generation()
            st.rerun()
        st.caption(
            "Recalculé le "
            + datetime.now().strftime("%d/%m/%Y à %H:%M:%S")
            + f" à partir de {len(by_weight)} titres valorisés."
        )
        chart = pd.DataFrame(
            {
                "Titre": [r.holding.name for r in by_weight],
                "Poids (%)": [r.weight * 100 for r in by_weight],
            }
        ).set_index("Titre")
        st.bar_chart(chart, horizontal=True)

        report = allocation.allocate(by_weight)
        st.subheader("🧭 Ventilation par domaine")
        if report.allocations:
            domains = pd.DataFrame(
                {
                    "Domaine": [item.domain for item in report.allocations],
                    "Poids (%)": [
                        round(item.weight * 100, 2) for item in report.allocations
                    ],
                    "Valeur (€)": [round(item.value, 2) for item in report.allocations],
                    "Titres": [", ".join(item.labels) for item in report.allocations],
                    "Note": [
                        allocation.participation_note(item.weight)[0]
                        for item in report.allocations
                    ],
                }
            )
            st.altair_chart(_domain_pie(domains))
            st.caption(
                "Note /10 : qualité de la participation (zone cible 10–25 %), "
                "la liste des titres est en infobulle."
            )
            provenance = ", ".join(
                f"{item.domain} ({item.source})"
                for item in report.allocations
                if item.source != "inconnu"
            )
            if provenance:
                st.caption("Classification : " + provenance + ".")
            if report.unclassified_weight:
                st.caption(
                    "Part non classée : "
                    f"{format_percent(report.unclassified_weight, signed=False)}."
                )
        else:
            st.caption("Aucun titre valorisé pour cette ventilation.")

        st.subheader("🏷️ Ventilation par thème PEA")
        if report.themes:
            ordered = sorted(report.themes.items(), key=lambda item: -item[1])
            themes = pd.DataFrame(
                {
                    "Thème": tuple(name for name, _ in ordered),
                    "Poids (%)": [round(weight * 100, 2) for _, weight in ordered],
                    "Définition": [
                        pea.THEME_DEFINITIONS.get(name, "") for name, _ in ordered
                    ],
                    "Libellé": [
                        format_number(weight * 100, 1) + " %" for _, weight in ordered
                    ],
                    "Titres": [
                        ", ".join(report.theme_labels.get(name, ()))
                        for name, _ in ordered
                    ],
                    "Note": [
                        allocation.participation_note(weight)[0]
                        for _, weight in ordered
                    ],
                }
            )
            st.altair_chart(_theme_bar(themes))
            st.caption(
                "Note /10 : qualité de la participation (zone cible 10–25 %), "
                "la liste des titres est en infobulle."
            )
            total = sum(item.weight for item in report.allocations)
            unthemed = total - report.themed_weight
            if total and unthemed > 0.001:
                st.caption(
                    f"{format_percent(unthemed / total, signed=False)} "
                    "des titres valorisés sont sans thème PEA (ETF ou hors "
                    "univers)."
                )
        else:
            st.caption(
                "Aucun titre de l'univers PEA valorisé : pas de ventilation par thème."
            )

        if report.unclassified_lines:
            st.subheader(
                "⚠️ Lignes non classées ("
                + format_percent(report.unclassified_weight, signed=False)
                + ")"
            )
            if report.unclassified_weight >= allocation.UNCERTAIN_SHARE:
                st.warning(
                    "Classification incomplète, à confirmer : corrigez le domaine "
                    "de ces lignes dans « Lignes du portefeuille »."
                )
            else:
                st.caption(
                    "Corrigez le domaine de ces lignes dans « Lignes du portefeuille »."
                )
            st.dataframe(
                pd.DataFrame(
                    [
                        {
                            "Titre": line.name,
                            "Ticker": line.symbol or "—",
                            "ISIN": line.isin or "—",
                            "Poids (%)": line.weight * 100,
                        }
                        for line in report.unclassified_lines
                    ]
                ),
                hide_index=True,
                width="stretch",
            )

        st.subheader("🌱 Domaines absents à considérer")
        gaps = allocation.missing_domains(report)
        if gaps:
            for gap in gaps:
                st.markdown(
                    f"- **{gap.domain}** — {gap.reason} "
                    f"Ex. : {', '.join(gap.examples)}."
                )
        else:
            st.caption("Tous les domaines de la taxonomie sont représentés.")

        st.subheader("🎯 Profil d'investisseur")
        profile = allocation.investor_profile(report)
        st.metric("Profil", profile.headline)
        st.caption(profile.detail)
        if profile.note:
            st.caption(profile.note)
        st.caption(
            "Ventilation indicative fondée sur les secteurs et thèmes de "
            "l'univers PEA, complétée par des alias locaux (biotechnologies, ETF "
            "thématiques). Un domaine peut être corrigé ligne par ligne dans "
            "l'éditeur. Les domaines seulement pressentis ne sont pas proposés "
            "comme absents. Pas un conseil en investissement."
        )

        st.subheader("🕸️ Toile d'araignée du profil")
        axes = allocation.radar_axes(report)
        st.components.v1.html(_radar_svg(axes), height=320, scrolling=False)
        st.markdown(allocation.radar_summary(report, profile))
        st.caption(
            "Chaque axe famille = part des titres classés dans cette famille de "
            "domaines ; « Diversification » combine l'équilibre entre domaines "
            "(indice de Herfindahl) et leur nombre : 0 pour un seul domaine, "
            "100 dès huit domaines d'égale part. Indication visuelle, pas un "
            "conseil en investissement."
        )


@st.fragment(run_every=REFRESH_SECONDS)
def _render_valuation(portfolio_id: str, generation: int = 0) -> None:
    """Évaluation des titres et valeur globale, rafraîchies automatiquement."""
    portfolio = store.get(portfolio_id)
    holdings = list(portfolio.holdings) if portfolio else []
    rows, summary = compute(holdings, portfolio.cash if portfolio else 0.0)

    st.metric(
        "Valeur du portefeuille",
        format_euros(summary.total_value),
        border=True,
    )
    st.caption("Titres + espèces disponibles.")
    st.subheader("📊 Évaluation des titres")

    columns = st.columns(4)
    day_delta = (
        format_euros(summary.day_change, signed=True)
        if summary.day_change is not None
        else None
    )
    columns[0].metric(
        "Valeur des titres",
        format_euros(summary.holdings_value),
        delta=day_delta,
        border=True,
    )
    if summary.day_change_percent is not None:
        columns[1].metric(
            "Variation du jour des titres",
            format_percent(summary.day_change_percent),
            delta=day_delta,
            border=True,
        )
    if summary.gain is not None and summary.gain_percent is not None:
        columns[2].metric(
            "Plus-value latente",
            format_euros(summary.gain, signed=True),
            delta=format_percent(summary.gain_percent),
            border=True,
        )
    if summary.total_cost is not None:
        columns[3].metric(
            "Prix de revient", format_euros(summary.total_cost), border=True
        )

    without_cost = [r.holding.name for r in rows if r.is_priced and r.gain is None]
    if without_cost and summary.gain is not None:
        st.caption(
            "Plus-value et prix de revient calculés hors lignes sans PRU : "
            + ", ".join(without_cost)
            + "."
        )
    if summary.unpriced:
        st.warning(
            "Non valorisées (ticker introuvable ou cours indisponible) : "
            + ", ".join(summary.unpriced)
            + ". Elles sont exclues des totaux."
        )

    df = holdings_dataframe(rows, recommendations_for(rows))
    search_col, advice_col = st.columns([1, 2], vertical_alignment="bottom")
    query = search_col.text_input(
        "Rechercher un titre",
        placeholder="🔎 Rechercher un titre ou un ticker…",
        key="portfolio-search",
        label_visibility="collapsed",
    )
    advice = advice_col.pills(
        "Avis",
        ADVICE_FILTERS,
        default="Tous",
        key="portfolio-advice-filter",
        label_visibility="collapsed",
    )
    filtered_rows, filtered_df = filter_holdings(rows, df, query, advice or "Tous")
    if filtered_df.empty:
        st.info("Aucun titre ne correspond à ce filtre.")
        return

    table_generation = st.session_state.get(TABLE_KEY, 0)
    event = st.dataframe(
        style_holdings(filtered_df),
        hide_index=True,
        width="stretch",
        on_select="rerun",
        selection_mode="single-cell",
        key=f"portfolio-table-{table_generation}",
        column_config={
            "Titre": st.column_config.TextColumn(
                "Titre",
                help="Cliquez sur une cellule pour ouvrir la fiche du titre.",
                pinned=True,
                width="medium",
            ),
            "Ticker": st.column_config.TextColumn("Ticker", pinned=True, width="small"),
            "Avis": st.column_config.TextColumn("Avis", pinned=True, width="small"),
            "Pourquoi": st.column_config.TextColumn("Pourquoi", width="large"),
        },
    )
    cells = event.selection.cells if event else []
    if cells:
        row = filtered_rows[cells[0][0]]
        if row.holding.symbol:
            st.session_state[TABLE_KEY] = table_generation + 1  # efface la sélection
            open_in_screener(row.holding.symbol, row.holding.name)
            st.rerun()

    by_weight = sorted(
        (r for r in rows if r.weight is not None),
        key=lambda r: r.weight,
        reverse=True,
    )
    _render_allocation(by_weight, generation)

    symbols = tuple(sorted({h.symbol for h in holdings if h.symbol}))
    quotes_entry = load_quotes(symbols)
    currencies = tuple(
        sorted(
            {
                q.currency
                for q in quotes_entry.value.values()
                if q and q.currency and q.currency.upper() != pf.BASE_CURRENCY
            }
        )
    )
    line = sources_line(quote=quotes_entry, fx=load_fx(currencies))
    if line:
        st.caption(line)

    st.caption(
        "Cliquez sur une cellule (par exemple le titre) pour ouvrir la fiche du "
        "titre dans le screener, avec le détail de l'analyse par horizon. Cours "
        "Yahoo Finance (souvent différés de 15 min), actualisés toutes les "
        f"{REFRESH_SECONDS} s. PRU tel qu'importé, supposé en euros. Valeurs en "
        "devise étrangère converties en euros au taux du moment."
    )
    st.caption(
        "Avis : 🟢 à renforcer, 🟡 à garder, 🔴 à vendre. Il s'appuie sur les "
        "verdicts long terme et moyen terme du screener ; une ligne pesant plus "
        f"de {MAX_WEIGHT * 100:.0f} % du portefeuille n'est pas renforcée. Il ne "
        "dépend pas de votre plus-value. Indicateur automatique, pas un conseil "
        "en investissement."
    )


def _render_portfolio_detail(portfolio_id: str) -> None:
    """Détail du portefeuille : valorisation, évolution, lignes et cash."""
    portfolio = store.get(portfolio_id)
    if portfolio is None:  # pragma: no cover - le sélecteur est validé
        return
    generation = st.session_state.get(VALUATION_GENERATION_KEY, 0)
    _render_valuation(portfolio_id, generation)
    _render_evolution(portfolio)
    st.divider()
    with st.expander("✏️ Ajuster les lignes", expanded=False):
        _render_editor(portfolio)
    st.divider()
    _render_cash_editor(portfolio)
    _render_cash_suggestions(portfolio)


@dataclass(frozen=True)
class PositionSummary:
    """Position agrégée d'un ticker (plusieurs lignes possibles)."""

    quantity: float
    pru: float | None
    value: float | None
    weight: float | None
    gain: float | None


def _position_summary(rows: list[pf.HoldingValuation]) -> PositionSummary:
    quantity = sum(row.holding.quantity for row in rows)
    values = [row.value for row in rows if row.value is not None]
    weights = [row.weight for row in rows if row.weight is not None]
    gains = [row.gain for row in rows if row.gain is not None]
    costed = [row for row in rows if row.holding.unit_cost is not None]
    pru = None
    if costed and len(costed) == len(rows) and quantity:
        pru = (
            sum(row.holding.unit_cost * row.holding.quantity for row in costed)
            / quantity
        )
    return PositionSummary(
        quantity=quantity,
        pru=pru,
        value=sum(values) if values else None,
        weight=sum(weights) if weights else None,
        gain=sum(gains) if gains else None,
    )


def ticker_position(
    symbol: str,
) -> tuple[list[pf.HoldingValuation], PositionSummary] | None:
    """Lignes et position agrégée d'un ticker détenu ; ``None`` sinon."""
    default = store.default()
    rows, _ = compute(store.get_default_holdings(), default.cash if default else 0.0)
    positions = [row for row in rows if row.holding.symbol == symbol]
    if not positions:
        return None
    return positions, _position_summary(positions)


def is_held(ticker: str) -> bool:
    """Vrai si ``ticker`` figure dans le portefeuille suivi."""
    return ticker_position(ticker.strip().upper()) is not None


def _render_advice(recommendation: Recommendation) -> None:
    """Bandeau d'avis : badge coloré et explication courte."""
    st.badge(
        action_label(recommendation.action),
        color=ACTION_BADGE_COLOURS.get(recommendation.action, "gray"),
    )
    st.write(recommendation.reasoning)


def _render_position_metrics(position: PositionSummary, columns: int = 4) -> None:
    quantity = position.quantity
    quantity_label = (
        format_number(quantity, 0)
        if float(quantity).is_integer()
        else format_number(quantity, 2)
    )
    metrics = (
        ("Quantité", quantity_label),
        (
            "PRU moyen",
            format_euros(position.pru) if position.pru is not None else "—",
        ),
        (
            "Valeur",
            format_euros(position.value) if position.value is not None else "—",
        ),
        (
            "Poids du portefeuille",
            format_percent(position.weight, signed=False)
            if position.weight is not None
            else "—",
        ),
    )
    for start in range(0, len(metrics), columns):
        grid = st.columns(columns)
        for column, (label, value) in zip(grid, metrics[start : start + columns]):
            column.metric(label, value)
    if position.gain is not None:
        st.caption(
            "Plus-value latente : " + format_euros(position.gain, signed=True) + "."
        )


def _render_horizon_details(assessments: list[HorizonAssessment]) -> None:
    if not assessments:
        st.caption("Analyse indisponible pour ce titre.")
        return
    for assessment in assessments:
        st.markdown(f"**{assessment.horizon}** — {assessment.verdict}")
        st.caption(assessment.reasoning)


@st.fragment(run_every=REFRESH_SECONDS)
def render_ticker_advice(ticker: str) -> None:
    """Carte d'avis portefeuille affichée à côté du cours dans la fiche."""
    symbol = ticker.strip().upper()
    found = ticker_position(symbol)
    if found is None:
        return
    _, position = found

    assessment = load_assessments((symbol,)).get(symbol)
    assessments = _horizons(assessment)
    recommendation = recommend(assessments, position.weight)

    with st.container(border=True):
        st.markdown("##### 💼 Avis portefeuille")
        _render_advice(recommendation)
        _render_position_metrics(position, columns=2)
        with st.expander("Détail de l'avis par horizon"):
            _render_horizon_details(assessments)

    if assessment:
        line = sources_line(**assessment.sources)
        if line:
            st.caption(line)
    st.caption(
        "Avis fondé sur les verdicts long terme et moyen terme ; il ne dépend "
        f"pas de votre plus-value. Une ligne pesant plus de "
        f"{MAX_WEIGHT * 100:.0f} % du portefeuille n'est pas renforcée."
    )


def render_position_details(ticker: str) -> None:
    """Onglet « Portefeuille » de la fiche : position, avis et détail."""
    symbol = ticker.strip().upper()
    found = ticker_position(symbol)
    if found is None:
        st.info("Vous ne détenez pas ce titre dans le portefeuille suivi.")
        st.button(
            "📥 Importer mon portefeuille",
            on_click=go_to,
            args=(VIEW_IMPORT,),
            width="stretch",
        )
        return

    _, position = found
    assessment = load_assessments((symbol,)).get(symbol)
    assessments = _horizons(assessment)
    recommendation = recommend(assessments, position.weight)

    _render_advice(recommendation)
    st.divider()
    _render_position_metrics(position)
    with st.expander("Détail de l'avis par horizon", expanded=True):
        _render_horizon_details(assessments)
    st.button(
        "📊 Ouvrir le portefeuille",
        on_click=go_to,
        args=(VIEW_PORTFOLIO,),
        width="stretch",
    )
    if assessment:
        line = sources_line(**assessment.sources)
        if line:
            st.caption(line)
    st.caption(
        f"Une ligne pesant plus de {MAX_WEIGHT * 100:.0f} % du portefeuille "
        "n'est pas renforcée. Indicateur automatique, pas un conseil en "
        "investissement."
    )


def _render_portfolio_settings() -> None:
    """Alias conservé pour les anciens appels : ouvre la gestion complète."""
    _render_management()


# --- Page d'import ------------------------------------------------------------


def _select_mapping(
    columns: list[str], detected: dict[str, str | None], key: str
) -> dict[str, str | None]:
    mapping: dict[str, str | None] = {}
    options = [EMPTY_OPTION, *columns]
    grid = st.columns(len(pf.FIELDS))
    for column, name in zip(grid, pf.FIELDS):
        current = detected.get(name)
        choice = column.selectbox(
            pf.FIELD_LABELS[name] + (" *" if name in pf.REQUIRED_FIELDS else ""),
            options,
            index=options.index(current) if current in options else 0,
            key=f"{key}::{name}",
        )
        mapping[name] = None if choice == EMPTY_OPTION else choice
    return mapping


def _resolve(holding: pf.Holding) -> tuple[str | None, str]:
    """Ticker et nom Yahoo d'une ligne ; le ticker du fichier est prioritaire."""
    if holding.symbol:
        return holding.symbol, ""
    for query in (holding.isin, holding.name):
        if not query:
            continue
        candidates = load_candidates(query) or []
        symbol = pf.pick_symbol([c.symbol for c in candidates])
        if symbol:
            name = next(c.name for c in candidates if c.symbol == symbol)
            return symbol, name
    return None, ""


IMPORT_STEPS = ("1. Fichier", "2. Colonnes", "3. Vérification")


def _render_import_steps(active: int) -> None:
    """Fil d'Ariane de l'assistant d'import (1 = fichier, 3 = vérification)."""
    columns = st.columns(len(IMPORT_STEPS))
    for index, (column, label) in enumerate(zip(columns, IMPORT_STEPS), start=1):
        if index < active:
            marker = "✅"
        elif index == active:
            marker = "🔵"
        else:
            marker = "⚪"
        column.markdown(f"{marker} **{label}**")
    st.divider()


def render_import_page() -> None:
    st.header("📥 Importer mon portefeuille (PEA)")
    uploaded = st.file_uploader(
        "Export de votre portefeuille",
        type=["xlsx", "xls", "csv"],
        key="portfolio-upload",
        help="Excel ou CSV exporté depuis votre banque ou courtier.",
    )
    if uploaded is None:
        _render_import_steps(1)
        st.info(
            "Déposez votre export de positions pour commencer. Les colonnes "
            "**libellé**, **code ISIN**, **quantité** et **PRU** sont détectées "
            "automatiquement, puis vous vérifiez les tickers avant de valider."
        )
        st.caption(
            "Le fichier est lu en mémoire, uniquement sur la machine qui exécute "
            "l'application ; seuls les codes ISIN / libellés sont envoyés à Yahoo "
            "Finance pour retrouver les tickers."
        )
        return

    try:
        raw = pf.read_table(uploaded.getvalue(), uploaded.name)
    except pf.PortfolioImportError as exc:
        st.error(str(exc))
        return
    if raw.empty:
        st.error("Le fichier est vide.")
        return

    file_key = f"{uploaded.name}:{uploaded.size}"
    confirmed_key = f"{file_key}::columns"
    confirmed = st.session_state.get(confirmed_key)

    if not confirmed:
        detected_row = pf.detect_header_row(raw)
        header_row = (
            st.number_input(
                "Ligne contenant les titres de colonnes",
                min_value=1,
                max_value=len(raw),
                value=(detected_row or 0) + 1,
                key=f"{file_key}::header",
            )
            - 1
        )
        table = pf.apply_header(raw, int(header_row))
        columns = list(table.columns)
        _render_import_steps(2)
        mapping = _select_mapping(
            columns, pf.detect_columns(columns), f"{file_key}::{header_row}"
        )
        st.caption("Aperçu des 8 premières lignes du fichier :")
        # Colonnes brutes hétérogènes (nombres et textes) : affichées en texte.
        st.dataframe(table.head(8).astype("string"), hide_index=True)
        if st.button("Continuer vers la vérification →", type="primary"):
            st.session_state[confirmed_key] = {
                "mapping": mapping,
                "header_row": header_row,
            }
            st.rerun()
        return

    table = pf.apply_header(raw, int(confirmed["header_row"]))
    mapping = confirmed["mapping"]
    _render_import_steps(3)

    try:
        holdings, skipped = pf.extract_holdings(table, mapping)
    except pf.PortfolioImportError as exc:
        st.error(f"{exc} Rechargez le fichier pour corriger les colonnes.")
        return
    if not holdings:
        st.error("Aucune ligne exploitable (quantité positive) n'a été trouvée.")
        return

    with st.spinner("Recherche des tickers…"):
        resolved = [_resolve(h) for h in holdings]

    preview = pd.DataFrame(
        {
            "Libellé": [h.name for h in holdings],
            "ISIN": [h.isin or "" for h in holdings],
            "Ticker": [symbol or "" for symbol, _ in resolved],
            "Nom Yahoo Finance": [name for _, name in resolved],
            "Quantité": [h.quantity for h in holdings],
            "PRU (€)": [h.unit_cost for h in holdings],
        }
    )
    unresolved = int((preview["Ticker"] == "").sum())
    if unresolved:
        st.warning(
            f"{unresolved} ticker(s) non trouvé(s) : complétez la colonne Ticker "
            "(ex. `MC.PA`), sinon la ligne ne sera pas valorisée."
        )
    edited = st.data_editor(
        preview,
        hide_index=True,
        disabled=[c for c in preview.columns if c != "Ticker"],
        column_config={
            "Ticker": st.column_config.TextColumn(
                "Ticker ✏️", help="Modifiable : ticker Yahoo Finance (ex. AI.PA)."
            ),
            "PRU (€)": st.column_config.NumberColumn(format="%.2f"),
        },
        key=f"{file_key}::editor",
    )
    if skipped:
        with st.expander(f"{len(skipped)} ligne(s) ignorée(s)"):
            st.write("\n".join(f"- {line}" for line in skipped))

    cash = st.number_input(
        "Espèces importées (€)",
        min_value=0.0,
        step=10.0,
        value=float(pf.extract_cash(table, mapping)),
        help=(
            "Montant lu dans les lignes « Espèces / Liquidités / Solde / Cash » "
            "de l'export ; modifiable avant l'import."
        ),
    )

    name = st.text_input(
        "Nom du portefeuille",
        value=Path(uploaded.name).stem or "Portefeuille importé",
        help="Un nouveau portefeuille réel sera créé ; le précédent reste disponible.",
    )
    is_default = st.checkbox(
        "Portefeuille par défaut",
        value=store.default() is None,
        help="C'est ce portefeuille que suivent les alertes et les avis PEA.",
    )
    if st.button(f"✅ Importer {len(holdings)} ligne(s)", type="primary"):
        final = [
            pf.Holding(
                name=h.name,
                quantity=h.quantity,
                isin=h.isin,
                symbol=normalise_symbol(symbol) if isinstance(symbol, str) else None,
                unit_cost=h.unit_cost,
            )
            for h, symbol in zip(holdings, edited["Ticker"])
        ]
        created = store.create(
            name,
            pf.PortfolioKind.REAL,
            holdings=final,
            cash=cash,
            is_default=is_default,
        )
        store.set_active(created.id)
        go_to(VIEW_PORTFOLIO)
        st.rerun()
