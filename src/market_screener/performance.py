"""Logique partagée de performance (sections « Portefeuille » et « Performance »).

Fonctions pures (pas de Streamlit) : reconstruction de la valeur des titres
(quantités actuelles × clôture), facettes en union, variation de période,
table d'indicateurs, note /20 du portefeuille et graphiques Altair.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass

import altair as alt
import pandas as pd

from market_screener import allocation, pea
from market_screener import portfolio as pf
from market_screener.data import Sourced
from market_screener.formatting import format_signed

# --- Périodes et références de marché ----------------------------------------

#: Périodes affichées → périodes Yahoo (défaut « 1 an » dans les deux sections).
EVOLUTION_PERIODS = (
    ("1 j", "1d"),
    ("5 j", "5d"),
    ("1 mois", "1mo"),
    ("6 mois", "6mo"),
    ("1 an", "1y"),
    ("5 ans", "5y"),
)

#: Références de comparaison, groupées (groupe, libellé, symbole Yahoo).
#: Or et cryptos sont des champs à part de la section « Performance ».
EVOLUTION_BENCHMARKS: tuple[tuple[str, str, str], ...] = (
    ("Indices", "CAC 40", "^FCHI"),
    ("Indices", "S&P 500", "^GSPC"),
    ("Indices", "Nasdaq Composite", "^IXIC"),
    ("Indices", "Dow Jones 30", "^DJI"),
    ("Indices", "Nasdaq 100", "^NDX"),
    ("Indices", "Russell 2000", "^RUT"),
    ("Indices", "DAX", "^GDAXI"),
    ("Indices", "Euro Stoxx 50", "^STOXX50E"),
    ("Indices", "Stoxx Europe 600", "^STOXXE"),
    ("Indices", "FTSE 100", "^FTSE"),
    ("Indices", "IBEX 35", "^IBEX"),
    ("Indices", "Nikkei 225", "^N225"),
    ("Indices", "Hang Seng", "^HSI"),
    ("Indices", "KOSPI", "^KS11"),
    ("ETF", "MSCI World (ETF)", "IWDA.L"),
    ("ETF", "FTSE All-World (ETF)", "VWRL.L"),
    ("ETF", "ETF CAC 40 (PEA)", "CW8.PA"),
    ("ETF", "ETF S&P 500 (PEA)", "PSP5.PA"),
    ("ETF", "ETF Nasdaq-100 (PEA)", "PANX.PA"),
    ("ETF", "ETF MSCI Emerging (PEA)", "PAEEM.PA"),
    ("Or", "Or (futures COMEX)", "GC=F"),
    ("Or", "Or (ETF GLD)", "GLD"),
    ("Cryptos", "Bitcoin (BTC)", "BTC-USD"),
    ("Cryptos", "Ethereum (ETH)", "ETH-USD"),
    ("Cryptos", "Solana (SOL)", "SOL-USD"),
    ("Cryptos", "XRP", "XRP-USD"),
    ("Cryptos", "Cardano (ADA)", "ADA-USD"),
    ("Cryptos", "BNB", "BNB-USD"),
)

#: Groupes de références, dans l'ordre d'affichage des champs.
BENCHMARK_GROUPS: tuple[str, ...] = tuple(
    dict.fromkeys(group for group, _, _ in EVOLUTION_BENCHMARKS)
)

#: Libellé → symbole Yahoo.
BENCHMARK_BY_NAME: dict[str, str] = {
    label: symbol for _, label, symbol in EVOLUTION_BENCHMARKS
}

#: Libellé → groupe d'affichage.
BENCHMARK_GROUP_OF: dict[str, str] = {
    label: group for group, label, _ in EVOLUTION_BENCHMARKS
}

#: Références cochées par défaut dans la section « Performance ».
EVOLUTION_BENCHMARK_DEFAULTS = (
    "ETF CAC 40 (PEA)",
    "ETF S&P 500 (PEA)",
    "ETF MSCI Emerging (PEA)",
    "ETF Nasdaq-100 (PEA)",
    "CAC 40",
)


def benchmark_names(group: str | None = None) -> tuple[str, ...]:
    """Libellés des références, dans l'ordre du catalogue (un groupe ou tous)."""
    return tuple(
        label for g, label, _ in EVOLUTION_BENCHMARKS if group is None or g == group
    )


def benchmark_symbols() -> tuple[str, ...]:
    """Symboles Yahoo de tout le catalogue, sans doublon.

    Permet de vérifier la disponibilité de **toutes** les références en un
    seul appel ``load_history()`` (même cache ``HISTORY_SECONDS``).
    """
    return tuple(dict.fromkeys(symbol for _, _, symbol in EVOLUTION_BENCHMARKS))


