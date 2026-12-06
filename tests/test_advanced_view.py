"""Tests de la vue « Advanced » : setup, navigation, chat (agent simulé),
conversation persistée."""

from __future__ import annotations

import json

from streamlit.testing.v1 import AppTest

from market_screener import advanced_view, db, llm, navigation

_SETUP_SCRIPT = """
from market_screener import advanced_view
advanced_view.render_advanced_page()
"""

_CHAT_SCRIPT = """
from market_screener import advanced_view
advanced_view.render_advanced_page()
"""

_SETTINGS_SCRIPT = """
from market_screener import advanced_view
advanced_view.render_llm_settings()
"""

_AGENT_TEXT = "Votre portefeuille vaut 10 000 €."


def _patch_agent(monkeypatch):
    """Simule l'analyste : un appel d'outil puis une réponse finale."""

    def fake_run_agent(**kwargs):
        yield llm.LLMEvent(kind="tool_call", name="get_portfolio", arguments={})
        yield llm.LLMEvent(kind="tool_result", name="get_portfolio", result={})
        yield llm.LLMEvent(kind="text", text="Votre portefeuille ")
        yield llm.LLMEvent(kind="text", text="vaut 10 000 €.")
        yield llm.LLMEvent(kind="done", text=_AGENT_TEXT)

    monkeypatch.setattr(llm, "run_agent", fake_run_agent)


def _assert_no_error(at: AppTest) -> None:
    assert not [error.value for error in at.exception]


def _chat_texts(at: AppTest) -> list[str]:
    texts = []
    for message in at.get("chat_message"):
        texts.extend(markdown.value for markdown in message.markdown)
    return texts


def _session(at: AppTest, key: str):
    try:
        return at.session_state[key]
    except KeyError:
        return None


# --- Visibilité de la navigation ----------------------------------------------------


def test_nav_excludes_advanced_without_key():
    assert navigation.VIEW_ADVANCED not in navigation.nav_views()


def test_nav_includes_advanced_with_key():
    llm.set_api_key("AIzaTest")
    assert navigation.VIEW_ADVANCED in navigation.nav_views()


# --- Écran de setup ------------------------------------------------------------------


def test_setup_screen_without_key():
    at = AppTest.from_string(_SETUP_SCRIPT).run()
    _assert_no_error(at)
    infos = " ".join(info.value for info in at.get("info"))
    assert "Gemini" in infos
    assert "Réglages" in infos
    # Pas de champ de saisie de clé ici : elle se saisit dans les réglages.
    assert not at.get("text_input")


# --- Chat -----------------------------------------------------------------------------


def test_chat_renders_answer(monkeypatch):
    llm.set_api_key("AIzaTest")
    _patch_agent(monkeypatch)
    at = AppTest.from_string(_CHAT_SCRIPT).run()
    _assert_no_error(at)
    # Conversation vide : starters + champ de saisie, pas encore de message.
    assert not _chat_texts(at)
    assert len(at.get("button")) == len(advanced_view.STARTERS)
    at.get("chat_input")[0].set_value("Bonjour")
    at.run()
    _assert_no_error(at)
    conversation = _session(at, advanced_view.CONVERSATION_KEY)
    assert [item["role"] for item in conversation] == ["user", "model"]
    assert conversation[0]["text"] == "Bonjour"
    assert conversation[1]["text"] == _AGENT_TEXT
    texts = _chat_texts(at)
    assert any("Bonjour" in text for text in texts)
    assert any(
        _AGENT_TEXT in text and "conseil en investissement" in text for text in texts
    )
    # Le marqueur d'outil est affiché dans la réponse.
    assert any("🔧" in text and "Portefeuille" in text for text in texts)


def test_starter_click(monkeypatch):
    llm.set_api_key("AIzaTest")
    _patch_agent(monkeypatch)
    at = AppTest.from_string(_CHAT_SCRIPT).run()
    _assert_no_error(at)
    label, prompt = advanced_view.STARTERS[0]
    button = next(
        item for item in at.get("button") if item.key == f"advanced::starter::{label}"
    )
    button.set_value(True)
    at.run()
    _assert_no_error(at)
    conversation = _session(at, advanced_view.CONVERSATION_KEY)
    assert conversation is not None
    assert conversation[0] == {"role": "user", "text": prompt}
    assert conversation[1]["role"] == "model"


