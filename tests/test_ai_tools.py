"""Tests des outils du LLM : logique mockée et garde de sérialisation JSON."""

from __future__ import annotations

import json
from datetime import datetime, timezone

import numpy as np
import pandas as pd
import pytest

from market_screener import ai_tools
from market_screener import performance_view as perf_view
from market_screener import portfolio as pf
from market_screener import portfolio_store as store
from market_screener.providers.types import NewsArticle


def _fake_compute(prices: dict[str, float]):
    """Valorisation déterministe : quantité × prix (devise unique, euros)."""

    def compute(holdings, cash=0.0):
        rows = []
        for holding in holdings:
            price = prices.get((holding.symbol or "").upper())
            value = holding.quantity * price if price else None
            rows.append((holding, value))
        total = sum(value for _, value in rows if value)
        out = [
            pf.HoldingValuation(
                holding=holding,
                price=prices.get((holding.symbol or "").upper()),
                currency="EUR",
                value=value,
                weight=(value / total) if value is not None and total else None,
            )
            for holding, value in rows
        ]
        summary = pf.PortfolioSummary(
            total_value=total + cash,
            day_change=None,
            day_change_percent=None,
            total_cost=None,
            gain=None,
            gain_percent=None,
            holdings_count=len(out),
            priced_count=sum(1 for row in out if row.value is not None),
            holdings_value=total,
            cash=cash,
        )
        return out, summary

    return compute


PRICES = {"MC.PA": 600.0, "AI.PA": 100.0, "IWDA.L": 100.0}


@pytest.fixture
def active_portfolio(tmp_path, monkeypatch):
    """Portefeuille actif : 10 LVMH (PRU 500), 5 Air Liquide, 2 000 € espèces."""
    # Isoler du ``portefeuille.json`` du développeur (migration du 1er lancement).
    monkeypatch.setattr(pf, "DEFAULT_STORE", tmp_path / "portefeuille.json")
    store.ensure_portfolios()
    store.add_holding(
        store.DEFAULT_ID, pf.Holding("LVMH", 10, symbol="MC.PA", unit_cost=500)
    )
    store.add_holding(
        store.DEFAULT_ID, pf.Holding("Air Liquide", 5, symbol="AI.PA", unit_cost=100)
    )
    store.set_cash(store.DEFAULT_ID, 2000.0)
    return store.active()


def _patch_scoring(monkeypatch, curve=None):
    """Mocke la courbe de portefeuille et la référence de la note /20."""
    monkeypatch.setattr(ai_tools, "load_history", lambda symbols, period: {})
    monkeypatch.setattr(perf_view, "_portfolio_curve", lambda rows, period: (curve, []))
    if curve is None:
        monkeypatch.setattr(perf_view, "_reference_frame", lambda entry: None)
    else:
        reference = pd.DataFrame({"Close": pd.Series([100.0, 102.0])})
        monkeypatch.setattr(perf_view, "_reference_frame", lambda entry: reference)


# --- get_portfolio ------------------------------------------------------------------


def test_get_portfolio(active_portfolio, monkeypatch):
    monkeypatch.setattr(ai_tools, "compute", _fake_compute(PRICES))
    result = ai_tools.run_tool("get_portfolio", {})
    assert "erreur" not in result
    json.dumps(result)
    assert result["valeur_totale_eur"] == 10 * 600 + 5 * 100 + 2000
    assert result["valeur_titres_eur"] == 6500.0
    assert result["especes_eur"] == 2000.0
    assert result["nombre_de_lignes"] == 2
    lvmh = next(item for item in result["titres"] if item["symbole"] == "MC.PA")
    assert lvmh["valeur_eur"] == 6000.0
    assert lvmh["poids_pct"] == pytest.approx(6000.0 / 6500.0 * 100, abs=0.01)


# --- get_score ------------------------------------------------------------------------


