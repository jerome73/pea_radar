"""Lecture de la base d'univers PEA et périmètre actif de la page Idées.

La base (``pea_universe.db`` dans le dossier de données, voir
:mod:`market_screener.paths`) est remplie par le pipeline
:mod:`market_screener.universe_pipeline`. Ce module la lit sans Streamlit :
- :func:`effective_universe` : valeurs éligibles du périmètre choisi
  (repli sur la liste curée de 72 valeurs tant que la base n'existe pas) ;
- :func:`load_selection` / :func:`save_selection` : périmètre persisté
  (``app_state`` de la base d'état, comme les réglages d'alertes) ;
- :func:`find_in_db` : complétion de :func:`market_screener.pea.find`.

Les statuts possibles d'une ligne : ``ACTIVE`` (dans une composition lue),
``ARCHIVED`` (sortie de sa composition — jamais supprimée), ``CUSTOM``
(ajout manuel, jamais modifiée par le pipeline).
"""

from __future__ import annotations

import json
import os
import sqlite3
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from market_screener import db, pea
from market_screener.universe_pipeline import DEFAULT_DB, ENV_PATH

SELECTION_KEY = "universe.selection"
CURATED_KEY = "curated"

# --- Catalogue des indices activables (affiché dans la section « Univers PEA ») -------


@dataclass(frozen=True)
class IndexInfo:
    """Un périmètre activable, avec sa description lisible par l'utilisateur."""

    key: str
    label: str
    description: str
    recommended: bool = False


INDEX_INFO: tuple[IndexInfo, ...] = (
    IndexInfo(
        "CAC 40",
        "🇫🇷 CAC 40",
        "Les 40 plus grosses et plus liquides entreprises cotées sur Euronext "
        "Paris (LVMH, TotalEnergies, Air Liquide, STMicroelectronics…)",
        True,
    ),
    IndexInfo(
        "DAX",
        "🇩🇪 DAX",
        "Les 40 plus grosses entreprises allemandes (SAP, Allianz, BMW, Siemens…)",
        True,
    ),
    IndexInfo(
        "IBEX 35",
        "🇪🇸 IBEX 35",
        "Les 35 plus grosses entreprises espagnoles (Inditex, Santander, Iberdrola…)",
        True,
    ),
    IndexInfo(
        "FTSE MIB",
        "🇮🇹 FTSE MIB",
        "Les 40 plus grosses entreprises italiennes (UniCredit, Enel, Ferrari…)",
        True,
    ),
    IndexInfo(
        "SBF 120",
        "🇫🇷 SBF 120",
        "Le CAC 40 + 80 autres grandes et moyennes valeurs : une vue élargie "
        "du marché de Paris",
    ),
    IndexInfo(
        "CAC Mid 60",
        "🇫🇷 CAC Mid 60",
        "Les 60 moyennes capitalisations françaises (capitalisation ≈ 0,5–4 Md€)",
    ),
    IndexInfo(
        "AEX",
        "🇳🇱 AEX",
        "Les 30 plus grosses entreprises néerlandaises (ASML, Philips, Heineken…)",
    ),
    IndexInfo(
        "BEL 20",
        "🇧🇪 BEL 20",
        "Les 20 plus grosses entreprises belges (AB InBev, Ageas, UCB…)",
    ),
    IndexInfo(
        "ATX",
        "🇦🇹 ATX",
        "Les 20 plus grosses entreprises autrichiennes (Raiffeisen, OMV, Erste Group…)",
    ),
    IndexInfo(
        "OMXS30",
        "🇸🇪 OMXS30",
        "Les 30 plus grosses entreprises suédoises (Volvo, Ericsson, H&M…)",
    ),
    IndexInfo(
        "Helsinki 25",
        "🇫🇮 Helsinki 25",
        "Les 25 plus grosses entreprises finlandaises (Nokia, Fortum, Nokian Renkaat…)",
    ),
    IndexInfo(
        "CPH 25",
        "🇩🇰 CPH 25",
        "Les 25 plus grosses entreprises danoises (Novo Nordisk, DSV, Carlsberg…)",
    ),
    IndexInfo(
        CURATED_KEY,
        "📋 Liste curée",
        "Les ~72 valeurs sélectionnées à la main (grandes valeurs phares de "
        "l'Europe) — l'univers de référence actuel",
    ),
)

INDEX_KEYS = frozenset(info.key for info in INDEX_INFO)

