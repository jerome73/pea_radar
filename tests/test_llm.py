"""Tests de la couche LLM : client Gemini (SSE simulé) et boucle d'agent."""

from __future__ import annotations

import json

import pytest

from market_screener import llm, llm_gemini


class FakeResponse:
    """Réponse ``requests`` simulée : statut + lignes SSE (+ corps texte)."""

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


def _sse(*chunks: dict) -> list[str]:
    lines = [f"data: {json.dumps(chunk, ensure_ascii=False)}" for chunk in chunks]
    lines.append("data: [DONE]")
    return lines


class ScriptedClient:
    """Client simulé : une liste de chunks par tour de modèle."""

    def __init__(self, scripts: list[list[dict]]) -> None:
        self.scripts = list(scripts)
        self.calls: list[tuple] = []

    def stream(self, system, contents, tools):
        self.calls.append((system, contents, tools))
        return iter(self.scripts.pop(0))


# --- Client Gemini ---------------------------------------------------------------


def test_gemini_stream_parses_sse(monkeypatch):
    chunks = [
        {"candidates": [{"content": {"parts": [{"text": "Bonjour"}]}}]},
        {"candidates": [{"content": {"parts": [{"text": " !"}]}}]},
    ]
    posted: dict = {}

    def fake_post(url, json=None, headers=None, timeout=None, stream=None):
        posted["url"] = url
        posted["headers"] = headers
        posted["json"] = json
        return FakeResponse(200, _sse(*chunks))

    monkeypatch.setattr(llm_gemini.requests, "post", fake_post)
    client = llm_gemini.GeminiClient("AIzaTest", "gemini-3.8-flash")
    got = list(
        client.stream("sys", [{"role": "user", "parts": [{"text": "salut"}]}], [])
    )

    texts = [
        part["text"]
        for chunk in got
        for part in chunk["candidates"][0]["content"]["parts"]
    ]
    assert texts == ["Bonjour", " !"]
    assert posted["headers"] == {"x-goog-api-key": "AIzaTest"}
    assert "gemini-3.8-flash:streamGenerateContent" in posted["url"]
    assert "alt=sse" in posted["url"]
    assert posted["json"]["systemInstruction"] == {"parts": [{"text": "sys"}]}
    assert "tools" not in posted["json"]  # sans outils : la clé est absente


def test_gemini_stream_sends_declarations(monkeypatch):
    declarations = [{"name": "get_portfolio", "description": "d", "parameters": {}}]
    posted: dict = {}

    def fake_post(url, json=None, headers=None, timeout=None, stream=None):
        posted["json"] = json
        return FakeResponse(200, ["data: [DONE]"])

    monkeypatch.setattr(llm_gemini.requests, "post", fake_post)
    list(
        llm_gemini.GeminiClient("k", "m").stream(
            "s", [{"role": "user", "parts": [{"text": "?"}]}], declarations
        )
    )
    assert posted["json"]["tools"] == [{"functionDeclarations": declarations}]


@pytest.mark.parametrize(
    "status, pattern",
    [
        (429, "Quota gratuit"),
        (401, "Clé ou modèle refusés"),
        (400, "Clé ou modèle refusés"),
        (404, "Modèle introuvable"),
        (503, "momentanément indisponible"),
    ],
)
def test_gemini_http_errors(monkeypatch, status, pattern):
    monkeypatch.setattr(
        llm_gemini.requests, "post", lambda *a, **k: FakeResponse(status)
    )
    with pytest.raises(llm.LLMError, match=pattern):
        list(llm_gemini.GeminiClient("k", "m").stream("s", [], []))


def test_gemini_network_error(monkeypatch):
    def fake_post(*args, **kwargs):
        raise llm_gemini.requests.ConnectionError("connexion coupée")

    monkeypatch.setattr(llm_gemini.requests, "post", fake_post)
    with pytest.raises(llm.LLMError, match="Impossible de contacter Gemini"):
        list(llm_gemini.GeminiClient("k", "m").stream("s", [], []))


def test_gemini_payload_quota_http_200(monkeypatch):
    """Le free tier renvoie parfois le quota avec HTTP 200 dans la charge."""
    error = {"error": {"code": 429, "message": "You exceeded your free quota."}}
    monkeypatch.setattr(
        llm_gemini.requests, "post", lambda *a, **k: FakeResponse(200, _sse(error))
    )
    with pytest.raises(llm.LLMError, match="Quota gratuit"):
        list(llm_gemini.GeminiClient("k", "m").stream("s", [], []))


