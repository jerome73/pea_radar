"""Dossier de données utilisateur de PEA Radar.

Par défaut : ``~/.market_screener/`` (version web / dev). L'application
native macOS (bundle py2app) pointe vers ``~/Library/Application Support/
PEA Radar/`` via la variable d'environnement ``PEA_RADAR_DATA_DIR`` fixée
par le lanceur, afin que l'installation de l'app démarre sur des données
vierges, sans toucher aux données de la version web.
"""

from __future__ import annotations

import os
from pathlib import Path

ENV_DATA_DIR = "PEA_RADAR_DATA_DIR"

_FALLBACK = Path.home() / ".market_screener"


def data_dir() -> Path:
    """Dossier de données effectif (créé si surchargé par variable d'env).

    Les fichiers concrets (``state.db``, ``pea_universe.db``…) restent
    surchargeables individuellement par leurs variables d'env propres
    (``MARKET_SCREENER_DB``, ``PEA_UNIVERSE_DB``…), utilisées par les tests.
    """
    override = os.environ.get(ENV_DATA_DIR)
    if not override:
        return _FALLBACK
    path = Path(override).expanduser()
    path.mkdir(parents=True, exist_ok=True)
    return path
