"""Client Gemini (REST + SSE) : fournisseur par défaut du free tier.

Sans SDK officiel : un ``POST`` en streaming SSE. Les chunks rendus sont des
charges Gemini brutes (``candidates[0].content.parts`` = ``text`` /
``functionCall``) : un adaptateur d'un autre fournisseur (Ollama, Groq…) peut
produire exactement la même forme sans toucher à la boucle d'agent.

La recherche web (grounding Google Search) est une capacité optionnelle :
si le modèle ou le tier la refuse (HTTP 400/404 explicite), la requête est
rejouée sans et le client porte le drapeau ``search_degraded``.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

import requests

from .llm import LLMError

API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"
TIMEOUT_SECONDS = 90

#: Marqueurs d'un message d'erreur (429 parfois renvoyé avec HTTP 200).
_QUOTA_MARKERS = ("quota", "rate", "limit", "too many", "429")

#: Marqueurs d'un refus de la recherche web (grounding Google Search).
_SEARCH_MARKERS = ("google_search", "search grounding", "grounding", "search tool")


class GeminiClient:
    """Client Gemini en streaming pour une paire (clé, modèle)."""

    def __init__(self, api_key: str, model: str, web_search: bool = False) -> None:
        self._api_key = api_key
        self._model = model
        self._web_search = web_search
        #: True si la requête a été rejouée sans recherche web (refusée).
        self.search_degraded = False

    def _payload(
        self,
        system: str,
        contents: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": contents,
            "generationConfig": {"temperature": 0.4},
        }
        tool_payloads: list[dict[str, Any]] = []
        if tools:
            tool_payloads.append({"functionDeclarations": tools})
        if self._web_search:
            tool_payloads.append({"google_search": {}})
        if tool_payloads:
            payload["tools"] = tool_payloads
        return payload

    def _post(self, url: str, payload: dict[str, Any]) -> requests.Response:
        try:
            return requests.post(
                url,
                json=payload,
                headers={"x-goog-api-key": self._api_key},
                timeout=TIMEOUT_SECONDS,
                stream=True,
            )
        except requests.RequestException as exc:
            raise LLMError(
                f"Impossible de contacter Gemini ({exc.__class__.__name__}). "
                "Vérifiez votre connexion réseau."
            ) from exc

    def stream(
        self,
        system: str,
        contents: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> Iterator[dict[str, Any]]:
        """Requête ``streamGenerateContent`` ; rend un chunk par ligne SSE.

        Raises:
            LLMError: réseau, HTTP 4xx/5xx ou erreur dans la charge (quota).
        """
        url = f"{API_BASE}/{self._model}:streamGenerateContent?alt=sse"
        response = self._post(url, self._payload(system, contents, tools))
        if (
            self._web_search
            and response.status_code in (400, 404)
            and any(
                marker in (response.text or "").lower() for marker in _SEARCH_MARKERS
            )
        ):
            # Le modèle ou le tier refuse la recherche web : on rejoue sans.
            self._web_search = False
            self.search_degraded = True
            response = self._post(url, self._payload(system, contents, tools))
        _classify_http_error(response.status_code)
        for line in response.iter_lines(decode_unicode=True):
            if not line:
                continue
            line = line.strip()
            if not line.startswith("data:"):
                continue
            data = line[len("data:") :].strip()
            if data == "[DONE]":
                return
            try:
                chunk = json.loads(data)
            except json.JSONDecodeError:
                continue
            _check_payload_error(chunk)
            yield chunk


def _classify_http_error(status: int) -> None:
    """Traduit un code HTTP Gemini en message français prêt à afficher."""
    if status < 400:
        return
    if status == 429:
        raise LLMError(
            "Quota gratuit atteint : le free tier Gemini est limité par "
            "minute. Patientez une minute puis réessayez."
        )
    if status in (400, 401, 403):
        raise LLMError(
            "Clé ou modèle refusés par Gemini : vérifiez la clé d'API et le "
            "modèle choisi dans les réglages."
        )
    if status == 404:
        raise LLMError(
            "Modèle introuvable chez Gemini : choisissez-en un autre dans les réglages."
        )
    if status >= 500:
        raise LLMError(
            "Gemini est momentanément indisponible (erreur serveur). "
            "Réessayez dans un instant."
        )
    raise LLMError(f"Gemini a renvoyé une erreur HTTP {status}.")


def _check_payload_error(chunk: Any) -> None:
    """Gemini renvoie parfois ses erreurs (quota, sécurité) avec HTTP 200."""
    if not isinstance(chunk, dict):
        return
    error = chunk.get("error")
    if not isinstance(error, dict):
        return
    message = str(error.get("message", ""))
    if any(marker in message.lower() for marker in _QUOTA_MARKERS):
        raise LLMError("Quota gratuit atteint : patientez une minute puis réessayez.")
    raise LLMError(f"Gemini a renvoyé une erreur : {message or 'inconnue'}")


def ping(api_key: str, model: str) -> str:
    """Test de connexion : une question minimale doit être répondue."""
    client = GeminiClient(api_key, model)
    contents = [
        {"role": "user", "parts": [{"text": "Test de connexion : réponds OK."}]}
    ]
    answered = False
    for chunk in client.stream("Tu réponds en un mot.", contents, []):
        for candidate in chunk.get("candidates") or []:
            content = candidate.get("content") or {}
            for part in content.get("parts") or []:
                if isinstance(part, dict) and part.get("text"):
                    answered = True
    if not answered:
        raise LLMError(
            "Connexion établie, mais Gemini n'a renvoyé aucune réponse "
            "(modèle indisponible ?)."
        )
    return "Clé et modèle fonctionnent."
