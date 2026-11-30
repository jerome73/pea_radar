"""Évaluation de l'intérêt d'une action par horizon d'investissement.

Approche volontairement transparente : chaque horizon agrège quelques critères
notés +1 (favorable), 0 (neutre) ou -1 (défavorable). Un critère dont la donnée
est absente est ignoré (et signalé), jamais pénalisé.

- Court terme (< 1 mois) : technique pure. Les fondamentaux ne bougent pas en
  quelques semaines ; le cours est piloté par la dynamique et le sentiment.
- Moyen terme (1-6 mois) : tendance, consensus des analystes, dynamique des
  bénéfices.
- Long terme (> 6 mois) : santé financière (rentabilité, bilan, cash, croissance)
  et valorisation.

Module pur : aucune dépendance à yfinance ni à Streamlit.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Callable

import pandas as pd

FAVORABLE, NEUTRAL, UNFAVORABLE = 1, 0, -1

VERDICT_INTERESTING = "Intéressante"
VERDICT_NEUTRAL = "Neutre"
VERDICT_UNATTRACTIVE = "Peu intéressante"
VERDICT_INSUFFICIENT = "Données insuffisantes"

ACTION_STRENGTHEN = "À renforcer"
ACTION_KEEP = "À garder"
ACTION_SELL = "À vendre"

SCORE_THRESHOLD = 0.25  # |score moyen| au-delà duquel on tranche
MIN_SIGNALS = 2  # nombre minimal de critères disponibles pour conclure
MAX_WEIGHT = 0.10  # part du portefeuille au-delà de laquelle on ne renforce pas

SHORT_TERM = "Court terme (< 1 mois)"
MEDIUM_TERM = "Moyen terme (1-6 mois)"
LONG_TERM = "Long terme (> 6 mois)"

TRADING_DAYS_1M = 21
TRADING_DAYS_3M = 63
TRADING_DAYS_1Y = 252


@dataclass(frozen=True)
class Signal:
    """Résultat d'un critère : ``comment`` est formulé pour l'explication."""

    criterion: str
    value: str
    score: int
    comment: str

    @property
    def phrase(self) -> str:
        return f"{self.comment} ({self.criterion} {self.value})"


@dataclass(frozen=True)
class HorizonAssessment:
    """Verdict pour un horizon, avec son explication et le détail des critères."""

    horizon: str
    verdict: str
    score: float | None
    reasoning: str
    signals: tuple[Signal, ...]
    missing: tuple[str, ...] = ()


@dataclass(frozen=True)
class Recommendation:
    """Avis d'action sur une ligne de portefeuille, avec son explication."""

    action: str
    reasoning: str


# --- Indicateurs techniques --------------------------------------------------


def rsi(close: pd.Series, period: int = 14) -> float | None:
    """RSI de Wilder sur la dernière séance (0-100), ``None`` si trop peu de points."""
    close = close.dropna()
    if len(close) <= period:
        return None
    delta = close.diff().dropna()
    avg_gain = delta.clip(lower=0).ewm(alpha=1 / period, adjust=False).mean().iloc[-1]
    avg_loss = (-delta.clip(upper=0)).ewm(alpha=1 / period, adjust=False).mean()
    avg_loss = avg_loss.iloc[-1]
    if avg_loss == 0:
        return 100.0 if avg_gain > 0 else 50.0
    return float(100 - 100 / (1 + avg_gain / avg_loss))


def performance(close: pd.Series, sessions: int) -> float | None:
    """Variation relative du cours sur les ``sessions`` dernières séances."""
    close = close.dropna()
    if len(close) <= sessions:
        return None
    return float(close.iloc[-1] / close.iloc[-1 - sessions] - 1)


def moving_average(close: pd.Series, window: int) -> float | None:
    close = close.dropna()
    if len(close) < window:
        return None
    return float(close.tail(window).mean())


def annualised_volatility(close: pd.Series, sessions: int) -> float | None:
    returns = close.dropna().pct_change().dropna().tail(sessions)
    if len(returns) < sessions:
        return None
    return float(returns.std() * math.sqrt(TRADING_DAYS_1Y))