PRESETS: dict[str, dict] = {
    "quick": {
        "label": "⚡ Démarrage rapide",
        "indices": (CURATED_KEY,),
    },
    "baseline": {
        "label": "🇪🇺 Baseline ⭐",
        "indices": ("CAC 40", "DAX", "IBEX 35", "FTSE MIB"),
    },
    "complete": {
        "label": "🌍 Complet",
        "indices": tuple(info.key for info in INDEX_INFO if info.key != CURATED_KEY),
    },
}


def preset_label(key: str) -> str:
    return PRESETS.get(key, {}).get("label", "Sur mesure")


def match_preset(indices: tuple[str, ...]) -> str | None:
    """Clé du préréglage correspondant exactement, sinon ``None``."""
    wanted = set(indices)
    for key, preset in PRESETS.items():
        if wanted == set(preset["indices"]):
            return key
    return None


# --- Sélection persistée --------------------------------------------------------------


def load_selection() -> tuple[str, ...] | None:
    """Périmètre persisté, ou ``None`` s'il n'a jamais été choisi."""
    raw = db.state_get(SELECTION_KEY)
    if not raw:
        return None
    try:
        value = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(value, list):
        return None
    valid = tuple(key for key in value if key in INDEX_KEYS)
    return valid or None


def save_selection(indices: tuple[str, ...] | list[str]) -> None:
    valid = tuple(key for key in indices if key in INDEX_KEYS) or (CURATED_KEY,)
    db.state_set(SELECTION_KEY, json.dumps(list(valid), ensure_ascii=False))


def current_selection() -> tuple[str, ...]:
    """Périmètre actif (persisté, ou la liste curée par défaut)."""
    return load_selection() or (CURATED_KEY,)


# --- Lecture de la base ---------------------------------------------------------------

_frame_cache: dict[str, tuple[float, pd.DataFrame | None]] = {}


def _db_file() -> Path:
    override = os.environ.get(ENV_PATH)
    return Path(override).expanduser() if override else DEFAULT_DB


def reset_cache() -> None:
    _frame_cache.clear()


def load_universe() -> pd.DataFrame | None:
    """Toutes les lignes de la base (mémoïsée par mtime), ``None`` sans base."""
    path = _db_file()
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return None
    hit = _frame_cache.get(str(path))
    if hit is not None and hit[0] == mtime:
        return hit[1]
    frame: pd.DataFrame | None = None
    try:
        frame = pd.read_sql(
            "SELECT * FROM universe ORDER BY name",
            sqlite3.connect(str(path)),
        )
    except (sqlite3.Error, ValueError):
        frame = None
    _frame_cache[str(path)] = (mtime, frame)
    return frame


def db_last_run() -> str:
    path = _db_file()
    if not path.exists():
        return ""
    try:
        with sqlite3.connect(str(path)) as connection:
            row = connection.execute(
                "SELECT value FROM meta WHERE key = 'last_run'"
            ).fetchone()
    except sqlite3.Error:
        return ""
    return str(row[0]) if row else ""


def db_status() -> dict | None:
    """Statistiques de la base pour l'en-tête de la section, ou ``None``."""
    frame = load_universe()
    if frame is None or frame.empty:
        return None
    counts: dict[str, int] = {}
    for status in frame["status"]:
        counts[status] = counts.get(status, 0) + 1
    return {
        "last_run": db_last_run(),
        "active": counts.get("ACTIVE", 0),
        "custom": counts.get("CUSTOM", 0),
        "archived": counts.get("ARCHIVED", 0),
        "total": len(frame),
    }


# --- Univers effectif (Idées) ---------------------------------------------------------


def _candidate_from_row(row) -> pea.PeaCandidate:
    return pea.PeaCandidate(
        symbol=str(row.ticker_yf),
        name=str(row.name),
        country=str(row.country),
        sector=str(row.sector) if row.sector else "Non classé",
        theme=str(row.theme) if row.theme else "Autre",
    )


