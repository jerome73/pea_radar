"""Accès aux données de marché : façade stable pour l'interface.

Les appels réseau sont délégués à :mod:`market_screener.providers.registry`,
qui essaie ``yfinance`` puis, en cas d'échec, les fournisseurs freemium
configurés. Les fonctions historiques restent disponibles et renvoient la
valeur seule (sans la provenance) ; les variantes ``*_sourced`` exposent la
source et l'heure de récupération.
"""

from __future__ import annotations

from datetime import datetime, timezone

import pandas as pd

from market_screener.providers import registry
from market_screener.providers import yfinance as yf_provider
from market_screener.providers.base import Capability, Sourced
from market_screener.providers.types import (
    FUNDAMENTAL_KEYS,
    MARKET_STATES,
    MAX_NEWS_COUNT,
    MAX_SEARCH_RESULTS,
    SEARCHABLE_TYPES,
    NewsArticle,
    Quote,
    SearchResult,
    normalise_symbol,
    simplify_company_name,
)


class NewsUnavailableError(RuntimeError):
    """Levée quand les news ne peuvent pas être récupérées."""


class FundamentalsUnavailableError(RuntimeError):
    """Levée quand les données fondamentales ne peuvent pas être récupérées."""


class SearchUnavailableError(RuntimeError):
    """Levée quand la recherche de tickers échoue."""


class QuoteUnavailableError(RuntimeError):
    """Levée quand le cours en direct ne peut pas être récupéré."""


class HistoryUnavailableError(RuntimeError):
    """Levée quand l'historique de cotation ne peut pas être récupéré."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _normalise_ticker(ticker: str) -> str:
    return normalise_symbol(ticker)


def fetch_history_sourced(ticker: str, period: str = "1mo") -> Sourced[pd.DataFrame]:
    """Historique OHLCV et provenance (``yfinance`` ou ``Twelve Data``)."""
    symbol = normalise_symbol(ticker)
    try:
        entry = registry.fetch(Capability.HISTORY, symbol, {"period": period})
    except Exception as exc:
        raise HistoryUnavailableError(str(exc)) from exc
    if not isinstance(entry.value, pd.DataFrame):
        entry = Sourced(pd.DataFrame(), entry.source, entry.fetched_at, entry.stale)
    return entry


def fetch_history(ticker: str, period: str = "1mo") -> pd.DataFrame:
    """Historique OHLCV d'un ticker sur la période demandée."""
    return fetch_history_sourced(ticker, period).value


def fetch_quote_sourced(ticker: str) -> Sourced[Quote | None]:
    """Cours actuel et provenance ; ``value`` vaut ``None`` sans prix."""
    symbol = normalise_symbol(ticker)
    try:
        return registry.fetch(Capability.QUOTE, symbol)
    except Exception as exc:
        raise QuoteUnavailableError(str(exc)) from exc


def fetch_quote(ticker: str) -> Quote | None:
    """Cours actuel et variation du jour, ``None`` si aucun prix."""
    return fetch_quote_sourced(ticker).value


def fetch_fundamentals_sourced(ticker: str) -> Sourced[dict[str, float]]:
    """Ratios fondamentaux et provenance (``yfinance`` éventuellement complété)."""
    symbol = normalise_symbol(ticker)
    try:
        entry = registry.fetch(Capability.FUNDAMENTALS, symbol)
    except Exception as exc:
        raise FundamentalsUnavailableError(str(exc)) from exc
    if not isinstance(entry.value, dict):
        entry = Sourced({}, entry.source, entry.fetched_at, entry.stale)
    return entry


def fetch_fundamentals(ticker: str) -> dict[str, float]:
    """Sous-ensemble de ratios fondamentaux ; ``{}`` si indisponible."""
    return fetch_fundamentals_sourced(ticker).value


def fetch_news_sourced(ticker: str, count: int = 10) -> Sourced[list[NewsArticle]]:
    """Dernières news et provenance (``yfinance`` ou ``Finnhub``)."""
    symbol = normalise_symbol(ticker)
    if not 1 <= count <= MAX_NEWS_COUNT:
        raise ValueError(f"count doit être compris entre 1 et {MAX_NEWS_COUNT}.")
    try:
        entry = registry.fetch(Capability.NEWS, symbol, {"count": count, "days": 14})
    except Exception as exc:
        raise NewsUnavailableError(str(exc)) from exc
    if not isinstance(entry.value, list):
        entry = Sourced([], entry.source, entry.fetched_at, entry.stale)
    return entry


