"""Tests de la liste de suivi (sérialisation dans l'URL)."""

import pytest

from market_screener.watchlist import (
    MAX_WATCHLIST,
    normalise_symbol,
    parse_watchlist,
    serialize_watchlist,
    set_followed,
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (" mc.pa ", "MC.PA"),
        ("^FCHI", "^FCHI"),
        ("BTC-USD", "BTC-USD"),
        ("EURUSD=X", "EURUSD=X"),
        ("", None),
        ("AA PL", None),
        ("<script>", None),
        ("X" * 21, None),
    ],
)
def test_normalise_symbol(raw, expected):
    assert normalise_symbol(raw) == expected


def test_parse_watchlist_keeps_order_and_drops_duplicates_and_junk():
    assert parse_watchlist("aapl,MC.PA,,AAPL, msft ,<b>") == ["AAPL", "MC.PA", "MSFT"]


@pytest.mark.parametrize("raw", [None, "", ",,,"])
def test_parse_watchlist_empty(raw):
    assert parse_watchlist(raw) == []


def test_parse_watchlist_is_capped():
    raw = ",".join(f"T{i}" for i in range(MAX_WATCHLIST + 5))
    assert len(parse_watchlist(raw)) == MAX_WATCHLIST


def test_serialize_round_trip():
    symbols = ["AAPL", "MC.PA", "^FCHI"]
    assert parse_watchlist(serialize_watchlist(symbols)) == symbols


def test_set_followed_adds_at_end_without_duplicates():
    assert set_followed(["AAPL"], "mc.pa", True) == ["AAPL", "MC.PA"]
    assert set_followed(["AAPL", "MC.PA"], "AAPL", True) == ["MC.PA", "AAPL"]


def test_set_followed_removes_and_does_not_mutate_input():
    symbols = ["AAPL", "MC.PA"]
    assert set_followed(symbols, "AAPL", False) == ["MC.PA"]
    assert symbols == ["AAPL", "MC.PA"]


def test_set_followed_ignores_invalid_symbol_and_full_list():
    assert set_followed(["AAPL"], "pas valide", True) == ["AAPL"]
    full = [f"T{i}" for i in range(MAX_WATCHLIST)]
    assert set_followed(full, "NEW", True) == full
