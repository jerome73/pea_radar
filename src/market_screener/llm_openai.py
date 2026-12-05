"""Client « compatible OpenAI » : DeepSeek, Qwen (DashScope), Ollama local…

Tout endpoint exposant ``POST /chat/completions`` (protocole OpenAI) :
OpenAI, DeepSeek, OpenRouter, Groq, Qwen via DashScope, Ollama local
(``http://localhost:11434/v1``) et ses modèles (Qwen 3.8, etc.). Sans clé
pour un serveur local ; base URL, clé et nom de modèle se règlent dans les
réglages.

Traduit le protocole de la boucle d'agent (format Gemini) dans les deux
sens : messages ``contents`` + déclarations d'outils en entrée, chunks SSE
re-formatés en chunks Gemini en sortie — ``run_agent`` n'est pas touchée.
Ce fournisseur ne porte pas la capacité recherche web.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

import requests

from .llm import LLMError

TIMEOUT_SECONDS = 90

#: Services connus : (libellé, base URL, modèle suggéré).
PRESETS: tuple[tuple[str, str, str], ...] = (
    ("Ollama (local)", "http://localhost:11434/v1", ""),
    (
        "Qwen (DashScope)",
        "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "qwen-plus",
    ),
    ("DeepSeek", "https://api.deepseek.com/v1", "deepseek-chat"),
    ("OpenRouter", "https://openrouter.ai/api/v1", ""),
    ("Groq", "https://api.groq.com/openai/v1", ""),
    ("OpenAI", "https://api.openai.com/v1", ""),
    ("Autre (URL personnalisée)", "", ""),
)

PRESET_BY_LABEL: dict[str, tuple[str, str]] = {
    label: (base_url, model) for label, base_url, model in PRESETS
}


def _to_openai_messages(
    system: str, contents: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Conversation de l'agent (format Gemini) → messages OpenAI.

    Les appels d'outils reçoivent des identifiants séquentiels
    (``call_0``, ``call_1``…) et les résultats ``functionResponse`` qui
    suivent (toujours dans le même ordre) sont rattachés aux messages
    ``tool`` correspondants.
    """
    messages: list[dict[str, Any]] = [{"role": "system", "content": system}]
    pending_ids: list[str] = []
    for message in contents:
        role = message.get("role")
        parts = [
            part for part in (message.get("parts") or []) if isinstance(part, dict)
        ]
        if role == "model":
            text = "".join(
                part["text"] for part in parts if isinstance(part.get("text"), str)
            )
            tool_calls: list[dict[str, Any]] = []
            for part in parts:
                call = part.get("functionCall")
                if not isinstance(call, dict):
                    continue
                tool_calls.append(
                    {
                        "id": f"call_{len(tool_calls)}",
                        "type": "function",
                        "function": {
                            "name": str(call.get("name", "")),
                            "arguments": json.dumps(call.get("args") or {}),
                        },
                    }
                )
            pending_ids.extend(tool_call["id"] for tool_call in tool_calls)
            if tool_calls:
                messages.append(
                    {
                        "role": "assistant",
                        "content": text or None,
                        "tool_calls": tool_calls,
                    }
                )
            elif text:
                messages.append({"role": "assistant", "content": text})
        elif role == "user":
            for part in parts:
                response = part.get("functionResponse")
                if not isinstance(response, dict):
                    continue
                call_id = pending_ids.pop(0) if pending_ids else "call_0"
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call_id,
                        "content": json.dumps(
                            response.get("response"),
                            ensure_ascii=False,
                            default=str,
                        ),
                    }
                )
            text = "".join(
                part["text"] for part in parts if isinstance(part.get("text"), str)
            )
            if text:
                messages.append({"role": "user", "content": text})
    return messages


