"""Tests du client « compatible OpenAI » : flux SSE et réponses simulés.

Tout est réseau bloqué (``no_network``) : ``requests.post`` est simulé par
test. Le client couvre DeepSeek, Qwen (DashScope), OpenRouter, Groq et
Ollama local : même triple (base URL, clé, modèle), même protocole.
"""

from __future__ import annotations

import json

import pytest

from market_screener import llm, llm_openai


class FakeResponse:
    """Réponse ``requests`` simulée : statut + lignes SSE (+ corps JSON)."""

    def __init__(
        self,
        status_code: int = 200,
        lines: list[str] | None = None,
        text: str = "",
    ) -> None:
        self.status_code = status_code
        self.text = text
        self._lines = lines if lines is not None else []

    def iter_lines(self, decode_unicode: bool = True) -> list[str]:
        return list(self._lines)

    def json(self):
        return json.loads(self.text)


def _sse(*chunks: dict) -> list[str]:
    lines = [f"data: {json.dumps(chunk, ensure_ascii=False)}" for chunk in chunks]
    lines.append("data: [DONE]")
    return lines


def _delta(**delta) -> dict:
    return {"choices": [{"delta": delta}]}


# --- Conversion de la conversation ----------------------------------------------------


def test_messages_conversion_with_tool_turn():
    contents = [
        {"role": "user", "parts": [{"text": "Combien vaut mon portefeuille ?"}]},
        {
            "role": "model",
            "parts": [
                {"text": "Je consulte."},
                {"functionCall": {"name": "get_portfolio", "args": {}}},
            ],
        },
        {
            "role": "user",
            "parts": [
                {
                    "functionResponse": {
                        "name": "get_portfolio",
                        "response": {"total": 10000},
                    }
                }
            ],
        },
        {"role": "user", "parts": [{"text": "Merci"}]},
    ]
    messages = llm_openai._to_openai_messages("Système", contents)
    assert messages[0] == {"role": "system", "content": "Système"}
    assert messages[1] == {
        "role": "user",
        "content": "Combien vaut mon portefeuille ?",
    }
    assistant = messages[2]
    assert assistant["role"] == "assistant"
    assert assistant["content"] == "Je consulte."
    assert assistant["tool_calls"] == [
        {
            "id": "call_0",
            "type": "function",
            "function": {"name": "get_portfolio", "arguments": "{}"},
        }
    ]
    assert messages[3]["role"] == "tool"
    assert messages[3]["tool_call_id"] == "call_0"
    assert json.loads(messages[3]["content"]) == {"total": 10000}
    assert messages[4] == {"role": "user", "content": "Merci"}


def test_messages_conversion_multiple_tool_calls():
    contents = [
        {
            "role": "model",
            "parts": [
                {"functionCall": {"name": "a", "args": {"x": 1}}},
                {"functionCall": {"name": "b", "args": {}}},
            ],
        },
        {
            "role": "user",
            "parts": [
                {"functionResponse": {"name": "a", "response": {"ra": 1}}},
                {"functionResponse": {"name": "b", "response": {"rb": 2}}},
            ],
        },
    ]
    messages = llm_openai._to_openai_messages("s", contents)
    assistant = messages[1]
    assert assistant["content"] is None  # aucun texte avec les appels
    assert [call["id"] for call in assistant["tool_calls"]] == ["call_0", "call_1"]
    assert [call["function"]["name"] for call in assistant["tool_calls"]] == ["a", "b"]
    # Les résultats sont rattachés aux appels, dans l'ordre.
    assert [message["tool_call_id"] for message in messages[2:]] == [
        "call_0",
        "call_1",
    ]


def test_messages_conversion_empty_args_become_empty_object():
    messages = llm_openai._to_openai_messages(
        "s",
        [
            {
                "role": "model",
                "parts": [{"functionCall": {"name": "get_portfolio", "args": None}}],
            }
        ],
    )
    call = messages[1]["tool_calls"][0]
    assert json.loads(call["function"]["arguments"]) == {}


