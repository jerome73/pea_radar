"""Fournisseur de secours Finnhub (cours, fondamentaux, news, recherche)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from . import config, http
from .base import (
    AuthError,
    Capability,
    CapabilityUnsupportedError,
    ProviderUnavailableError,
)
from .types import (
    NewsArticle,
    Quote,
    SearchResult,
    clean_text,
    finite_float,
    guess_currency,
    normalise_symbol,
    parse_timestamp,
    safe_url,
)

NAME = "finnhub"
BASE_URL = "https://finnhub.io/api/v1"
CAPABILITIES = frozenset(
    {Capability.QUOTE, Capability.FUNDAMENTALS, Capability.NEWS, Capability.SEARCH}
)
CACHEABLE = True
DAILY_LIMIT = 800


def fetch(capability: Capability, symbol: str, params: dict[str, Any]) -> Any:
    """Appelle l'API Finnhub et renvoie la charge JSON brute."""
    if capability not in CAPABILITIES:
        raise CapabilityUnsupportedError(NAME, capability.value)
    token = _token()

    if capability is Capability.QUOTE:
        return _get("/quote", {"symbol": normalise_symbol(symbol), "token": token})
    if capability is Capability.FUNDAMENTALS:
        return _get(
            "/stock/metric",
            {"symbol": normalise_symbol(symbol), "metric": "all", "token": token},
        )
    if capability is Capability.NEWS:
        today = datetime.now(timezone.utc).date()
        days = int(params.get("days", 7))
        return _get(
            "/company-news",
            {
                "symbol": normalise_symbol(symbol),
                "from": (today - timedelta(days=days)).isoformat(),
                "to": today.isoformat(),
                "token": token,
            },
        )
    return _get("/search", {"q": symbol.strip(), "token": token})


def _get(path: str, params: dict[str, Any]) -> Any:
    payload = http.get_json(NAME, f"{BASE_URL}{path}", params)
    _raise_if_error(payload)
    return payload


def parse(
    capability: Capability, payload: Any, symbol: str, params: dict[str, Any]
) -> Any:
    """Normalise la réponse Finnhub vers les types du projet."""
    if capability is Capability.QUOTE:
        return _parse_quote(payload, symbol)
    if capability is Capability.FUNDAMENTALS:
        return _parse_fundamentals(payload)
    if capability is Capability.NEWS:
        return _parse_news(payload, int(params.get("count", 10)))
    if capability is Capability.SEARCH:
        return _parse_search(payload, int(params.get("max_results", 10)))
    return None


def _token() -> str:
    key = config.api_key(NAME)
    if not key:
        raise AuthError(NAME, "clé absente")
    return key


def _parse_quote(payload: Any, symbol: str) -> Quote | None:
    if not isinstance(payload, dict):
        return None
    price = finite_float(payload.get("c"))
    if not price or price <= 0:
        return None
    return Quote(
        symbol=normalise_symbol(symbol),
        price=price,
        previous_close=finite_float(payload.get("pc")),
        currency=guess_currency(symbol),
        market_time=parse_timestamp(payload.get("t")),
    )


def _parse_fundamentals(payload: Any) -> dict[str, float]:
    metric = payload.get("metric") if isinstance(payload, dict) else None
    if not isinstance(metric, dict):
        return {}

    values: dict[str, float] = {}

    def put(key: str, *sources: str, factor: float = 1.0) -> None:
        for source in sources:
            value = finite_float(_as_number(metric.get(source)))
            if value is not None:
                values[key] = value * factor
                return

    put("earningsQuarterlyGrowth", "epsGrowthQuarterlyYoy", factor=0.01)
    put("earningsGrowth", "epsGrowthTTMYoy", factor=0.01)
    put(
        "revenueGrowth", "revenueGrowthTTMYoy", "revenueGrowthQuarterlyYoy", factor=0.01
    )
    put("returnOnEquity", "roeTTM", "roeRfy", factor=0.01)
    put("profitMargins", "netProfitMarginTTM", "netProfitMarginRfy", factor=0.01)
    put(
        "debtToEquity",
        "totalDebt/totalEquityQuarterly",
        "totalDebt/totalEquityAnnual",
    )
    put("currentRatio", "currentRatioQuarterly", "currentRatioAnnual")
    put("forwardPE", "forwardPE", "peForward")
    put("freeCashflow", "freeCashFlowTTM", "freeCashFlowAnnual")
    return values


def _as_number(value: Any) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value.replace(",", ""))
        except ValueError:
            return None
    return None


def _parse_news(payload: Any, count: int) -> list[NewsArticle]:
    if not isinstance(payload, list):
        return []
    articles: list[NewsArticle] = []
    for item in payload:
        if not isinstance(item, dict):
            continue
        title = clean_text(item.get("headline"))
        if not title:
            continue
        articles.append(
            NewsArticle(
                title=title,
                url=safe_url(item.get("url")),
                publisher=clean_text(item.get("source")),
                published_at=parse_timestamp(item.get("datetime")),
                summary=clean_text(item.get("summary")),
                thumbnail_url=safe_url(item.get("image")),
            )
        )
    oldest = datetime.min.replace(tzinfo=timezone.utc)
    articles.sort(key=lambda a: a.published_at or oldest, reverse=True)
    return articles[:count]


def _parse_search(payload: Any, max_results: int) -> list[SearchResult]:
    if not isinstance(payload, dict):
        return []
    accepted = {"Common Stock", "ETP", "ETF", "ADR"}
    results: list[SearchResult] = []
    seen: set[str] = set()
    for item in payload.get("result") or []:
        if not isinstance(item, dict):
            continue
        symbol = clean_text(item.get("displaySymbol")) or clean_text(item.get("symbol"))
        kind = clean_text(item.get("type"))
        if not symbol or symbol in seen or (kind and kind not in accepted):
            continue
        seen.add(symbol)
        results.append(
            SearchResult(
                symbol=symbol,
                name=clean_text(item.get("description")) or symbol,
                exchange=clean_text(item.get("exchange")),
                type_label="ETF" if kind in {"ETP", "ETF"} else "Action",
            )
        )
        if len(results) >= max_results:
            break
    return results


def _raise_if_error(payload: Any) -> None:
    """Finnhub signale parfois une clé invalide dans un corps HTTP 200."""
    if isinstance(payload, dict) and payload.get("error"):
        raise ProviderUnavailableError(NAME, str(payload["error"]))
