"""Fournisseur par défaut : yfinance, sans aucune clé d'API."""

from __future__ import annotations

import math
from collections.abc import Sequence
from datetime import datetime, timezone
from typing import Any

import pandas as pd
import yfinance as yf

from .base import Capability
from .types import (
    FUNDAMENTAL_KEYS,
    MAX_NEWS_COUNT,
    MAX_SEARCH_RESULTS,
    SEARCHABLE_TYPES,
    NewsArticle,
    Quote,
    SearchResult,
    clean_text,
    dig,
    guess_currency,
    normalise_symbol,
    parse_iso_datetime,
    parse_timestamp,
    pick_thumbnail,
    positive,
    safe_url,
    simplify_company_name,
)

NAME = "yfinance"
CAPABILITIES = frozenset(Capability)
CACHEABLE = False  # gratuit : le cache Streamlit suffit


def fetch(capability: Capability, symbol: str, params: dict[str, Any]) -> Any:
    """Interroge Yahoo Finance et renvoie des objets déjà normalisés."""
    if capability is Capability.QUOTE:
        return quote(symbol)
    if capability is Capability.HISTORY:
        return history(symbol, params.get("period", "1mo"))
    if capability is Capability.FUNDAMENTALS:
        return fundamentals(symbol)
    if capability is Capability.NEWS:
        return news(symbol, int(params.get("count", 10)))
    if capability is Capability.SEARCH:
        return search(symbol, int(params.get("max_results", MAX_SEARCH_RESULTS)))
    if capability is Capability.FX:
        rate = quote(f"{symbol}EUR=X")
        return rate.price if rate else None
    return None


def parse(
    capability: Capability, payload: Any, symbol: str, params: dict[str, Any]
) -> Any:
    """yfinance renvoie déjà des objets normalisés."""
    return payload


# --- Cours --------------------------------------------------------------------


def _official_close(symbol: str) -> float | None:
    """Cours de clôture officielle : dernier ``Close`` quotidien non vide.

    Le dernier trade Yahoo (``regularMarketPrice``) peut différer de la
    clôture officielle fixée par les appels d'offres de clôture ; le broker
    valorise au cours officiel. ``None`` si l'historique est indisponible.
    """
    try:
        frame = yf.Ticker(symbol).history(period="1mo")
    except Exception:
        return None
    if frame is None or frame.empty or "Close" not in frame:
        return None
    closes = pd.to_numeric(frame["Close"], errors="coerce").dropna()
    if closes.empty:
        return None
    close = float(closes.iloc[-1])
    return close if close > 0 else None


def quote(symbol: str) -> Quote | None:
    """Cours actuel et variation du jour, ``None`` si aucun prix n'est fourni."""
    symbol = normalise_symbol(symbol)
    info = yf.Ticker(symbol).info or {}
    price = positive(info.get("regularMarketPrice")) or positive(
        info.get("currentPrice")
    )
    if price is None:
        return None

    state = clean_text(info.get("marketState"))
    extended_label, extended_price = None, None
    if state in ("PRE", "PREPRE"):
        extended_label, extended_price = "Pré-marché", info.get("preMarketPrice")
    elif state in ("POST", "POSTPOST", "CLOSED"):
        extended_label, extended_price = "Après-bourse", info.get("postMarketPrice")
    extended_price = positive(extended_price)
    if extended_price is None:
        extended_label = None

    official_close = None
    if state in ("CLOSED", "POSTPOST"):
        # Marché fermé : la valorisation doit reposer sur la clôture officielle.
        official_close = _official_close(symbol)

    delay = info.get("exchangeDataDelayedBy")
    return Quote(
        symbol=symbol,
        price=price,
        previous_close=positive(info.get("regularMarketPreviousClose"))
        or positive(info.get("previousClose")),
        currency=clean_text(info.get("currency")),
        name=clean_text(info.get("longName")) or clean_text(info.get("shortName")),
        market_time=parse_timestamp(info.get("regularMarketTime")),
        timezone_name=clean_text(info.get("exchangeTimezoneName")),
        market_state=state,
        delay_minutes=delay if isinstance(delay, int) and delay >= 0 else None,
        extended_label=extended_label,
        extended_price=extended_price,
        official_close=official_close,
    )