def fetch_news(ticker: str, count: int = 10) -> list[NewsArticle]:
    """Dernières news, les plus récentes d'abord."""
    return fetch_news_sourced(ticker, count).value


def search_tickers_sourced(
    query: str, max_results: int = MAX_SEARCH_RESULTS
) -> Sourced[list[SearchResult]]:
    """Recherche de tickers et provenance."""
    query = query.strip()
    if not query:
        return Sourced([], "local", _now())
    try:
        entry = registry.fetch(Capability.SEARCH, query, {"max_results": max_results})
    except Exception as exc:
        raise SearchUnavailableError(str(exc)) from exc
    if not isinstance(entry.value, list):
        entry = Sourced([], entry.source, entry.fetched_at, entry.stale)
    return entry


def search_tickers(
    query: str, max_results: int = MAX_SEARCH_RESULTS
) -> list[SearchResult]:
    """Recherche des tickers à partir d'un nom d'entreprise (ou d'un ticker)."""
    return search_tickers_sourced(query, max_results).value


def fetch_fx_sourced(currency: str) -> Sourced[float] | None:
    """Taux ``currency`` → EUR et provenance ; ``None`` si indisponible."""
    code = "GBP" if currency in ("GBp", "GBX") else currency.upper()
    if code == "EUR":
        return Sourced(1.0, "fixe", _now())
    try:
        entry = registry.fetch(Capability.FX, code)
    except Exception:
        return None
    if not isinstance(entry.value, (int, float)) or entry.value <= 0:
        return None
    return Sourced(float(entry.value), entry.source, entry.fetched_at, entry.stale)


def fetch_fx(currency: str) -> float | None:
    entry = fetch_fx_sourced(currency)
    return entry.value if entry else None


def fetch_quotes_sourced(
    symbols: tuple[str, ...] | list[str],
) -> Sourced[dict[str, Quote | None]]:
    """Cours de plusieurs tickers en un seul appel groupé quand c'est possible."""
    cleaned = tuple(dict.fromkeys(normalise_symbol(s) for s in symbols if s))
    if not cleaned:
        return Sourced({}, "local", _now())

    try:
        quotes = _bulk_quotes(cleaned)
    except Exception:
        return _quotes_one_by_one(cleaned)

    values: dict[str, Quote | None] = {symbol: quotes.get(symbol) for symbol in cleaned}
    if not any(value is not None for value in values.values()):
        return _quotes_one_by_one(cleaned)
    return Sourced(values, "yfinance", _now())


def fetch_quotes(symbols: tuple[str, ...] | list[str]) -> dict[str, Quote | None]:
    return fetch_quotes_sourced(symbols).value


def _quotes_one_by_one(
    symbols: tuple[str, ...],
) -> Sourced[dict[str, Quote | None]]:
    """Repli ticker par ticker (la chaîne de secours et le budget s'appliquent)."""
    values: dict[str, Quote | None] = {}
    sources: set[str] = set()
    for symbol in symbols:
        try:
            entry = fetch_quote_sourced(symbol)
        except QuoteUnavailableError:
            values[symbol] = None
            continue
        values[symbol] = entry.value
        sources.add(entry.source)
    label = " + ".join(sorted(sources)) if sources else "indisponible"
    return Sourced(values, label, _now())


def _bulk_quotes(symbols: tuple[str, ...]) -> dict[str, Quote | None]:
    """Un seul téléchargement Yahoo pour tous les tickers demandés."""
    return yf_provider.bulk_quotes(symbols)


__all__ = [
    "FUNDAMENTAL_KEYS",
    "MAX_NEWS_COUNT",
    "MAX_SEARCH_RESULTS",
    "MARKET_STATES",
    "SEARCHABLE_TYPES",
    "FundamentalsUnavailableError",
    "HistoryUnavailableError",
    "NewsArticle",
    "NewsUnavailableError",
    "Quote",
    "QuoteUnavailableError",
    "SearchResult",
    "SearchUnavailableError",
    "Sourced",
    "fetch_fundamentals",
    "fetch_fundamentals_sourced",
    "fetch_fx",
    "fetch_fx_sourced",
    "fetch_history",
    "fetch_history_sourced",
    "fetch_news",
    "fetch_news_sourced",
    "fetch_quote",
    "fetch_quote_sourced",
    "fetch_quotes",
    "fetch_quotes_sourced",
    "search_tickers",
    "search_tickers_sourced",
    "simplify_company_name",
]
