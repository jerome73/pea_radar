"""Détection d'alertes actualités sur les titres du portefeuille.

Module pur (ni Streamlit, ni réseau direct) : la classification par mots-clés,
la planification des scans et la fenêtre de recherche sont testables sans
accès Internet. Les appels réseau passent par un ``fetcher`` injectable, dont
la valeur par défaut agrège toutes les sources via ``registry.fetch_all``.

Une alerte n'est créée que pour un signal fort, ou pour un signal modéré si
l'utilisateur a activé l'option dédiée. Les mots-clés responsables de la
décision sont conservés et affichés dans l'interface (« Pourquoi »).
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from market_screener import db
from market_screener.providers.types import (
    parse_iso_datetime,
    title_mentions_entity,
)

STRONG_NEGATIVE = "strong_negative"
NEGATIVE = "negative"
STRONG_POSITIVE = "strong_positive"
POSITIVE = "positive"

NEGATIVE_SEVERITIES = frozenset({STRONG_NEGATIVE, NEGATIVE})
POSITIVE_SEVERITIES = frozenset({STRONG_POSITIVE, POSITIVE})
STRONG_SEVERITIES = frozenset({STRONG_NEGATIVE, STRONG_POSITIVE})
ALL_SEVERITIES = NEGATIVE_SEVERITIES | POSITIVE_SEVERITIES

# Créneaux d'auto-rafraîchissement (heure locale), validés avec l'utilisateur.
SCAN_HOURS = (8, 12, 16)

# Fenêtre du tout premier scan, puis chevauchement pour ne rien manquer.
FIRST_SCAN_HOURS = 24
OVERLAP_HOURS = 1

LAST_SCAN_KEY = "alerts.last_scan"
LAST_SCAN_STATS_KEY = "alerts.last_scan_stats"
SCAN_NEWS_COUNT = 20
NEWS_WINDOW = "3d"

Fetcher = Callable[[str, str, dict[str, Any]], Any]


# --- Règles de classification --------------------------------------------------


@dataclass(frozen=True)
class Classification:
    """Sévérité retenue et mots-clés ayant déclenché l'alerte."""

    severity: str
    keywords: tuple[str, ...]

    @property
    def polarity(self) -> str:
        return "negative" if self.severity in NEGATIVE_SEVERITIES else "positive"


@dataclass(frozen=True)
class ScanResult:
    """Résultat agrégé d'un scan (compteurs et sources effectivement interrogées)."""

    inserted: int
    sources: tuple[str, ...]
    errors: tuple[str, ...]
    articles: int


@dataclass(frozen=True)
class _Rule:
    severity: str
    label: str
    pattern: re.Pattern[str]


_NEGATIVE_STRONG = (
    "profit warning",
    "mise en garde",
    "avertissement sur les résultats",
    "alerte sur les résultats",
    "investigation",
    "enquête",
    "scandale",
    "cyberattaque",
    "cyber attaque",
    "sanction",
    "amende",
    "condamnation",
    "dégradation",
    "litige",
    "faillite",
    "dépôt de bilan",
    "rappel de produits",
    "plan social",
    "licenciements",
    "suspension de cotation",
    "augmentation de capital",
    "ouverture du capital",
    "dilution",
    "placement privé",
    "appel au marché",
    "perte nette",
    "effondrement",
    "warning",
    "fraud",
    "bankruptcy",
    "probe",
    "lawsuit",
    "downgrade",
    "recall",
    "layoffs",
    "capital increase",
    "rights issue",
)

_NEGATIVE_MODERATE = (
    "baisse",
    "recul",
    "perte",
    "déception",
    "décevant",
    "révision à la baisse",
    "résultats inférieurs",
    "ventes en baisse",
    "moins bien que prévu",
    "pression sur les marges",
    "dette",
    "litige mineur",
    "decline",
    "drop",
    "weak",
    "miss",
    "lower guidance",
    "disappointing",
    "shortfall",
)

_POSITIVE_STRONG = (
    "offre publique d'achat",
    "acquisition",
    "fusion",
    "rehausse ses prévisions",
    "relève ses prévisions",
    " relève sa guidance ",
    "rachat d'actions",
    "dividende en hausse",
    "record",
    "surperformance",
    "consensus acheteur",
    "takeover",
    "merger",
    "buyback",
    "outperform",
    "raises guidance",
    "beats expectations",
)

_POSITIVE_MODERATE = (
    "hausse",
    "progression",
    "croissance",
    "amélioration",
    "bonne performance",
    "contrat",
    "commande",
    "partenariat",
    "innovation",
    "growth",
    "rise",
    "gain",
    "contract",
    "partnership",
)


