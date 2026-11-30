"""Notation des idées PEA et séparation portefeuille / découvertes.

Module sans Streamlit : les calculs sont testables, la mise en cache et
l'affichage restent dans la vue.
"""

from __future__ import annotations

from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable

from market_screener.analysis import (
    ACTION_STRENGTHEN,
    HorizonAssessment,
    Recommendation,
    assess,
    recommend,
)
from market_screener.data import (
    FundamentalsUnavailableError,
    HistoryUnavailableError,
    fetch_fundamentals_sourced,
    fetch_history_sourced,
)
from market_screener.pea import PeaCandidate, eligible_universe
from market_screener.providers.base import Sourced
from market_screener.providers.types import guess_currency

ANALYSIS_PERIOD = "1y"

# Cinq dimensions du score composite (poids, critères d'analyse associés).
DIMENSIONS: tuple[tuple[str, float, frozenset[str]], ...] = (
    (
        "Qualité",
        0.30,
        frozenset(
            {
                "ROE",
                "marge nette",
                "dette/FP",
                "ratio de liquidité",
                "FCF",
                "croiss. CA",
            }
        ),
    ),
    ("Valorisation", 0.25, frozenset({"PER prévisionnel", "potentiel"})),
    ("Momentum", 0.20, frozenset({"MM50 vs MM200", "perf. 3 mois"})),
    ("Risque", 0.15, frozenset({"volatilité annualisée", "RSI 14 j"})),
    ("Consensus", 0.10, frozenset({"consensus", "croiss. bénéfices"})),
)

MAX_WORKERS = 6


@dataclass(frozen=True)
class Idea:
    """Une valeur notée : score composite, sous-scores et verdicts bruts."""

    candidate: PeaCandidate
    price: float | None
    currency: str | None
    composite: float | None
    scores: dict[str, float | None]
    horizons: tuple[HorizonAssessment, ...]
    sources: dict[str, str]
    fetched_at: datetime
    stale: bool = False

    @property
    def verdicts(self) -> dict[str, str]:
        return {assessment.horizon: assessment.verdict for assessment in self.horizons}


@dataclass(frozen=True)
class HoldingIdea:
    """Idée déjà détenue, retenue parce que l'avis autorise un renforcement."""

    idea: Idea
    recommendation: Recommendation
    weight: float


def score_candidate(candidate: PeaCandidate) -> Idea | None:
    """Note une valeur ; ``None`` si l'historique est insuffisant."""
    try:
        history_entry = fetch_history_sourced(candidate.symbol, ANALYSIS_PERIOD)
    except HistoryUnavailableError:
        return None
    history = history_entry.value
    if history is None or history.empty or "Close" not in history:
        return None
    close = history["Close"].dropna()
    if len(close) < 60:
        return None

    fundamentals_entry: Sourced | None
    try:
        fundamentals_entry = fetch_fundamentals_sourced(candidate.symbol)
        fundamentals = fundamentals_entry.value
    except FundamentalsUnavailableError:
        fundamentals_entry = None
        fundamentals = {}

    assessments = assess(close, fundamentals)
    scores = {
        label: _group_score(assessments, criteria) for label, _, criteria in DIMENSIONS
    }
    sources = {"historique": history_entry.source}
    if fundamentals_entry is not None and fundamentals:
        sources["fondamentaux"] = fundamentals_entry.source
    stale = history_entry.stale or bool(fundamentals_entry and fundamentals_entry.stale)

    return Idea(
        candidate=candidate,
        price=float(close.iloc[-1]),
        currency=guess_currency(candidate.symbol),
        composite=_composite(scores),
        scores=scores,
        horizons=tuple(assessments),
        sources=sources,
        fetched_at=history_entry.fetched_at,
        stale=stale,
    )


def _group_score(
    assessments: Iterable[HorizonAssessment], criteria: frozenset[str]
) -> float | None:
    values = [
        signal.score
        for assessment in assessments
        for signal in assessment.signals
        if signal.criterion in criteria
    ]
    if not values:
        return None
    return (sum(values) / len(values) + 1) * 50


def _composite(scores: dict[str, float | None]) -> float | None:
    weighted = 0.0
    total_weight = 0.0
    for label, weight, _ in DIMENSIONS:
        value = scores.get(label)
        if value is None:
            continue
        weighted += value * weight
        total_weight += weight
    return weighted / total_weight if total_weight else None


def rank_universe(
    progress: Callable[[int, int], None] | None = None,
) -> list[Idea]:
    """Note tout l'univers PEA, en parallèle, trié par score décroissant."""
    candidates = eligible_universe()
    ideas: list[Idea] = []
    total = len(candidates)
    if not total:
        return ideas
    if total == 1:
        idea = score_candidate(candidates[0])
        if progress:
            progress(1, 1)
        return [idea] if idea else []

    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
        futures = {executor.submit(score_candidate, c): c for c in candidates}
        for index, future in enumerate(as_completed(futures), start=1):
            idea = future.result()
            if idea is not None:
                ideas.append(idea)
            if progress:
                progress(index, total)

    ideas.sort(key=_sort_key)
    return ideas


def _sort_key(idea: Idea) -> tuple[int, float]:
    return (0, -(idea.composite or 0.0)) if idea.composite is not None else (1, 0.0)


def split_ideas(
    ideas: Iterable[Idea], weights: dict[str, float]
) -> tuple[list[HoldingIdea], list[Idea]]:
    """Sépare renforcements possibles et nouvelles idées.

    Une valeur détenue n'est retenue que si l'avis du moteur est « À renforcer »,
    c'est-à-dire si elle pèse moins de ``MAX_WEIGHT`` (10 %) du portefeuille.
    """
    reinforce: list[HoldingIdea] = []
    discover: list[Idea] = []
    for idea in ideas:
        symbol = idea.candidate.symbol
        weight = weights.get(symbol)
        if weight is None:
            discover.append(idea)
            continue
        recommendation = recommend(list(idea.horizons), weight)
        if recommendation.action == ACTION_STRENGTHEN:
            reinforce.append(HoldingIdea(idea, recommendation, weight))
    reinforce.sort(key=lambda item: -(item.idea.composite or 0.0))
    return reinforce, discover


def headroom(weight: float, maximum: float) -> float:
    """Points de poids restants avant le plafond de renforcement."""
    return max(maximum - weight, 0.0)


def now() -> datetime:
    return datetime.now(timezone.utc)
