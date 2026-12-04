"""Outils exposés au LLM : le portefeuille, la note, les références et les titres.

Chaque outil est de la logique pure de l'application : le modèle ne connaît
aucun chiffre par lui-même, il n'interprète que les résultats renvoyés ici.
Tous les résultats sont sérialisables en JSON (les valeurs numpy et NaN sont
converties) et les erreurs renvoyées au modèle sous forme ``{"erreur": …}``.

Ajouter un outil = une entrée dans :data:`TOOLS` (fonction, description,
schéma de paramètres) ; la boucle d'agent et la vue ne changent pas.
"""

from __future__ import annotations

import math
from dataclasses import replace
from typing import Any

import numpy as np
import pandas as pd

from market_screener import performance_view as perf_view
from market_screener import portfolio as pf
from market_screener import portfolio_store as store
from market_screener import universe as universe_mod
from market_screener.data import fetch_fundamentals, fetch_news
from market_screener.performance import (
    BENCHMARK_BY_NAME,
    EVOLUTION_PERIODS,
    curve_return,
    score_portfolio,
)
from market_screener.portfolio_view import compute, load_fx, load_history, load_quotes

#: Périodes valides (codes Yahoo), défaut « 1 an ».
_PERIOD_CODES = tuple(code for _, code in EVOLUTION_PERIODS)
DEFAULT_PERIOD = "1y"

#: Références comparées par ``get_benchmarks`` (libellés du catalogue).
BENCHMARK_TOOL_SET = (
    "CAC 40",
    "ETF S&P 500 (PEA)",
    "MSCI World (ETF)",
    "Or (ETF GLD)",
    "Bitcoin (BTC)",
)


def _valid_period(value: Any) -> str:
    code = str(value or "").strip()
    return code if code in _PERIOD_CODES else DEFAULT_PERIOD


def _round(value: Any) -> float | None:
    if value is None:
        return None
    number = float(value)
    if math.isnan(number):
        return None
    return round(number, 2)


def _pct(value: Any) -> float | None:
    """Fraction (0,15) → pourcentage arrondi (15,0) ; None si absente."""
    if value is None:
        return None
    return _round(float(value) * 100.0)


def _clean(value: Any) -> str | None:
    """Cellule pandas → texte, ``None`` si vide."""
    if value is None:
        return None
    if isinstance(value, float) and math.isnan(value):
        return None
    text = str(value).strip()
    return text or None


def _to_float(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(number):
        return None
    return number


def _jsonable(value: Any) -> Any:
    """Valeur sérialisable en JSON : le modèle doit lire les résultats."""
    if value is None or isinstance(value, (str, bool)):
        return value
    if isinstance(value, np.integer):
        return int(value)
    if isinstance(value, np.floating):
        value = float(value)
    if isinstance(value, np.bool_):
        return bool(value)
    if isinstance(value, float) and math.isnan(value):
        return None
    if isinstance(value, (int, float)):
        return value
    if isinstance(value, pd.DataFrame):
        return _jsonable(value.to_dict(orient="records"))
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_jsonable(item) for item in value]
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value)


# --- Outils ---------------------------------------------------------------------


def tool_get_portfolio() -> dict[str, Any]:
    """Valorisation du portefeuille actif (en euros)."""
    portfolio = store.active()
    rows, summary = compute(list(portfolio.holdings), portfolio.cash)
    lines = [
        {
            "titre": row.holding.name or row.holding.symbol or "?",
            "symbole": row.holding.symbol,
            "isin": row.holding.isin,
            "quantité": row.holding.quantity,
            "devise": row.currency,
            "cours": _round(row.price),
            "valeur_eur": _round(row.value),
            "poids_pct": _pct(row.weight),
            "plus_value_eur": _round(row.gain),
            "plus_value_pct": _pct(row.gain_percent),
        }
        for row in rows
    ]
    return {
        "portefeuille": portfolio.name,
        "nombre_de_lignes": summary.holdings_count,
        "lignes_valorisees": summary.priced_count,
        "valeur_titres_eur": _round(summary.holdings_value),
        "especes_eur": _round(summary.cash),
        "valeur_totale_eur": _round(summary.total_value),
        "titres": lines,
    }


