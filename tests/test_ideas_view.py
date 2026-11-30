"""Tests de la vue Idées PEA : tags de thème avec définition en infobulle."""

from __future__ import annotations

from datetime import datetime, timezone

from streamlit.testing.v1 import AppTest

from market_screener import ideas_view as iv
from market_screener import pea
from market_screener.pea import THEME_COLORS, THEME_DEFINITIONS
from market_screener.screening import Idea


def _idea(theme: str = "Croissance") -> Idea:
    candidate = pea.find("DSY.PA")
    assert candidate is not None
    if theme != candidate.theme:
        candidate = pea.PeaCandidate(
            candidate.symbol,
            candidate.name,
            candidate.country,
            candidate.sector,
            theme,
        )
    return Idea(
        candidate=candidate,
        price=100.0,
        currency="EUR",
        composite=72.0,
        scores={},
        horizons=(),
        sources={"cours": "yfinance"},
        fetched_at=datetime(2026, 11, 30, tzinfo=timezone.utc),
    )


def test_theme_badge_carries_definition_and_color():
    badge = iv._theme_badge("Croissance")

    assert ">Croissance</span>" in badge
    assert f'title="{THEME_DEFINITIONS["Croissance"]}"' in badge
    assert THEME_COLORS["Croissance"] in badge


def test_theme_badge_falls_back_for_unknown_theme():
    badge = iv._theme_badge("Inconnu")

    assert ">Inconnu</span>" in badge
    assert 'title=""' in badge


_CARD_SCRIPT = """
import streamlit as st
from datetime import datetime, timezone
from market_screener import ideas_view as iv
from market_screener import pea
from market_screener.screening import Idea

candidate = pea.find("DSY.PA")
idea = Idea(
    candidate=candidate,
    price=100.0,
    currency="EUR",
    composite=72.0,
    scores={},
    horizons=(),
    sources={"cours": "yfinance"},
    fetched_at=datetime(2026, 11, 30, tzinfo=timezone.utc),
)
iv._render_card(idea)
"""


def test_card_renders_theme_badge_with_tooltip():
    at = AppTest.from_string(_CARD_SCRIPT).run()
    assert not [error.value for error in at.exception]

    markdown = "\n".join(item.value for item in at.markdown)
    assert ">Croissance</span>" in markdown
    assert THEME_DEFINITIONS["Croissance"] in markdown
    assert THEME_COLORS["Croissance"] in markdown
    # Le badge n'est interprété que si le markdown autorise le HTML :
    # sans ``unsafe_allow_html``, Streamlit affiche le span en brut.
    badge_elements = [
        item for item in at.markdown if ">Croissance</span>" in item.value
    ]
    assert badge_elements
    assert all(item.proto.allow_html for item in badge_elements)
