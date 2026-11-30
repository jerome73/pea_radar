"""Tests des fournisseurs, de la chaîne de secours et du cache (aucun réseau)."""

from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import patch

import pandas as pd
import pytest

from market_screener import db
from market_screener.providers import config, finnhub, frankfurter, registry, twelvedata
from market_screener.providers.base import (
    AllProvidersFailedError,
    AuthError,
    Capability,
    ProviderUnavailableError,
    Sourced,
    SymbolNotFoundError,
)
from market_screener.providers.types import guess_currency

# --- Normalisation ------------------------------------------------------------


def test_finnhub_quote_is_normalised():
    payload = {"c": 142.5, "pc": 140.0, "t": 1_700_000_000}
    quote = finnhub.parse(Capability.QUOTE, payload, "AI.PA", {})

    assert quote is not None
    assert quote.price == 142.5
    assert quote.previous_close == 140.0
    assert quote.currency == "EUR"
    assert quote.change_percent == pytest.approx(142.5 / 140.0 - 1)


def test_finnhub_quote_without_price_returns_none():
    assert finnhub.parse(Capability.QUOTE, {"c": 0, "pc": 0}, "X", {}) is None


def test_finnhub_fundamentals_convert_percentages_to_ratios():
    payload = {
        "metric": {
            "roeTTM": 25.0,
            "netProfitMarginTTM": 12.5,
            "revenueGrowthTTMYoy": 8.0,
            "totalDebt/totalEquityQuarterly": 45.2,
            "currentRatioQuarterly": 1.8,
            "freeCashFlowTTM": 1_000_000.0,
            "forwardPE": 18.4,
        }
    }

    values = finnhub.parse(Capability.FUNDAMENTALS, payload, "X", {})

    assert values["returnOnEquity"] == pytest.approx(0.25)
    assert values["profitMargins"] == pytest.approx(0.125)
    assert values["revenueGrowth"] == pytest.approx(0.08)
    assert values["debtToEquity"] == pytest.approx(45.2)  # déjà en %
    assert values["currentRatio"] == pytest.approx(1.8)
    assert values["forwardPE"] == pytest.approx(18.4)


def test_finnhub_news_sorted_and_cleaned():
    payload = [
        {"headline": "Ancienne", "datetime": 100, "url": "https://a.test"},
        {"headline": "Récente", "datetime": 200, "url": "https://b.test"},
        {"headline": "  ", "datetime": 300},
    ]

    articles = finnhub.parse(Capability.NEWS, payload, "X", {"count": 10})

    assert [article.title for article in articles] == ["Récente", "Ancienne"]


def test_finnhub_search_filters_unsupported_types():
    payload = {
        "result": [
            {
                "displaySymbol": "AI.PA",
                "description": "Air Liquide",
                "type": "Common Stock",
            },
            {"displaySymbol": "X.PA", "description": "Obligation", "type": "Bond"},
        ]
    }

    results = finnhub.parse(Capability.SEARCH, payload, "air liquide", {})

    assert [result.symbol for result in results] == ["AI.PA"]


def test_twelvedata_history_is_sorted_ascending():
    payload = {
        "values": [
            {"datetime": "2024-01-03", "close": "12.5", "open": "12.0"},
            {"datetime": "2024-01-02", "close": "11.5", "open": "11.0"},
        ]
    }

    frame = twelvedata.parse(Capability.HISTORY, payload, "AI.PA", {})

    assert list(frame.index) == sorted(frame.index)
    assert frame["Close"].iloc[-1] == pytest.approx(12.5)
    assert isinstance(frame.index, pd.DatetimeIndex)


def test_twelvedata_quote_uses_returned_currency():
    payload = {
        "close": "142.3",
        "previous_close": "140.0",
        "currency": "EUR",
        "name": "Air Liquide",
    }

    quote = twelvedata.parse(Capability.QUOTE, payload, "AI.PA", {})

    assert quote is not None
    assert quote.currency == "EUR"
    assert quote.name == "Air Liquide"


def test_frankfurter_rate():
    rate = frankfurter.parse(Capability.FX, {"rates": {"EUR": 0.92}}, "USD", {})
    assert rate == pytest.approx(0.92)


def test_guess_currency_from_suffix():
    assert guess_currency("AI.PA") == "EUR"
    assert guess_currency("ASML.AS") == "EUR"
    assert guess_currency("AAPL") == "USD"
    assert guess_currency("VOD.L") == "GBP"


# --- Chaîne de secours --------------------------------------------------------


@pytest.fixture
def finnhub_key(monkeypatch):
    monkeypatch.setenv("FINNHUB_API_KEY", "test-key")
    config.configure({})


def _failing_yfinance(*_args, **_kwargs):
    raise ProviderUnavailableError("yfinance", "limite atteinte")


