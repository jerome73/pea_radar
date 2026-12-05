"""Couche LLM générique : configuration et boucle modèle → outils.

Le LLM ne connaît aucun chiffre par lui-même : il n'interprète que les
résultats des outils (logique pure de l'application). Deux fournisseurs :
Gemini (``llm_gemini``) et tout endpoint compatible OpenAI (``llm_openai``
— DeepSeek, Qwen/DashScope, OpenRouter, Groq, Ollama local…). Chacun est un
module client implémentant le même protocole ``stream(system, contents,
tools) -> chunks`` ; la boucle, les outils et les vues ne changent pas. Les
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
STATE_KEY_MODEL = "llm.model"  # modèle Gemini, stockage d'avant phase 3
STATE_KEY_GEMINI_MODEL = "llm.gemini.model"
STATE_KEY_WEB_SEARCH = "llm.web_search"
STATE_KEY_PROVIDER = "llm.provider"
STATE_KEY_OPENAI_API = "llm.openai.api_key"
STATE_KEY_OPENAI_MODEL = "llm.openai.model"
STATE_KEY_OPENAI_BASE_URL = "llm.openai.base_url"
ENV_KEY = "GEMINI_API_KEY"

PROVIDER_GEMINI = "gemini"
PROVIDER_OPENAI = "openai"
PROVIDERS: tuple[str, ...] = (PROVIDER_GEMINI, PROVIDER_OPENAI)

#: Base URL par défaut du fournisseur « compatible OpenAI ».
OPENAI_DEFAULT_BASE_URL = "https://api.openai.com/v1"


class LLMError(Exception):
    """Erreur d'un fournisseur LLM, message français prêt à afficher."""


# --- Configuration (fournisseur, clé et modèle, état applicatif) ----------------


def provider() -> str:
    """Fournisseur configuré (``gemini`` par défaut)."""
    value = db.state_get(STATE_KEY_PROVIDER)
    value = value.strip() if isinstance(value, str) else ""
    return value if value in PROVIDERS else PROVIDER_GEMINI


def set_provider(value: str) -> None:
    value = value.strip()
    if value in PROVIDERS:
        db.state_set(STATE_KEY_PROVIDER, value)


def api_key() -> str | None:
    """Clé d'API du fournisseur configuré (``None`` si absente)."""
    if provider() == PROVIDER_OPENAI:
        value = db.state_get(STATE_KEY_OPENAI_API)
        value = value.strip() if isinstance(value, str) else ""
        return value or None
    key = db.state_get(STATE_KEY_API)
    if key and key.strip():
        return key.strip()
    env = os.environ.get(ENV_KEY, "").strip()
    return env or None


def set_api_key(key: str) -> None:
    """Enregistre la clé du fournisseur configuré ; vide la retire."""
    key = key.strip()
    if provider() == PROVIDER_OPENAI:
        db.state_set(STATE_KEY_OPENAI_API, key)
        return
    db.state_set(STATE_KEY_API, key)


def remove_api_key() -> None:
    """Retire les identifiants du fournisseur configuré.

    Pour « compatible OpenAI », le nom de modèle est retiré aussi : il est
    le marqueur « configuré » d'un fournisseur local sans clé (Ollama).
    """
    set_api_key("")
    if provider() == PROVIDER_OPENAI:
        db.state_set(STATE_KEY_OPENAI_MODEL, "")


def openai_base_url_stored() -> str:
    """Base URL enregistrée, vide si jamais réglée.

    Le champ de réglage s'appuie sur cette valeur brute (vide = placeholder) ;
    au chargement, :func:`openai_base_url` applique le défaut.
    """
    value = db.state_get(STATE_KEY_OPENAI_BASE_URL)
    return value.strip() if isinstance(value, str) else ""


def openai_base_url() -> str:
    """Base URL du fournisseur « compatible OpenAI » (défaut : OpenAI)."""
    return openai_base_url_stored() or OPENAI_DEFAULT_BASE_URL


def openai_model() -> str:
    """Nom de modèle « compatible OpenAI » (libre), vide si absent."""
    value = db.state_get(STATE_KEY_OPENAI_MODEL)
    return value.strip() if isinstance(value, str) else ""


def set_openai_base_url(url: str) -> None:
    db.state_set(STATE_KEY_OPENAI_BASE_URL, url.strip())


def model() -> str:
    """Modèle du fournisseur configuré.

    Gemini : parmi :data:`MODELS` (repli sur le stockage d'origine
    ``llm.model``), sinon le défaut. Compatible OpenAI : nom libre.
    """
    if provider() == PROVIDER_OPENAI:
        return openai_model()
    value = db.state_get(STATE_KEY_GEMINI_MODEL)
    if value and value.strip() in dict(MODELS):
        return value.strip()
    legacy = db.state_get(STATE_KEY_MODEL)
    if legacy and legacy.strip() in dict(MODELS):
        return legacy.strip()
    return DEFAULT_MODEL


def set_model(model_id: str) -> None:
    model_id = model_id.strip()
    if provider() == PROVIDER_OPENAI:
        db.state_set(STATE_KEY_OPENAI_MODEL, model_id)
        return
    if model_id in dict(MODELS):
        db.state_set(STATE_KEY_GEMINI_MODEL, model_id)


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
    """La section « Advanced » n'est visible que si le fournisseur est prêt.

    Gemini : une clé est présente. Compatible OpenAI : un nom de modèle
    (une clé n'est pas requise pour un serveur local comme Ollama).
    """
    if provider() == PROVIDER_OPENAI:
        return bool(model())
    return api_key() is not None


def web_search_supported() -> bool:
    """La recherche web est, pour l'instant, une capacité Gemini."""
    return provider() == PROVIDER_GEMINI


def build_client() -> Any:
    """Client du fournisseur configuré, prêt pour :func:`run_agent`."""
    if provider() == PROVIDER_OPENAI:
        from market_screener import llm_openai

        return llm_openai.OpenAIClient(openai_base_url(), api_key() or "", model())
    from market_screener import llm_gemini

    return llm_gemini.GeminiClient(
        api_key() or "", model(), web_search=web_search_enabled()
    )


def ping(
    provider_id: str,
    api_key: str | None,
    model: str,
    base_url: str = "",
) -> str:
    """Test de connexion pour la configuration en cours d'édition (bouton 🧪).

    Raises:
        LLMError: réseau, clé ou modèle refusés.
    """
    if provider_id == PROVIDER_OPENAI:
        from market_screener import llm_openai

        return llm_openai.ping(base_url or openai_base_url(), api_key or "", model)
    from market_screener import llm_gemini

    return llm_gemini.ping(api_key or "", model)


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
