"""Tests de la logique de performance (module ``market_screener.performance``)."""

from __future__ import annotations

import pandas as pd
import pytest

from market_screener import performance as perf
from market_screener import portfolio as pf


def test_curve_return_computes_period_change():
    dates = pd.to_datetime(["2026-11-28", "2026-11-30"])
    series = pd.Series([100.0, 110.0], index=dates)

    assert perf.curve_return(series) == pytest.approx(10.0)


def test_curve_return_ignores_leading_missing_points():
    dates = pd.to_datetime(["2026-11-28", "2026-11-29", "2026-11-30"])
    series = pd.Series([float("nan"), 100.0, 90.0], index=dates)

    assert perf.curve_return(series) == pytest.approx(-10.0)


def test_curve_return_is_none_when_not_priced():
    dates = pd.to_datetime(["2026-11-28", "2026-11-30"])

    assert perf.curve_return(pd.Series([100.0, float("nan")], index=dates)) is None
    assert perf.curve_return(pd.Series([0.0, 10.0], index=dates)) is None
    assert perf.curve_return(pd.Series(dtype="float64")) is None


def test_has_enough_history_requires_two_priced_points():
    dates = pd.to_datetime(["2026-11-28", "2026-11-29", "2026-11-30"])

    assert perf.has_enough_history(pd.Series([100.0, float("nan"), 110.0], index=dates))
    assert not perf.has_enough_history(
        pd.Series([100.0, float("nan"), float("nan")], index=dates)
    )


def test_performance_table_reports_change_and_spreads():
    dates = pd.to_datetime(["2026-11-28", "2026-11-30"])
    curves = {
        "PEA principal": pd.Series([100.0, 110.0], index=dates),
        "CAC 40": pd.Series([8000.0, 8080.0], index=dates),
    }

    table = perf.performance_table(curves, ["CAC 40"])

    assert table["Série"].tolist() == ["PEA principal", "CAC 40"]
    row = table[table["Série"] == "PEA principal"].iloc[0]
    assert row["Variation période (%)"] == pytest.approx(10.0)
    assert row["Écart vs CAC 40 (pp)"] == "+9,0"
    # La référence elle-même n'a pas d'écart : tiret.
    bench = table[table["Série"] == "CAC 40"].iloc[0]
    assert bench["Écart vs CAC 40 (pp)"] == "—"


def test_performance_table_leaves_spread_empty_when_curve_is_missing():
    dates = pd.to_datetime(["2026-11-28", "2026-11-30"])
    curves = {
        "PEA principal": pd.Series([100.0, 110.0], index=dates),
        "Sans historique": pd.Series([float("nan")] * 2, index=dates),
        "CAC 40": pd.Series([8000.0, 8080.0], index=dates),
    }

    table = perf.performance_table(curves, ["CAC 40"])

    missing = table[table["Série"] == "Sans historique"].iloc[0]
    assert pd.isna(missing["Variation période (%)"])
    assert missing["Écart vs CAC 40 (pp)"] == ""


# --- Note du portefeuille sur 20 ------------------------------------------------


def _curve(values: list[float]) -> pd.Series:
    index = pd.bdate_range("2026-01-02", periods=len(values))
    return pd.Series(values, index=index)


def _row(name: str, symbol: str | None, value: float = 100.0, currency=None):
    return pf.HoldingValuation(
        pf.Holding(name, 1, symbol=symbol), value=value, weight=0.5, currency=currency
    )


def test_benchmark_catalog_is_grouped_and_consistent():
    labels = [label for _, label, _ in perf.EVOLUTION_BENCHMARKS]

    assert len(labels) == len(set(labels))
    assert list(perf.BENCHMARK_GROUPS) == ["Indices", "ETF", "Or", "Cryptos"]
    assert set(perf.BENCHMARK_BY_NAME) == set(labels)
    assert all(
        perf.BENCHMARK_GROUP_OF[label] == group
        for group, label, _ in perf.EVOLUTION_BENCHMARKS
    )
    assert set(perf.benchmark_symbols()) == {
        symbol for _, _, symbol in perf.EVOLUTION_BENCHMARKS
    }


def test_benchmark_defaults_cover_pea_etfs_and_cac40():
    assert perf.EVOLUTION_BENCHMARK_DEFAULTS == (
        "ETF CAC 40 (PEA)",
        "ETF S&P 500 (PEA)",
        "ETF MSCI Emerging (PEA)",
        "ETF Nasdaq-100 (PEA)",
        "CAC 40",
    )
    assert set(perf.EVOLUTION_BENCHMARK_DEFAULTS) <= set(perf.BENCHMARK_BY_NAME)


def test_score_performance_uses_gap_against_reference():
    item = perf._score_performance(12.0, "CAC 40", 8.0)
    # 10 points + 0,5 point par pp d'avance (4 pp).
    assert item.score == pytest.approx(12.0)
    assert "CAC 40" in item.detail

    lagging = perf._score_performance(-5.0, "CAC 40", 8.0)
    assert lagging.score == pytest.approx(3.5)


