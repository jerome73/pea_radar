"""Couche LLM générique : configuration et boucle modèle → outils.

Le LLM ne connaît aucun chiffre par lui-même : il n'interprète que les
résultats des outils (logique pure de l'application). Ajouter un fournisseur
(Gemini, API compatibles OpenAI, Ollama local…) ne demande qu'un module
client qui implémente le même protocole ``stream(system, contents, tools)
-> chunks`` ; la boucle, les outils et les vues ne changent pas. Les
capacités propres à un fournisseur (recherche web, par exemple) sont portées
par le client et remontent sous forme d'événements génériques (``sources``).
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any, Callable

from market_screener import db

#: Modèle par défaut (free tier Gemini, version stable conseillée).
DEFAULT_MODEL = "gemini-3.8-flash"

#: Modèles proposés dans les réglages (id, libellé).
MODELS: tuple[tuple[str, str], ...] = (
    ("gemini-3.8-flash", "Gemini 3.8 Flash — stable, recommandé"),
    ("gemini-3.5-flash-lite", "Gemini 3.5 Flash-Lite — le plus rapide"),
    ("gemini-4-hydrogen", "Gemini 4 Hydrogen — raisonnement approfondi"),
)

STATE_KEY_API = "llm.gemini.api_key"
STATE_KEY_MODEL = "llm.model"
STATE_KEY_WEB_SEARCH = "llm.web_search"
ENV_KEY = "GEMINI_API_KEY"


class LLMError(Exception):
    """Erreur d'un fournisseur LLM, message français prêt à afficher."""


# --- Configuration (clé et modèle, stockés dans l'état applicatif) -------------


def api_key() -> str | None:
    """Clé d'API Gemini : état applicatif, puis variable d'environnement."""
    key = db.state_get(STATE_KEY_API)
    if key and key.strip():
        return key.strip()
    env = os.environ.get(ENV_KEY, "").strip()
    return env or None


def set_api_key(key: str) -> None:
    """Enregistre la clé ; une chaîne vide (ou blanche) la retire."""
    db.state_set(STATE_KEY_API, key.strip())


def remove_api_key() -> None:
    set_api_key("")


def model() -> str:
    """Modèle choisi (parmi :data:`MODELS`), sinon le défaut."""
    value = db.state_get(STATE_KEY_MODEL)
    if value and value.strip() in dict(MODELS):
        return value.strip()
    return DEFAULT_MODEL


def set_model(model_id: str) -> None:
    model_id = model_id.strip()
    if model_id in dict(MODELS):
        db.state_set(STATE_KEY_MODEL, model_id)


def web_search_enabled() -> bool:
    """Recherche web dans l'analyse (activée par défaut, désactivable).

    Utilisée uniquement par la section « Advanced » : le reste de
    l'application ne dépend jamais d'un modèle.
    """
    value = db.state_get(STATE_KEY_WEB_SEARCH)
    if value in ("0", "1"):
        return value == "1"
    return True


def set_web_search(enabled: bool) -> None:
    db.state_set(STATE_KEY_WEB_SEARCH, "1" if enabled else "0")


def is_configured() -> bool:
    """La section « Advanced » n'est visible que si une clé est présente."""
    return api_key() is not None


# --- Boucle d'agent -------------------------------------------------------------


@dataclass(frozen=True)
class LLMEvent:
    """Événement émis par :func:`run_agent`.

    ``kind`` vaut ``"text"`` (fragment de la réponse, à afficher en direct),
    ``"tool_call"`` / ``"tool_result"`` (marqueurs d'outils), ``"sources"``
    (sources web jointes par le fournisseur : ``result["sources"]`` = liste
    de ``{"title", "url"}``) ou ``"done"`` (``text`` = réponse finale
    complète, à conserver dans la conversation).
    """

    kind: str
    text: str = ""
    name: str = ""
    arguments: dict[str, Any] = field(default_factory=dict)
    result: dict[str, Any] = field(default_factory=dict)


