"""Tests de la page de biographie de l'auteur."""

from __future__ import annotations

import streamlit as st
from streamlit.testing.v1 import AppTest

from market_screener import branding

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