def effective_universe(
    selection: tuple[str, ...] | None = None,
) -> tuple[pea.PeaCandidate, ...]:
    """Valeurs éligibles du périmètre choisi (ACTIVE + CUSTOM de la base).

    Sans base (pipeline jamais lancé) : repli sur la liste curée de 72
    valeurs, quel que soit le périmètre demandé.
    """
    sel = tuple(selection) if selection else current_selection()
    if not sel:
        sel = (CURATED_KEY,)
    wanted = set(sel)
    frame = load_universe()
    if frame is None or frame.empty:
        # Pas de base (pipeline jamais lancé) : la liste curée fait office de
        # périmètre, quel que soit l'index demandé.
        return tuple(
            candidate
            for candidate in pea.PEA_UNIVERSE
            if pea.is_pea_eligible(candidate)
        )
    out: dict[str, pea.PeaCandidate] = {}
    if CURATED_KEY in wanted:
        for candidate in pea.PEA_UNIVERSE:
            if pea.is_pea_eligible(candidate):
                out[candidate.symbol] = candidate
    for row in frame.itertuples(index=False):
        if row.status not in ("ACTIVE", "CUSTOM"):
            continue
        sources = tuple(
            source for source in str(row.source_index).split("; ") if source
        )
        # Les titres CUSTOM font toujours partie de l'univers : ils sont
        # des ajouts explicites de l'utilisateur.
        if row.status != "CUSTOM" and not (set(sources) & wanted):
            continue
        out.setdefault(str(row.ticker_yf), _candidate_from_row(row))
    return tuple(out.values())


# --- Complétion de pea.find -----------------------------------------------------------

_symbol_cache: dict[str, tuple[float, dict[str, pea.PeaCandidate]]] = {}


def _symbols() -> dict[str, pea.PeaCandidate]:
    path = _db_file()
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return {}
    hit = _symbol_cache.get(str(path))
    if hit is not None and hit[0] == mtime:
        return hit[1]
    frame = load_universe()
    index: dict[str, pea.PeaCandidate] = {}
    if frame is not None and not frame.empty:
        for row in frame.itertuples(index=False):
            if row.status not in ("ACTIVE", "CUSTOM"):
                continue
            index.setdefault(str(row.ticker_yf), _candidate_from_row(row))
    _symbol_cache[str(path)] = (mtime, index)
    return index


def find_in_db(symbol: str) -> pea.PeaCandidate | None:
    """Valeur de la base portant ce ticker (ACTIVE ou CUSTOM)."""
    return _symbols().get(symbol.strip().upper())


def add_custom(
    *,
    ticker: str,
    name: str,
    country: str,
    sector: str | None = None,
    theme: str | None = None,
    isin: str | None = None,
) -> pea.PeaCandidate:
    """Ajoute (ou remplace) un titre CUSTOM dans la base, sans Streamlit.

    La table est créée si nécessaire : un utilisateur peut ajouter un titre
    avant d'avoir lancé le pipeline.
    """
    from datetime import datetime, timezone

    from market_screener.universe_pipeline import UNIVERSE_SCHEMA

    path = _db_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    now_iso = datetime.now(timezone.utc).isoformat()
    with sqlite3.connect(str(path)) as connection:
        connection.executescript(UNIVERSE_SCHEMA)
        connection.execute(
            "INSERT INTO universe (isin, ticker_yf, name, country, exchange, "
            "sector, theme, source_index, status, last_updated) "
            "VALUES (?, ?, ?, ?, NULL, ?, ?, 'custom', 'CUSTOM', ?) "
            "ON CONFLICT(ticker_yf) DO UPDATE SET "
            "name = excluded.name, country = excluded.country, "
            "sector = excluded.sector, theme = excluded.theme, "
            "isin = excluded.isin, last_updated = excluded.last_updated",
            (
                isin,
                ticker.upper(),
                name.strip(),
                country.upper(),
                sector,
                theme,
                now_iso,
            ),
        )
    reset_cache()
    candidate = pea.PeaCandidate(
        symbol=ticker.upper(),
        name=name.strip(),
        country=country.upper(),
        sector=sector or "Non classé",
        theme=theme or "Autre",
    )
    return candidate


# --- Estimation de latence (badge de la section) --------------------------------------


def latency_estimate(count: int) -> tuple[str, str]:
    """(emoji, texte) : coût du 1er calcul du classement Idées pour N valeurs."""
    if count <= 90:
        return "🟢", f"~30 s ({count} valeurs), puis en cache 24 h"
    if count <= 300:
        return "🟠", f"~1–2 min ({count} valeurs), puis en cache 24 h"
    return "🔴", f"~4–6 min ({count} valeurs), puis en cache 24 h"


def universe_count(selection: tuple[str, ...] | None = None) -> int:
    return len(effective_universe(selection))
