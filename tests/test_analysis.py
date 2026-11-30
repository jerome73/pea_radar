"""Tests du module analysis (fonctions pures, aucune donnée réseau)."""

import numpy as np
import pandas as pd
import pytest

from market_screener.analysis import (
    ACTION_KEEP,
    ACTION_SELL,
    ACTION_STRENGTHEN,
    FAVORABLE,
    LONG_TERM,
    MEDIUM_TERM,
    NEUTRAL,
    SHORT_TERM,
    UNFAVORABLE,
    VERDICT_INSUFFICIENT,
    VERDICT_INTERESTING,
    VERDICT_NEUTRAL,
    VERDICT_UNATTRACTIVE,
    HorizonAssessment,
    Signal,
    annualised_volatility,
    assess,
    assess_horizon,
    moving_average,
    performance,
    recommend,
    rsi,
)


def prices(values) -> pd.Series:
    values = list(values)
    index = pd.bdate_range("2025-01-01", periods=len(values))
    return pd.Series(values, index=index, dtype=float)


def steady(start: float, daily_rate: float, sessions: int = 260) -> pd.Series:
    return prices(start * (1 + daily_rate) ** np.arange(sessions))


HEALTHY = {
    "returnOnEquity": 0.25,
    "profitMargins": 0.20,
    "debtToEquity": 50.0,
    "currentRatio": 2.0,
    "freeCashflow": 1e9,
    "revenueGrowth": 0.10,
    "forwardPE": 12.0,
}

FRAGILE = {
    "returnOnEquity": 0.02,
    "profitMargins": -0.05,
    "debtToEquity": 350.0,
    "currentRatio": 0.6,
    "freeCashflow": -2e8,
    "revenueGrowth": -0.08,
    "forwardPE": -4.0,
}


# --- Indicateurs -------------------------------------------------------------


def test_rsi_extremes():
    assert rsi(steady(100, 0.01)) == pytest.approx(100.0)
    assert rsi(steady(100, -0.01)) == pytest.approx(0.0)
    assert rsi(prices([100] * 30)) == 50.0


def test_rsi_needs_enough_points():
    assert rsi(prices(range(10))) is None


def test_performance_and_moving_average():
    close = prices([100, 110, 121])
    assert performance(close, 2) == pytest.approx(0.21)
    assert performance(close, 3) is None
    assert moving_average(close, 3) == pytest.approx(110.333, rel=1e-3)
    assert moving_average(close, 4) is None


def test_volatility_is_zero_for_constant_growth():
    assert annualised_volatility(steady(100, 0.001), 21) == pytest.approx(0, abs=1e-9)
    assert annualised_volatility(prices([1, 2]), 21) is None


# --- Horizons ----------------------------------------------------------------


def test_long_term_healthy_company_is_interesting():
    result = assess_horizon(LONG_TERM, steady(100, 0), HEALTHY)

    assert result.verdict == VERDICT_INTERESTING
    assert result.score == pytest.approx(1.0)
    assert all(s.score == FAVORABLE for s in result.signals)
    assert "rentabilité élevée (ROE 25 %)" in result.reasoning
    assert "valorisation attractive" in result.reasoning
    assert result.missing == ()


def test_long_term_fragile_company_is_unattractive():
    result = assess_horizon(LONG_TERM, steady(100, 0), FRAGILE)

    assert result.verdict == VERDICT_UNATTRACTIVE
    assert result.score == pytest.approx(-1.0)
    assert "➖" in result.reasoning and "➕" not in result.reasoning
    assert "pertes attendues" in result.reasoning
    assert "consomme du cash" in result.reasoning


def test_missing_data_is_ignored_and_reported():
    bank_like = {"returnOnEquity": 0.18, "profitMargins": 0.30, "forwardPE": 13.0}

    result = assess_horizon(LONG_TERM, steady(100, 0), bank_like)

    assert result.verdict == VERDICT_INTERESTING
    assert len(result.signals) == 3
    assert set(result.missing) == {
        "endettement",
        "liquidité",
        "free cash flow",
        "croissance du CA",
    }
    assert "Non disponible : " in result.reasoning