def test_get_score(active_portfolio, monkeypatch):
    monkeypatch.setattr(ai_tools, "compute", _fake_compute(PRICES))
    curve = pd.Series([100.0, 110.0])  # +10 %
    _patch_scoring(monkeypatch, curve)
    result = ai_tools.run_tool("get_score", {"period": "1y"})
    assert "erreur" not in result
    json.dumps(result)
    assert result["periode"] == "1y"
    assert result["reference"] == "CAC 40"
    assert result["variation_reference_pct"] == pytest.approx(2.0)
    assert result["note_sur_20"] is not None
    assert result["criteres"]


def test_get_score_invalid_period_defaults(active_portfolio, monkeypatch):
    monkeypatch.setattr(ai_tools, "compute", _fake_compute(PRICES))
    _patch_scoring(monkeypatch, pd.Series([100.0, 110.0]))
    result = ai_tools.run_tool("get_score", {"period": "9 ans"})
    assert result["periode"] == "1y"


# --- get_benchmarks -------------------------------------------------------------------


def test_get_benchmarks(active_portfolio, monkeypatch):
    closes = {
        "^FCHI": [100.0, 101.0],
        "PSP5.PA": [100.0, 99.0],
        "IWDA.L": [100.0, 102.0],
        "GLD": [100.0, 103.0],
        "BTC-USD": [100.0, 98.0],
    }
    monkeypatch.setattr(
        ai_tools, "load_history", lambda symbols, period: {s: s for s in symbols}
    )

    def fake_reference(entry):
        return pd.DataFrame({"Close": pd.Series(closes[entry])})

    monkeypatch.setattr(perf_view, "_reference_frame", fake_reference)
    result = ai_tools.run_tool("get_benchmarks", {"period": "5y"})
    assert "erreur" not in result
    json.dumps(result)
    assert result["periode"] == "5y"
    by_name = {item["reference"]: item for item in result["references"]}
    assert len(by_name) == len(ai_tools.BENCHMARK_TOOL_SET)
    assert by_name["CAC 40"]["variation_pct"] == pytest.approx(1.0)
    assert by_name["Bitcoin (BTC)"]["variation_pct"] == pytest.approx(-2.0)


# --- get_fundamentals -----------------------------------------------------------------


def test_get_fundamentals(monkeypatch):
    def fake_fetch(ticker):
        return {
            "currentPrice": 600.0,
            "forwardPE": float("nan"),
            "returnOnEquity": np.float64(0.2),
        }

    monkeypatch.setattr(ai_tools, "fetch_fundamentals", fake_fetch)
    result = ai_tools.run_tool("get_fundamentals", {"symbol": "MC.PA"})
    assert "erreur" not in result
    json.dumps(result)
    assert result["valeurs"]["currentPrice"] == 600.0
    assert result["valeurs"]["forwardPE"] is None  # NaN → None
    assert result["valeurs"]["returnOnEquity"] == pytest.approx(0.2)


def test_get_fundamentals_unavailable(monkeypatch):
    def fake_fetch(ticker):
        raise RuntimeError("fournisseur en panne")

    monkeypatch.setattr(ai_tools, "fetch_fundamentals", fake_fetch)
    result = ai_tools.run_tool("get_fundamentals", {"symbol": "MC.PA"})
    assert "erreur" in result
    assert "panne" in result["erreur"]


def test_get_fundamentals_missing_symbol():
    result = ai_tools.run_tool("get_fundamentals", {"symbol": "  "})
    assert "erreur" in result


# --- get_news ------------------------------------------------------------------------


def test_get_news(monkeypatch):
    def fake_fetch(ticker, count=10):
        assert count <= 10
        return [
            NewsArticle(
                title="LVMH : résultats en hausse",
                url="https://exemple.fr/actu",
                publisher="Exemple",
                published_at=datetime(2026, 12, 1, tzinfo=timezone.utc),
            )
        ]

    monkeypatch.setattr(ai_tools, "fetch_news", fake_fetch)
    result = ai_tools.run_tool("get_news", {"symbol": "MC.PA", "count": 99})
    assert "erreur" not in result
    json.dumps(result)
    article = result["articles"][0]
    assert article["titre"] == "LVMH : résultats en hausse"
    assert article["source"] == "Exemple"
    assert article["date"] == "2026-12-01"


# --- get_universe_rank ----------------------------------------------------------------


