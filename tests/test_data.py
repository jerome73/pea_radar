"""Tests du module data (yfinance est mocké : aucun appel réseau)."""

from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest

from market_screener.data import (
    MAX_NEWS_COUNT,
    FundamentalsUnavailableError,
    NewsArticle,
    NewsUnavailableError,
    Quote,
    QuoteUnavailableError,
    SearchResult,
    SearchUnavailableError,
    fetch_fundamentals,
    fetch_history,
    fetch_news,
    fetch_quote,
    search_tickers,
    simplify_company_name,
)


@patch("market_screener.providers.yfinance.yf.Ticker")
def test_fetch_history_normalises_ticker(mock_ticker):
    expected = pd.DataFrame({"Close": [1.0, 2.0]})
    mock_ticker.return_value.history.return_value = expected

    result = fetch_history("  aapl ", period="5d")

    mock_ticker.assert_called_once_with("AAPL")
    mock_ticker.return_value.history.assert_called_once_with(period="5d")
    pd.testing.assert_frame_equal(result, expected)


def test_fetch_history_rejects_empty_ticker():
    with pytest.raises(ValueError):
        fetch_history("   ")


# --- News -------------------------------------------------------------------

NEW_FORMAT_ITEM = {
    "id": "abc",
    "content": {
        "title": "  Apple dévoile un nouveau produit  ",
        "summary": "Résumé de l'article.",
        "pubDate": "2026-11-05T14:30:00Z",
        "provider": {"displayName": "Reuters"},
        "canonicalUrl": {"url": "https://example.com/canonical"},
        "clickThroughUrl": {"url": "https://example.com/article"},
        "thumbnail": {
            "originalUrl": "https://example.com/original.jpg",
            "resolutions": [
                {"url": "https://example.com/big.jpg", "width": 1200},
                {"url": "https://example.com/small.jpg", "width": 170},
            ],
        },
    },
}

OLD_FORMAT_ITEM = {
    "title": "Ancien format",
    "publisher": "Yahoo",
    "link": "https://example.com/old",
    "providerPublishTime": 1762353000,
}


@patch("market_screener.providers.yfinance.yf.Ticker")
def test_fetch_news_parses_current_format(mock_ticker):
    mock_ticker.return_value.get_news.return_value = [NEW_FORMAT_ITEM]

    [article] = fetch_news(" aapl", count=5)

    mock_ticker.assert_called_once_with("AAPL")
    mock_ticker.return_value.get_news.assert_called_once_with(count=5, tab="news")
    assert article == NewsArticle(
        title="Apple dévoile un nouveau produit",
        url="https://example.com/article",
        publisher="Reuters",
        published_at=datetime(2026, 11, 5, 14, 30, tzinfo=timezone.utc),
        summary="Résumé de l'article.",
        thumbnail_url="https://example.com/small.jpg",
    )


@patch("market_screener.providers.yfinance.yf.Ticker")
def test_fetch_news_parses_legacy_format(mock_ticker):
    mock_ticker.return_value.get_news.return_value = [OLD_FORMAT_ITEM]

    [article] = fetch_news("AAPL")

    assert article.title == "Ancien format"
    assert article.url == "https://example.com/old"
    assert article.publisher == "Yahoo"
    assert article.published_at == datetime.fromtimestamp(1762353000, tz=timezone.utc)
    assert article.thumbnail_url is None


@patch("market_screener.providers.yfinance.yf.Ticker")
def test_fetch_news_tolerates_missing_and_malformed_fields(mock_ticker):
    mock_ticker.return_value.get_news.return_value = [
        {"content": {"title": "Minimal"}},
        {
            "content": {
                "title": "Champs invalides",
                "pubDate": "pas une date",
                "provider": "pas un dict",
                "clickThroughUrl": {"url": "javascript:alert(1)"},
                "thumbnail": {"resolutions": [{"url": None}]},
            }
        },
    ]

    minimal, malformed = fetch_news("AAPL")

    assert minimal == NewsArticle(title="Minimal")
    assert malformed == NewsArticle(title="Champs invalides")