def _score_reference(period: str) -> tuple[str | None, float | None]:
    """Première référence exploitable pour la note /20 (défaut : CAC 40)."""
    names = ("CAC 40", "ETF S&P 500 (PEA)", "MSCI World (ETF)")
    symbols = tuple(BENCHMARK_BY_NAME[name] for name in names)
    histories = load_history(symbols, period)
    for name in names:
        frame = perf_view._reference_frame(histories.get(BENCHMARK_BY_NAME[name]))
        if frame is not None:
            return name, curve_return(frame["Close"])
    return None, None


def _buy_price_eur(symbol: str) -> float | None:
    """Cours actuel d'un titre converti en euros (titre non détenu).

    Utilise le prix de valorisation (clôture officielle une fois le marché
    fermé) comme le reste de l'application.
    """
    try:
        quotes = load_quotes((symbol,)).value
    except Exception:
        return None
    quote = quotes.get(symbol)
    if quote is None or not quote.valuation_price:
        return None
    if quote.currency and quote.currency.upper() != pf.BASE_CURRENCY:
        try:
            rates = load_fx((quote.currency,)).value
        except Exception:
            return None
        converted = pf.to_eur(quote.valuation_price, quote.currency, rates)
        if converted is None:
            return None
        return converted
    return float(quote.valuation_price)


def _score_of(holdings: list[pf.Holding], cash: float, period: str) -> float | None:
    """Note /20 d'un portefeuille donné sur la période (None si indisponible)."""
    rows, _ = compute(holdings, cash)
    curve, _excluded = perf_view._portfolio_curve(rows, period)
    reference_name, reference_change = _score_reference(period)
    score = score_portfolio(rows, curve, reference_name, reference_change)
    return _round(score.overall)


def tool_get_score(period: str = DEFAULT_PERIOD) -> dict[str, Any]:
    """Note /20 du portefeuille actif, par critère, sur la période."""
    period = _valid_period(period)
    portfolio = store.active()
    rows, _ = compute(list(portfolio.holdings), portfolio.cash)
    curve, _excluded = perf_view._portfolio_curve(rows, period)
    reference_name, reference_change = _score_reference(period)
    score = score_portfolio(rows, curve, reference_name, reference_change)
    return {
        "portefeuille": portfolio.name,
        "periode": period,
        "note_sur_20": _round(score.overall),
        "reference": reference_name,
        "variation_reference_pct": _round(reference_change),
        "criteres": [
            {
                "critere": item.name,
                "score": _round(item.score),
                "detail": item.detail,
            }
            for item in score.items
        ],
    }


def tool_get_benchmarks(period: str = DEFAULT_PERIOD) -> dict[str, Any]:
    """Variation de période des références fixes (indices, ETFs, or, crypto)."""
    period = _valid_period(period)
    symbols = tuple(BENCHMARK_BY_NAME[name] for name in BENCHMARK_TOOL_SET)
    histories = load_history(symbols, period)
    references = []
    for name in BENCHMARK_TOOL_SET:
        frame = perf_view._reference_frame(histories.get(BENCHMARK_BY_NAME[name]))
        references.append(
            {
                "reference": name,
                "symbole": BENCHMARK_BY_NAME[name],
                "variation_pct": _round(
                    curve_return(frame["Close"]) if frame is not None else None
                ),
            }
        )
    return {"periode": period, "references": references}