def test_get_universe_rank(monkeypatch):
    frame = pd.DataFrame(
        [
            {
                "ticker_yf": "MC.PA",
                "name": "LVMH",
                "country": "France",
                "exchange": "EPA",
                "sector": "Luxe",
                "theme": "Consommation",
                "status": "ACTIVE",
            },
            {
                "ticker_yf": "BNP.PA",
                "name": "BNP Paribas",
                "country": "France",
                "exchange": "EPA",
                "sector": "Finance",
                "theme": None,
                "status": "ACTIVE",
            },
            {
                "ticker_yf": "SOGN.PA",
                "name": "Société Générale",
                "country": "France",
                "exchange": "EPA",
                "sector": "Finance",
                "theme": "Finance",
                "status": "ACTIVE",
            },
        ]
    )
    monkeypatch.setattr(ai_tools.universe_mod, "load_universe", lambda: frame)
    result = ai_tools.run_tool("get_universe_rank", {"symbol": "mc.pa"})
    assert "erreur" not in result
    json.dumps(result)
    assert result["dans_l_univers"] is True
    assert result["titre"] == "LVMH"
    assert result["secteur"] == "Luxe"
    assert result["titres_meme_secteur"] == 1
    same_sector = ai_tools.run_tool("get_universe_rank", {"symbol": "BNP.PA"})
    assert same_sector["titres_meme_secteur"] == 2
    absent = ai_tools.run_tool("get_universe_rank", {"symbol": "AAPL"})
    assert absent["dans_l_univers"] is False
    assert absent["taille_de_l_univers"] == 3


def test_get_universe_rank_without_database(monkeypatch):
    monkeypatch.setattr(ai_tools.universe_mod, "load_universe", lambda: None)
    result = ai_tools.run_tool("get_universe_rank", {"symbol": "MC.PA"})
    assert "erreur" in result
    assert "univers" in result["erreur"].lower()


# --- simulate_trade -------------------------------------------------------------------


def _patch_buy_quote(monkeypatch):
    """Cours de valorisation des titres achetés mais non détenus."""
    from market_screener.data import Quote
    from market_screener.providers.base import Sourced

    stamp = datetime(2026, 12, 4, tzinfo=timezone.utc)
    quotes = {"IWDA.L": Quote("IWDA.L", 100.0, currency="EUR")}
    monkeypatch.setattr(
        ai_tools,
        "load_quotes",
        lambda symbols: Sourced({s: quotes.get(s) for s in symbols}, "test", stamp),
    )


def test_simulate_trade_full_sell_and_buy(active_portfolio, monkeypatch):
    monkeypatch.setattr(ai_tools, "compute", _fake_compute(PRICES))
    _patch_buy_quote(monkeypatch)
    _patch_scoring(monkeypatch, pd.Series([100.0, 105.0]))
    result = ai_tools.run_tool(
        "simulate_trade",
        {
            "sells": [{"symbol": "AI.PA", "quantity": 5}],
            "buys": [{"symbol": "IWDA.L", "amount_eur": 2000.0}],
        },
    )
    assert "erreur" not in result
    json.dumps(result)
    assert result["avant"]["valeur_totale_eur"] == 6500 + 2000
    # Vente intégrale d'Air Liquide + 20 IWDA.L à 100 €, espèces épuisées.
    assert result["apres"]["valeur_totale_eur"] == 6000 + 2000
    assert result["apres"]["especes_eur"] == 0.0
    assert any("vente intégrale" in op for op in result["operations"])
    assert any("IWDA.L" in op for op in result["operations"])
    # La simulation n'écrit jamais dans le registre.
    assert len(store.active().holdings) == 2