# Marqueurs de négation juste avant le mot-clé (« rejet de la mise en garde »,
# « aucune condamnation », « no profit warning »…). Une occurrence de mot-clé
# précédée de l'un de ces marqueurs (fenêtre de 15 caractères) est annulée ;
# la règle ne déclenche que si au moins une occurrence non négative subsiste.
# (La négation *après* le mot-clé, « mise en garde rejetée », n'est pas gérée.)
_NEGATION_WINDOW = 15
_NEGATION_PATTERN = re.compile(
    r"(?<!\w)(pas|aucun|aucune|aucuns|aucunes|sans|ni|no|non|rejet"
    r"|rejetée?|démenti?|déboulonné?|échec)(?!\w)",
    re.IGNORECASE,
)


def _is_negated(text: str, start: int) -> bool:
    """Vrai si un marqueur de négation précède la position ``start``."""
    window = text[max(0, start - _NEGATION_WINDOW) : start]
    return _NEGATION_PATTERN.search(window) is not None


def _rules(
    severity: str, labels: Sequence[str], *, case_sensitive: bool = False
) -> tuple[_Rule, ...]:
    """Compile des motifs avec frontières de mots (pas de correspondance partielle)."""
    flags = 0 if case_sensitive else re.IGNORECASE
    return tuple(
        _Rule(
            severity,
            label.strip(),
            re.compile(rf"(?<!\w){re.escape(label.strip())}(?!\w)", flags),
        )
        for label in labels
        if label.strip()
    )


_RULES = (
    _rules(STRONG_NEGATIVE, _NEGATIVE_STRONG),
    _rules(NEGATIVE, _NEGATIVE_MODERATE),
    _rules(STRONG_POSITIVE, _POSITIVE_STRONG),
    _rules(POSITIVE, _POSITIVE_MODERATE),
    # Acronymes : sensibles à la casse pour éviter « ak » dans un mot ordinaire.
    _rules(STRONG_NEGATIVE, ("AK",), case_sensitive=True),
    _rules(STRONG_POSITIVE, ("OPA",), case_sensitive=True),
)
_RULES = tuple(rule for group in _RULES for rule in group)


def classify(
    title: str, summary: str | None = None, *, include_moderate: bool = False
) -> Classification | None:
    """Classifie une news ; ``None`` si aucun signal ne justifie une alerte.

    Priorité : négatif fort > positif fort > négatif modéré > positif modéré.
    En cas de signaux opposés, le négatif est privilégié (prudence).
    """
    text = " ".join(part for part in (title, summary or "") if part)
    matches: dict[str, list[str]] = {severity: [] for severity in ALL_SEVERITIES}
    for rule in _RULES:
        occurrences = [
            match
            for match in rule.pattern.finditer(text)
            if not _is_negated(text, match.start())
        ]
        if occurrences:
            matches[rule.severity].append(rule.label)

    for severity in (STRONG_NEGATIVE, STRONG_POSITIVE):
        if matches[severity]:
            return Classification(severity, tuple(dict.fromkeys(matches[severity])))
    if include_moderate:
        for severity in (NEGATIVE, POSITIVE):
            if matches[severity]:
                return Classification(severity, tuple(dict.fromkeys(matches[severity])))
    return None


def keywords_by_severity() -> dict[str, tuple[str, ...]]:
    """Mots-clés par sévérité, affichés dans la documentation."""
    return {
        STRONG_NEGATIVE: _NEGATIVE_STRONG + ("AK",),
        NEGATIVE: _NEGATIVE_MODERATE,
        STRONG_POSITIVE: _POSITIVE_STRONG + ("OPA",),
        POSITIVE: _POSITIVE_MODERATE,
    }


def alert_key(symbol: str, title: str) -> str:
    """Clé stable (ticker + titre normalisé) pour dédupliquer toutes les sources."""
    normalised = re.sub(r"[^a-z0-9]+", "", str(title).casefold())
    raw = f"{symbol.strip().upper()}|{normalised}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:20]


# --- Planification ------------------------------------------------------------


def _local(moment: datetime) -> datetime:
    """Heure locale, avec fuseau (un ``datetime`` naïf est supposé local)."""
    return moment.astimezone()


def scan_due(now: datetime, last_scan: datetime | None) -> bool:
    """Vrai si un des créneaux 8 h / 12 h / 16 h a été franchi depuis ``last_scan``."""
    local_now = _local(now)
    for hour in SCAN_HOURS:
        slot = local_now.replace(hour=hour, minute=0, second=0, microsecond=0)
        if local_now < slot:
            continue
        if last_scan is None or _local(last_scan) < slot:
            return True
    return False


def next_slot(now: datetime) -> datetime:
    """Prochain créneau de scan, en heure locale (fuseau conservé)."""
    local_now = _local(now)
    for hour in SCAN_HOURS:
        candidate = local_now.replace(hour=hour, minute=0, second=0, microsecond=0)
        if candidate > local_now:
            return candidate
    tomorrow = local_now + timedelta(days=1)
    return tomorrow.replace(hour=SCAN_HOURS[0], minute=0, second=0, microsecond=0)