def tool_get_fundamentals(symbol: str) -> dict[str, Any]:
    """Chiffres clés d'un titre (cours, valorisation, rentabilité, dette…)."""
    symbol = str(symbol or "").strip()
    if not symbol:
        return {"erreur": "Paramètre « symbol » manquant."}
    try:
        fundamentals = fetch_fundamentals(symbol)
    except Exception as exc:  # le fournisseur a échoué : le modèle s'adapte
        return {"erreur": f"Fondamentaux indisponibles pour {symbol} : {exc}"}
    return {
        "symbole": symbol,
        "valeurs": _jsonable(fundamentals),
        "note": (
            "clés en anglais : currentPrice, forwardPE, returnOnEquity, "
            "profitMargins, debtToEquity, freeCashflow, earningsGrowth, "
            "revenueGrowth, recommendationMean, targetMeanPrice, "
            "numberOfAnalystOpinions…"
        ),
    }


def tool_get_news(symbol: str, count: int = 5) -> dict[str, Any]:
    """Dernières actualités d'un titre (titre, source, date, lien)."""
    symbol = str(symbol or "").strip()
    if not symbol:
        return {"erreur": "Paramètre « symbol » manquant."}
    try:
        count = int(count)
    except (TypeError, ValueError):
        count = 5
    count = max(1, min(count, 10))
    try:
        articles = fetch_news(symbol, count)
    except Exception as exc:  # le fournisseur a échoué : le modèle s'adapte
        return {"erreur": f"Actualités indisponibles pour {symbol} : {exc}"}
    items = [
        {
            "titre": article.title,
            "source": article.publisher,
            "date": (
                article.published_at.date().isoformat()
                if article.published_at
                else None
            ),
            "url": article.url,
        }
        for article in articles
    ]
    return {"symbole": symbol, "articles": items}


def tool_get_universe_rank(symbol: str) -> dict[str, Any]:
    """Place d'un titre dans l'univers PEA éligible (secteur, pays, thème…)."""
    symbol = str(symbol or "").strip()
    if not symbol:
        return {"erreur": "Paramètre « symbol » manquant."}
    frame = universe_mod.load_universe()
    if frame is None:
        return {
            "erreur": (
                "L'univers PEA n'est pas encore construit : passez par la "
                "section « 📡 Univers PEA » puis « 🔄 Actualiser l'univers »."
            )
        }
    needle = symbol.upper()
    match = frame[frame["ticker_yf"].astype(str).str.upper() == needle]
    if match.empty:
        return {
            "titre": symbol,
            "dans_l_univers": False,
            "taille_de_l_univers": int(len(frame)),
        }
    row = match.iloc[0]
    sector = _clean(row.get("sector"))
    same_sector = 0
    if sector:
        same_sector = int(
            (
                (frame["sector"].astype(str).str.upper() == sector.upper())
                & (frame["status"] == "ACTIVE")
            ).sum()
        )
    return {
        "titre": str(row["name"]),
        "symbole": str(row["ticker_yf"]),
        "dans_l_univers": True,
        "pays": _clean(row.get("country")),
        "bourse": _clean(row.get("exchange")),
        "secteur": sector,
        "theme": _clean(row.get("theme")),
        "titres_meme_secteur": same_sector,
        "taille_de_l_univers": int(len(frame)),
    }