def test_fallback_to_finnhub_when_yfinance_fails(finnhub_key):
    with (
        patch(
            "market_screener.providers.yfinance.fetch", side_effect=_failing_yfinance
        ),
        patch(
            "market_screener.providers.finnhub.fetch",
            return_value={"c": 10.0, "pc": 9.0, "t": 1_700_000_000},
        ),
    ):
        entry = registry.fetch(Capability.QUOTE, "AI.PA")

    assert isinstance(entry, Sourced)
    assert entry.source == "finnhub"
    assert entry.value.price == 10.0
    assert not entry.stale


def test_without_key_only_yfinance_is_used():
    with patch(
        "market_screener.providers.yfinance.fetch", side_effect=_failing_yfinance
    ):
        with pytest.raises(AllProvidersFailedError):
            registry.fetch(Capability.QUOTE, "AI.PA")


def test_symbol_not_found_stops_the_chain(finnhub_key):
    finnhub_call = patch("market_screener.providers.finnhub.fetch")
    with (
        patch(
            "market_screener.providers.yfinance.fetch",
            side_effect=SymbolNotFoundError("yfinance", "inconnu"),
        ),
        finnhub_call as mocked,
    ):
        entry = registry.fetch(Capability.QUOTE, "ZZZZ")

    assert entry.value is None
    assert entry.source == "yfinance"
    mocked.assert_not_called()


def test_auth_error_disables_provider(finnhub_key):
    with (
        patch(
            "market_screener.providers.yfinance.fetch", side_effect=_failing_yfinance
        ),
        patch(
            "market_screener.providers.finnhub.fetch",
            side_effect=AuthError("finnhub", "clé refusée"),
        ),
    ):
        with pytest.raises(AllProvidersFailedError):
            registry.fetch(Capability.QUOTE, "AI.PA")

    assert db.is_disabled("finnhub")


def test_cache_avoids_second_call(finnhub_key):
    fetch_mock = patch(
        "market_screener.providers.finnhub.fetch",
        return_value={"c": 10.0, "pc": 9.0, "t": 1_700_000_000},
    )
    with (
        patch(
            "market_screener.providers.yfinance.fetch", side_effect=_failing_yfinance
        ),
        fetch_mock as mocked,
    ):
        registry.fetch(Capability.QUOTE, "AI.PA")
        registry.fetch(Capability.QUOTE, "AI.PA")

    assert mocked.call_count == 1


def test_budget_exhaustion_skips_paid_provider(finnhub_key, monkeypatch):
    monkeypatch.setattr(registry, "DAILY_LIMITS", {"finnhub": 1})
    fetch_mock = patch("market_screener.providers.finnhub.fetch")
    with (
        patch(
            "market_screener.providers.yfinance.fetch", side_effect=_failing_yfinance
        ),
        fetch_mock as mocked,
    ):
        with pytest.raises(AllProvidersFailedError):
            registry.fetch(Capability.QUOTE, "AI.PA")

    mocked.assert_not_called()


def test_stale_cache_is_served_when_everything_fails():
    key = registry._cache_key("finnhub", Capability.QUOTE, "AI.PA", {})
    db.cache_set(
        key,
        provider="finnhub",
        capability="quote",
        symbol="AI.PA",
        payload={"c": 7.5, "pc": 7.0, "t": 1_700_000_000},
        ttl_seconds=-1,
    )

    with patch(
        "market_screener.providers.yfinance.fetch", side_effect=_failing_yfinance
    ):
        entry = registry.fetch(Capability.QUOTE, "AI.PA")

    assert entry.stale is True
    assert entry.value.price == 7.5


def test_fundamentals_are_completed_by_finnhub(finnhub_key):
    with (
        patch(
            "market_screener.providers.yfinance.fetch",
            return_value={"returnOnEquity": 0.2},
        ),
        patch(
            "market_screener.providers.finnhub.fetch",
            return_value={"metric": {"netProfitMarginTTM": 10.0}},
        ),
    ):
        entry = registry.fetch(Capability.FUNDAMENTALS, "AI.PA")

    assert entry.source == "yfinance+finnhub"
    assert entry.value["returnOnEquity"] == pytest.approx(0.2)
    assert entry.value["profitMargins"] == pytest.approx(0.1)


def test_configured_status_never_exposes_key():
    config.configure({"finnhub": "secret"})
    status = registry.status()

    assert status["finnhub"]["configured"] is True
    assert "secret" not in str(status)


def test_invalidate_clears_cache_but_not_budget(finnhub_key):
    db.budget_increment("finnhub")
    db.cache_set(
        "k",
        provider="finnhub",
        capability="quote",
        symbol="X",
        payload={"c": 1},
        ttl_seconds=60,
    )

    registry.invalidate()

    assert db.cache_count() == 0
    assert db.budget_count("finnhub") == 1


def test_source_label_marks_stale_values():
    entry = Sourced(1.0, "finnhub", datetime.now(timezone.utc), stale=True)
    assert entry.label == "finnhub (périmée)"