def test_gemini_payload_error_http_200(monkeypatch):
    error = {"error": {"code": 500, "message": "Something bad happened"}}
    monkeypatch.setattr(
        llm_gemini.requests, "post", lambda *a, **k: FakeResponse(200, _sse(error))
    )
    with pytest.raises(
        llm.LLMError, match="Gemini a renvoyé une erreur : Something bad"
    ):
        list(llm_gemini.GeminiClient("k", "m").stream("s", [], []))


def test_gemini_stream_web_search_tools(monkeypatch):
    posted: list[dict] = []

    def fake_post(url, json=None, headers=None, timeout=None, stream=None):
        posted.append(json)
        return FakeResponse(200, ["data: [DONE]"])

    monkeypatch.setattr(llm_gemini.requests, "post", fake_post)
    declarations = [{"name": "get_portfolio", "description": "d", "parameters": {}}]
    client = llm_gemini.GeminiClient("k", "m", web_search=True)
    list(client.stream("s", [], declarations))
    assert posted[-1]["tools"] == [
        {"functionDeclarations": declarations},
        {"google_search": {}},
    ]
    list(llm_gemini.GeminiClient("k", "m", web_search=True).stream("s", [], []))
    assert posted[-1]["tools"] == [{"google_search": {}}]
    list(llm_gemini.GeminiClient("k", "m").stream("s", [], declarations))
    assert posted[-1]["tools"] == [{"functionDeclarations": declarations}]


def test_gemini_web_search_fallback(monkeypatch):
    """Modèle qui refuse la recherche web : requête rejouée sans, réponse OK."""
    ok = {"candidates": [{"content": {"parts": [{"text": "ok"}]}}]}
    posted: list[dict] = []

    def fake_post(url, json=None, headers=None, timeout=None, stream=None):
        posted.append(json)
        if len(posted) == 1:
            body = (
                '{"error": {"code": 400, "message": "Tool google_search '
                'is not supported for this model"}}'
            )
            return FakeResponse(400, [], text=body)
        return FakeResponse(200, _sse(ok))

    monkeypatch.setattr(llm_gemini.requests, "post", fake_post)
    client = llm_gemini.GeminiClient("k", "m", web_search=True)
    chunks = list(client.stream("s", [], []))
    assert len(posted) == 2
    assert "google_search" in json.dumps(posted[0])
    assert "tools" not in posted[1]
    assert client.search_degraded
    parts = chunks[0]["candidates"][0]["content"]["parts"]
    assert parts[0]["text"] == "ok"


def test_gemini_web_search_no_fallback_on_other_error(monkeypatch):
    calls = 0

    def fake_post(url, json=None, headers=None, timeout=None, stream=None):
        nonlocal calls
        calls += 1
        body = '{"error": {"code": 401, "message": "API key not valid"}}'
        return FakeResponse(401, [], text=body)

    monkeypatch.setattr(llm_gemini.requests, "post", fake_post)
    client = llm_gemini.GeminiClient("k", "m", web_search=True)
    with pytest.raises(llm.LLMError, match="Clé ou modèle refusés"):
        list(client.stream("s", [], []))
    assert calls == 1
    assert not client.search_degraded


def test_gemini_ping_ok(monkeypatch):
    ok = {"candidates": [{"content": {"parts": [{"text": "OK"}]}}]}
    monkeypatch.setattr(
        llm_gemini.requests, "post", lambda *a, **k: FakeResponse(200, _sse(ok))
    )
    assert llm_gemini.ping("k", "m") == "Clé et modèle fonctionnent."


def test_gemini_ping_empty(monkeypatch):
    empty = {"candidates": [{"content": {"parts": []}}]}
    monkeypatch.setattr(
        llm_gemini.requests, "post", lambda *a, **k: FakeResponse(200, _sse(empty))
    )
    with pytest.raises(llm.LLMError, match="aucune réponse"):
        llm_gemini.ping("k", "m")


# --- Boucle d'agent ----------------------------------------------------------------


def test_run_agent_tool_then_answer():
    script_call = [
        {
            "candidates": [
                {
                    "content": {
                        "parts": [
                            {"functionCall": {"name": "get_portfolio", "args": {}}}
                        ]
                    }
                }
            ]
        }
    ]

    def _text_chunk(text: str) -> dict:
        return {"candidates": [{"content": {"parts": [{"text": text}]}}]}

    script_answer = [_text_chunk("Votre portefeuille "), _text_chunk("vaut 10 000 €.")]
    client = ScriptedClient([script_call, script_answer])
    executed: list[tuple] = []

    def executor(name, arguments):
        executed.append((name, arguments))
        return {"valeur_totale_eur": 10000.0}

    events = list(
        llm.run_agent(
            system="sys",
            history=[
                {"role": "user", "parts": [{"text": "Combien vaut mon portefeuille ?"}]}
            ],
            tools=[{"name": "get_portfolio"}],
            executor=executor,
            client=client,
        )
    )
    assert [event.kind for event in events] == [
        "tool_call",
        "tool_result",
        "text",
        "text",
        "done",
    ]
    assert executed == [("get_portfolio", {})]
    assert events[-1].text == "Votre portefeuille vaut 10 000 €."
    # Le 2e tour reçoit le tour modèle puis la réponse d'outil (rôle « user »).
    second_contents = client.calls[1][1]
    assert second_contents[1] == {
        "role": "model",
        "parts": [{"functionCall": {"name": "get_portfolio", "args": {}}}],
    }
    assert second_contents[2] == {
        "role": "user",
        "parts": [
            {
                "functionResponse": {
                    "name": "get_portfolio",
                    "response": {"valeur_totale_eur": 10000.0},
                }
            }
        ],
    }