# --- Formatage ---------------------------------------------------------------


def _fr(value: float, decimals: int = 0) -> str:
    return f"{value:.{decimals}f}".replace(".", ",").replace("-", "−")


def _pct(value: float, signed: bool = False) -> str:
    percent = value * 100
    text = _fr(percent, 1 if abs(percent) < 10 else 0)
    if signed and value >= 0:
        text = "+" + text
    return f"{text} %"


def _money(value: float) -> str:
    for threshold, suffix in ((1e9, "Md"), (1e6, "M")):
        if abs(value) >= threshold:
            return f"{_fr(value / threshold, 1)} {suffix}"
    return _fr(value)


# --- Règles ------------------------------------------------------------------


def _num(data: dict[str, Any], key: str) -> float | None:
    value = data.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not math.isfinite(value):
        return None
    return float(value)


def _grade(
    value: float,
    good: float,
    bad: float,
    labels: tuple[str, str, str],
    higher_is_better: bool = True,
) -> tuple[int, str]:
    """Note ``value`` selon deux seuils ; ``labels`` = (favorable, neutre, défav.)."""
    if higher_is_better:
        is_good, is_bad = value > good, value < bad
    else:
        is_good, is_bad = value < good, value > bad
    if is_good:
        return FAVORABLE, labels[0]
    if is_bad:
        return UNFAVORABLE, labels[2]
    return NEUTRAL, labels[1]


Rule = Callable[[pd.Series, dict[str, Any]], "Signal | None"]


def _rule_rsi(close: pd.Series, _: dict[str, Any]) -> Signal | None:
    value = rsi(close)
    if value is None:
        return None
    score, comment = _grade(
        value,
        30,
        70,
        ("survente, rebond technique possible", "zone neutre", "surachat, repli"),
        higher_is_better=False,
    )
    return Signal("RSI 14 j", _fr(value), score, comment)


def _rule_price_vs_ma20(close: pd.Series, _: dict[str, Any]) -> Signal | None:
    ma20 = moving_average(close, 20)
    if ma20 is None:
        return None
    gap = close.dropna().iloc[-1] / ma20 - 1
    score, comment = _grade(
        gap,
        0.01,
        -0.01,
        ("cours au-dessus de sa MM20", "cours proche de sa MM20", "cours sous sa MM20"),
    )
    return Signal("écart MM20", _pct(gap, True), score, comment)


def _rule_perf_1m(close: pd.Series, _: dict[str, Any]) -> Signal | None:
    value = performance(close, TRADING_DAYS_1M)
    if value is None:
        return None
    score, comment = _grade(
        value, 0.03, -0.03, ("dynamique positive", "cours stable", "dynamique négative")
    )
    return Signal("perf. 1 mois", _pct(value, True), score, comment)


def _rule_volatility(close: pd.Series, _: dict[str, Any]) -> Signal | None:
    value = annualised_volatility(close, TRADING_DAYS_1M)
    if value is None:
        return None
    score, comment = _grade(
        value,
        0.25,
        0.50,
        ("volatilité faible", "volatilité modérée", "volatilité élevée"),
        higher_is_better=False,
    )
    return Signal("volatilité annualisée", _pct(value), score, comment)


def _rule_trend(close: pd.Series, _: dict[str, Any]) -> Signal | None:
    ma50, ma200 = moving_average(close, 50), moving_average(close, 200)
    if ma50 is None or ma200 is None:
        return None
    value = _pct(ma50 / ma200 - 1, True)
    if ma50 >= ma200:
        return Signal("MM50 vs MM200", value, FAVORABLE, "tendance de fond haussière")
    return Signal("MM50 vs MM200", value, UNFAVORABLE, "tendance de fond baissière")


def _rule_perf_3m(close: pd.Series, _: dict[str, Any]) -> Signal | None:
    value = performance(close, TRADING_DAYS_3M)
    if value is None:
        return None
    score, comment = _grade(
        value,
        0.05,
        -0.05,
        ("momentum positif", "cours sans direction", "momentum négatif"),
    )
    return Signal("perf. 3 mois", _pct(value, True), score, comment)