def history(symbol: str, period: str = "1mo") -> pd.DataFrame:
    """Historique OHLCV, indexé par date (vide si le ticker est inconnu)."""
    return yf.Ticker(normalise_symbol(symbol)).history(period=period)


# --- Fondamentaux -------------------------------------------------------------


def fundamentals(symbol: str) -> dict[str, float]:
    """Sous-ensemble de ``Ticker.info`` : seules les valeurs finies sont gardées."""
    info = yf.Ticker(normalise_symbol(symbol)).info or {}
    values: dict[str, float] = {}
    for key in FUNDAMENTAL_KEYS:
        value = info.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            continue
        if math.isfinite(value):
            values[key] = float(value)
    return values


# --- News ---------------------------------------------------------------------


def news(symbol: str, count: int = 10) -> list[NewsArticle]:
    """Dernières news, les plus récentes d'abord (stratégie historique du projet)."""
    symbol = normalise_symbol(symbol)
    if not 1 <= count <= MAX_NEWS_COUNT:
        raise ValueError(f"count doit être compris entre 1 et {MAX_NEWS_COUNT}.")

    errors: list[str] = []
    try:
        articles = _parse_articles(yf.Ticker(symbol).get_news(count=count, tab="news"))
        if articles:
            return articles[:count]
    except Exception as exc:  # yfinance lève des exceptions variées
        errors.append(f"get_news : {exc}")

    found: dict[str, NewsArticle] = {}
    answered = False
    for query, name in _news_queries(symbol):
        if len(found) >= count:
            break
        try:
            items = yf.Search(
                query,
                max_results=1,
                news_count=max(count, 10),
                lists_count=0,
                raise_errors=True,
            ).news
        except Exception as exc:  # yfinance lève des exceptions variées
            errors.append(f"recherche « {query} » : {exc}")
            continue
        answered = True
        for item in items or []:
            if name and not _is_related(item, symbol, name):
                continue
            article = _parse_article(item)
            if article is not None:
                found.setdefault(article.url or article.title, article)

    if not answered and errors:
        raise RuntimeError(" ; ".join(errors))
    oldest = datetime.min.replace(tzinfo=timezone.utc)
    ordered = sorted(
        found.values(), key=lambda a: a.published_at or oldest, reverse=True
    )
    return ordered[:count]


def _news_queries(symbol: str):
    """Requêtes de recherche : le ticker, puis les noms simplifiés de l'entreprise."""
    yield symbol, None
    try:
        info = yf.Ticker(symbol).info or {}
    except Exception:  # noms indisponibles : on se contente du ticker
        return
    seen: set[str] = set()
    for key in ("shortName", "longName"):
        raw = info.get(key)
        name = simplify_company_name(raw) if isinstance(raw, str) else ""
        if name and name.casefold() not in seen and name.upper() != symbol:
            seen.add(name.casefold())
            yield name, name


def _is_related(item: Any, symbol: str, name: str) -> bool:
    """Article lié à l'entreprise : ticker cité par Yahoo ou nom dans le titre."""
    if not isinstance(item, dict):
        return False
    related = item.get("relatedTickers")
    if isinstance(related, list) and symbol in (str(t).upper() for t in related):
        return True
    title = item.get("title")
    return isinstance(title, str) and name.casefold() in title.casefold()


def _parse_articles(items: Any) -> list[NewsArticle]:
    articles = []
    for item in items or []:
        article = _parse_article(item)
        if article is not None:
            articles.append(article)
    return articles


