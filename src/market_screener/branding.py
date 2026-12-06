"""Identité de l'application : nom, signature et assets.

Toute la cohérence produit (titre, signature, logo) passe par ce module :
l'interface, la documentation et les tests partagent les mêmes constantes.
"""

from __future__ import annotations

from pathlib import Path

APP_TITLE = "PEA Radar"
APP_TAGLINE = "Vos titres. Vos signaux. Vos décisions."
APP_AUTHOR = "Jérôme ARNOU · IA boosted"
AUTHOR_NOTE = (
    "Créé par Jérôme ARNOU, avec un développement assisté par IA. "
    "Les données sont indicatives, les décisions restent humaines."
)
AUTHOR_CHILDREN = ("Gabin", "Jules", "Milo")
_CHILDREN_TEXT = ", ".join(AUTHOR_CHILDREN[:-1]) + " et " + AUTHOR_CHILDREN[-1]
AUTHOR_BIO = (
    "Passionné par la technologie, l'informatique et les idées qui deviennent "
    "concrètes.\n\n"
    "Depuis de nombreuses années, j'évolue dans l'univers du développement "
    "logiciel, des architectures informatiques, du Big Data et de l'IA, avec un "
    "intérêt plus récent pour l'intelligence artificielle générative et "
    "agentique.\n\n"
    "J'aime comprendre, expérimenter, assembler les briques technologiques et "
    "surtout créer des outils utiles, simples et accessibles.\n\n"
    "Ce petit logiciel est né de cette envie : partir d'une idée, explorer les "
    "possibilités et construire une solution pratique, en mêlant curiosité, "
    "pragmatisme et plaisir de créer.\n\n"
    "Et lorsque je ne suis pas devant un écran, il y a de bonnes chances que je "
    "sois quelque part en montagne, à explorer des coins à cristaux ou en "
    "parapente.\n"
    "La montagne est aussi une passion que j'essaie de partager au max avec mes "
    f"trois enfants ({_CHILDREN_TEXT}), notamment à travers le ski et le "
    "parapente !"
)

PAGE_TITLE = f"{APP_TITLE} — Alertes & Idées"
DOCS_LABEL = "📖 Mode d'emploi"
ABOUT_LABEL = "👤 À propos de l'auteur"
ALERTS_HEADING = "🔔 Le radar a sonné"

ASSETS_DIR = Path(__file__).parent / "assets"
LOGO_PATH = ASSETS_DIR / "pea_radar.svg"
ICON_PATH = ASSETS_DIR / "pea_radar_icon.svg"

# Fonds de sections. Les images sont conservées à la racine du projet
# (hors du package) et référencées directement.
PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
ABOUT_BG_PATH = PROJECT_ROOT / "cristal-parapente-ia.png"
# Fond de la page d'accueil (maille de réseau de neurones).
HOME_BG_PATH = PROJECT_ROOT / "reseau-neurones.png"

# Fond de la barre latérale (maille de réseau de neurones), même racine.
SIDEBAR_BG_PATH = PROJECT_ROOT / "reseau-neurones.png"