def test_run_agent_empty_response():
    client = ScriptedClient([[{"candidates": [{"content": {"parts": []}}]}]])
    with pytest.raises(llm.LLMError, match="aucune réponse"):
        list(
            llm.run_agent(
                system="s",
                history=[{"role": "user", "parts": [{"text": "?"}]}],
                tools=[],
                executor=lambda name, arguments: {},
                client=client,
            )
        )


def test_run_agent_max_rounds():
    script = [
        {
            "candidates": [
                {
                    "content": {
                        "parts": [
                            {"functionCall": {"name": "get_portfolio", "args": {}}}
                        ]
                    }
                }
            ]
        }
    ]
    client = ScriptedClient([script] * 10)
    events = list(
        llm.run_agent(
            system="s",
            history=[{"role": "user", "parts": [{"text": "?"}]}],
            tools=[],
            executor=lambda name, arguments: {},
            client=client,
            max_rounds=6,
        )
    )
    assert len(client.calls) == 6
    assert sum(event.kind == "tool_call" for event in events) == 6
    assert events[-1].kind == "done"
    assert "interrompue" in events[-1].text


def test_run_agent_yields_web_sources():
    """Le grounding d'un chunk final remonte comme événement ``sources``."""
    chunk = {
        "candidates": [
            {
                "content": {"parts": [{"text": "réponse"}]},
                "groundingMetadata": {
                    "groundingChunks": [
                        {"web": {"uri": "https://exemple.fr/a", "title": "A"}},
                        {"web": {"uri": "https://exemple.fr/b"}},
                        {"web": {"uri": "https://exemple.fr/a", "title": "A (bis)"}},
                    ]
                },
            }
        ]
    }
    client = ScriptedClient([[chunk]])
    events = list(
        llm.run_agent(
            system="s",
            history=[{"role": "user", "parts": [{"text": "?"}]}],
            tools=[],
            executor=lambda name, arguments: {},
            client=client,
        )
    )
    assert [event.kind for event in events] == ["text", "sources", "done"]
    assert events[1].result["sources"] == [
        {"title": "A", "url": "https://exemple.fr/a"},
        {"title": "https://exemple.fr/b", "url": "https://exemple.fr/b"},
    ]


def test_run_agent_does_not_mutate_history():
    history = [{"role": "user", "parts": [{"text": "?"}]}]
    script_answer = [{"candidates": [{"content": {"parts": [{"text": "réponse"}]}}]}]
    client = ScriptedClient([script_answer])
    events = list(
        llm.run_agent(
            system="s",
            history=history,
            tools=[],
            executor=lambda name, arguments: {},
            client=client,
        )
    )
    assert events[-1].text == "réponse"
    assert history == [{"role": "user", "parts": [{"text": "?"}]}]


# --- Configuration -------------------------------------------------------------------


def test_api_key_roundtrip():
    assert llm.api_key() is None
    assert not llm.is_configured()
    llm.set_api_key("  AIzaTest123  ")
    assert llm.api_key() == "AIzaTest123"
    assert llm.is_configured()
    llm.remove_api_key()
    assert llm.api_key() is None
    assert not llm.is_configured()


def test_api_key_env_fallback(monkeypatch):
    monkeypatch.setenv(llm.ENV_KEY, "AIzaEnv")
    assert llm.api_key() == "AIzaEnv"
    llm.set_api_key("AIzaStored")  # l'état applicatif prime sur l'env
    assert llm.api_key() == "AIzaStored"


def test_model_roundtrip():
    assert llm.model() == llm.DEFAULT_MODEL
    llm.set_model("gemini-3.5-flash-lite")
    assert llm.model() == "gemini-3.5-flash-lite"
    llm.set_model("modele-inconnu")  # ignoré : on garde le modèle valide
    assert llm.model() == "gemini-3.5-flash-lite"


