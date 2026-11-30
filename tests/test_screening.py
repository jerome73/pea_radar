"""Tests de la notation des idées PEA (aucune donnée réseau)."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from market_screener.analysis import (
    ACTION_STRENGTHEN,
    FAVORABLE,
    LONG_TERM,
    MEDIUM_TERM,
    SHORT_TERM,
    VERDICT_INTERESTING,
    VERDICT_NEUTRAL,
    VERDICT_UNATTRACTIVE,
    HorizonAssessment,
    Signal,
)
from market_screener.pea import PeaCandidate
from market_screener.screening import (
    Idea,
    _composite,
    _group_score,
    headroom,
    split_ideas,
)

CANDIDATE = PeaCandidate("AI.PA", "Air Liquide", "FR", "Chimie", "Qualité")


def _assessment(horizon: str, verdict: str, *signals: tuple[str, int]):
    return HorizonAssessment(
        horizon=horizon,
        verdict=verdict,
        score=0.5 if verdict == VERDICT_INTERESTING else 0.0,
        reasoning="",
        signals=tuple(
            Signal(criterion, "x", score, "commentaire") for criterion, score in signals
        ),
    )


def _idea(weight_agnostic: bool = True) -> Idea:
    horizons = (
        _assessment(
            LONG_TERM, VERDICT_INTERESTING, ("ROE", FAVORABLE), ("FCF", FAVORABLE)
        ),
        _assessment(MEDIUM_TERM, VERDICT_NEUTRAL, ("MM50 vs MM200", FAVORABLE)),
        _assessment(SHORT_TERM, VERDICT_NEUTRAL, ("volatilité annualisée", 0)),
    )
    return Idea(
        candidate=CANDIDATE,
        price=142.3,
        currency="EUR",
        composite=72.0,
        scores={"Qualité": 80.0, "Valorisation": 60.0},
        horizons=horizons,
        sources={"historique": "yfinance"},
        fetched_at=datetime.now(timezone.utc),
    )


def test_group_score_averages_matching_criteria():
    assessment = _assessment(
        LONG_TERM, VERDICT_NEUTRAL, ("ROE", 1), ("FCF", -1), ("PER prévisionnel", 1)
    )

    quality = _group_score((assessment,), frozenset({"ROE", "FCF"}))

    assert quality == 50.0


def test_group_score_is_none_without_matching_signal():
    assessment = _assessment(LONG_TERM, VERDICT_NEUTRAL, ("ROE", 1))
    assert _group_score((assessment,), frozenset({"consensus"})) is None


def test_composite_renormalises_available_dimensions():
    assert _composite({"Qualité": 80.0, "Momentum": 60.0}) == 72.0
    assert _composite({}) is None


def test_held_title_is_kept_when_advice_is_strengthen():
    reinforce, discover = split_ideas([_idea()], {"AI.PA": 0.04})

    assert len(reinforce) == 1
    assert reinforce[0].recommendation.action == ACTION_STRENGTHEN
    assert discover == []


def test_held_title_over_the_cap_is_excluded():
    reinforce, discover = split_ideas([_idea()], {"AI.PA": 0.12})

    assert reinforce == []
    assert discover == []


def test_unheld_title_is_a_discovery():
    reinforce, discover = split_ideas([_idea()], {})

    assert reinforce == []
    assert discover[0].candidate.symbol == "AI.PA"


def test_unattractive_held_title_is_not_reinforced():
    idea = _idea()
    bearish = (
        _assessment(LONG_TERM, VERDICT_UNATTRACTIVE, ("ROE", -1)),
        _assessment(MEDIUM_TERM, VERDICT_UNATTRACTIVE, ("MM50 vs MM200", -1)),
        _assessment(SHORT_TERM, VERDICT_NEUTRAL),
    )
    idea = Idea(
        candidate=idea.candidate,
        price=idea.price,
        currency=idea.currency,
        composite=20.0,
        scores={},
        horizons=bearish,
        sources={},
        fetched_at=idea.fetched_at,
    )

    reinforce, discover = split_ideas([idea], {"AI.PA": 0.03})

    assert reinforce == []
    assert discover == []


def test_headroom_never_negative():
    assert headroom(0.04, 0.10) == pytest.approx(0.06)
    assert headroom(0.20, 0.10) == 0.0
