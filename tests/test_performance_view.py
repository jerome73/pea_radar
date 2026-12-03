"""Tests de la vue « Performance » : comparatif portefeuilles, indices et périmètre."""

from __future__ import annotations

from datetime import datetime, timezone

import pandas as pd
import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from market_screener import performance_view as pview
from market_screener import portfolio as pf
from market_screener import portfolio_store as store
from market_screener.data import Sourced

_PERFORMANCE_SCRIPT = """
from market_screener import performance_view as pview
pview.render_performance_page()
"""

DATES = pd.to_datetime(["2026-11-28", "2026-11-29", "2026-11-30"])
STAMP = datetime(2026, 11, 30, tzinfo=timezone.utc)

CLOSES = {
    "MC.PA": [200.0, 202.0, 204.0],  # +2,0 %
    "AI.PA": [100.0, 101.0, 102.0],  # +2,0 %
    "TTE.PA": [60.0, 59.0, 58.0],  # -3,3 %
    "^FCHI": [8000.0, 8050.0, 8100.0],  # +1,0 %
    "^GSPC": [7000.0, 7100.0, 7050.0],  # +0,7 %
}


@pytest.fixture
def demo_portfolios(tmp_path, monkeypatch):
    """Portefeuille actif (LVMH) et portefeuille démo (Air Liquide, Total)."""
    monkeypatch.setattr(pf, "DEFAULT_STORE", tmp_path / "portefeuille.json")
    st.session_state.clear()
    store.ensure_portfolios()
    store.add_holding(
        store.DEFAULT_ID, pf.Holding("LVMH", 1, symbol="MC.PA", unit_cost=600)
    )
    demo = store.create("Portefeuille démo", pf.PortfolioKind.VIRTUAL, activate=False)
    store.add_holding(
        demo.id, pf.Holding("Air Liquide", 2, symbol="AI.PA", unit_cost=100)
    )
    store.add_holding(demo.id, pf.Holding("Total", 1, symbol="TTE.PA", unit_cost=60))
    return demo


def _assert_no_error(at: AppTest) -> None:
    assert not [error.value for error in at.exception]


def _fake_compute():
    def compute(holdings, cash=0.0):
        rows = [
            pf.HoldingValuation(holding, value=100.0, weight=1.0 / len(holdings))
            for holding in holdings
        ]
        return rows, None

    return compute


def _fake_history(closes=CLOSES):
    fetched: list[tuple] = []

    def load_history(symbols, period):
        fetched.append((tuple(symbols), period))
        return {
            symbol: Sourced(
                pd.DataFrame({"Close": closes[symbol]}, index=DATES), "yfinance", STAMP
            )
            for symbol in symbols
            if symbol in closes
        }

    return load_history, fetched


def test_portfolio_curve_carries_date_index(demo_portfolios, monkeypatch):
    """La courbe d'un portefeuille doit garder un index en date (alignement)."""
    monkeypatch.setattr(pview, "compute", _fake_compute())
    monkeypatch.setattr(pview, "load_history", _fake_history()[0])

    rows = pview.compute([pf.Holding("LVMH", 1, symbol="MC.PA")], 0.0)[0]
    value, excluded = pview._portfolio_curve(rows, "1y")

    assert excluded == []
    assert value.index.dtype == "datetime64[ns]"