def test_gemini_model_legacy_fallback():
    """Le stockage d'avant phase 3 (``llm.model``) est encore lu."""
    from market_screener import db

    db.state_set(llm.STATE_KEY_MODEL, "gemini-3.5-flash-lite")
    assert llm.model() == "gemini-3.5-flash-lite"
    llm.set_model("gemini-4-hydrogen")
    assert llm.model() == "gemini-4-hydrogen"
    # L'écriture va dans le stockage par fournisseur ; le legacy reste intact.
    assert db.state_get(llm.STATE_KEY_GEMINI_MODEL) == "gemini-4-hydrogen"
    assert db.state_get(llm.STATE_KEY_MODEL) == "gemini-3.5-flash-lite"
    # Un legacy invalide est ignoré au profit du défaut.
    db.state_set(llm.STATE_KEY_MODEL, "modele-ancien-casse")
    assert llm.model() == "gemini-4-hydrogen"


# --- Multi-fournisseurs ---------------------------------------------------------------


def test_provider_roundtrip():
    assert llm.provider() == llm.PROVIDER_GEMINI
    llm.set_provider(" openai ")
    assert llm.provider() == llm.PROVIDER_OPENAI
    llm.set_provider("inconnu")  # ignoré : on garde le fournisseur courant
    assert llm.provider() == llm.PROVIDER_OPENAI
    llm.set_provider(llm.PROVIDER_GEMINI)
    assert llm.provider() == llm.PROVIDER_GEMINI


def test_openai_keys_and_model_roundtrip():
    from market_screener import db

    llm.set_provider(llm.PROVIDER_OPENAI)
    assert llm.api_key() is None
    assert llm.model() == ""
    assert not llm.is_configured()  # pas encore de modèle
    llm.set_model("qwen3:8b")
    assert llm.model() == "qwen3:8b"
    assert llm.is_configured()  # local : un nom de modèle suffit
    llm.set_api_key("sk-qwen")
    assert llm.api_key() == "sk-qwen"
    assert db.state_get(llm.STATE_KEY_OPENAI_API) == "sk-qwen"
    llm.remove_api_key()
    assert llm.api_key() is None
    assert not llm.is_configured()  # le retrait efface aussi le modèle
    # La clé OpenAI ne touche pas au stockage Gemini.
    assert db.state_get(llm.STATE_KEY_API) is None
    llm.set_provider(llm.PROVIDER_GEMINI)


def test_openai_key_isolated_from_gemini():
    llm.set_provider(llm.PROVIDER_OPENAI)
    llm.set_api_key("sk-qwen")
    llm.set_provider(llm.PROVIDER_GEMINI)
    assert llm.api_key() is None


def test_openai_base_url_default_and_roundtrip():
    assert llm.openai_base_url() == llm.OPENAI_DEFAULT_BASE_URL
    assert llm.openai_base_url_stored() == ""
    llm.set_openai_base_url("  http://localhost:11434/v1  ")
    assert llm.openai_base_url_stored() == "http://localhost:11434/v1"
    assert llm.openai_base_url() == "http://localhost:11434/v1"
    assert llm.openai_model() == ""


def test_web_search_supported_by_provider():
    assert llm.web_search_supported() is True  # défaut : Gemini
    llm.set_provider(llm.PROVIDER_OPENAI)
    assert llm.web_search_supported() is False
    llm.set_provider(llm.PROVIDER_GEMINI)


def test_build_client_dispatches_gemini():
    from market_screener import llm_gemini

    llm.set_api_key("AIzaTest")
    client = llm.build_client()
    assert isinstance(client, llm_gemini.GeminiClient)


def test_build_client_dispatches_openai(monkeypatch):
    from market_screener import llm_openai

    llm.set_provider(llm.PROVIDER_OPENAI)
    llm.set_model("deepseek-chat")
    llm.set_api_key("sk-test")
    llm.set_openai_base_url("https://api.deepseek.com/v1")
    posted: dict = {}

    def fake_post(url, json=None, headers=None, timeout=None, stream=None):
        posted.update(url=url, headers=headers)
        return FakeResponse(200, ["data: [DONE]"])

    monkeypatch.setattr(llm_openai.requests, "post", fake_post)
    client = llm.build_client()
    assert isinstance(client, llm_openai.OpenAIClient)
    list(client.stream("s", [{"role": "user", "parts": [{"text": "?"}]}], []))
    assert posted["url"] == "https://api.deepseek.com/v1/chat/completions"
    assert posted["headers"]["Authorization"] == "Bearer sk-test"


def test_web_search_default_and_roundtrip():
    assert llm.web_search_enabled() is True  # activée par défaut
    llm.set_web_search(False)
    assert llm.web_search_enabled() is False
    llm.set_web_search(True)
    assert llm.web_search_enabled() is True
