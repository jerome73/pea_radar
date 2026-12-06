"""Tests des fonds partagés : sections (Accueil / À propos) et barre latérale."""

from __future__ import annotations

import base64
from pathlib import Path
from unittest.mock import patch

from market_screener import branding, section_bg


def test_section_background_css_embeds_the_cristal_image():
    css = section_bg.section_background_css("bottom right")
    assert css is not None
    assert "stMainBlockContainer" in css
    assert "background-position: bottom right" in css
    encoded = base64.b64encode(branding.ABOUT_BG_PATH.read_bytes()).decode("ascii")
    assert f"data:image/png;base64,{encoded}" in css


def test_home_background_css_embeds_the_neural_mesh():
    css = section_bg.section_background_css("center", image_path=branding.HOME_BG_PATH)
    assert css is not None
    assert "background-position: center" in css
    encoded = base64.b64encode(branding.HOME_BG_PATH.read_bytes()).decode("ascii")
    assert f"data:image/png;base64,{encoded}" in css
    cristal = base64.b64encode(branding.ABOUT_BG_PATH.read_bytes()).decode("ascii")
    assert f"data:image/png;base64,{cristal}" not in css


def test_sidebar_background_css_embeds_the_neural_mesh():
    css = section_bg.sidebar_background_css()
    assert css is not None
    assert "stSidebar" in css
    encoded = base64.b64encode(branding.SIDEBAR_BG_PATH.read_bytes()).decode("ascii")
    assert f"data:image/png;base64,{encoded}" in css


def test_background_css_is_none_when_the_image_is_missing():
    missing = Path("/non/existant.png")
    with patch.object(section_bg, "SIDEBAR_BG_PATH", missing):
        assert section_bg.sidebar_background_css("top") is None
    with patch.object(section_bg, "ABOUT_BG_PATH", missing):
        assert section_bg.section_background_css("top") is None
    with patch.object(branding, "HOME_BG_PATH", missing):
        assert (
            section_bg.section_background_css("top", image_path=branding.HOME_BG_PATH)
            is None
        )
