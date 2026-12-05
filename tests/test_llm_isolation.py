"""Garantie : le LLM ne bloque jamais l'app hors section « Advanced ».

L'application entière doit démarrer et rester navigable :
- sans aucune clé de modèle configurée → zéro appel LLM au démarrage,
  dans la navigation et dans les autres vues (les points d'entrée du
  LLM sont « piégés » : tout appel fait échouer le test) ;
- avec un modèle configuré mais son fournisseur en panne → l'erreur
  reste contenue dans le chat « Advanced » et les autres vues
  continuent de fonctionner.

Toute la suite de tests tourne réseau bloqué (``no_network``) : ces
tests couvrent donc aussi la machine sans connexion.

Chaque vue est rendue dans sa propre instance ``AppTest`` (un seul
run) : l'``AppTest`` de Streamlit 1.50 est cassé au second run dès que
le script contient un ``st.segmented_control`` mono-sélection à
options texte (sa sérialisation d'état itère la valeur scalaire
caractère par caractère), et la barre de navigation de l'app en est
un. Le scénario « panne contenue dans le chat » rend la vue Advanced
seule, où le double run fonctionne.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from market_screener import app, llm, llm_gemini, llm_openai, navigation
from market_screener import portfolio as pf

APP_PATH = Path(app.__file__)

TRAP = "Le LLM a été appelé en dehors de la section « Advanced »"

_ADVANCED_SCRIPT = """
from market_screener import advanced_view
advanced_view.render_advanced_page()
"""


def _no_errors(at: AppTest, context: str) -> None:
    assert not [error.value for error in at.exception], context


def _run_app_once(view: str) -> AppTest:
    """Lance l'app complète sur la vue demandée (un seul run)."""
    at = AppTest.from_file(str(APP_PATH))
    at.session_state[navigation.VIEW_KEY] = view
    return at.run()


@pytest.fixture
def hermetic_app(tmp_path, monkeypatch):
    """Environnement d'app neuf et déterministe.

    Portefeuille initial sans positions (aucun scan réseau) et pas de
    build d'univers en arrière-plan (fil daemon, couvert par ses
    propres tests) : seul l'affichage de l'app est testé ici.
    """
    monkeypatch.setattr(pf, "DEFAULT_STORE", tmp_path / "portefeuille.json")
    monkeypatch.setattr(app.universe_build, "maybe_start_build", lambda: None)


@pytest.fixture
def llm_trap(monkeypatch):
    """Piège les points d'entrée du LLM : tout appel échoue le test."""

    def _trap(*args, **kwargs):
        raise AssertionError(TRAP)

    monkeypatch.setattr(llm, "run_agent", _trap)
    monkeypatch.setattr(llm_gemini, "ping", _trap)
    monkeypatch.setattr(llm_gemini.GeminiClient, "stream", _trap)
    monkeypatch.setattr(llm_openai, "ping", _trap)
    monkeypatch.setattr(llm_openai.OpenAIClient, "stream", _trap)


@pytest.fixture
def dead_provider(monkeypatch):
    """Fournisseur en panne : les points d'entrée lèvent ``LLMError``."""

    def _dead(*args, **kwargs):
        raise llm.LLMError("Fournisseur injoignable.")

    monkeypatch.setattr(llm, "run_agent", _dead)
    monkeypatch.setattr(llm_gemini, "ping", _dead)
    monkeypatch.setattr(llm_gemini.GeminiClient, "stream", _dead)
    monkeypatch.setattr(llm_openai, "ping", _dead)
    monkeypatch.setattr(llm_openai.OpenAIClient, "stream", _dead)


def test_app_renders_every_view_without_llm_key(monkeypatch, llm_trap, hermetic_app):
    """Sans clé : « Advanced » masqué (check local), zéro appel LLM."""
    monkeypatch.delenv(llm.ENV_KEY, raising=False)
    assert navigation.VIEW_ADVANCED not in navigation.nav_views()

    for view in navigation.nav_views():
        at = _run_app_once(view)
        _no_errors(at, f"vue « {view} »")


def test_app_renders_every_view_when_provider_is_down(dead_provider, hermetic_app):
    """Clé configurée, fournisseur en panne : toutes les vues passent.

    Si une vue hors « Advanced » appelait le LLM, l'``LLMError``
    ferait échouer le rendu et le test avec elle.
    """
    llm.set_api_key("AIzaTest")
    assert navigation.VIEW_ADVANCED in navigation.nav_views()

    for view in navigation.nav_views():
        at = _run_app_once(view)
        _no_errors(at, f"vue « {view} »")


def test_app_renders_every_view_when_openai_provider_is_down(
    dead_provider, hermetic_app
):
    """Fournisseur « compatible OpenAI » configuré sans clé (Ollama) et en
    panne : toutes les vues passent, « Advanced » comprise au rendu."""
    llm.set_provider(llm.PROVIDER_OPENAI)
    llm.set_model("qwen3:8b")
    assert navigation.VIEW_ADVANCED in navigation.nav_views()

    for view in navigation.nav_views():
        at = _run_app_once(view)
        _no_errors(at, f"vue « {view} »")


def test_provider_outage_is_contained_in_advanced_chat(dead_provider, hermetic_app):
    """Panne du fournisseur : l'erreur s'affiche dans le chat, point."""
    llm.set_api_key("AIzaTest")
    at = AppTest.from_string(_ADVANCED_SCRIPT).run()
    _no_errors(at, "rendu de la vue")
    at.get("chat_input")[0].set_value("Analyse mon portefeuille")
    at.run()
    _no_errors(at, "question posée pendant la panne")
    errors = "\n".join(error.value for error in at.error)
    assert "Fournisseur injoignable" in errors


def test_openai_outage_is_contained_in_advanced_chat(dead_provider, hermetic_app):
    """Panne d'un fournisseur « compatible OpenAI » : contenu dans le chat."""
    llm.set_provider(llm.PROVIDER_OPENAI)
    llm.set_model("qwen3:8b")
    at = AppTest.from_string(_ADVANCED_SCRIPT).run()
    _no_errors(at, "rendu de la vue")
    at.get("chat_input")[0].set_value("Analyse mon portefeuille")
    at.run()
    _no_errors(at, "question posée pendant la panne")
    errors = "\n".join(error.value for error in at.error)
    assert "Fournisseur injoignable" in errors