def test_insufficient_data():
    result = assess_horizon(LONG_TERM, steady(100, 0), {"returnOnEquity": 0.3})

    assert result.verdict == VERDICT_INSUFFICIENT
    assert result.score is None
    assert "Trop peu de données" in result.reasoning


def test_negative_equity_is_unfavorable():
    [signal] = [
        s
        for s in assess_horizon(
            LONG_TERM, steady(100, 0), {**HEALTHY, "debtToEquity": -120.0}
        ).signals
        if s.criterion == "dette/FP"
    ]
    assert signal.score == UNFAVORABLE
    assert signal.comment == "fonds propres négatifs"


def test_short_term_uses_price_action_only():
    falling = prices(list(np.linspace(100, 98, 230)) + list(np.linspace(98, 80, 30)))

    result = assess_horizon(SHORT_TERM, falling, HEALTHY)

    criteria = {s.criterion: s.score for s in result.signals}
    # Les fondamentaux (pourtant excellents) n'entrent pas dans le court terme.
    assert set(criteria) == {
        "RSI 14 j",
        "écart MM20",
        "perf. 1 mois",
        "volatilité annualisée",
    }
    assert criteria["écart MM20"] == UNFAVORABLE
    assert criteria["perf. 1 mois"] == UNFAVORABLE
    # RSI très bas = survente, lu comme rebond possible
    assert criteria["RSI 14 j"] == FAVORABLE
    # Baisse parfaitement régulière : volatilité quasi nulle
    assert criteria["volatilité annualisée"] == FAVORABLE
    assert result.verdict == VERDICT_NEUTRAL


def test_short_term_volatile_downtrend_is_unattractive():
    rng = np.random.default_rng(0)
    base = list(np.full(230, 100.0))
    crash = 100 * np.cumprod(1 + rng.normal(-0.01, 0.05, 30))
    result = assess_horizon(SHORT_TERM, prices(base + list(crash)), {})

    criteria = {s.criterion: s.score for s in result.signals}
    assert criteria["volatilité annualisée"] == UNFAVORABLE
    assert result.verdict == VERDICT_UNATTRACTIVE


def test_short_term_flat_market_explains_neutral_signals():
    result = assess_horizon(SHORT_TERM, prices([100, 102] * 130), {})

    assert result.verdict == VERDICT_NEUTRAL
    assert "Signaux neutres" in result.reasoning
    assert "cours proche de sa MM20" in result.reasoning


def test_medium_term_rising_trend_with_bullish_analysts():
    fundamentals = {
        "currentPrice": 100.0,
        "targetMeanPrice": 125.0,
        "numberOfAnalystOpinions": 20,
        "recommendationMean": 1.8,
        "earningsQuarterlyGrowth": 0.2,
    }

    result = assess_horizon(MEDIUM_TERM, steady(50, 0.003), fundamentals)

    assert result.verdict == VERDICT_INTERESTING
    assert result.score == pytest.approx(1.0)
    assert "tendance de fond haussière" in result.reasoning


def test_target_ignored_with_too_few_analysts():
    fundamentals = {
        "currentPrice": 100.0,
        "targetMeanPrice": 300.0,
        "numberOfAnalystOpinions": 1,
    }

    result = assess_horizon(MEDIUM_TERM, steady(100, 0), fundamentals)

    assert "objectif des analystes" in result.missing


def test_short_history_skips_long_moving_averages():
    result = assess_horizon(MEDIUM_TERM, steady(100, 0.001, sessions=60), {})

    assert "tendance MM50/MM200" in result.missing