def test_tools_payload_wraps_declarations():
    declaration = {
        "name": "get_portfolio",
        "description": "d",
        "parameters": {"type": "object"},
    }
    assert llm_openai._tools_payload([declaration]) == [
        {"type": "function", "function": declaration}
    ]


# --- Flux SSE → chunks Gemini ---------------------------------------------------------


def test_stream_renders_text_deltas(monkeypatch):
    posted: dict = {}

    def fake_post(url, json=None, headers=None, timeout=None, stream=None):
        posted.update(url=url, json=json, headers=headers)
        return FakeResponse(
            200, _sse(_delta(content="Bonjour"), _delta(content=" !"), _delta())
        )

    monkeypatch.setattr(llm_openai.requests, "post", fake_post)
    client = llm_openai.OpenAIClient("http://localhost:11434/v1", "", "qwen3:8b")
    chunks = list(
        client.stream("sys", [{"role": "user", "parts": [{"text": "salut"}]}], [])
    )
    texts = [
        part["text"]
        for chunk in chunks
        for part in chunk["candidates"][0]["content"]["parts"]
    ]
    assert texts == ["Bonjour", " !"]
    assert posted["url"] == "http://localhost:11434/v1/chat/completions"
    assert "Authorization" not in posted["headers"]  # local : pas de clé
    assert posted["json"]["model"] == "qwen3:8b"
    assert posted["json"]["stream"] is True
    assert posted["json"]["messages"][0] == {"role": "system", "content": "sys"}
    assert "tools" not in posted["json"]  # sans outils : la clé est absente


def test_stream_sends_tools_payload(monkeypatch):
    posted: dict = {}

    def fake_post(url, json=None, headers=None, timeout=None, stream=None):
        posted.update(json=json, headers=headers)
        return FakeResponse(200, _sse(_delta()))

    monkeypatch.setattr(llm_openai.requests, "post", fake_post)
    declarations = [{"name": "get_portfolio", "description": "d", "parameters": {}}]
    client = llm_openai.OpenAIClient("https://api.deepseek.com/v1", "sk-x", "m")
    list(client.stream("s", [], declarations))
    assert posted["json"]["tools"] == [
        {"type": "function", "function": declarations[0]}
    ]
    assert posted["headers"]["Authorization"] == "Bearer sk-x"


def test_stream_accumulates_tool_call_deltas(monkeypatch):
    """Les arguments d'outil arrivent en fragments : un chunk final unique."""
    lines = _sse(
        _delta(
            tool_calls=[
                {
                    "index": 0,
                    "function": {"name": "get_score", "arguments": '{"period": '},
                }
            ]
        ),
        _delta(tool_calls=[{"index": 0, "function": {"arguments": '"1a"}'}}]),
        _delta(
            tool_calls=[
                {"index": 1, "function": {"name": "get_portfolio", "arguments": "{}"}}
            ]
        ),
    )
    monkeypatch.setattr(
        llm_openai.requests, "post", lambda *a, **k: FakeResponse(200, lines)
    )
    client = llm_openai.OpenAIClient("http://h/v1", "", "m")
    chunks = list(client.stream("s", [], []))
    assert len(chunks) == 1
    parts = chunks[0]["candidates"][0]["content"]["parts"]
    assert parts == [
        {"functionCall": {"name": "get_score", "args": {"period": "1a"}}},
        {"functionCall": {"name": "get_portfolio", "args": {}}},
    ]


def test_stream_ignores_malformed_lines(monkeypatch):
    lines = [
        "data: {ceci n'est pas du JSON",
        "event: ping",
        f"data: {json.dumps(_delta(content='ok'))}",
        "data: [DONE]",
    ]
    monkeypatch.setattr(
        llm_openai.requests, "post", lambda *a, **k: FakeResponse(200, lines)
    )
    client = llm_openai.OpenAIClient("http://h/v1", "", "m")
    chunks = list(client.stream("s", [], []))
    parts = chunks[0]["candidates"][0]["content"]["parts"]
    assert parts == [{"text": "ok"}]