def _chunk_parts(chunk: Any) -> list[dict[str, Any]]:
    """Pièces (``text`` / ``functionCall``) d'un chunk Gemini."""
    if not isinstance(chunk, dict):
        return []
    candidates = chunk.get("candidates") or []
    if not candidates or not isinstance(candidates[0], dict):
        return []
    content = candidates[0].get("content") or {}
    parts = content.get("parts") or []
    return [part for part in parts if isinstance(part, dict)]


def _chunk_grounding(chunk: Any) -> list[dict[str, str]]:
    """Sources web jointes par le fournisseur (grounding), si présentes."""
    if not isinstance(chunk, dict):
        return []
    candidates = chunk.get("candidates") or []
    if not candidates or not isinstance(candidates[0], dict):
        return []
    metadata = candidates[0].get("groundingMetadata")
    if not isinstance(metadata, dict):
        return []
    sources: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in metadata.get("groundingChunks") or []:
        if not isinstance(item, dict):
            continue
        web = item.get("web")
        if not isinstance(web, dict):
            continue
        url = str(web.get("uri") or "").strip()
        if not url or url in seen:
            continue
        seen.add(url)
        title = str(web.get("title") or "").strip()
        sources.append({"title": title or url, "url": url})
    return sources


def run_agent(
    *,
    system: str,
    history: list[dict[str, Any]],
    tools: list[dict[str, Any]],
    executor: Callable[[str, dict[str, Any]], dict[str, Any]],
    client: Any,
    max_rounds: int = 6,
) -> Iterator[LLMEvent]:
    """Boucle modèle → outils, agnostique du fournisseur.

    ``history`` est la conversation en format Gemini (messages ``user`` /
    ``model``), le nouveau message utilisateur compris en dernier. Les tours
    d'outils restent internes à cette fonction : la conversation conservée ne
    reçoit que la réponse finale (voir l'événement ``done``).

    Raises:
        LLMError: réponse vide du modèle.
    """
    contents: list[dict[str, Any]] = [dict(message) for message in history]
    last_text = ""
    for _ in range(max_rounds):
        parts: list[dict[str, Any]] = []
        text_parts: list[str] = []
        grounding: list[dict[str, str]] = []
        for chunk in client.stream(system, contents, tools):
            grounding.extend(_chunk_grounding(chunk))
            for part in _chunk_parts(chunk):
                if "functionCall" in part:
                    parts.append(part)
                elif part.get("text"):
                    parts.append(part)
                    text_parts.append(part["text"])
                    yield LLMEvent(kind="text", text=part["text"])
        last_text = "".join(text_parts)
        calls = [part["functionCall"] for part in parts if "functionCall" in part]
        if not calls:
            if not last_text:
                raise LLMError(
                    "Le modèle n'a renvoyé aucune réponse (réponse vide ou "
                    "bloquée). Réessayez, éventuellement avec une autre "
                    "formulation."
                )
            if grounding:
                yield LLMEvent(kind="sources", result={"sources": grounding})
            yield LLMEvent(kind="done", text=last_text)
            return
        contents.append({"role": "model", "parts": parts})
        responses: list[dict[str, Any]] = []
        for call in calls:
            if not isinstance(call, dict):
                continue
            name = str(call.get("name", ""))
            arguments = call.get("args")
            if not isinstance(arguments, dict):
                arguments = {}
            yield LLMEvent(kind="tool_call", name=name, arguments=arguments)
            result = executor(name, arguments)
            yield LLMEvent(kind="tool_result", name=name, result=result)
            responses.append({"functionResponse": {"name": name, "response": result}})
        if responses:
            contents.append({"role": "user", "parts": responses})
    yield LLMEvent(
        kind="done",
        text=last_text
        or "L'analyse a été interrompue : trop d'appels d'outils successifs.",
    )