def _rule_target_upside(close: pd.Series, data: dict[str, Any]) -> Signal | None:
    target = _num(data, "targetMeanPrice")
    analysts = _num(data, "numberOfAnalystOpinions")
    price = _num(data, "currentPrice") or (
        float(close.dropna().iloc[-1]) if not close.dropna().empty else None
    )
    if target is None or not price or (analysts is not None and analysts < 3):
        return None
    upside = target / price - 1
    score, comment = _grade(
        upside,
        0.10,
        0.0,
        (
            "objectif des analystes nettement au-dessus du cours",
            "potentiel limité selon les analystes",
            "cours au-dessus de l'objectif des analystes",
        ),
    )
    return Signal("potentiel", _pct(upside, True), score, comment)


def _rule_consensus(_: pd.Series, data: dict[str, Any]) -> Signal | None:
    value = _num(data, "recommendationMean")
    if value is None:
        return None
    score, comment = _grade(
        value,
        2.0,
        3.0,
        ("analystes acheteurs", "consensus mitigé", "analystes réservés"),
        higher_is_better=False,
    )
    return Signal("consensus", f"{_fr(value, 1)}/5", score, comment)


def _rule_eps_growth(_: pd.Series, data: dict[str, Any]) -> Signal | None:
    value = _num(data, "earningsQuarterlyGrowth")
    if value is None:
        value = _num(data, "earningsGrowth")
    if value is None:
        return None
    score, comment = _grade(
        value,
        0.10,
        0.0,
        ("bénéfices en hausse", "bénéfices stables", "bénéfices en baisse"),
    )
    return Signal("croiss. bénéfices", _pct(value, True), score, comment)


def _rule_roe(_: pd.Series, data: dict[str, Any]) -> Signal | None:
    value = _num(data, "returnOnEquity")
    if value is None:
        return None
    score, comment = _grade(
        value,
        0.15,
        0.08,
        ("rentabilité élevée", "rentabilité correcte", "rentabilité faible"),
    )
    return Signal("ROE", _pct(value), score, comment)


def _rule_margin(_: pd.Series, data: dict[str, Any]) -> Signal | None:
    value = _num(data, "profitMargins")
    if value is None:
        return None
    score, comment = _grade(
        value, 0.15, 0.05, ("marges solides", "marges moyennes", "marges faibles")
    )
    return Signal("marge nette", _pct(value), score, comment)


def _rule_debt(_: pd.Series, data: dict[str, Any]) -> Signal | None:
    value = _num(data, "debtToEquity")  # yfinance l'exprime en %
    if value is None:
        return None
    if value < 0:
        return Signal(
            "dette/FP", _pct(value / 100), UNFAVORABLE, "fonds propres négatifs"
        )
    score, comment = _grade(
        value,
        100,
        200,
        ("endettement maîtrisé", "endettement notable", "endettement lourd"),
        higher_is_better=False,
    )
    return Signal("dette/FP", _pct(value / 100), score, comment)


def _rule_current_ratio(_: pd.Series, data: dict[str, Any]) -> Signal | None:
    value = _num(data, "currentRatio")
    if value is None:
        return None
    score, comment = _grade(
        value,
        1.5,
        1.0,
        ("liquidité confortable", "liquidité juste", "liquidité tendue"),
    )
    return Signal("ratio de liquidité", _fr(value, 2), score, comment)


def _rule_fcf(_: pd.Series, data: dict[str, Any]) -> Signal | None:
    value = _num(data, "freeCashflow")
    if value is None:
        return None
    if value > 0:
        return Signal("FCF", _money(value), FAVORABLE, "génère du cash")
    return Signal("FCF", _money(value), UNFAVORABLE, "consomme du cash")


def _rule_revenue_growth(_: pd.Series, data: dict[str, Any]) -> Signal | None:
    value = _num(data, "revenueGrowth")
    if value is None:
        return None
    score, comment = _grade(
        value,
        0.05,
        0.0,
        ("chiffre d'affaires en croissance", "CA stable", "CA en recul"),
    )
    return Signal("croiss. CA", _pct(value, True), score, comment)


