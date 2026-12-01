"""Réinitialisation des données locales de PEA Radar.

Déclenchée depuis la page « À propos » (double confirmation) : efface les
fichiers de données du dossier courant, conservé. L'univers PEA effacé est
reconstruit automatiquement au rerun suivant (voir
:mod:`market_screener.universe_build`).
"""

from __future__ import annotations

import shutil
from pathlib import Path

from market_screener.paths import data_dir

#: Fichiers de données effacés par :func:`reset_data`.
DATA_FILES = (
    "state.db",
    "portefeuille.json",
    "portefeuille.json.backup",
    "pea_universe.db",
    "ticker_map.json",
)

#: Sous-dossier de cache effacé par :func:`reset_data`.
CACHE_DIR = "universe_cache"


def reset_data() -> Path:
    """Efface les données du dossier courant et renvoie ce dossier.

    Seuls les fichiers connus sont supprimés ; le dossier est conservé.
    """
    target = data_dir()
    for name in DATA_FILES:
        (target / name).unlink(missing_ok=True)
    cache = target / CACHE_DIR
    if cache.is_dir():
        shutil.rmtree(cache)
    return target
