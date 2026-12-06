"""Fonds partagés : sections (Accueil, À propos) et barre latérale.

Les images de la racine du projet sont injectées en data URI dans le style
des conteneurs correspondants : aucune requête réseau, aucune copie d'asset.
"""

from __future__ import annotations

import base64
from pathlib import Path

from market_screener.branding import ABOUT_BG_PATH, SIDEBAR_BG_PATH

_MIME_BY_SUFFIX = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".svg": "image/svg+xml",
}

_CACHE: dict[tuple[str, str, str], str | None] = {}


def _background_css(image_path: Path, selector: str, position: str) -> str | None:
    """Construit le ``<style>`` du conteneur, mis en cache.

    ``None`` si le fichier d'image est absent : la page reste lisible sans.
    """
    key = (str(image_path), selector, position)
    if key in _CACHE:
        return _CACHE[key]
    try:
        encoded = base64.b64encode(image_path.read_bytes()).decode("ascii")
    except OSError:
        _CACHE[key] = None
        return None
    mime = _MIME_BY_SUFFIX.get(image_path.suffix.lower(), "image/png")
    css = (
        "<style>\n"
        f'[data-testid="{selector}"] {{\n'
        f'  background-image: url("data:{mime};base64,{encoded}");\n'
        "  background-size: cover;\n"
        f"  background-position: {position};\n"
        "  background-repeat: no-repeat;\n"
        "  background-color: #0B1120;\n"
        "}\n"
        "</style>"
    )
    _CACHE[key] = css
    return css


def section_background_css(
    position: str = "center top",
    image_path: Path | None = None,
) -> str | None:
    """Fond du conteneur principal (pages Accueil et À propos)."""
    return _background_css(
        image_path or ABOUT_BG_PATH, "stMainBlockContainer", position
    )


def sidebar_background_css(position: str = "center") -> str | None:
    """Fond de la barre latérale gauche."""
    return _background_css(SIDEBAR_BG_PATH, "stSidebar", position)