def _tools_payload(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Déclarations Gemini (``name``/``description``/``parameters``) →
    ``tools`` OpenAI ; le schéma JSON est déjà compatible."""
    return [{"type": "function", "function": tool} for tool in tools]


def _check_payload_error(chunk: dict[str, Any]) -> None:
    """Certains fournisseurs renvoient leur erreur dans le flux (HTTP 200)."""
    error = chunk.get("error")
    if not isinstance(error, dict):
        return
    message = str(error.get("message", "")) or str(error)
    raise LLMError(f"Le fournisseur a renvoyé une erreur : {message}")


def _iter_chunks(response: requests.Response) -> Iterator[dict[str, Any]]:
    """Flux SSE OpenAI → chunks format Gemini.

    Les fragments de texte sont rendus à mesure (affichage en direct) ; les
    appels d'outils — dont les ``arguments`` arrivent par fragments — sont
    accumulés par index et rendus en un chunk ``functionCall`` final.
    """
    tool_buffers: dict[int, dict[str, str]] = {}
    for raw_line in response.iter_lines(decode_unicode=True):
        line = (raw_line or "").strip()
        if not line.startswith("data:"):
            continue
        data = line[len("data:") :].strip()
        if data == "[DONE]":
            break
        try:
            chunk = json.loads(data)
        except json.JSONDecodeError:
            continue
        _check_payload_error(chunk)
        choices = chunk.get("choices") or []
        if not choices or not isinstance(choices[0], dict):
            continue
        delta = choices[0].get("delta")
        if not isinstance(delta, dict):
            continue
        text = delta.get("content")
        if isinstance(text, str) and text:
            yield {"candidates": [{"content": {"parts": [{"text": text}]}}]}
        for tool_call in delta.get("tool_calls") or []:
            if not isinstance(tool_call, dict):
                continue
            try:
                index = int(tool_call.get("index", 0))
            except (TypeError, ValueError):
                index = 0
            buffer = tool_buffers.setdefault(index, {"name": "", "arguments": ""})
            function = tool_call.get("function")
            if not isinstance(function, dict):
                continue
            if function.get("name"):
                buffer["name"] = str(function["name"])
            if function.get("arguments"):
                buffer["arguments"] += str(function["arguments"])
    if tool_buffers:
        parts: list[dict[str, Any]] = []
        for index in sorted(tool_buffers):
            buffer = tool_buffers[index]
            args: dict[str, Any] = {}
            if buffer["arguments"]:
                try:
                    parsed = json.loads(buffer["arguments"])
                    if isinstance(parsed, dict):
                        args = parsed
                except json.JSONDecodeError:
                    args = {}
            parts.append({"functionCall": {"name": buffer["name"], "args": args}})
        yield {"candidates": [{"content": {"parts": parts}}]}


def _classify_http_error(status: int, base_url: str) -> None:
    """Traduit un code HTTP en message français prêt à afficher."""
    if status < 400:
        return
    if status in (401, 403):
        raise LLMError(
            "Clé d'API refusée par le fournisseur : vérifiez la clé dans les réglages."
        )
    if status == 404:
        raise LLMError(
            f"Modèle ou endpoint introuvable sur {base_url} : vérifiez la "
            "base URL et le nom du modèle dans les réglages."
        )
    if status == 429:
        raise LLMError(
            "Limite de requêtes atteinte chez le fournisseur. Réessayez "
            "dans un instant."
        )
    if status >= 500:
        raise LLMError(
            "Le fournisseur rencontre un problème technique. Réessayez dans un instant."
        )
    raise LLMError(f"Le fournisseur a renvoyé une erreur HTTP {status}.")


class OpenAIClient:
    """Client en streaming pour un triple (base URL, clé, modèle)."""

    def __init__(self, base_url: str, api_key: str, model: str) -> None:
        self._base_url = base_url.rstrip("/")
        self._api_key = api_key
        self._model = model
        #: Ce fournisseur ne porte pas la capacité recherche web.
        self.search_degraded = False

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        return headers

    def _post(self, payload: dict[str, Any]) -> requests.Response:
        url = f"{self._base_url}/chat/completions"
        try:
            return requests.post(
                url,
                json=payload,
                headers=self._headers(),
                timeout=TIMEOUT_SECONDS,
                stream=True,
            )
        except requests.ConnectionError as exc:
            raise LLMError(
                f"Impossible de joindre {self._base_url} : pour un serveur "
                "local (Ollama), vérifiez qu'il est lancé et la base URL."
            ) from exc
        except requests.RequestException as exc:
            raise LLMError(
                f"Impossible de contacter le fournisseur "
                f"({exc.__class__.__name__}). Vérifiez votre connexion "
                "réseau."
            ) from exc

    def stream(
        self,
        system: str,
        contents: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> Iterator[dict[str, Any]]:
        """Requête ``/chat/completions`` (SSE) ; rend des chunks Gemini.

        Raises:
            LLMError: réseau, HTTP 4xx/5xx ou erreur dans la charge.
        """
        payload: dict[str, Any] = {
            "model": self._model,
            "stream": True,
            "temperature": 0.4,
            "messages": _to_openai_messages(system, contents),
        }
        if tools:
            payload["tools"] = _tools_payload(tools)
        response = self._post(payload)
        _classify_http_error(response.status_code, self._base_url)
        yield from _iter_chunks(response)


def ping(base_url: str, api_key: str, model: str) -> str:
    """Test de connexion : une question minimale doit être répondue."""
    client = OpenAIClient(base_url, api_key, model)
    payload: dict[str, Any] = {
        "model": model,
        "stream": False,
        "max_tokens": 8,
        "messages": [
            {"role": "system", "content": "Tu réponds en un mot."},
            {"role": "user", "content": "Test de connexion : réponds OK."},
        ],
    }
    response = client._post(payload)
    _classify_http_error(response.status_code, base_url)
    try:
        body = response.json()
    except ValueError:
        raise LLMError(f"Réponse inattendue de {base_url} (JSON illisible).") from None
    if not isinstance(body, dict) or not body.get("choices"):
        error = body.get("error") if isinstance(body, dict) else None
        message = ""
        if isinstance(error, dict):
            message = str(error.get("message", ""))
        elif error:
            message = str(error)
        if message:
            raise LLMError(f"Le fournisseur a renvoyé une erreur : {message}")
        raise LLMError(
            "Connexion établie, mais aucune réponse du modèle (modèle indisponible ?)."
        )
    return f"Le modèle « {model} » répond via {base_url}."
