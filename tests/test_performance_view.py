"""Tests de la vue « Performance » : comparatif portefeuilles, références, note /20."""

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
    "^FCHI": [8000.0, 8040.0, 8080.0],  # +1,0 %
    "^GSPC": [7000.0, 7100.0, 7050.0],  # +0,7 %
    "CW8.PA": [100.0, 100.5, 101.0],  # +1,0 %
    "PSP5.PA": [100.0, 101.0, 102.0],  # +2,0 %
    "PANX.PA": [100.0, 99.0, 99.5],  # -0,5 %
    "PAEEM.PA": [100.0, 100.8, 101.6],  # +1,6 %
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
    # Un champ de références par groupe (Indices, ETF, Or, Cryptos).
    fields = {item.key: item for item in at.multiselect}
    assert list(fields) == [
        "performance-portfolios",
        "performance-benchmarks-Indices",
        "performance-benchmarks-Or",
        "performance-benchmarks-ETF",
        "performance-benchmarks-Cryptos",
    ]
    # Défauts : portefeuille actif + les cinq références cochées par défaut
    # (les or et cryptos n'ont pas d'historique dans le faux, donc vides).
    assert fields["performance-portfolios"].value == ["PEA principal"]
    assert fields["performance-benchmarks-Indices"].value == ["CAC 40"]
    assert set(fields["performance-benchmarks-ETF"].value) == {
        "ETF CAC 40 (PEA)",
        "ETF S&P 500 (PEA)",
        "ETF Nasdaq-100 (PEA)",
        "ETF MSCI Emerging (PEA)",
    }
    assert fields["performance-benchmarks-Or"].value == []
    assert fields["performance-benchmarks-Cryptos"].value == []
    # Un seul fetch groupé pour les références, puis un fetch par portefeuille.
    assert fetched[0] == (pview.benchmark_symbols(), "1y")
    assert fetched[1] == (("MC.PA",), "1y")
    assert len(at.dataframe) == 2
    table = at.dataframe[0].value
    assert list(table.columns) == [
        "Série",
        "Variation période (%)",
        "Écart vs CAC 40 (pp)",
        "Écart vs ETF CAC 40 (PEA) (pp)",
        "Écart vs ETF S&P 500 (PEA) (pp)",
        "Écart vs ETF MSCI Emerging (PEA) (pp)",
        "Écart vs ETF Nasdaq-100 (PEA) (pp)",
    ]
    assert table["Série"].tolist() == [
        "PEA principal",
        "CAC 40",
        "ETF CAC 40 (PEA)",
        "ETF S&P 500 (PEA)",
        "ETF MSCI Emerging (PEA)",
        "ETF Nasdaq-100 (PEA)",
    ]
    row = table[table["Série"] == "PEA principal"].iloc[0]
    assert row["Variation période (%)"] == pytest.approx(2.0)
    assert row["Écart vs CAC 40 (pp)"] == "+1,0"
    captions = " ".join(caption.value for caption in at.caption)
    assert "Méthode : reconstruction quantités actuelles" in captions


def test_performance_page_renders_score(demo_portfolios, monkeypatch):
    """Note /20 sur la fenêtre : critères, N/A sur fenêtre courte, explication."""
    monkeypatch.setattr(pview, "compute", _fake_compute())
    monkeypatch.setattr(pview, "load_history", _fake_history()[0])

    at = AppTest.from_string(_PERFORMANCE_SCRIPT).run()
    _assert_no_error(at)

    assert "🎯 Note du portefeuille sur 20" in [item.value for item in at.subheader]
    score_table = at.dataframe[1].value
    assert score_table["Critère"].tolist() == [
        "Performance vs référence",
        "Diversité",
        "Risque (fenêtre)",
        "Concentration",
        "Devises",
        "Global",
    ]
    # +2,0 % vs CAC 40 +1,0 % → 10,5 ; un titre / un domaine → 3,0 ;
    # 3 points de courbe → risque N/A ; 100 % concentré → 0,0 ; 100 % EUR → 20,0.
    assert score_table["PEA principal"].tolist() == [
        "10.5",
        "3.0",
        "N/A",
        "0.0",
        "20.0",
        "8.4",
    ]
    assert any(
        "PEA principal : explication de la note" in expander.label
        for expander in at.expander
    )
    captions = " ".join(caption.value for caption in at.caption)
    assert "Note /20 calculée sur la période sélectionnée" in captions


def test_performance_page_hides_references_without_curve(demo_portfolios, monkeypatch):
    """Une référence sans historique sur la période n'est pas proposée."""
    closes = {symbol: values for symbol, values in CLOSES.items() if symbol != "^GSPC"}
    monkeypatch.setattr(pview, "compute", _fake_compute())
    monkeypatch.setattr(pview, "load_history", _fake_history(closes)[0])

    at = AppTest.from_string(_PERFORMANCE_SCRIPT).run()
    _assert_no_error(at)

    indices = at.multiselect[1]
    assert "S&P 500" not in indices.options
    assert "CAC 40" in indices.options
    table = at.dataframe[0].value
    assert "S&P 500" not in table["Série"].tolist()


def test_performance_page_switches_period_to_five_years(demo_portfolios, monkeypatch):
    monkeypatch.setattr(pview, "compute", _fake_compute())
    load_history, fetched = _fake_history()
    monkeypatch.setattr(pview, "load_history", load_history)

    at = AppTest.from_string(_PERFORMANCE_SCRIPT).run()
    _assert_no_error(at)

    at.radio[0].set_value("5 ans").run()
    _assert_no_error(at)

    # Le dernier run a tout refetché sur 5 ans.
    assert fetched[-2:] == [
        (pview.benchmark_symbols(), "5y"),
        (("MC.PA",), "5y"),
    ]


def test_performance_page_reports_missing_history(demo_portfolios, monkeypatch):
    monkeypatch.setattr(pview, "compute", _fake_compute())
    monkeypatch.setattr(pview, "load_history", lambda symbols, period: {})

    at = AppTest.from_string(_PERFORMANCE_SCRIPT).run()
    _assert_no_error(at)

    assert any("N/A" in info.value for info in at.info)
    assert not at.dataframe
    # Aucune référence sans historique n'est proposée comme option.
    for field in at.multiselect[1:]:
        assert field.options == []
    captions = " ".join(caption.value for caption in at.caption)
    assert "Sans historique : PEA principal." in captions