def test_stream_error_in_payload(monkeypatch):
    """Certains fournisseurs renvoient leur erreur dans le flux (HTTP 200)."""
    error = {"error": {"message": "model not found"}}
    monkeypatch.setattr(
        llm_openai.requests, "post", lambda *a, **k: FakeResponse(200, _sse(error))
    )
    with pytest.raises(llm.LLMError, match="model not found"):
        list(llm_openai.OpenAIClient("http://h/v1", "", "m").stream("s", [], []))


@pytest.mark.parametrize(
    "status, pattern",
    [
        (401, "Clé d'API refusée"),
        (403, "Clé d'API refusée"),
        (404, "introuvable"),
        (429, "Limite de requêtes"),
        (500, "problème technique"),
        (503, "problème technique"),
    ],
)
def test_stream_http_errors(monkeypatch, status, pattern):
    monkeypatch.setattr(
        llm_openai.requests, "post", lambda *a, **k: FakeResponse(status)
    )
    with pytest.raises(llm.LLMError, match=pattern):
        list(llm_openai.OpenAIClient("http://h/v1", "", "m").stream("s", [], []))


def test_stream_connection_error_is_friendly(monkeypatch):
    def fake_post(*args, **kwargs):
        raise llm_openai.requests.ConnectionError("connection refused")

    monkeypatch.setattr(llm_openai.requests, "post", fake_post)
    with pytest.raises(
        llm.LLMError, match="Impossible de joindre http://localhost:11434/v1"
    ):
        list(
            llm_openai.OpenAIClient("http://localhost:11434/v1", "", "m").stream(
                "s", [], []
            )
        )


# --- Test de connexion (bouton 🧪) ----------------------------------------------------


def test_ping_ok(monkeypatch):
    body = {"choices": [{"message": {"content": "OK"}}]}
    monkeypatch.setattr(
        llm_openai.requests,
        "post",
        lambda *a, **k: FakeResponse(200, text=json.dumps(body)),
    )
    assert llm_openai.ping("http://h/v1", "", "m") == (
        "Le modèle « m » répond via http://h/v1."
    )


def test_ping_payload_is_non_streaming(monkeypatch):
    posted: dict = {}

    def fake_post(url, json=None, headers=None, timeout=None, stream=None):
        posted.update(url=url, json=json)
        return FakeResponse(200, text='{"choices": [{}]}')

    monkeypatch.setattr(llm_openai.requests, "post", fake_post)
    llm_openai.ping("http://h/v1", "k", "m")
    assert posted["url"] == "http://h/v1/chat/completions"
    assert posted["json"]["stream"] is False
    assert posted["json"]["max_tokens"] == 8


def test_ping_http_error(monkeypatch):
    monkeypatch.setattr(llm_openai.requests, "post", lambda *a, **k: FakeResponse(401))
    with pytest.raises(llm.LLMError, match="Clé d'API refusée"):
        llm_openai.ping("http://h/v1", "mauvaise", "m")


def test_ping_error_in_body(monkeypatch):
    body = {"error": {"message": "quota exceeded"}}
    monkeypatch.setattr(
        llm_openai.requests,
        "post",
        lambda *a, **k: FakeResponse(200, text=json.dumps(body)),
    )
    with pytest.raises(llm.LLMError, match="quota exceeded"):
        llm_openai.ping("http://h/v1", "", "m")


def test_ping_unexpected_body(monkeypatch):
    monkeypatch.setattr(
        llm_openai.requests,
        "post",
        lambda *a, **k: FakeResponse(200, text="html, pas du JSON"),
    )
    with pytest.raises(llm.LLMError, match="JSON illisible"):
        llm_openai.ping("http://h/v1", "", "m")