@pytest.mark.parametrize(
    ("value", "expected"),
    [(0.20, FAVORABLE), (0.10, NEUTRAL), (0.05, NEUTRAL), (0.03, UNFAVORABLE)],
)
def test_margin_thresholds(value, expected):
    result = assess_horizon(
        LONG_TERM, steady(100, 0), {"profitMargins": value, "returnOnEquity": 0.1}
    )
    [margin] = [s for s in result.signals if s.criterion == "marge nette"]
    assert margin.score == expected


def test_non_numeric_fundamentals_are_ignored():
    junk = {"returnOnEquity": "n/a", "profitMargins": float("nan"), "forwardPE": True}

    result = assess_horizon(LONG_TERM, steady(100, 0), junk)

    assert result.signals == ()
    assert result.verdict == VERDICT_INSUFFICIENT


def test_assess_returns_three_horizons_in_order():
    results = assess(steady(100, 0.001), HEALTHY)

    assert [r.horizon for r in results] == [SHORT_TERM, MEDIUM_TERM, LONG_TERM]


# --- Avis de portefeuille -----------------------------------------------------

PRO = Signal("ROE", "25 %", FAVORABLE, "rentabilité élevée")
CON = Signal("dette/FP", "250 %", UNFAVORABLE, "endettement lourd")


def assessment(horizon, verdict, score=0.5, signals=()):
    return HorizonAssessment(
        horizon=horizon,
        verdict=verdict,
        score=score,
        reasoning="",
        signals=tuple(signals),
    )


def test_recommend_strengthens_interesting_long_term():
    result = recommend(
        [
            assessment(MEDIUM_TERM, VERDICT_NEUTRAL, 0.0),
            assessment(LONG_TERM, VERDICT_INTERESTING, 0.5, [PRO]),
        ],
        weight=0.05,
    )

    assert result.action == ACTION_STRENGTHEN
    assert "rentabilité élevée (ROE 25 %)" in result.reasoning
    assert "Moyen terme : neutre" in result.reasoning


def test_recommend_sells_unattractive_long_term():
    result = recommend(
        [
            assessment(MEDIUM_TERM, VERDICT_NEUTRAL, 0.0),
            assessment(LONG_TERM, VERDICT_UNATTRACTIVE, -0.5, [CON]),
        ]
    )

    assert result.action == ACTION_SELL
    assert "endettement lourd (dette/FP 250 %)" in result.reasoning


def test_recommend_does_not_strengthen_heavy_position():
    assessments = [
        assessment(MEDIUM_TERM, VERDICT_NEUTRAL, 0.0),
        assessment(LONG_TERM, VERDICT_INTERESTING, 0.5, [PRO]),
    ]

    result = recommend(assessments, weight=0.2)

    assert result.action == ACTION_KEEP
    assert "20 %" in result.reasoning
    assert "sans renforcer" in result.reasoning


def test_recommend_keeps_contradictory_signals():
    strong_long_term = [
        assessment(MEDIUM_TERM, VERDICT_UNATTRACTIVE, -0.5),
        assessment(LONG_TERM, VERDICT_INTERESTING, 0.5, [PRO]),
    ]
    weak_long_term = [
        assessment(MEDIUM_TERM, VERDICT_INTERESTING, 0.5),
        assessment(LONG_TERM, VERDICT_UNATTRACTIVE, -0.5, [CON]),
    ]

    for assessments in (strong_long_term, weak_long_term):
        result = recommend(assessments, weight=0.05)
        assert result.action == ACTION_KEEP
        assert "contradictoires" in result.reasoning


def test_recommend_keeps_neutral_long_term():
    result = recommend([assessment(LONG_TERM, VERDICT_NEUTRAL, 0.0)])

    assert result.action == ACTION_KEEP
    assert "mitigés" in result.reasoning
    assert "moyen terme : indisponible" in result.reasoning


def test_recommend_keeps_without_enough_data():
    insufficient = recommend([assessment(LONG_TERM, VERDICT_INSUFFICIENT, None)])
    missing = recommend([])

    for result in (insufficient, missing):
        assert result.action == ACTION_KEEP
        assert "Données insuffisantes" in result.reasoning