def test_starter_click_mid_conversation(monkeypatch):
    """En cours de discussion, les questions types restent accessibles."""
    llm.set_api_key("AIzaTest")
    _patch_agent(monkeypatch)
    at = AppTest.from_string(_CHAT_SCRIPT).run()
    at.get("chat_input")[0].set_value("Première question")
    at.run()
    _assert_no_error(at)
    # L'expander « Questions types » se rend au run suivant, avec le
    # bouton « Nouvelle conversation ».
    at.run()
    _assert_no_error(at)
    assert len(at.get("button")) == len(advanced_view.STARTERS) + 1
    label, prompt = advanced_view.STARTERS[0]
    button = next(
        item for item in at.get("button") if item.key == f"advanced::starter::{label}"
    )
    button.set_value(True)
    at.run()
    _assert_no_error(at)
    conversation = _session(at, advanced_view.CONVERSATION_KEY)
    assert conversation[2] == {"role": "user", "text": prompt}
    assert conversation[3]["role"] == "model"


def test_new_chat_reset(monkeypatch):
    llm.set_api_key("AIzaTest")
    _patch_agent(monkeypatch)
    at = AppTest.from_string(_CHAT_SCRIPT).run()
    at.get("chat_input")[0].set_value("Première question")
    at.run()
    _assert_no_error(at)
    assert len(_session(at, advanced_view.CONVERSATION_KEY)) == 2
    # Le bouton « Nouveau chat » apparaît au run suivant (la conversation a
    # grossi pendant le run précédent, avant son rendu).
    at.run()
    _assert_no_error(at)
    reset = next(item for item in at.get("button") if item.key == "advanced::reset")
    reset.set_value(True)
    at.run()
    _assert_no_error(at)
    assert _session(at, advanced_view.CONVERSATION_KEY) == []


def test_chat_agent_error_is_displayed(monkeypatch):
    llm.set_api_key("AIzaTest")

    def failing(**kwargs):
        raise llm.LLMError("Quota gratuit atteint : patientez une minute.")
        yield  # pragma: no cover - marque la fonction comme générateuse

    monkeypatch.setattr(llm, "run_agent", failing)
    at = AppTest.from_string(_CHAT_SCRIPT).run()
    at.get("chat_input")[0].set_value("Bonjour")
    at.run()
    _assert_no_error(at)
    errors = " ".join(error.value for error in at.get("error"))
    assert "Quota" in errors
    # L'erreur n'est pas conservée comme réponse du modèle.
    conversation = _session(at, advanced_view.CONVERSATION_KEY)
    assert [item["role"] for item in conversation] == ["user"]


def test_chat_renders_web_sources(monkeypatch):
    llm.set_api_key("AIzaTest")
    source = {"title": "Boursorama", "url": "https://boursorama.fr/a"}

    def fake_run_agent(**kwargs):
        yield llm.LLMEvent(kind="text", text="Le marché est en hausse [1].")
        yield llm.LLMEvent(kind="sources", result={"sources": [source]})
        yield llm.LLMEvent(kind="done", text="Le marché est en hausse [1].")

    monkeypatch.setattr(llm, "run_agent", fake_run_agent)
    at = AppTest.from_string(_CHAT_SCRIPT).run()
    at.get("chat_input")[0].set_value("Analyse")
    at.run()
    _assert_no_error(at)
    texts = _chat_texts(at)
    assert any(
        "Sources web" in text and "Boursorama" in text and "boursorama.fr/a" in text
        for text in texts
    )
    conversation = _session(at, advanced_view.CONVERSATION_KEY)
    assert conversation[1]["sources"] == [source]
    # Au run suivant, les sources conservées sont re-rendues.
    at.run()
    _assert_no_error(at)
    texts = _chat_texts(at)
    assert any("Sources web" in text and "Boursorama" in text for text in texts)