@patch("market_screener.providers.yfinance.yf.Ticker")
def test_fetch_news_skips_entries_without_title(mock_ticker):
    mock_ticker.return_value.get_news.return_value = [
        {"content": {"summary": "sans titre"}},
        {"content": {"title": "   "}},
        "pas un dict",
        None,
        {"content": {"title": "Valide"}},
    ]

    assert [a.title for a in fetch_news("AAPL")] == ["Valide"]


@patch("market_screener.providers.yfinance.yf.Ticker")
def test_fetch_news_limits_result_to_count(mock_ticker):
    mock_ticker.return_value.get_news.return_value = [
        {"content": {"title": f"Article {i}"}} for i in range(5)
    ]

    assert len(fetch_news("AAPL", count=3)) == 3


def search_item(title, ts, tickers=(), link=None):
    """Article au format renvoyé par ``yf.Search(...).news``."""
    return {
        "title": title,
        "publisher": "Reuters",
        "link": link or f"https://example.com/{abs(hash(title))}",
        "providerPublishTime": ts,
        "relatedTickers": list(tickers),
    }


@patch("market_screener.providers.yfinance.yf.Search")
@patch("market_screener.providers.yfinance.yf.Ticker")
def test_fetch_news_uses_get_news_when_it_works(mock_ticker, mock_search):
    mock_ticker.return_value.get_news.return_value = [{"content": {"title": "OK"}}]

    assert [a.title for a in fetch_news("AAPL")] == ["OK"]
    mock_search.assert_not_called()


@pytest.mark.parametrize("failure", ["error", "empty"])
@patch("market_screener.providers.yfinance.yf.Search")
@patch("market_screener.providers.yfinance.yf.Ticker")
def test_fetch_news_falls_back_to_search_by_symbol(mock_ticker, mock_search, failure):
    if failure == "error":
        mock_ticker.return_value.get_news.side_effect = RuntimeError("404")
    else:
        mock_ticker.return_value.get_news.return_value = []
    mock_search.return_value.news = [
        search_item("Ancien", 1_700_000_000),
        search_item("Récent", 1_800_000_000),
    ]

    articles = fetch_news("aapl", count=2)

    assert [a.title for a in articles] == ["Récent", "Ancien"]  # plus récent d'abord
    assert mock_search.call_args_list[0].args == ("AAPL",)
    assert mock_search.call_args_list[0].kwargs["news_count"] == 10


@patch("market_screener.providers.yfinance.yf.Search")
@patch("market_screener.providers.yfinance.yf.Ticker")
def test_fetch_news_searches_company_name_and_filters_unrelated(
    mock_ticker, mock_search
):
    """Cas des valeurs européennes : rien sur « MC.PA », des news sur « LVMH »."""
    mock_ticker.return_value.get_news.side_effect = RuntimeError("404")
    mock_ticker.return_value.info = {
        "shortName": "LVMH",
        "longName": "LVMH Moët Hennessy - Louis Vuitton, Société Européenne",
    }
    by_query = {
        "MC.PA": [],
        "LVMH": [
            search_item("Luxe : ticker cité", 1_800_000_300, ["MC.PA", "KER.PA"]),
            search_item("LVMH dans le titre", 1_800_000_200),
            search_item("Hors sujet", 1_800_000_100, ["KER.PA"]),
            search_item("Doublon", 1_800_000_050, ["MC.PA"], link="https://x/1"),
        ],
        "LVMH Moët Hennessy": [
            search_item("Doublon", 1_800_000_050, ["MC.PA"], link="https://x/1"),
        ],
    }
    mock_search.side_effect = lambda query, **_: MagicMock(news=by_query[query])

    articles = fetch_news("MC.PA", count=10)

    assert [a.title for a in articles] == [
        "Luxe : ticker cité",
        "LVMH dans le titre",
        "Doublon",
    ]
    assert [c.args[0] for c in mock_search.call_args_list] == [
        "MC.PA",
        "LVMH",
        "LVMH Moët Hennessy",
    ]


@patch("market_screener.providers.yfinance.yf.Search")
@patch("market_screener.providers.yfinance.yf.Ticker")
def test_fetch_news_stops_searching_once_enough_articles(mock_ticker, mock_search):
    mock_ticker.return_value.get_news.side_effect = RuntimeError("404")
    mock_search.return_value.news = [
        search_item(f"Article {i}", 1_800_000_000 + i) for i in range(5)
    ]

    assert len(fetch_news("AAPL", count=3)) == 3
    mock_search.assert_called_once()  # pas de recherche par nom


