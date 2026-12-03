"""Logique partagée de performance (sections « Portefeuille » et « Performance »).

Fonctions pures (pas de Streamlit) : reconstruction de la valeur des titres
(quantités actuelles × clôture), facettes en union, variation de période,
table d'indicateurs et graphiques Altair.
"""

from __future__ import annotations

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

#: Références de marché (libellé → symbole Yahoo), testées sur 5 ans.
EVOLUTION_BENCHMARKS: tuple[tuple[str, str], ...] = (
    ("CAC 40", "^FCHI"),
    ("S&P 500", "^GSPC"),
    ("Nasdaq Composite", "^IXIC"),
    ("Dow Jones 30", "^DJI"),
    ("DAX", "^GDAXI"),
    ("Euro Stoxx 50", "^STOXX50E"),
    ("MSCI World (ETF)", "IWDA.L"),
    ("FTSE All-World (ETF)", "VWRL.L"),
    ("ETF CAC 40 (PEA)", "CW8.PA"),
    ("ETF S&P 500 (PEA)", "PSP5.PA"),
    ("ETF Nasdaq-100 (PEA)", "PANX.PA"),
    ("ETF MSCI Emerging (PEA)", "PAEEM.PA"),
)

#: Références cochées par défaut dans la section « Performance ».
EVOLUTION_BENCHMARK_DEFAULTS = ("CAC 40", "S&P 500")


def _currency_code(currency: str | None) -> str:
    return "GBP" if currency in ("GBp", "GBX") else (currency or "").upper()


# --- Facettes (union, façon moteur de recherche) ------------------------------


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


def _evolution_stacked_chart(
    frame: pd.DataFrame,
    total: pd.Series,
    reference: pd.Series | None = None,
) -> alt.Chart:
    """Aires empilées par élément de l'union, total en ligne émeraude.

    ``frame`` : index ``Date``, une colonne par élément (le libellé colonne
    porte le poids actuel de l'élément, affiché en légende). ``reference``
    (portefeuille complet) est tracée en ligne bleue en pointillés.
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
    layers = areas + total_line
    if reference is not None and not reference.empty:
        ref_line = (
            alt.Chart(
                pd.DataFrame(
                    {
                        "Date": reference.index,
                        "Portefeuille (€)": reference.round(2).values,
                    }
                )
            )
            .encode(x=alt.X("Date:T", title=None), y=alt.Y("Portefeuille (€):Q"))
            .mark_line(color="#1e88e5", strokeWidth=2, strokeDash=[6, 3])
        )
        layers = layers + ref_line
    return layers.properties(height=280)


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