def test_score_performance_is_clamped_between_0_and_20():
    assert perf._score_performance(50.0, "CAC 40", 0.0).score == 20.0
    assert perf._score_performance(-50.0, "CAC 40", 0.0).score == 0.0


def test_score_performance_is_na_without_data():
    assert perf._score_performance(None, "CAC 40", 8.0).score is None
    assert perf._score_performance(10.0, None, None).score is None


def test_score_diversity_scales_with_holdings_and_domains():
    rows = [
        _row("LVMH", "MC.PA"),
        _row("Air Liquide", "AI.PA"),
        _row("Total", "TTE.PA"),
        _row("Ipsen", "IPN.PA"),
    ]

    item = perf._score_diversity(rows)

    # 4 titres (4/10) + 4 domaines (4/5) → 4 + 8.
    assert item.score == pytest.approx(12.0)
    assert "4 titre(s)" in item.detail
    assert "4 domaine(s)" in item.detail


def test_score_risk_is_na_on_short_window():
    item = perf._score_risk(_curve([100.0] * 10))

    assert item.score is None
    assert "trop courte" in item.detail


def test_score_risk_rewards_stability_over_drawdowns():
    stable = _curve([100.0 + index * 0.1 for index in range(40)])
    wild = _curve([100.0, 90.0] * 20)

    assert perf._score_risk(stable).score > perf._score_risk(wild).score


def test_score_concentration_penalizes_a_single_large_holding():
    item = perf._score_concentration([_row("LVMH", "MC.PA")])

    assert item.score == 0.0
    assert "100 %" in item.detail

    spread = perf._score_concentration(
        [_row(f"T{i}", f"T{i}.PA", value=10.0) for i in range(20)]
    )
    # 5 % par titre, sous le seuil de 5 % : note complète.
    assert spread.score == pytest.approx(20.0)

    middle = perf._score_concentration(
        [_row(f"T{i}", f"T{i}.PA", value=10.0) for i in range(10)]
    )
    # 10 % par titre : entre 5 % (20 pts) et 30 % (0 pt) → 16 points.
    assert middle.score == pytest.approx(16.0)


def test_score_currency_penalizes_foreign_exposure():
    european = perf._score_currency([_row("LVMH", "MC.PA", value=100.0)])
    assert european.score == pytest.approx(20.0)

    quarter_foreign = perf._score_currency(
        [
            _row("LVMH", "MC.PA", value=75.0),
            _row("Prosus", "PRX.AS", value=25.0, currency="GBp"),
        ]
    )
    # 25 % hors euro : au milieu de 0 % (20 pts) et 50 % (0 pt).
    assert quarter_foreign.score == pytest.approx(10.0)

    half_foreign = perf._score_currency(
        [
            _row("LVMH", "MC.PA", value=50.0),
            _row("Prosus", "PRX.AS", value=50.0, currency="GBp"),
        ]
    )
    assert half_foreign.score == pytest.approx(0.0)

    all_foreign = perf._score_currency(
        [_row("Prosus", "PRX.AS", value=100.0, currency="GBp")]
    )
    assert all_foreign.score == 0.0


def test_score_portfolio_averages_available_criteria_only():
    rows = [_row("LVMH", "MC.PA")]
    curve = _curve([100.0] * 40)

    score = perf.score_portfolio(rows, curve, "CAC 40", 0.0)

    available = [item.score for item in score.items if item.score is not None]
    assert score.overall == pytest.approx(sum(available) / len(available))
    assert [item.name for item in score.items] == list(perf.SCORE_CRITERION_NAMES)


def test_score_portfolio_is_na_when_curve_missing():
    score = perf.score_portfolio([_row("LVMH", "MC.PA")], None, None, None)

    assert score.items[0].score is None  # performance
    assert score.items[2].score is None  # risque
    # Les critères structurels (diversité, concentration, devises) restent notés.
    assert score.items[1].score is not None
    assert score.items[3].score is not None
    assert score.items[4].score is not None


def test_evolution_chart_overlays_selection_curve():
    dates = pd.to_datetime(["2026-11-28", "2026-11-29", "2026-11-30"])
    series = pd.DataFrame({"Date": dates, "Valeur (€)": [260.0, 261.0, 262.0]})
    selection = pd.Series([200.0, 201.0, 202.0], index=dates)

    spec = perf._evolution_chart(series, selection=selection).to_dict()

    marks = [layer["mark"] for layer in spec["layer"]]
    assert [mark["type"] for mark in marks] == ["area", "line", "line"]
    assert marks[1]["color"] == "#1e88e5"
    assert marks[2]["color"] == "#34D399"


def test_evolution_chart_without_selection_keeps_original_rendering():
    dates = pd.to_datetime(["2026-11-28", "2026-11-29"])
    series = pd.DataFrame({"Date": dates, "Valeur (€)": [260.0, 262.0]})

    spec = perf._evolution_chart(series).to_dict()

    marks = [layer["mark"] for layer in spec["layer"]]
    assert [mark["type"] for mark in marks] == ["area", "line"]