@patch("market_screener.providers.yfinance.yf.Search")
@patch("market_screener.providers.yfinance.yf.Ticker")
def test_fetch_news_empty_when_sources_answer_without_news(mock_ticker, mock_search):
    mock_ticker.return_value.get_news.return_value = []
    mock_ticker.return_value.info = {}
    mock_search.return_value.news = []

    assert fetch_news("PSP5.PA") == []


@patch("market_screener.providers.yfinance.yf.Search")
@patch("market_screener.providers.yfinance.yf.Ticker")
def test_fetch_news_unavailable_when_every_source_fails(mock_ticker, mock_search):
    mock_ticker.return_value.get_news.side_effect = RuntimeError("Yahoo down")
    type(mock_ticker.return_value).info = property(
        lambda self: (_ for _ in ()).throw(RuntimeError("info down"))
    )
    mock_search.side_effect = RuntimeError("search down")

    with pytest.raises(NewsUnavailableError, match="Yahoo down.*search down"):
        fetch_news("AAPL")


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("L'Air Liquide S.A.", "Air Liquide"),
        (
            "LVMH Moët Hennessy - Louis Vuitton, Société Européenne",
            "LVMH Moët Hennessy",
        ),
        ("Apple Inc.", "Apple"),
        ("TotalEnergies SE", "TotalEnergies"),
        ("BNP Paribas SA", "BNP Paribas"),
        ("Microsoft Corporation", "Microsoft"),
        ("Kering SA", "Kering"),
    ],
)
def test_simplify_company_name(raw, expected):
    assert simplify_company_name(raw) == expected


@pytest.mark.parametrize("count", [0, -1, MAX_NEWS_COUNT + 1])
def test_fetch_news_rejects_invalid_count(count):
    with pytest.raises(ValueError):
        fetch_news("AAPL", count=count)


def test_fetch_news_rejects_empty_ticker():
    with pytest.raises(ValueError):
        fetch_news("  ")


# --- Fondamentaux ------------------------------------------------------------


@patch("market_screener.providers.yfinance.yf.Ticker")
def test_fetch_fundamentals_keeps_only_known_numeric_keys(mock_ticker):
    mock_ticker.return_value.info = {
        "returnOnEquity": 0.25,
        "freeCashflow": 10**9,
        "currentRatio": float("nan"),
        "debtToEquity": None,
        "forwardPE": "Infinity",
        "profitMargins": True,
        "sector": "Technology",
        "unrelatedKey": 42,
    }

    result = fetch_fundamentals(" aapl ")

    mock_ticker.assert_called_once_with("AAPL")
    assert result == {"returnOnEquity": 0.25, "freeCashflow": 1e9}


@patch("market_screener.providers.yfinance.yf.Ticker")
def test_fetch_fundamentals_empty_info(mock_ticker):
    mock_ticker.return_value.info = {}

    assert fetch_fundamentals("XXXX") == {}


@patch("market_screener.providers.yfinance.yf.Ticker")
def test_fetch_fundamentals_wraps_errors(mock_ticker):
    type(mock_ticker.return_value).info = property(
        lambda self: (_ for _ in ()).throw(RuntimeError("boom"))
    )

    with pytest.raises(FundamentalsUnavailableError, match="boom"):
        fetch_fundamentals("AAPL")


# --- Recherche ---------------------------------------------------------------