# --- Conversation persistée -----------------------------------------------------------


def test_conversation_persists_across_sessions(monkeypatch):
    """Serveur/onglet neuf : le fil est restauré depuis le disque."""
    llm.set_api_key("AIzaTest")
    _patch_agent(monkeypatch)
    at = AppTest.from_string(_CHAT_SCRIPT).run()
    at.get("chat_input")[0].set_value("Première question")
    at.run()
    _assert_no_error(at)
    stored = json.loads(db.state_get(advanced_view.CONVERSATION_STATE_KEY))
    assert stored[0] == {"role": "user", "text": "Première question"}
    # Nouvelle session : état de session Streamlit vide, même disque.
    at2 = AppTest.from_string(_CHAT_SCRIPT).run()
    _assert_no_error(at2)
    conversation = _session(at2, advanced_view.CONVERSATION_KEY)
    assert [item["role"] for item in conversation] == ["user", "model"]
    assert conversation[0]["text"] == "Première question"
    assert conversation[1]["text"] == _AGENT_TEXT
    texts = _chat_texts(at2)
    assert any("Première question" in text for text in texts)
    assert any(_AGENT_TEXT in text for text in texts)


def test_new_conversation_clears_disk(monkeypatch):
    llm.set_api_key("AIzaTest")
    _patch_agent(monkeypatch)
    at = AppTest.from_string(_CHAT_SCRIPT).run()
    at.get("chat_input")[0].set_value("Question")
    at.run()
    _assert_no_error(at)
    # Le bouton « Nouvelle conversation » apparaît au run suivant.
    at.run()
    _assert_no_error(at)
    reset = next(item for item in at.get("button") if item.key == "advanced::reset")
    reset.set_value(True)
    at.run()
    _assert_no_error(at)
    assert _session(at, advanced_view.CONVERSATION_KEY) == []
    assert json.loads(db.state_get(advanced_view.CONVERSATION_STATE_KEY)) == []


# --- Réglages « Analyse IA » ----------------------------------------------------------


def _selectbox(at: AppTest, key: str):
    return next(item for item in at.get("selectbox") if item.key == key)


def _text_input(at: AppTest, key: str):
    return next(item for item in at.get("text_input") if item.key == key)


def test_llm_settings_renders(monkeypatch):
    at = AppTest.from_string(_SETTINGS_SCRIPT).run()
    _assert_no_error(at)
    provider = _selectbox(at, "llm::provider")
    assert provider.value == llm.PROVIDER_GEMINI
    # Mode Gemini : selectbox modèle + champ clé (et case recherche web).
    model = _selectbox(at, "llm::model")
    assert model.value in [model_id for model_id, _ in llm.MODELS]
    assert [item.key for item in at.get("text_input")] == ["llm::key"]
    keys = {button.key for button in at.get("button")}
    assert {"llm::save", "llm::test", "llm::remove"} <= keys


def test_llm_settings_saves_key_and_model(monkeypatch):
    at = AppTest.from_string(_SETTINGS_SCRIPT).run()
    _text_input(at, "llm::key").set_value("AIzaNouvelle")
    _selectbox(at, "llm::model").set_value("gemini-3.5-flash-lite")
    save = next(button for button in at.get("button") if button.key == "llm::save")
    save.set_value(True)
    at.run()
    _assert_no_error(at)
    assert llm.api_key() == "AIzaNouvelle"
    assert llm.model() == "gemini-3.5-flash-lite"


def test_llm_settings_web_search_toggle(monkeypatch):
    assert llm.web_search_enabled() is True  # défaut activé
    at = AppTest.from_string(_SETTINGS_SCRIPT).run()
    _assert_no_error(at)
    checkbox = next(
        item for item in at.get("checkbox") if item.key == "llm::web_search"
    )
    assert checkbox.value is True
    checkbox.set_value(False)
    save = next(button for button in at.get("button") if button.key == "llm::save")
    save.set_value(True)
    at.run()
    _assert_no_error(at)
    assert llm.web_search_enabled() is False
    llm.set_web_search(True)  # remise à zéro pour les autres tests


