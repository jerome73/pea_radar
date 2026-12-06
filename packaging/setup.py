"""Bundle py2app de PEA Radar (fenêtre pywebview + serveur Streamlit embarqué).

Lancer depuis la racine du projet via ``scripts/build_dmg.sh``, ou directement :

    cd packaging && PEA_RADAR_ICON=build/pea_radar.icns \
        ../.venv/bin/python setup.py py2app
"""

from __future__ import annotations

import os

from setuptools import setup

APP = ["launcher.py"]

# Dépendances exécutées à l'exécution par Streamlit (invisibles pour
# l'analyse statique du lanceur) : on les force explicitement.
INCLUDES = [
    "streamlit",
    "pandas",
    "numpy",
    "yfinance",
    "altair",
    "bs4",
    "lxml",
    "openpyxl",
    "xlrd",
    "requests",
    "market_screener",
]

OPTIONS = {
    "argv_emulation": False,
    # Empaquette tout le site-packages du venv (pandas, yfinance, streamlit…).
    "site_packages": True,
    "includes": INCLUDES,
    "plist": {
        "CFBundleDisplayName": "PEA Radar",
        "CFBundleName": "PEA Radar",
        "CFBundleIdentifier": "fr.jarnou.pea-radar",
        "CFBundleShortVersionString": "1.3.2",
        "CFBundleVersion": "7",
        "NSHighResolutionCapable": True,
        # Le serveur Streamlit tourne en http local (127.0.0.1).
        "NSAppTransportSecurity": {"NSAllowsArbitraryLoads": True},
    },
}

# Icône .icns fournie par scripts/build_dmg.sh (SVG -> icns via qlmanage/iconutil).
_icon = os.environ.get("PEA_RADAR_ICON")
if _icon and os.path.exists(_icon):
    OPTIONS["iconfile"] = _icon
elif _icon:
    # Ne jamais retomber silencieusement sur l'icône Python par défaut :
    # ce serait invisible dans le plist (CFBundleIconFile = PythonApplet.icns).
    print(f"⚠️  PEA_RADAR_ICON={_icon} introuvable : icône Python par défaut !")

if __name__ == "__main__":
    setup(app=APP, options={"py2app": OPTIONS})