@patch("market_screener.providers.yfinance.yf.Search")
def test_search_tickers_filters_types_and_deduplicates(mock_search):
    mock_search.return_value.quotes = [
        {
            "symbol": "MC.PA",
            "shortname": "LVMH",
            "longname": "LVMH Moët Hennessy - Louis Vuitton, Société Européenne",
            "exchDisp": "Paris",
            "quoteType": "EQUITY",
        },
        {"symbol": "SMC=F", "shortname": "LVMH futures", "quoteType": "FUTURE"},
        {"symbol": "MC.PA", "shortname": "doublon", "quoteType": "EQUITY"},
        {"symbol": "XYZ", "shortname": "Un ETF", "exchange": "PCX", "quoteType": "ETF"},
        {"symbol": "NONAME", "quoteType": "EQUITY"},
        {"shortname": "sans symbole", "quoteType": "EQUITY"},
        "pas un dict",
    ]

    results = search_tickers("  lvmh ")

    kwargs = mock_search.call_args.kwargs
    assert mock_search.call_args.args == ("lvmh",)
    assert kwargs["enable_fuzzy_query"] is True
    assert kwargs["news_count"] == 0
    assert results == [
        SearchResult(
            "MC.PA",
            "LVMH Moët Hennessy - Louis Vuitton, Société Européenne",
            "Paris",
            "Action",
        ),
        SearchResult("XYZ", "Un ETF", "PCX", "ETF"),
        SearchResult("NONAME", "NONAME", None, "Action"),
    ]


@patch("market_screener.providers.yfinance.yf.Search")
def test_search_tickers_respects_max_results(mock_search):
    mock_search.return_value.quotes = [
        {"symbol": f"T{i}", "shortname": f"Société {i}", "quoteType": "EQUITY"}
        for i in range(30)
    ]

    assert len(search_tickers("société", max_results=5)) == 5


@patch("market_screener.providers.yfinance.yf.Search")
def test_search_tickers_empty_query_skips_network(mock_search):
    assert search_tickers("   ") == []
    mock_search.assert_not_called()


@patch("market_screener.providers.yfinance.yf.Search")
def test_search_tickers_wraps_errors(mock_search):
    mock_search.side_effect = RuntimeError("timeout")

    with pytest.raises(SearchUnavailableError, match="timeout"):
        search_tickers("apple")


# --- Cours en direct ---------------------------------------------------------

LIVE_INFO = {
    "regularMarketPrice": 344.17,
    "currentPrice": 1.0,
    "regularMarketPreviousClose": 349.51,
    "previousClose": 1.0,
    "currency": "USD",
    "longName": "Apple Inc.",
    "shortName": "Apple",
    "regularMarketTime": 1793912401,
    "exchangeTimezoneName": "America/New_York",
    "marketState": "PRE",
    "exchangeDataDelayedBy": 15,
    "preMarketPrice": 341.51,
    "postMarketPrice": 999.0,
}


@patch("market_screener.providers.yfinance.yf.Ticker")
def test_fetch_quote_computes_day_change(mock_ticker):
    mock_ticker.return_value.info = LIVE_INFO

    quote = fetch_quote(" aapl")

    mock_ticker.assert_called_once_with("AAPL")
    assert quote.price == 344.17
    assert quote.previous_close == 349.51
    assert quote.change == pytest.approx(-5.34)
    assert quote.change_percent == pytest.approx(-0.015278, rel=1e-4)
    assert quote.name == "Apple Inc."
    assert quote.currency == "USD"
    assert quote.market_time == datetime.fromtimestamp(1793912401, tz=timezone.utc)
    assert quote.market_state_label == "Pré-ouverture"
    assert quote.delay_minutes == 15
    assert (quote.extended_label, quote.extended_price) == ("Pré-marché", 341.51)


@pytest.mark.parametrize(
    ("state", "expected"),
    [
        ("REGULAR", (None, None)),
        ("POST", ("Après-bourse", 999.0)),
        ("CLOSED", ("Après-bourse", 999.0)),
    ],
)
@patch("market_screener.providers.yfinance.yf.Ticker")
def test_fetch_quote_extended_hours_depend_on_market_state(
    mock_ticker, state, expected
):
    mock_ticker.return_value.info = {**LIVE_INFO, "marketState": state}

    quote = fetch_quote("AAPL")

    assert (quote.extended_label, quote.extended_price) == expected


# --- Clôture officielle --------------------------------------------------------

CLOSED_INFO = {
    "regularMarketPrice": 398.8,
    "regularMarketPreviousClose": 397.1,
    "currency": "EUR",
    "longName": "Vinci",
    "marketState": "CLOSED",
    "exchangeTimezoneName": "Europe/Paris",
}


