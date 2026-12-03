"""Tests de la logique de performance (module ``market_screener.performance``)."""

from __future__ import annotations

import pandas as pd
import pytest

from market_screener import performance as perf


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
