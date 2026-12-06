"""Tests de la page de biographie de l'auteur."""

from __future__ import annotations

import streamlit as st
from streamlit.testing.v1 import AppTest

from market_screener import about_view, branding, paths

_SCRIPT = """
import streamlit as st
from market_screener.about_view import render_about_page
from market_screener.navigation import current_view
render_about_page()
st.caption("view=" + current_view())
"""


def _run():
    st.session_state.clear()
    return AppTest.from_string(_SCRIPT).run()


def test_about_page_shows_full_biography_and_signature():
    at = _run()
    assert not [error.value for error in at.exception]

    assert [header.value for header in at.header] == [branding.ABOUT_LABEL]
    body = "\n".join(markdown.value for markdown in at.markdown)
    assert "Passionné par la technologie" in body
    assert "Big Data et de l'IA" in body
    assert "Gabin, Jules et Milo" in body
    assert "ski et le parapente" in body
    captions = "\n".join(caption.value for caption in at.caption)
    assert branding.APP_TITLE in captions
    assert branding.APP_AUTHOR in captions


def test_about_back_button_returns_to_screener():
    at = _run()
    button = [item for item in at.button if item.key == "about::back"]
    assert len(button) == 1

    button[0].click().run()
    assert not [error.value for error in at.exception]
    assert "view=screener" in [caption.value for caption in at.caption]


def test_docs_page_links_to_biography():
    st.session_state.clear()
    at = AppTest.from_string(
        """
import streamlit as st
from market_screener.docs_view import render_docs_page
from market_screener.navigation import current_view
render_docs_page()
st.caption("view=" + current_view())
"""
    ).run()
    assert not [error.value for error in at.exception]

    link = [item for item in at.button if item.key == "open::about-from-docs"]
    assert len(link) == 1
    link[0].click().run()
    assert "view=about" in [caption.value for caption in at.caption]


def test_about_page_shows_data_section(tmp_path, monkeypatch):
    monkeypatch.setenv(paths.ENV_DATA_DIR, str(tmp_path / "PEA Radar"))
    at = _run()

    assert not [error.value for error in at.exception]
    assert about_view.RESET_OPEN_KEY in [item.key for item in at.button]
    captions = "\n".join(caption.value for caption in at.caption)
    assert "Dossier de données" in captions


def test_about_reset_confirm_wipes_data(tmp_path, monkeypatch):
    target = tmp_path / "PEA Radar"
    target.mkdir()
    (target / "state.db").write_text("données")
    (target / "pea_universe.db").write_text("données")
    monkeypatch.setenv(paths.ENV_DATA_DIR, str(target))

    at = _run()
    at.button(key=about_view.RESET_OPEN_KEY).click().run()
    assert any(b.key == about_view.RESET_CONFIRM_KEY for b in at.button)
    at.button(key=about_view.RESET_CONFIRM_KEY).click().run()

    assert not (target / "state.db").exists()
    assert not (target / "pea_universe.db").exists()
    success = "\n".join(item.value for item in at.success)
    assert "réinitialisées" in success


def test_about_reset_cancel_keeps_data(tmp_path, monkeypatch):
    target = tmp_path / "PEA Radar"
    target.mkdir()
    (target / "state.db").write_text("données")
    monkeypatch.setenv(paths.ENV_DATA_DIR, str(target))

    at = _run()
    at.button(key=about_view.RESET_OPEN_KEY).click().run()
    at.button(key=about_view.RESET_CANCEL_KEY).click().run()

    assert (target / "state.db").exists()


def test_docs_advanced_methodology():
    """L'onglet Méthodologie documente Advanced : agent, outils, exemple."""
    from market_screener import ai_tools

    st.session_state.clear()
    at = AppTest.from_string(
        """
from market_screener.docs_view import render_docs_page
render_docs_page()
"""
    ).run()
    assert not [error.value for error in at.exception]

    subheaders = [value.value for value in at.subheader]
    assert "🧠 Advanced — agent LLM et outils" in subheaders
    body = "\n".join(markdown.value for markdown in at.markdown)
    assert "État de santé" in body
    assert "🔧" in body
    # Le tableau des outils est généré depuis ai_tools.TOOLS.
    tools_frame = next(
        value
        for value in (item.value for item in at.dataframe)
        if hasattr(value, "columns") and "Outil" in list(value.columns)
    )
    assert len(tools_frame) == len(ai_tools.TOOLS)
    assert set(tools_frame["Outil"]) == {
        entry["label"] for entry in ai_tools.TOOLS.values()
    }