@pytest.mark.parametrize(
    ("state", "close", "expected"),
    [
        ("CLOSED", 398.5, 398.5),
        ("POSTPOST", 398.5, 398.5),
        ("REGULAR", 398.5, 344.17),
        ("POST", 398.5, 344.17),
        ("CLOSED", None, 344.17),
    ],
)
def test_valuation_price_prefers_official_close_when_closed(state, close, expected):
    quote = Quote(symbol="X", price=344.17, market_state=state, official_close=close)

    assert quote.valuation_price == expected


@patch("market_screener.providers.yfinance.yf.Ticker")
def test_fetch_quote_uses_official_close_when_market_closed(mock_ticker):
    mock_ticker.return_value.info = CLOSED_INFO
    # Le 3ᵉ jour est la clôture officielle ; le premier est vide (anomalie Yahoo).
    mock_ticker.return_value.history.return_value = pd.DataFrame(
        {"Close": [float("nan"), 397.9, 398.5]}
    )

    quote = fetch_quote("DG.PA")

    assert quote.official_close == 398.5
    assert quote.valuation_price == 398.5
    # La variation du jour reste calculée sur le dernier trade Yahoo.
    assert quote.change == pytest.approx(398.8 - 397.1)


@patch("market_screener.providers.yfinance.yf.Ticker")
def test_fetch_quote_keeps_live_price_during_session(mock_ticker):
    mock_ticker.return_value.info = {**CLOSED_INFO, "marketState": "REGULAR"}

    quote = fetch_quote("DG.PA")

    assert quote.official_close is None
    assert quote.valuation_price == quote.price
    mock_ticker.return_value.history.assert_not_called()


@pytest.mark.parametrize(
    "frame",
    [
        pd.DataFrame(),
        pd.DataFrame({"Close": [float("nan")]}),
        pd.DataFrame({"Close": [-3.0]}),
    ],
)
@patch("market_screener.providers.yfinance.yf.Ticker")
def test_fetch_quote_falls_back_to_live_price_without_close(mock_ticker, frame):
    mock_ticker.return_value.info = CLOSED_INFO
    mock_ticker.return_value.history.return_value = frame

    quote = fetch_quote("DG.PA")

    assert quote.official_close is None
    assert quote.valuation_price == quote.price


@patch("market_screener.providers.yfinance.yf.Ticker")
def test_fetch_quote_tolerates_history_failure(mock_ticker):
    mock_ticker.return_value.info = CLOSED_INFO
    mock_ticker.return_value.history.side_effect = RuntimeError("hors-ligne")

    quote = fetch_quote("DG.PA")

    assert quote.official_close is None
    assert quote.valuation_price == quote.price


@patch("market_screener.providers.yfinance.yf.Ticker")
def test_fetch_quote_falls_back_and_tolerates_missing_fields(mock_ticker):
    mock_ticker.return_value.info = {
        "currentPrice": 50.0,
        "previousClose": 40.0,
        "marketState": "WEIRD",
        "exchangeDataDelayedBy": "?",
        "preMarketPrice": float("nan"),
    }

    quote = fetch_quote("XYZ")

    assert quote.price == 50.0
    assert quote.change == 10.0
    assert quote.change_percent == pytest.approx(0.25)
    assert quote.market_state_label == "WEIRD"
    assert quote.delay_minutes is None
    assert quote.name is None and quote.market_time is None
    assert quote.extended_label is None


@patch("market_screener.providers.yfinance.yf.Ticker")
def test_fetch_quote_without_previous_close(mock_ticker):
    mock_ticker.return_value.info = {"regularMarketPrice": 10.0}

    quote = fetch_quote("XYZ")

    assert quote.change is None and quote.change_percent is None


@pytest.mark.parametrize("info", [{}, None, {"regularMarketPrice": 0}])
@patch("market_screener.providers.yfinance.yf.Ticker")
def test_fetch_quote_returns_none_without_price(mock_ticker, info):
    mock_ticker.return_value.info = info

    assert fetch_quote("XXXX") is None


@patch("market_screener.providers.yfinance.yf.Ticker")
def test_fetch_quote_wraps_errors(mock_ticker):
    type(mock_ticker.return_value).info = property(
        lambda self: (_ for _ in ()).throw(RuntimeError("rate limited"))
    )

    with pytest.raises(QuoteUnavailableError, match="rate limited"):
        fetch_quote("AAPL")