def _currency_code(currency: str | None) -> str:
    return "GBP" if currency in ("GBp", "GBX") else (currency or "").upper()


# --- Facettes (union, façon moteur de recherche) ------------------------------


@dataclass(frozen=True)
class EvolutionSelection:
    """Résultat du filtrage par facettes de l'évolution (union)."""

    active: bool
    rows: tuple[pf.HoldingValuation, ...]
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
    son thème PEA ou son ticker). Sans sélection, tout est retenu.
    """
    domain_set = set(domains)
    theme_set = set(themes)
    symbol_set = {
        symbol.strip().upper() for symbol in symbols if symbol and symbol.strip()
    }
    active = bool(domain_set or theme_set or symbol_set)
    kept: list[pf.HoldingValuation] = []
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
        covered.append(
            f"{label} ({domain}" + (f" · {theme}" if theme is not None else "") + ")"
        )
    kept_value = sum(row.value or 0.0 for row in kept)
    total_value = sum(row.value or 0.0 for row in rows)
    weight = (kept_value / total_value * 100.0) if total_value else None
    return EvolutionSelection(
        active, tuple(kept), tuple(covered), tuple(outside), weight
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


# --- Reconstruction de la valeur ----------------------------------------------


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


# --- Indicateurs de performance ------------------------------------------------


def has_enough_history(series: pd.Series) -> bool:
    """Une courbe exploitable a au moins deux points non nuls."""
    return series.dropna().shape[0] >= 2


def curve_return(series: pd.Series) -> float | None:
    """Variation (%) entre la première et la dernière valeur non nulle."""
    priced = series.dropna()
    if priced.shape[0] < 2 or not priced.iloc[0]:
        return None
    return (float(priced.iloc[-1]) / float(priced.iloc[0]) - 1.0) * 100.0


def performance_table(
    curves: dict[str, pd.Series], benchmark_names: list[str]
) -> pd.DataFrame:
    """Table d'indicateurs : variation de période et écart (pp) vs références.

    La colonne « Variation période (%) » reste numérique ; les écarts sont
    des libellés (« +1,0 », « — » pour la référence elle-même, vide si une
    variation est inconnue) : le mélange str/float est illisible en Arrow.
    """
    returns = {label: curve_return(series) for label, series in curves.items()}
    records: list[dict] = []
    for label, change in returns.items():
        record: dict = {"Série": label}
        record["Variation période (%)"] = None if change is None else round(change, 1)
        for name in benchmark_names:
            column = f"Écart vs {name} (pp)"
            if label == name:
                record[column] = "—"
            elif change is None or returns.get(name) is None:
                record[column] = ""
            else:
                record[column] = format_signed(round(change - returns[name], 1), 1)
        records.append(record)
    return pd.DataFrame(records)


# --- Graphiques ----------------------------------------------------------------


def _evolution_chart(
    series: pd.DataFrame, selection: pd.Series | None = None
) -> alt.Chart:
    """Aire + ligne pour la valeur des titres dans le temps.

    ``selection`` (série indexée par date) est superposée en ligne émeraude :
    l'évolution du périmètre filtré, sur le même graphique et la même période
    que le portefeuille complet.
    """
    base = alt.Chart(series).encode(
        x=alt.X("Date:T", title=None),
        y=alt.Y("Valeur (€):Q", title=None),
        tooltip=["Date", "Valeur (€)"],
    )
    chart = base.mark_area(color="#1e88e5", opacity=0.15) + base.mark_line(
        color="#1e88e5", strokeWidth=2
    )
    if selection is not None and not selection.empty:
        frame = pd.DataFrame(
            {"Date": selection.index, "Valeur (€)": selection.round(2).values}
        )
        overlay = alt.Chart(frame).encode(
            x=alt.X("Date:T", title=None),
            y=alt.Y("Valeur (€):Q", title=None),
            tooltip=["Date", "Valeur (€)"],
        )
        chart = chart + overlay.mark_line(color="#34D399", strokeWidth=2)
    return chart.properties(height=280)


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


# --- Note du portefeuille sur 20 ----------------------------------------------
# Calculée sur la fenêtre temporelle sélectionnée. La méthodologie de
# ``docs_view.py`` est générée depuis ``SCORE_CRITERIA`` : ne pas recopier les
# seuils ailleurs.


#: Base et pente de la note « Performance vs référence » (points par pp d'écart).
SCORE_PERF_BASE = 10.0
SCORE_PERF_SLOPE = 0.5
#: Cibles de la note « Diversité » (nombre de titres / de domaines).
SCORE_DIVERSITY_TARGET_HOLDINGS = 10
SCORE_DIVERSITY_TARGET_DOMAINS = 5
#: Barème « Risque » : volatilité annualisée (%) et drawdown maximal (%).
SCORE_RISK_VOL_BEST = 10.0  # → 20 points
SCORE_RISK_VOL_WORST = 30.0  # → 0 point
SCORE_RISK_DD_BEST = 5.0  # → 20 points
SCORE_RISK_DD_WORST = 25.0  # → 0 point
#: Nombre minimal de points de la courbe pour mesurer le risque.
SCORE_RISK_MIN_POINTS = 30
#: Barème « Concentration » : poids du plus gros titre (%).
SCORE_CONCENTRATION_BEST = 5.0  # → 20 points
SCORE_CONCENTRATION_WORST = 30.0  # → 0 point
#: Part de la valeur hors euro à partir de laquelle la note « Devises » est 0.
SCORE_CURRENCY_FOREIGN_NEUTRAL = 50.0

#: Critères de la note /20 (libellé, règle). Source unique interface + docs.
SCORE_CRITERIA: tuple[tuple[str, str], ...] = (
    (
        "Performance vs référence",
        f"{SCORE_PERF_BASE:.0f} points + {SCORE_PERF_SLOPE:g} point(s) par point "
        "de pourcentage d'avance sur la première référence cochée (CAC 40 si "
        "aucune), borné entre 0 et 20.",
    ),
    (
        "Diversité",
        f"10 points × proportion de titres (plafond "
        f"{SCORE_DIVERSITY_TARGET_HOLDINGS}) + 10 points × proportion de "
        f"domaines (plafond {SCORE_DIVERSITY_TARGET_DOMAINS}).",
    ),
    (
        "Risque (fenêtre)",
        f"Moyenne de deux barèmes : volatilité annualisée "
        f"({SCORE_RISK_VOL_BEST:g} % → 20 points, {SCORE_RISK_VOL_WORST:g} % → 0) "
        f"et drawdown maximal ({SCORE_RISK_DD_BEST:g} % → 20 points, "
        f"{SCORE_RISK_DD_WORST:g} % → 0).",
    ),
    (
        "Concentration",
        f"Poids du plus gros titre : ≤ {SCORE_CONCENTRATION_BEST:g} % → 20 "
        f"points, ≥ {SCORE_CONCENTRATION_WORST:g} % → 0 point (linéaire).",
    ),
    (
        "Devises",
        f"Part de la valeur en euros : 100 % → 20 points, "
        f"{SCORE_CURRENCY_FOREIGN_NEUTRAL:g} % ou moins → 0 point.",
    ),
)

SCORE_CRITERION_NAMES: tuple[str, ...] = tuple(name for name, _ in SCORE_CRITERIA)


@dataclass(frozen=True)
class ScoreItem:
    """Un critère de la note /20 : score (0–20) ou N/A, avec explication."""

    name: str
    score: float | None
    detail: str


@dataclass(frozen=True)
class PortfolioScore:
    """Note globale /20 = moyenne des critères disponibles."""

    items: tuple[ScoreItem, ...]

    @property
    def overall(self) -> float | None:
        available = [item.score for item in self.items if item.score is not None]
        if not available:
            return None
        return sum(available) / len(available)


def _score_linear(value: float, best: float, worst: float) -> float:
    """Barème linéaire : ``best`` → 20 points, ``worst`` → 0 point (borné)."""
    if worst <= best:
        return 20.0
    ratio = (worst - value) / (worst - best)
    return max(0.0, min(1.0, ratio)) * 20.0


def _max_drawdown(values: pd.Series) -> float:
    """Drawdown maximal en % d'une série de valeurs (0 si aucun)."""
    if values.empty:
        return 0.0
    peak = values.cummax()
    drawdown = values / peak - 1.0
    return float(-drawdown.min() * 100.0)


