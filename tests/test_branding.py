"""Tests de l'identité produit : libellés, signature et assets SVG."""

from __future__ import annotations

from xml.etree import ElementTree

from market_screener import branding


def test_identity_constants_are_coherent():
    assert branding.APP_TITLE == "PEA Radar"
    assert branding.APP_TAGLINE == "Vos titres. Vos signaux. Vos décisions."
    assert "Jérôme ARNOU" in branding.APP_AUTHOR
    assert "IA boosted" in branding.APP_AUTHOR
    assert "assisté par IA" in branding.AUTHOR_NOTE
    assert branding.PAGE_TITLE.startswith(branding.APP_TITLE)
    assert branding.DOCS_LABEL == "📖 Mode d'emploi"
    assert branding.ABOUT_LABEL == "👤 À propos de l'auteur"
    assert branding.ALERTS_HEADING == "🔔 Le radar a sonné"


def test_author_biography_keeps_the_author_voiced_text():
    assert branding.AUTHOR_CHILDREN == ("Gabin", "Jules", "Milo")
    assert branding.AUTHOR_BIO.startswith(
        "Passionné par la technologie, l'informatique et les idées qui deviennent"
    )
    assert "intelligence artificielle générative et agentique" in branding.AUTHOR_BIO
    assert "curiosité, pragmatisme et plaisir de créer" in branding.AUTHOR_BIO
    assert (
        "mes trois enfants (Gabin, Jules et Milo), notamment à travers le ski "
        "et le parapente !" in branding.AUTHOR_BIO
    )


def test_hidden_views_stay_out_of_main_navigation():
    from market_screener.navigation import (
        VIEW_ABOUT,
        VIEW_DOCS,
        VIEW_LABELS,
        nav_views,
    )

    views = nav_views()
    assert VIEW_DOCS not in views
    assert VIEW_ABOUT not in views
    assert VIEW_LABELS[VIEW_DOCS] in branding.DOCS_LABEL
    assert VIEW_LABELS[VIEW_ABOUT] in branding.ABOUT_LABEL


def test_logo_assets_exist_and_are_valid_svg():
    for path in (branding.LOGO_PATH, branding.ICON_PATH):
        assert path.is_file(), path
        root = ElementTree.parse(path).getroot()
        assert root.tag.endswith("svg")
        assert root.attrib.get("viewBox")

    wordmark = branding.LOGO_PATH.read_text(encoding="utf-8")
    assert "PEA" in wordmark and "Radar" in wordmark
    assert "Vos titres" in wordmark
