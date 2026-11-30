"""Tests du lecteur d'univers PEA : périmètres, sélection, repli curé, CUSTOM."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from market_screener import pea, universe
from market_screener import universe_pipeline as up

# (isin, ticker_yf, name, country, exchange, sector, theme, source_index,
#  status, last_updated)
ROWS: tuple[tuple, ...] = (
    (
        "FR0000121972",
        "MC.PA",
        "LVMH",
        "FR",
        ".PA",
        "Luxe",
        "Qualité",
        "CAC 40",
        "ACTIVE",
        "2026-01-01T00:00:00",
    ),
    (
        "DE0007164600",
        "SAP.DE",
        "SAP",
        "DE",
        ".DE",
        "Tech",
        "Qualité",
        "DAX",
        "ACTIVE",
        "2026-01-01T00:00:00",
    ),
    # Ticker absent de la liste curée statique : sert à vérifier la fusion.
    (
        "DE0008404005",
        "XYZ.DE",
        "Neue Aktie",
        "DE",
        ".DE",
        "Tech",
        "Qualité",
        "DAX",
        "ACTIVE",
        "2026-01-01T00:00:00",
    ),
    (
        "ES0109300FJ9",
        "ITX.MC",
        "Inditex",
        "ES",
        ".MC",
        "Distribution",
        "Qualité",
        "CAC 40; IBEX 35",
        "ACTIVE",
        "2026-01-01T00:00:00",
    ),
    (
        None,
        "OLD.PA",
        "Ancienne Valeur",
        "FR",
        ".PA",
        None,
        None,
        "SBF 120",
        "ARCHIVED",
        "2026-01-01T00:00:00",
    ),
)


def _write_db(rows: list[tuple]) -> Path:
    path = Path(up.db_path())
    path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(str(path)) as connection:
        connection.executescript(up.UNIVERSE_SCHEMA)
        connection.executemany(
            "INSERT INTO universe (isin, ticker_yf, name, country, exchange, "
            "sector, theme, source_index, status, last_updated) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            rows,
        )
        connection.execute(
            "INSERT INTO meta (key, value) VALUES ('last_run', ?)",
            ("2026-01-01T00:00:00",),
        )
    universe.reset_cache()
    return path


# --- Univers effectif -----------------------------------------------------------------


def test_effective_universe_fallback_curated_without_db() -> None:
    # Sans base : la liste curée (72 valeurs), quel que soit le périmètre.
    assert len(pea.PEA_UNIVERSE) == 72
    assert len(universe.effective_universe()) == 72
    assert len(universe.effective_universe(("DAX",))) == 72
    # La sélection persistée n'y change rien tant que la base n'existe pas.
    universe.save_selection(("CAC 40",))
    assert len(universe.effective_universe()) == 72


def test_effective_universe_scope_filters_sources() -> None:
    _write_db(list(ROWS))
    got = universe.effective_universe(("CAC 40",))
    symbols = {c.symbol for c in got}
    # La ligne ITX porte double source (« CAC 40; IBEX 35 ») : retenue.
    assert symbols == {"MC.PA", "ITX.MC"}
    # ARCHIVED jamais inclus ; DAX hors périmètre.
    assert "OLD.PA" not in symbols and "SAP.DE" not in symbols
    # Le nom/secteur de la base est porté sur les candidats.
    lvmh = next(c for c in got if c.symbol == "MC.PA")
    assert lvmh.name == "LVMH" and lvmh.sector == "Luxe"


def test_effective_universe_curated_key_merges_static_and_db() -> None:
    _write_db(list(ROWS))
    got = universe.effective_universe(("DAX", universe.CURATED_KEY))
    symbols = {c.symbol for c in got}
    # Les 72 curées (MC.PA, SAP.DE, ITX.MC y sont déjà) + XYZ.DE (source DAX).
    assert "XYZ.DE" in symbols
    assert len(symbols) == 73
    assert "OLD.PA" not in symbols


def test_custom_rows_always_included() -> None:
    rows = list(ROWS) + [
        (
            None,
            "MYTICK.PA",
            "Mon Titre",
            "FR",
            ".PA",
            "Tech",
            "Croissance",
            "custom",
            "CUSTOM",
            "2026-01-01T00:00:00",
        ),
    ]
    _write_db(rows)
    got = universe.effective_universe(("DAX",))
    symbols = {c.symbol for c in got}
    # Les lignes de source DAX + le titre CUSTOM, toujours présent.
    assert symbols == {"SAP.DE", "XYZ.DE", "MYTICK.PA"}
    assert "MC.PA" not in symbols
    assert "OLD.PA" not in symbols  # ARCHIVED jamais inclus


# --- Sélection persistée --------------------------------------------------------------


def test_selection_default_and_persistence() -> None:
    assert universe.load_selection() is None
    assert universe.current_selection() == (universe.CURATED_KEY,)
    universe.save_selection(("CAC 40", "DAX"))
    assert universe.load_selection() == ("CAC 40", "DAX")
    assert universe.current_selection() == ("CAC 40", "DAX")
    # Les clés inconnues sont écartées ; liste vide → repli curé.
    universe.save_selection(("Inconnu",))
    assert universe.current_selection() == (universe.CURATED_KEY,)


def test_selection_corrupted_state() -> None:
    from market_screener import db

    db.state_set(universe.SELECTION_KEY, "{pas du json")
    assert universe.load_selection() is None
    db.state_set(universe.SELECTION_KEY, "42")
    assert universe.load_selection() is None
    assert universe.current_selection() == (universe.CURATED_KEY,)


# --- Préréglages ----------------------------------------------------------------------


def test_presets() -> None:
    assert universe.match_preset((universe.CURATED_KEY,)) == "quick"
    assert universe.match_preset(("CAC 40", "DAX", "IBEX 35", "FTSE MIB")) == "baseline"
    assert universe.match_preset(("CAC 40", "DAX")) is None
    complete = universe.PRESETS["complete"]["indices"]
    assert len(complete) == 12
    assert universe.CURATED_KEY not in complete
    assert universe.preset_label("quick") == "⚡ Démarrage rapide"
    assert universe.preset_label("inconnu") == "Sur mesure"
    # Les 4 indices recommandés sont marqués.
    recommended = {i.key for i in universe.INDEX_INFO if i.recommended}
    assert recommended == {"CAC 40", "DAX", "IBEX 35", "FTSE MIB"}


# --- Lecture de la base ---------------------------------------------------------------


def test_db_status_without_db() -> None:
    assert universe.load_universe() is None
    assert universe.db_status() is None
    assert universe.db_last_run() == ""


def test_db_status_counts() -> None:
    _write_db(list(ROWS))
    status = universe.db_status()
    assert status == {
        "last_run": "2026-01-01T00:00:00",
        "active": 4,
        "custom": 0,
        "archived": 1,
        "total": 5,
    }


# --- Ajout CUSTOM et complétion pea.find ----------------------------------------------


def test_add_custom_creates_db_and_is_found() -> None:
    assert Path(up.db_path()).exists() is False
    candidate = universe.add_custom(
        ticker="mytick.pa",
        name=" Mon Titre ",
        country="fr",
        sector="Tech",
        theme="Croissance",
        isin="FR001400QVM0",
    )
    assert candidate.symbol == "MYTICK.PA"
    assert candidate.country == "FR"
    found = universe.find_in_db("mytick.pa")
    assert found is not None and found.name == "Mon Titre"
    # pea.find retombe sur la base pour les symboles inconnus de la liste curée.
    pea_found = pea.find("MYTICK.PA")
    assert pea_found is not None and pea_found.theme == "Croissance"
    status = universe.db_status()
    assert status is not None
    assert status["custom"] == 1 and status["total"] == 1


def test_add_custom_replaces_existing() -> None:
    universe.add_custom(ticker="T1.PA", name="Premier", country="FR")
    universe.add_custom(ticker="t1.pa", name="Second", country="DE")
    status = universe.db_status()
    assert status is not None and status["total"] == 1
    assert universe.find_in_db("T1.PA") is not None
    assert universe.find_in_db("T1.PA").name == "Second"
    assert universe.find_in_db("T1.PA").country == "DE"


def test_find_in_db_ignores_archived_and_missing() -> None:
    _write_db(list(ROWS))
    assert universe.find_in_db("OLD.PA") is None  # ARCHIVED
    assert universe.find_in_db("INEXISTANT.PA") is None
    assert pea.find("OLD.PA") is None
    lvmh = pea.find("MC.PA")
    assert lvmh is not None  # trouvé via la liste curée, en priorité


# --- Estimation de latence ------------------------------------------------------------


def test_latency_estimate() -> None:
    assert universe.latency_estimate(72)[0] == "🟢"
    assert universe.latency_estimate(90)[0] == "🟢"
    assert universe.latency_estimate(150)[0] == "🟠"
    assert universe.latency_estimate(300)[0] == "🟠"
    assert universe.latency_estimate(600)[0] == "🔴"
    _, text = universe.latency_estimate(72)
    assert "72" in text and "30 s" in text and "24 h" in text