def _score_performance(
    change: float | None,
    reference_name: str | None,
    reference_change: float | None,
) -> ScoreItem:
    name = "Performance vs référence"
    if change is None:
        return ScoreItem(name, None, "Historique du portefeuille insuffisant.")
    if reference_name is None or reference_change is None:
        return ScoreItem(name, None, "Aucune référence exploitable.")
    gap = change - reference_change
    score = max(0.0, min(20.0, SCORE_PERF_BASE + SCORE_PERF_SLOPE * gap))
    detail = (
        f"{change:+.1f} % sur la période, {reference_name} "
        f"{reference_change:+.1f} % (écart {gap:+.1f} pp)"
    )
    return ScoreItem(name, score, detail)


def _score_diversity(rows: list[pf.HoldingValuation]) -> ScoreItem:
    name = "Diversité"
    if not rows:
        return ScoreItem(name, None, "Portefeuille vide.")
    symbols = {row.holding.symbol for row in rows if row.holding.symbol}
    domains = {
        allocation.classify(
            row.holding.symbol, row.holding.name, row.holding.isin, row.holding.domain
        )
        for row in rows
    }
    score = 10.0 * min(
        1.0, len(symbols) / SCORE_DIVERSITY_TARGET_HOLDINGS
    ) + 10.0 * min(1.0, len(domains) / SCORE_DIVERSITY_TARGET_DOMAINS)
    detail = f"{len(symbols)} titre(s) réparti(s) sur {len(domains)} domaine(s)."
    return ScoreItem(name, score, detail)


