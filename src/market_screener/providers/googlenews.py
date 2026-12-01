"""Fournisseur Google Actualités RSS : presse FR/EN, gratuit et sans clé.

Le flux est public et utilisé ici **uniquement à titre personnel**, conformément
à la notice du flux Google News (usage personnel non commercial dans un lecteur
de flux). Les flux RSS directs de Boursorama / La Tribune ayant disparu (404),
le flux Google agrège déjà ces titres pour les valeurs du SBF120.

Format : ``https://news.google.com/rss/search?q="<nom>" when:3d&hl=fr&gl=FR``
"""

from __future__ import annotations

import html
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any

from . import http
from .base import Capability, CapabilityUnsupportedError, ProviderUnavailableError
from .types import NewsArticle, clean_text, safe_url, title_mentions_entity

NAME = "googlenews"
BASE_URL = "https://news.google.com/rss/search"
CAPABILITIES = frozenset({Capability.NEWS})
CACHEABLE = True  # payload = texte RSS, sérialisable dans le cache SQLite
DEFAULT_WHEN = "3d"
DEFAULT_COUNT = 20

_TAG = re.compile(r"<[^>]+>")


def fetch(capability: Capability, symbol: str, params: dict[str, Any]) -> Any:
    """Télécharge le flux RSS de l'entreprise ( Charge brute : texte XML ).

    La requête combine le nom ET le ticker (``"Air Liquide" OR "AI.PA"``) :
    le ticker ramène les analyses boursières, le nom la presse.
    """
    if capability is not Capability.NEWS:
        raise CapabilityUnsupportedError(NAME, capability.value)
    query = str(params.get("query") or symbol).strip()
    when = str(params.get("when") or DEFAULT_WHEN)
    if query.lower() != symbol.lower():
        terms = f'"{query}" OR "{symbol}"'
    else:
        terms = f'"{query}"'
    return http.get_text(
        NAME,
        BASE_URL,
        {
            "q": f"{terms} when:{when}",
            "hl": "fr",
            "gl": "FR",
            "ceid": "FR:fr",
        },
    )


def parse(
    capability: Capability, payload: Any, symbol: str, params: dict[str, Any]
) -> Any:
    """Convertit le flux RSS en :class:`NewsArticle`, les plus récentes d'abord.

    Quand le scan a fourni un nom distinct du ticker, chaque article doit en
    outre **citer la société dans son titre** : la recherche Google sur un nom
    générique (« Orange », « Total ») ramène sinon des articles sans rapport
    (la commune, un patronyme, un autre secteur).
    """
    if capability is not Capability.NEWS:
        return None
    if not isinstance(payload, str):
        raise ProviderUnavailableError(NAME, "flux RSS illisible")
    articles = _parse_feed(payload, int(params.get("count", DEFAULT_COUNT)))
    name = str(params.get("query") or "").strip()
    if name and name.lower() != symbol.lower():
        articles = _entity_related(articles, name, symbol)
    return articles


def _entity_related(
    articles: list[NewsArticle], name: str, symbol: str
) -> list[NewsArticle]:
    """Filtre : le titre doit citer la société (ou le ticker), pas un homonyme."""
    return [
        article
        for article in articles
        if title_mentions_entity(article.title or "", symbol, name)
    ]


def _parse_feed(xml_text: str, count: int) -> list[NewsArticle]:
    """Analyse le XML avec la bibliothèque standard (aucune dépendance ajoutée)."""
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        raise ProviderUnavailableError(NAME, f"XML invalide : {exc}") from exc

    articles: list[NewsArticle] = []
    for item in root.findall(".//item"):
        title = clean_text(item.findtext("title"))
        if not title:
            continue
        source = item.find("source")
        publisher = clean_text(source.text if source is not None else None)
        if not publisher:
            # Google ajoute souvent « - Éditeur » à la fin du titre.
            title, _, suffix = title.rpartition(" - ")
            publisher = clean_text(suffix) or None
            if not title:
                continue
        articles.append(
            NewsArticle(
                title=title,
                url=safe_url(item.findtext("link")),
                publisher=publisher,
                published_at=_parse_date(item.findtext("pubDate")),
                summary=_clean_summary(item.findtext("description")),
            )
        )

    oldest = datetime.min.replace(tzinfo=timezone.utc)
    articles.sort(key=lambda a: a.published_at or oldest, reverse=True)
    return articles[: max(count, 1)]


def _parse_date(value: Any) -> datetime | None:
    """Date RFC 822 d'un flux RSS (``Fri, 27 Nov 2026 21:26:26 GMT``)."""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = parsedate_to_datetime(value.strip())
    except (TypeError, ValueError, IndexError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _clean_summary(value: Any) -> str | None:
    """Retire le HTML de la description et normalise les entités XML/HTML."""
    if not isinstance(value, str) or not value.strip():
        return None
    text = html.unescape(_TAG.sub(" ", value))
    return clean_text(re.sub(r"\s+", " ", text))