def test_llm_settings_remove_key(monkeypatch):
    llm.set_api_key("AIzaTest")
    at = AppTest.from_string(_SETTINGS_SCRIPT).run()
    remove = next(button for button in at.get("button") if button.key == "llm::remove")
    remove.set_value(True)
    at.run()
    _assert_no_error(at)
    assert llm.api_key() is None


def test_llm_settings_test_button(monkeypatch):
    llm.set_api_key("AIzaTest")

    class FakeResponse:
        def __init__(self, lines):
            self.status_code = 200
            self._lines = lines

        def iter_lines(self, decode_unicode=True):
            return list(self._lines)

    import json as _json

    ok = {"candidates": [{"content": {"parts": [{"text": "OK"}]}}]}
    lines = [f"data: {_json.dumps(ok)}", "data: [DONE]"]
    from market_screener import llm_gemini

    monkeypatch.setattr(
        llm_gemini.requests,
        "post",
        lambda *a, **k: FakeResponse(lines),
    )
    at = AppTest.from_string(_SETTINGS_SCRIPT).run()
    test_button = next(
        button for button in at.get("button") if button.key == "llm::test"
    )
    test_button.set_value(True)
    at.run()
    _assert_no_error(at)
    successes = " ".join(success.value for success in at.get("success"))
    assert "Clé et modèle fonctionnent" in successes


# --- Réglages : fournisseur « compatible OpenAI » ------------------------------------


def _switch_to_openai(at: AppTest) -> None:
    _selectbox(at, "llm::provider").set_value(llm.PROVIDER_OPENAI)
    at.run()
    _assert_no_error(at)


def test_llm_settings_openai_mode_widgets():
    at = AppTest.from_string(_SETTINGS_SCRIPT).run()
    _switch_to_openai(at)
    # Pas le selectbox modèle Gemini, mais le selectbox « service ».
    selectboxes = {item.key for item in at.get("selectbox")}
    assert selectboxes == {"llm::provider", "llm::openai::preset"}
    # Base URL, nom du modèle (libre) et clé (optionnelle).
    assert {item.key for item in at.get("text_input")} == {
        "llm::openai::base_url",
        "llm::openai::model",
        "llm::key",
    }
    # La recherche web est une capacité Gemini : case absente.
    assert not [c for c in at.get("checkbox") if c.key == "llm::web_search"]


def test_llm_settings_openai_preset_prefill():
    at = AppTest.from_string(_SETTINGS_SCRIPT).run()
    _switch_to_openai(at)
    _selectbox(at, "llm::openai::preset").set_value("DeepSeek")
    at.run()
    _assert_no_error(at)
    assert (
        _text_input(at, "llm::openai::base_url").value == "https://api.deepseek.com/v1"
    )
    assert _text_input(at, "llm::openai::model").value == "deepseek-chat"


def test_llm_settings_saves_openai_without_key():
    """Fournisseur local (Ollama) : configuré sans aucune clé."""
    at = AppTest.from_string(_SETTINGS_SCRIPT).run()
    _switch_to_openai(at)
    _text_input(at, "llm::openai::base_url").set_value("http://localhost:11434/v1")
    _text_input(at, "llm::openai::model").set_value("qwen3:8b")
    save = next(button for button in at.get("button") if button.key == "llm::save")
    save.set_value(True)
    at.run()
    _assert_no_error(at)
    assert llm.provider() == llm.PROVIDER_OPENAI
    assert llm.openai_base_url() == "http://localhost:11434/v1"
    assert llm.model() == "qwen3:8b"
    assert llm.api_key() is None
    assert llm.is_configured()
    assert navigation.VIEW_ADVANCED in navigation.nav_views()
    # Au rerun post-enregistrement, les valeurs enregistrées sont affichées.
    assert _text_input(at, "llm::openai::base_url").value == "http://localhost:11434/v1"
    assert _text_input(at, "llm::openai::model").value == "qwen3:8b"
    assert _selectbox(at, "llm::provider").value == llm.PROVIDER_OPENAI