def _score_risk(curve: pd.Series | None) -> ScoreItem:
    name = "Risque (fenêtre)"
    if curve is None:
        return ScoreItem(name, None, "Historique du portefeuille insuffisant.")
    values = curve.dropna()
    if len(values) < SCORE_RISK_MIN_POINTS:
        return ScoreItem(
            name,
            None,
            f"Fenêtre trop courte ({len(values)} points) pour mesurer le risque.",
        )
    returns = values.pct_change().dropna()
    volatility = float(returns.std(ddof=1)) * math.sqrt(252) * 100.0
    drawdown = _max_drawdown(values)
    score = (
        _score_linear(volatility, SCORE_RISK_VOL_BEST, SCORE_RISK_VOL_WORST)
        + _score_linear(drawdown, SCORE_RISK_DD_BEST, SCORE_RISK_DD_WORST)
    ) / 2.0
    detail = f"Volatilité annualisée {volatility:.1f} %, drawdown max {drawdown:.1f} %."
    return ScoreItem(name, score, detail)


def _score_concentration(rows: list[pf.HoldingValuation]) -> ScoreItem:
    name = "Concentration"
    total = sum(row.value or 0.0 for row in rows)
    if not total:
        return ScoreItem(name, None, "Aucune valeur à analyser.")
    by_symbol: dict[str, float] = {}
    for row in rows:
        symbol = row.holding.symbol.strip().upper() if row.holding.symbol else None
        if symbol:
            by_symbol[symbol] = by_symbol.get(symbol, 0.0) + (row.value or 0.0)
    if not by_symbol:
        return ScoreItem(name, None, "Aucun titre avec un ticker.")
    largest = max(by_symbol.values()) / total * 100.0
    score = _score_linear(largest, SCORE_CONCENTRATION_BEST, SCORE_CONCENTRATION_WORST)
    return ScoreItem(name, score, f"Plus gros titre : {largest:.0f} % de la valeur.")


def _score_currency(rows: list[pf.HoldingValuation]) -> ScoreItem:
    name = "Devises"
    total = sum(row.value or 0.0 for row in rows)
    if not total:
        return ScoreItem(name, None, "Aucune valeur à analyser.")
    foreign = sum(
        row.value or 0.0
        for row in rows
        if _currency_code(row.currency) not in ("", pf.BASE_CURRENCY)
    )
    foreign_share = foreign / total * 100.0
    score = 20.0 * max(0.0, 1.0 - foreign_share / SCORE_CURRENCY_FOREIGN_NEUTRAL)
    detail = (
        "100 % en euros."
        if not foreign_share
        else f"{foreign_share:.0f} % de la valeur en devises."
    )
    return ScoreItem(name, score, detail)


def score_portfolio(
    rows: list[pf.HoldingValuation],
    curve: pd.Series | None,
    reference_name: str | None,
    reference_change: float | None,
) -> PortfolioScore:
    """Note /20 d'un portefeuille sur la fenêtre de sa courbe reconstruite.

    ``curve`` est la série de valeur du portefeuille (indexée par date) ;
    ``reference_change`` la variation (%) de la première référence cochée sur
    la même fenêtre (``reference_name`` ``None`` si aucune n'est exploitable).
    """
    change = curve_return(curve) if curve is not None else None
    items = (
        _score_performance(change, reference_name, reference_change),
        _score_diversity(rows),
        _score_risk(curve),
        _score_concentration(rows),
        _score_currency(rows),
    )
    return PortfolioScore(items)