def test_simulate_trade_partial_sell_and_merge_pru(active_portfolio, monkeypatch):
    seen: list[list] = []
    base = _fake_compute(PRICES)

    def recording(holdings, cash=0.0):
        seen.append(list(holdings))
        return base(holdings, cash)

    monkeypatch.setattr(ai_tools, "compute", recording)
    _patch_scoring(monkeypatch, pd.Series([100.0, 105.0]))
    result = ai_tools.run_tool(
        "simulate_trade",
        {
            "sells": [{"symbol": "MC.PA", "quantity": 4}],
            "buys": [{"symbol": "MC.PA", "amount_eur": 600.0}],
        },
    )
    assert result["erreurs"] == []
    # 10 − 4 vendus + 1 acheté (600 € / 600 €) = 7, PRU pondéré (500×6+600)/7.
    after = next(h for h in seen[-1] if h.symbol == "MC.PA")
    assert after.quantity == pytest.approx(7.0)
    assert after.unit_cost == pytest.approx((500 * 6 + 600 * 1) / 7)
    assert result["apres"]["especes_eur"] == 2000.0 - 600.0


def test_simulate_trade_errors(active_portfolio, monkeypatch):
    monkeypatch.setattr(ai_tools, "compute", _fake_compute({"MC.PA": 600.0}))
    _patch_scoring(monkeypatch)
    result = ai_tools.run_tool(
        "simulate_trade",
        {
            "sells": [{"symbol": "AAPL", "quantity": 1}],
            "buys": [{"symbol": "AAPL", "amount_eur": 100.0}],
        },
    )
    assert any("n'est pas dans le portefeuille" in err for err in result["erreurs"])
    assert any("cours indisponible" in err for err in result["erreurs"])
    assert result["operations"] == []


# --- Registry et sérialisation --------------------------------------------------------


def test_declarations_cover_all_tools():
    declarations = ai_tools.declarations()
    assert {item["name"] for item in declarations} == set(ai_tools.TOOLS)
    for declaration in declarations:
        assert declaration["description"]
        assert declaration["parameters"]["type"] == "object"


def test_run_tool_unknown():
    result = ai_tools.run_tool("get_magic", {})
    assert "erreur" in result
    assert "get_magic" in result["erreur"]


def test_run_tool_bad_arguments():
    result = ai_tools.run_tool("get_fundamentals", {"symbole": "MC.PA"})
    assert "erreur" in result


@pytest.mark.parametrize(
    "call",
    [
        ("get_portfolio", {}),
        ("get_score", {"period": "1y"}),
        ("get_benchmarks", {"period": "6mo"}),
        ("get_fundamentals", {"symbol": "MC.PA"}),
        ("get_news", {"symbol": "MC.PA", "count": 3}),
        ("get_universe_rank", {"symbol": "MC.PA"}),
        ("simulate_trade", {"sells": [], "buys": []}),
    ],
)
def test_tool_results_are_json_serializable(active_portfolio, monkeypatch, call):
    """Garde : chaque résultat d'outil passe dans ``json.dumps``."""
    monkeypatch.setattr(ai_tools, "compute", _fake_compute(PRICES))
    _patch_scoring(monkeypatch, pd.Series([100.0, 105.0]))
    monkeypatch.setattr(
        ai_tools,
        "fetch_fundamentals",
        lambda ticker: {"currentPrice": 600.0, "freeCashflow": float("nan")},
    )
    monkeypatch.setattr(
        ai_tools,
        "fetch_news",
        lambda ticker, count=10: [NewsArticle(title="t", url="u", publisher="p")],
    )
    frame = pd.DataFrame(
        [
            {
                "ticker_yf": "MC.PA",
                "name": "LVMH",
                "country": "France",
                "exchange": "EPA",
                "sector": "Luxe",
                "theme": None,
                "status": "ACTIVE",
            }
        ]
    )
    monkeypatch.setattr(ai_tools.universe_mod, "load_universe", lambda: frame)
    name, arguments = call
    result = ai_tools.run_tool(name, arguments)
    assert "erreur" not in result
    json.dumps(result)


def test_tool_label():
    assert ai_tools.tool_label("get_news", {"symbol": "MC.PA"}) == (
        "📰 Actualités · MC.PA"
    )
    assert ai_tools.tool_label("get_portfolio", {}) == "💼 Portefeuille"
    assert ai_tools.tool_label("get_score", {"period": "5y"}) == "🎯 Note /20 · 5y"
    assert ai_tools.tool_label("inconnu", {}) == "inconnu"
