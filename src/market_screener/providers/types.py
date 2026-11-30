"""Types normalisés partagés par les fournisseurs et la façade ``data``."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

MAX_NEWS_COUNT = 50
MAX_SEARCH_RESULTS = 10

# Ratios de ``Ticker.info`` utilisés par l'analyse de santé financière.
FUNDAMENTAL_KEYS = (
    "currentPrice",
    "targetMeanPrice",
    "numberOfAnalystOpinions",
    "recommendationMean",
    "earningsQuarterlyGrowth",
    "earningsGrowth",
    "revenueGrowth",
    "returnOnEquity",
    "profitMargins",
    "debtToEquity",
    "currentRatio",
    "freeCashflow",
    "forwardPE",
)

# Types de cotation proposés par la recherche (les futures, options, devises...
# sont exclus : l'analyse de santé financière n'a de sens que pour ces types).
SEARCHABLE_TYPES = {"EQUITY": "Action", "ETF": "ETF"}

MARKET_STATES = {
    "PREPRE": "Marché fermé",
    "PRE": "Pré-ouverture",
    "REGULAR": "Marché ouvert",
    "POST": "Après-bourse",
    "POSTPOST": "Marché fermé",
    "CLOSED": "Marché fermé",
}

# Devise déduite du suffixe de cotation, quand le fournisseur ne la renvoie pas.
SUFFIX_CURRENCIES = {
    ".PA": "EUR",
    ".AS": "EUR",
    ".DE": "EUR",
    ".MI": "EUR",
    ".MC": "EUR",
    ".BR": "EUR",
    ".LS": "EUR",
    ".VI": "EUR",
    ".HE": "EUR",
    ".IR": "EUR",
    ".ST": "EUR",
    ".CO": "EUR",
    ".OL": "NOK",
    ".L": "GBP",
    ".SW": "CHF",
    ".T": "JPY",
}


@dataclass(frozen=True)
class SearchResult:
    """Résultat de recherche : ticker et nom officiel de l'entreprise."""

    symbol: str
    name: str
    exchange: str | None = None
    type_label: str | None = None


@dataclass(frozen=True)
class Quote:
    """Cours en direct (séance régulière) et cotation hors séance éventuelle."""

    symbol: str
    price: float
    previous_close: float | None = None
    currency: str | None = None
    name: str | None = None
    market_time: datetime | None = None
    timezone_name: str | None = None
    market_state: str | None = None
    delay_minutes: int | None = None
    extended_label: str | None = None
    extended_price: float | None = None

    @property
    def change(self) -> float | None:
        """Variation absolue depuis la clôture précédente."""
        if self.previous_close is None:
            return None
        return self.price - self.previous_close

    @property
    def change_percent(self) -> float | None:
        """Variation relative (0.015 = +1,5 %) depuis la clôture précédente."""
        if not self.previous_close:
            return None
        return self.price / self.previous_close - 1

    @property
    def market_state_label(self) -> str | None:
        return MARKET_STATES.get(self.market_state or "", self.market_state)


@dataclass(frozen=True)
class NewsArticle:
    """Article de presse normalisé, indépendant du format brut du fournisseur."""

    title: str
    url: str | None = None
    publisher: str | None = None
    published_at: datetime | None = None
    summary: str | None = None
    thumbnail_url: str | None = None


def normalise_symbol(ticker: str) -> str:
    """Met un ticker en majuscules, sans espaces superflus."""
    symbol = ticker.strip().upper()
    if not symbol:
        raise ValueError("Le ticker ne peut pas être vide.")
    return symbol


def guess_currency(symbol: str) -> str | None:
    """Devise probable d'une cotation, d'après son suffixe (``.PA`` → EUR)."""
    upper = symbol.upper()
    for suffix, currency in SUFFIX_CURRENCIES.items():
        if upper.endswith(suffix):
            return currency
    return "USD" if "." not in upper else None


def positive(value: Any) -> float | None:
    """Nombre strictement positif et fini, sinon ``None``."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not math.isfinite(value) or value <= 0:
        return None
    return float(value)


def finite_float(value: Any) -> float | None:
    """Nombre fini (positif, négatif ou nul), sinon ``None``.

    Accepte aussi les nombres encodés en chaîne, fréquents chez Twelve Data.
    """
    if isinstance(value, str):
        try:
            value = float(value.replace(",", ""))
        except ValueError:
            return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not math.isfinite(value):
        return None
    return float(value)


def clean_text(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def safe_url(value: Any) -> str | None:
    """N'accepte que les URL http(s), pour éviter les liens ``javascript:``."""
    if isinstance(value, str) and value.startswith(("https://", "http://")):
        return value
    return None


def parse_iso_datetime(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def parse_timestamp(value: Any) -> datetime | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        return datetime.fromtimestamp(value, tz=timezone.utc)
    except (OverflowError, OSError, ValueError):
        return None


def pick_thumbnail(thumbnail: Any) -> str | None:
    """Choisit la plus petite résolution disponible (suffisante pour une vignette)."""
    if not isinstance(thumbnail, dict):
        return None
    resolutions = [
        r
        for r in thumbnail.get("resolutions") or []
        if isinstance(r, dict) and safe_url(r.get("url"))
    ]
    if resolutions:
        smallest = min(resolutions, key=lambda r: r.get("width") or float("inf"))
        return smallest["url"]
    return safe_url(thumbnail.get("originalUrl"))


def dig(data: Any, *keys: str) -> Any:
    for key in keys:
        if not isinstance(data, dict):
            return None
        data = data.get(key)
    return data


_LEGAL_SUFFIX = re.compile(
    r"\b(s\.?a\.?|s\.?e\.?|s\.?c\.?a\.?|inc\.?|corp(oration)?\.?|plc|"
    r"n\.?v\.?|ag|ltd\.?|limited|holdings?|group)\s*$",
    re.IGNORECASE,
)


def simplify_company_name(name: str) -> str:
    """Nom utilisable en recherche : ``"L'Air Liquide S.A."`` → ``"Air Liquide"``,
    ``"LVMH Moët Hennessy - Louis Vuitton, Société Européenne"`` →
    ``"LVMH Moët Hennessy"``."""
    name = re.split(r"\s+-\s+|,", name)[0].strip()
    previous = None
    while previous != name:
        previous = name
        name = _LEGAL_SUFFIX.sub("", name).strip(" .,")
    return re.sub(r"^l['’]\s*", "", name, flags=re.IGNORECASE).strip()