def test_performance_page_renders_default_comparison(demo_portfolios, monkeypatch):
    monkeypatch.setattr(pview, "compute", _fake_compute())
    load_history, fetched = _fake_history()
    monkeypatch.setattr(pview, "load_history", load_history)

    at = AppTest.from_string(_PERFORMANCE_SCRIPT).run()
    _assert_no_error(at)

    assert "📊 Performance" in [item.value for item in at.subheader]
    assert at.radio[0].key == "performance-period"
    assert at.radio[0].value == "1 an"
    assert [item.key for item in at.multiselect] == [
        "performance-portfolios",
        "performance-benchmarks",
        "performance-facet-domains",
        "performance-facet-themes",
        "performance-facet-symbols",
    ]
    # Défauts : portefeuille actif + CAC 40 / S&P 500.
    assert at.multiselect[0].value == ["PEA principal"]
    assert at.multiselect[1].value == ["CAC 40", "S&P 500"]
    # Un fetch par portefeuille, puis un seul fetch pour les références.
    assert fetched == [(("MC.PA",), "1y"), (("^FCHI", "^GSPC"), "1y")]
    assert len(at.dataframe) == 1
    table = at.dataframe[0].value
    assert list(table.columns) == [
        "Série",
        "Variation période (%)",
        "Écart vs CAC 40 (pp)",
        "Écart vs S&P 500 (pp)",
    ]
    assert table["Série"].tolist() == ["PEA principal", "CAC 40", "S&P 500"]
    row = table[table["Série"] == "PEA principal"].iloc[0]
    assert row["Variation période (%)"] == pytest.approx(2.0)
    assert row["Écart vs CAC 40 (pp)"] == "+0,8"
    captions = " ".join(caption.value for caption in at.caption)
    assert "Méthode : reconstruction quantités actuelles" in captions


def test_performance_page_switches_period_to_five_years(demo_portfolios, monkeypatch):
    monkeypatch.setattr(pview, "compute", _fake_compute())
    load_history, fetched = _fake_history()
    monkeypatch.setattr(pview, "load_history", load_history)

    at = AppTest.from_string(_PERFORMANCE_SCRIPT).run()
    _assert_no_error(at)

    at.radio[0].set_value("5 ans").run()
    _assert_no_error(at)

    # Le dernier run a tout refetché sur 5 ans.
    assert fetched[-2:] == [(("MC.PA",), "5y"), (("^FCHI", "^GSPC"), "5y")]


def test_performance_page_applies_scope_to_each_portfolio(demo_portfolios, monkeypatch):
    """Le périmètre s'applique à chaque portefeuille ; celui sans ligne est exclu."""
    monkeypatch.setattr(pview, "compute", _fake_compute())
    monkeypatch.setattr(pview, "load_history", _fake_history()[0])

    at = AppTest.from_string(_PERFORMANCE_SCRIPT).run()
    _assert_no_error(at)

    at.multiselect[0].set_value(["PEA principal", "Portefeuille démo"]).run()
    _assert_no_error(at)
    # Facettes calculées sur l'union des deux portefeuilles.
    assert "Énergie & Utilities" in at.multiselect[2].options
    at.multiselect[2].set_value(["Énergie & Utilities"]).run()
    _assert_no_error(at)

    table = at.dataframe[0].value
    # « PEA principal » n'a aucun titre de ce domaine : exclu du comparatif.
    assert table["Série"].tolist() == ["Portefeuille démo", "CAC 40", "S&P 500"]
    row = table[table["Série"] == "Portefeuille démo"].iloc[0]
    assert row["Variation période (%)"] == pytest.approx(-3.3)
    captions = " ".join(caption.value for caption in at.caption)
    assert "🎯 Portefeuille démo : 1 lignes sur 2 retenues — 50 % de la valeur" in (
        captions
    )
    assert "Total (Énergie & Utilities · Valeur)" in captions
    assert "hors périmètre : Air Liquide" in captions
    assert "Hors périmètre (aucune ligne couverte) : PEA principal." in captions


def test_performance_page_reports_missing_history(demo_portfolios, monkeypatch):
    monkeypatch.setattr(pview, "compute", _fake_compute())
    monkeypatch.setattr(pview, "load_history", lambda symbols, period: {})

    at = AppTest.from_string(_PERFORMANCE_SCRIPT).run()
    _assert_no_error(at)

    assert any("N/A" in info.value for info in at.info)
    assert not at.dataframe
    captions = " ".join(caption.value for caption in at.caption)
    assert "Sans historique : PEA principal, CAC 40, S&P 500." in captions