def _rule_valuation(_: pd.Series, data: dict[str, Any]) -> Signal | None:
    value = _num(data, "forwardPE")
    if value is None:
        return None
    if value <= 0:
        return Signal(
            "PER prévisionnel", _fr(value, 1), UNFAVORABLE, "pertes attendues"
        )
    score, comment = _grade(
        value,
        15,
        35,
        (
            "valorisation attractive",
            "valorisation raisonnable",
            "valorisation exigeante",
        ),
        higher_is_better=False,
    )
    return Signal("PER prévisionnel", _fr(value, 1), score, comment)


HORIZON_RULES: dict[str, tuple[tuple[str, Rule], ...]] = {
    SHORT_TERM: (
        ("RSI", _rule_rsi),
        ("position vs MM20", _rule_price_vs_ma20),
        ("performance 1 mois", _rule_perf_1m),
        ("volatilité", _rule_volatility),
    ),
    MEDIUM_TERM: (
        ("tendance MM50/MM200", _rule_trend),
        ("performance 3 mois", _rule_perf_3m),
        ("objectif des analystes", _rule_target_upside),
        ("consensus des analystes", _rule_consensus),
        ("croissance des bénéfices", _rule_eps_growth),
    ),
    LONG_TERM: (
        ("ROE", _rule_roe),
        ("marge nette", _rule_margin),
        ("endettement", _rule_debt),
        ("liquidité", _rule_current_ratio),
        ("free cash flow", _rule_fcf),
        ("croissance du CA", _rule_revenue_growth),
        ("valorisation", _rule_valuation),
    ),
}


# --- Agrégation --------------------------------------------------------------


def _verdict(score: float | None) -> str:
    if score is None:
        return VERDICT_INSUFFICIENT
    if score >= SCORE_THRESHOLD:
        return VERDICT_INTERESTING
    if score <= -SCORE_THRESHOLD:
        return VERDICT_UNATTRACTIVE
    return VERDICT_NEUTRAL


def _reasoning(signals: list[Signal], score: float | None, missing: list[str]) -> str:
    if score is None:
        return f"Trop peu de données disponibles ({len(signals)} critère(s))."
    pros = [s.phrase for s in signals if s.score == FAVORABLE]
    cons = [s.phrase for s in signals if s.score == UNFAVORABLE]
    parts = []
    if pros:
        parts.append("➕ " + " ; ".join(pros) + ".")
    if cons:
        parts.append("➖ " + " ; ".join(cons) + ".")
    if not pros and not cons:
        neutral = [s.phrase for s in signals]
        parts.append("Signaux neutres : " + " ; ".join(neutral) + ".")
    parts.append(f"Score {_fr(score, 2)} sur {len(signals)} critères.")
    if missing:
        parts.append("Non disponible : " + ", ".join(missing) + ".")
    return " ".join(parts)


def assess_horizon(
    horizon: str, close: pd.Series, fundamentals: dict[str, Any]
) -> HorizonAssessment:
    """Évalue un horizon à partir des cours de clôture et des fondamentaux."""
    signals: list[Signal] = []
    missing: list[str] = []
    for name, rule in HORIZON_RULES[horizon]:
        signal = rule(close, fundamentals)
        if signal is None:
            missing.append(name)
        else:
            signals.append(signal)

    score = (
        sum(s.score for s in signals) / len(signals)
        if len(signals) >= MIN_SIGNALS
        else None
    )
    return HorizonAssessment(
        horizon=horizon,
        verdict=_verdict(score),
        score=score,
        reasoning=_reasoning(signals, score, missing),
        signals=tuple(signals),
        missing=tuple(missing),
    )


def assess(close: pd.Series, fundamentals: dict[str, Any]) -> list[HorizonAssessment]:
    """Évalue les trois horizons.

    Args:
        close: Cours de clôture quotidiens, idéalement sur au moins un an
            (la tendance MM50/MM200 nécessite 200 séances).
        fundamentals: Dictionnaire de ratios (clés au format ``Ticker.info``).
    """
    return [assess_horizon(h, close, fundamentals) for h in HORIZON_RULES]