def _parse_article(item: Any) -> NewsArticle | None:
    """Convertit une entrée brute yfinance en :class:`NewsArticle`."""
    if not isinstance(item, dict):
        return None
    content = item.get("content")
    if isinstance(content, dict):
        title = content.get("title")
        url = dig(content, "clickThroughUrl", "url") or dig(
            content, "canonicalUrl", "url"
        )
        publisher = dig(content, "provider", "displayName")
        published_at = parse_iso_datetime(content.get("pubDate"))
        summary = content.get("summary") or content.get("description")
        thumbnail = content.get("thumbnail")
    else:
        title = item.get("title")
        url = item.get("link")
        publisher = item.get("publisher")
        published_at = parse_timestamp(item.get("providerPublishTime"))
        summary = item.get("summary")
        thumbnail = item.get("thumbnail")

    if not isinstance(title, str) or not title.strip():
        return None
    return NewsArticle(
        title=title.strip(),
        url=safe_url(url),
        publisher=clean_text(publisher),
        published_at=published_at,
        summary=clean_text(summary),
        thumbnail_url=pick_thumbnail(thumbnail),
    )


# --- Recherche ----------------------------------------------------------------


def search(query: str, max_results: int = MAX_SEARCH_RESULTS) -> list[SearchResult]:
    """Recherche tolérante aux fautes de frappe ; actions et ETF uniquement."""
    query = query.strip()
    if not query:
        return []
    quotes = yf.Search(
        query,
        max_results=max_results + 10,  # marge : on filtre ensuite par type
        news_count=0,
        lists_count=0,
        enable_fuzzy_query=True,
        raise_errors=True,
    ).quotes

    results: list[SearchResult] = []
    seen: set[str] = set()
    for item in quotes or []:
        if not isinstance(item, dict):
            continue
        symbol = clean_text(item.get("symbol"))
        quote_type = item.get("quoteType")
        if not symbol or quote_type not in SEARCHABLE_TYPES or symbol in seen:
            continue
        seen.add(symbol)
        results.append(
            SearchResult(
                symbol=symbol,
                name=clean_text(item.get("longname"))
                or clean_text(item.get("shortname"))
                or symbol,
                exchange=clean_text(item.get("exchDisp"))
                or clean_text(item.get("exchange")),
                type_label=SEARCHABLE_TYPES[quote_type],
            )
        )
        if len(results) >= max_results:
            break
    return results


# --- Cours groupés ------------------------------------------------------------


def bulk_quotes(symbols: Sequence[str]) -> dict[str, Quote | None]:
    """Cours de plusieurs tickers en un seul téléchargement Yahoo.

    Utilisé par le portefeuille : un appel groupé toutes les 60 s au lieu d'un
    appel par ligne, ce qui limite fortement le risque de limitation Yahoo.
    """
    symbols = tuple(symbols)
    if not symbols:
        return {}
    if len(symbols) == 1:
        frame = yf.Ticker(symbols[0]).history(period="5d")
        return {symbols[0]: _quote_from_frame(symbols[0], frame)}

    data = yf.download(
        tickers=" ".join(symbols),
        period="5d",
        group_by="ticker",
        auto_adjust=False,
        progress=False,
        threads=True,
    )
    quotes: dict[str, Quote | None] = {}
    available = (
        set(data.columns.get_level_values(0))
        if isinstance(data.columns, pd.MultiIndex)
        else set()
    )
    for symbol in symbols:
        quotes[symbol] = (
            _quote_from_frame(symbol, data[symbol]) if symbol in available else None
        )
    return quotes


def _quote_from_frame(symbol: str, frame: pd.DataFrame) -> Quote | None:
    if frame is None or frame.empty or "Close" not in frame:
        return None
    closes = frame["Close"].dropna()
    if closes.empty:
        return None
    price = float(closes.iloc[-1])
    if price <= 0:
        return None
    previous = float(closes.iloc[-2]) if len(closes) >= 2 else None
    last = closes.index[-1]
    return Quote(
        symbol=symbol,
        price=price,
        previous_close=previous,
        currency=guess_currency(symbol),
        market_time=last.to_pydatetime() if hasattr(last, "to_pydatetime") else None,
    )
