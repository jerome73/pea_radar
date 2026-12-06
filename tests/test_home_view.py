"""Tests de la page d'accueil."""

from __future__ import annotations

import base64

import streamlit as st
from streamlit.testing.v1 import AppTest

from market_screener import branding, llm

_SCRIPT = """
import streamlit as st
from market_screener.home_view import render_home_page
from market_screener.navigation import current_view
render_home_page()
st.caption("view=" + current_view())
"""


def _run():
    st.session_state.clear()
    return AppTest.from_string(_SCRIPT).run()


def test_home_page_renders_welcome_and_sections():
    at = _run()
    assert not [error.value for error in at.exception]

    assert "view=home" in [caption.value for caption in at.caption]
    captions = "\n".join(caption.value for caption in at.caption)
    assert branding.APP_TITLE in captions

    subheaders = [value.value for value in at.subheader]
    assert "Qu'est-ce que PEA Radar ?" in subheaders
    assert "🚀 Par quoi commencer ?" in subheaders
    assert "🧭 La navigation en 30 secondes" in subheaders

    body = "\n".join(markdown.value for markdown in at.markdown)
    assert "LVMH" in body
    assert "SAP" in body
    assert "Apple" in body
    captions = "\n".join(caption.value for caption in at.caption)
    assert "sans clé API" in captions


def test_home_page_lists_the_seven_sections():
    at = _run()
    body = "\n".join(markdown.value for markdown in at.markdown)
    for section in (
        "Idées",
        "Alertes",
        "Portefeuille",
        "Performance",
        "Screener",
        "Univers PEA",
        "Advanced",
    ):
        assert section in body


def test_home_ctas_navigate_to_each_view():
    at = _run()
    for key, view in (
        ("home-go-ideas", "ideas"),
        ("home-go-portfolio", "portfolio"),
        ("home-go-performance", "performance"),
        ("home-go-alerts", "alerts"),
    ):
        button = [item for item in at.button if item.key == key]
        assert len(button) == 1, key
        button[0].click().run()
        assert not [error.value for error in at.exception]
        assert f"view={view}" in [caption.value for caption in at.caption]


def test_home_advanced_cta_only_when_configured():
    # Non configuré : pas de raccourci Advanced (comme la barre latérale).
    at = _run()
    assert not [error.value for error in at.exception]
    assert not [item for item in at.button if item.key == "home-go-advanced"]

    # Configuré : le raccourci apparaît et navigue vers la section.
    llm.set_api_key("AIzaTest")
    at = _run()
    assert not [error.value for error in at.exception]
    button = [item for item in at.button if item.key == "home-go-advanced"]
    assert len(button) == 1
    button[0].click().run()
    assert not [error.value for error in at.exception]
    assert "view=advanced" in [caption.value for caption in at.caption]


def test_home_background_uses_the_neural_mesh_texture():
    """L'Accueil prend la maille « réseaux de neurones » en fond."""
    at = _run()
    assert not [error.value for error in at.exception]

    style = next(
        value
        for value in (markdown.value for markdown in at.markdown)
        if value.lstrip().startswith("<style>")
    )
    mesh = base64.b64encode(branding.HOME_BG_PATH.read_bytes()).decode("ascii")
    cristal = base64.b64encode(branding.ABOUT_BG_PATH.read_bytes()).decode("ascii")
    assert f"data:image/png;base64,{mesh}" in style
    assert f"data:image/png;base64,{cristal}" not in style