def tool_simulate_trade(
    sells: list[dict[str, Any]] | None = None,
    buys: list[dict[str, Any]] | None = None,
    period: str = DEFAULT_PERIOD,
) -> dict[str, Any]:
    """Simule un arbitrage sans l'exécuter : valeur et note /20 avant/après.

    Ventes : réduction de la quantité (suppression si épuisée). Achats : au
    cours actuel converti en euros, PRU pondéré (``merge_holding``), espèces
    débitées.
    """
    period = _valid_period(period)
    portfolio = store.active()
    holdings = list(portfolio.holdings)
    cash = float(portfolio.cash or 0.0)
    before_rows, before_summary = compute(holdings, cash)
    prices = {
        (row.holding.symbol or "").upper(): row
        for row in before_rows
        if row.holding.symbol
    }
    operations: list[str] = []
    errors: list[str] = []

    for item in sells or []:
        if not isinstance(item, dict):
            errors.append("vente invalide (attendu : symbole + quantité)")
            continue
        symbol = str(item.get("symbol") or "").strip()
        if not symbol:
            errors.append("vente sans symbole")
            continue
        quantity = _to_float(item.get("quantity"))
        if quantity is None or quantity < 0:
            errors.append(f"vente de {symbol} sans quantité exploitable")
            continue
        found = next(
            (h for h in holdings if (h.symbol or "").upper() == symbol.upper()),
            None,
        )
        if found is None:
            errors.append(f"{symbol} n'est pas dans le portefeuille")
            continue
        remaining = found.quantity - quantity
        if remaining <= 0:
            holdings = [h for h in holdings if h is not found]
            operations.append(
                f"vente intégrale de {found.name or symbol} ({found.quantity})"
            )
        else:
            holdings = [
                replace(h, quantity=remaining) if h is found else h for h in holdings
            ]
            operations.append(f"vente de {quantity} {found.name or symbol}")

    for item in buys or []:
        if not isinstance(item, dict):
            errors.append("achat invalide (attendu : symbole + montant en euros)")
            continue
        symbol = str(item.get("symbol") or "").strip()
        if not symbol:
            errors.append("achat sans symbole")
            continue
        amount = _to_float(item.get("amount_eur"))
        if amount is None or amount <= 0:
            errors.append(f"achat de {symbol} sans montant en euros")
            continue
        row = prices.get(symbol.upper())
        if row is not None and row.value is not None and row.holding.quantity:
            price_eur = row.value / row.holding.quantity
            name = row.holding.name or symbol
        else:
            price_eur = _buy_price_eur(symbol)
            candidate = universe_mod.find_in_db(symbol)
            name = candidate.name if candidate is not None else symbol
        if price_eur is None:
            errors.append(f"{symbol} : cours indisponible, achat ignoré")
            continue
        quantity = round(amount / price_eur, 4)
        addition = pf.Holding(
            name=name,
            quantity=quantity,
            symbol=symbol,
            unit_cost=price_eur,
        )
        holdings = list(pf.merge_holding(holdings, addition))
        cash -= amount
        operations.append(f"achat de {quantity} {symbol} pour {amount:.0f} €")

    after_rows, after_summary = compute(tuple(holdings), cash)
    return {
        "periode": period,
        "operations": operations,
        "erreurs": errors,
        "avant": {
            "valeur_totale_eur": _round(before_summary.total_value),
            "especes_eur": _round(before_summary.cash),
            "note_sur_20": _score_of(list(portfolio.holdings), portfolio.cash, period),
        },
        "apres": {
            "valeur_totale_eur": _round(after_summary.total_value),
            "especes_eur": _round(after_summary.cash),
            "note_sur_20": _score_of(holdings, cash, period),
        },
    }


# --- Registry -------------------------------------------------------------------

_PERIOD_ENUM = {
    "type": "string",
    "enum": list(_PERIOD_CODES),
    "description": "Période : 1d, 5d, 1mo, 6mo, 1y (défaut), 5y",
}

_SYMBOL = {"type": "string", "description": "Ticker Yahoo (ex. MC.PA, IWDA.L)"}


def _tool(
    function: Any,
    label: str,
    description: str,
    properties: dict[str, Any],
    required: tuple[str, ...] = (),
) -> dict[str, Any]:
    parameters: dict[str, Any] = {
        "type": "object",
        "properties": properties,
    }
    if required:
        parameters["required"] = list(required)
    return {
        "function": function,
        "label": label,
        "description": description,
        "parameters": parameters,
    }