# --- Avis de portefeuille -----------------------------------------------------

_VERDICT_WORDS = {
    VERDICT_INTERESTING: "intéressant",
    VERDICT_NEUTRAL: "neutre",
    VERDICT_UNATTRACTIVE: "peu intéressant",
    VERDICT_INSUFFICIENT: "non évaluable",
}


def _horizon(
    assessments: list[HorizonAssessment], horizon: str
) -> HorizonAssessment | None:
    return next((a for a in assessments if a.horizon == horizon), None)


def _phrases(signals: tuple[Signal, ...], score: int, limit: int = 2) -> str:
    return " ; ".join([s.phrase for s in signals if s.score == score][:limit])


def _verdict_word(assessment: HorizonAssessment | None) -> str:
    if assessment is None:
        return "indisponible"
    return _VERDICT_WORDS.get(assessment.verdict, "indisponible")


def recommend(
    assessments: list[HorizonAssessment], weight: float | None = None
) -> Recommendation:
    """Avis de portefeuille fondé sur les verdicts long terme et moyen terme.

    Le long terme est l'ancre (horizon d'un PEA) ; le moyen terme confirme ou
    contredit. Le court terme, trop bruité, n'intervient pas. Une ligne déjà
    très lourde (``weight >= MAX_WEIGHT``) n'est jamais renforcée.

    Args:
        assessments: Verdicts renvoyés par :func:`assess`.
        weight: Part de la ligne dans le portefeuille (0 à 1), si connue.

    Returns:
        Un :class:`Recommendation` avec l'action et une explication courte.
    """
    long_term = _horizon(assessments, LONG_TERM)
    medium_term = _horizon(assessments, MEDIUM_TERM)
    medium = _verdict_word(medium_term)

    if long_term is None or long_term.verdict == VERDICT_INSUFFICIENT:
        return Recommendation(
            ACTION_KEEP,
            "Données insuffisantes pour évaluer le long terme : "
            "on conserve sans renforcer.",
        )

    if long_term.verdict == VERDICT_UNATTRACTIVE and (
        medium_term is None or medium_term.verdict != VERDICT_INTERESTING
    ):
        reasons = _phrases(long_term.signals, UNFAVORABLE) or "signaux défavorables"
        return Recommendation(
            ACTION_SELL,
            f"Long terme peu intéressant (score {_fr(long_term.score or 0, 2)}) : "
            f"{reasons}. Moyen terme : {medium}.",
        )

    if long_term.verdict == VERDICT_INTERESTING and (
        medium_term is None or medium_term.verdict != VERDICT_UNATTRACTIVE
    ):
        if weight is not None and weight >= MAX_WEIGHT:
            return Recommendation(
                ACTION_KEEP,
                "Titre intéressant à long terme, mais la ligne pèse déjà "
                f"{_pct(weight)} du portefeuille : on conserve sans renforcer.",
            )
        reasons = _phrases(long_term.signals, FAVORABLE) or "signaux favorables"
        return Recommendation(
            ACTION_STRENGTHEN,
            f"Long terme favorable (score {_fr(long_term.score or 0, 2)}) : "
            f"{reasons}. Moyen terme : {medium}.",
        )

    if long_term.verdict == VERDICT_INTERESTING:
        return Recommendation(
            ACTION_KEEP,
            "Long terme favorable mais moyen terme peu intéressant : "
            "signaux contradictoires, on conserve sans renforcer.",
        )

    if long_term.verdict == VERDICT_UNATTRACTIVE:
        return Recommendation(
            ACTION_KEEP,
            "Long terme peu intéressant mais moyen terme intéressant : "
            "signaux contradictoires, on conserve sans vendre.",
        )

    return Recommendation(
        ACTION_KEEP,
        "Signaux mitigés : long terme neutre "
        f"(score {_fr(long_term.score or 0, 2)}), moyen terme : {medium}.",
    )