def last_scan() -> datetime | None:
    """Date du dernier scan persisté, ou ``None`` si aucun scan n'a eu lieu."""
    raw = db.state_get(LAST_SCAN_KEY)
    return parse_iso_datetime(raw) if raw else None


def last_scan_stats() -> dict[str, Any] | None:
    """Bilan du dernier scan (articles analysés, alertes, sources, erreurs).

    Persistance par :func:`run_scan` : le scan automatique (page non ouverte)
    devient ainsi lisible depuis la page Alertes au lieu d'être avale en silence.
    """
    raw = db.state_get(LAST_SCAN_STATS_KEY)
    if not raw:
        return None
    try:
        stats = json.loads(raw)
    except json.JSONDecodeError:
        return None
    return stats if isinstance(stats, dict) else None


# --- Exécution d'un scan ------------------------------------------------------


def run_scan(
    symbols: Sequence[str],
    *,
    names: dict[str, str] | None = None,
    include_moderate: bool = False,
    fetcher: Fetcher | None = None,
    now: datetime | None = None,
    previous_scan: datetime | None = None,
    force: bool = False,
    max_workers: int = 5,
) -> ScanResult:
    """Interroge les news des titres détenus et insère les alertes retenues.

    ``fetcher(symbol, name, params)`` doit renvoyer un ``Sourced[list[NewsArticle]]``
    ou une simple liste. Les erreurs d'un titre sont collectées sans empêcher
    le scan des autres. Le titre de la dernière scan et le nettoyage des
    alertes lues anciennes sont appliqués en fin de traitement.
    """
    moment = now or datetime.now(timezone.utc)
    since = (
        previous_scan - timedelta(hours=OVERLAP_HOURS)
        if previous_scan
        else moment - timedelta(hours=FIRST_SCAN_HOURS)
    )
    slot = moment.astimezone().strftime("slot:%Y-%m-%d %H")

    if fetcher is None:

        def fetcher(symbol: str, name: str, params: dict[str, Any]) -> Any:
            from market_screener.providers import registry
            from market_screener.providers.base import Capability

            return registry.fetch_all(
                Capability.NEWS,
                symbol,
                {**params, "query": name or symbol},
                force=force,
            )

    def scan_symbol(symbol: str) -> tuple[int, list[str], str, int]:
        label = (names or {}).get(symbol, "")
        try:
            entry = fetcher(
                symbol,
                label,
                {"count": SCAN_NEWS_COUNT, "when": NEWS_WINDOW, "slot": slot},
            )
        except Exception as exc:  # noqa: BLE001 - un titre ne bloque pas le scan
            return 0, [f"{symbol} : {exc}"], "", 0
        articles = getattr(entry, "value", entry) or []
        if not isinstance(articles, (list, tuple)):
            return 0, [], "", 0
        source = str(getattr(entry, "source", "") or "")
        inserted = 0
        analyzed = 0
        for article in articles:
            published = getattr(article, "published_at", None)
            if published is not None:
                value = (
                    published
                    if published.tzinfo
                    else published.replace(tzinfo=timezone.utc)
                )
                if value < since:
                    continue
            title = getattr(article, "title", "")
            if not title:
                continue
            # Toutes sources confondues (yfinance associe mal les noms
            # génériques) : le titre doit citer la société, pas un homonyme.
            if not title_mentions_entity(title, symbol, label):
                continue
            analyzed += 1
            verdict = classify(
                title,
                getattr(article, "summary", None),
                include_moderate=include_moderate,
            )
            if verdict is None:
                continue
            if db.alert_insert(
                alert_key(symbol, title),
                symbol=symbol,
                name=label,
                title=title,
                url=getattr(article, "url", None),
                publisher=getattr(article, "publisher", None),
                published_at=published,
                severity=verdict.severity,
                keywords=list(verdict.keywords),
                source=source,
                created_at=moment,
            ):
                inserted += 1
        return inserted, [], source, analyzed

    targets = [s.strip().upper() for s in symbols if s and s.strip()]
    results: list[tuple[int, list[str], str, int]] = []
    if targets:
        with ThreadPoolExecutor(max_workers=max(1, max_workers)) as executor:
            results = list(executor.map(scan_symbol, targets))

    db.state_set(LAST_SCAN_KEY, moment.astimezone(timezone.utc).isoformat())
    db.state_set(
        LAST_SCAN_STATS_KEY,
        json.dumps(
            {
                "at": moment.astimezone(timezone.utc).isoformat(),
                "inserted": sum(result[0] for result in results),
                "articles": sum(result[3] for result in results),
                "sources": sorted({result[2] for result in results if result[2]}),
                "errors": [error for result in results for error in result[1]],
            },
            ensure_ascii=False,
        ),
    )
    db.alert_prune()
    return ScanResult(
        inserted=sum(result[0] for result in results),
        sources=tuple(sorted({result[2] for result in results if result[2]})),
        errors=tuple(error for result in results for error in result[1]),
        articles=sum(result[3] for result in results),
    )