TOOLS: dict[str, dict[str, Any]] = {
    "get_portfolio": _tool(
        tool_get_portfolio,
        "💼 Portefeuille",
        "Valorisation actuelle du portefeuille actif : chaque ligne (quantité, "
        "cours, valeur en euros, poids, plus-value), espèces et valeur totale. "
        "À appeler avant toute question sur la composition du portefeuille.",
        {},
    ),
    "get_score": _tool(
        tool_get_score,
        "🎯 Note /20",
        "Note /20 du portefeuille actif (performance, concentration, devises, "
        "drawdown…), par critère, comparée à une référence de marché.",
        {"period": _PERIOD_ENUM},
    ),
    "get_benchmarks": _tool(
        tool_get_benchmarks,
        "📈 Références",
        "Variation de période des références de marché : CAC 40, S&P 500 (PEA), "
        "MSCI World, or et Bitcoin.",
        {"period": _PERIOD_ENUM},
    ),
    "get_fundamentals": _tool(
        tool_get_fundamentals,
        "🔬 Fondamentaux",
        "Chiffres clés d'un titre : cours, valorisation, rentabilité, dettes, "
        "croissance (valeurs brutes en devise de cotation).",
        {"symbol": _SYMBOL},
        required=("symbol",),
    ),
    "get_news": _tool(
        tool_get_news,
        "📰 Actualités",
        "Dernières actualités d'un titre (titre, source, date, lien).",
        {
            "symbol": _SYMBOL,
            "count": {
                "type": "integer",
                "description": "Nombre d'articles (1 à 10, défaut 5)",
            },
        },
        required=("symbol",),
    ),
    "get_universe_rank": _tool(
        tool_get_universe_rank,
        "🌍 Univers PEA",
        "Place d'un titre dans l'univers PEA éligible : pays, bourse, secteur, "
        "thème et nombre de titres du même secteur.",
        {"symbol": _SYMBOL},
        required=("symbol",),
    ),
    "simulate_trade": _tool(
        tool_simulate_trade,
        "⚖️ Simulation d'arbitrage",
        "Simule un arbitrage (ventes et achats en euros) sans l'exécuter : "
        "valeur totale et note /20 avant et après. Les achats sont au cours "
        "actuel converti, PRU pondéré ; les espèces sont débitées.",
        {
            "sells": {
                "type": "array",
                "description": "Ventes : symbole + quantité à vendre",
                "items": {
                    "type": "object",
                    "properties": {
                        "symbol": _SYMBOL,
                        "quantity": {"type": "number"},
                    },
                    "required": ["symbol", "quantity"],
                },
            },
            "buys": {
                "type": "array",
                "description": "Achats : symbole + montant en euros à investir",
                "items": {
                    "type": "object",
                    "properties": {
                        "symbol": _SYMBOL,
                        "amount_eur": {"type": "number"},
                    },
                    "required": ["symbol", "amount_eur"],
                },
            },
            "period": _PERIOD_ENUM,
        },
    ),
}


def declarations() -> list[dict[str, Any]]:
    """Déclarations d'outils pour le modèle (functionDeclarations Gemini)."""
    return [
        {
            "name": name,
            "description": entry["description"],
            "parameters": entry["parameters"],
        }
        for name, entry in TOOLS.items()
    ]


def tool_label(name: str, arguments: dict[str, Any]) -> str:
    """Marqueur court affiché dans la conversation (ex. « 📰 Actualités · MC.PA »)."""
    entry = TOOLS.get(name)
    label = str(entry["label"]) if entry is not None else name
    suffix = " · ".join(
        str(arguments.get(key) or "").strip()
        for key in ("symbol", "period")
        if str(arguments.get(key) or "").strip()
    )
    return f"{label} · {suffix}" if suffix else label


def run_tool(name: str, arguments: dict[str, Any] | None) -> dict[str, Any]:
    """Exécute un outil sans jamais casser la conversation : les erreurs
    (inconnu, arguments, fournisseur) sont renvoyées au modèle."""
    entry = TOOLS.get(name)
    if entry is None:
        return {"erreur": f"Outil inconnu : {name}"}
    args = arguments if isinstance(arguments, dict) else {}
    try:
        result = entry["function"](**args)
    except TypeError as exc:
        return {"erreur": f"Appel invalide de {name} : {exc}"}
    except Exception as exc:  # un outil en échec doit alimenter le modèle
        return {"erreur": f"{entry['label']} a échoué : {exc}"}
    if not isinstance(result, dict):
        result = {"resultat": result}
    return _jsonable(result)
