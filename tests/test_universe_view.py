"""Tests de la vue « Univers PEA » (AppTest + table « Titres couverts »)."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from market_screener import universe
from market_screener import universe_pipeline as up
from market_screener import universe_view as uv

_SCRIPT = """
from market_screener.universe_view import render_universe_page
render_universe_page()
"""


def _run() -> AppTest:
    return AppTest.from_string(_SCRIPT).run()


# --- Base de test ---------------------------------------------------------------------

# (isin, ticker_yf, name, country, exchange, sector, theme, source_index,
#  status, last_updated)
ROWS: tuple[tuple, ...] = (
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


# --- Rendu de la page ----------------------------------------------------------------


def test_page_without_db_renders_curated_universe() -> None:
    at = _run()
    assert not [error.value for error in at.exception]
    assert [header.value for header in at.header] == ["🌍 Univers PEA"]
    assert "📋 Titres couverts (72)" in [h.value for h in at.subheader]
    captions = "\n".join(c.value for c in at.caption)
    assert "liste curée (72 valeurs)" in captions


def test_page_with_db_counts_effective_universe() -> None:
    _write_db(list(ROWS))
    at = _run()
    assert not [error.value for error in at.exception]
    # 72 curées + MYTICK (CUSTOM, toujours inclus) ; XYZ.DE (DAX) hors périmètre
    # curé ; OLD.PA archivée.
    assert "📋 Titres couverts (73)" in [h.value for h in at.subheader]
    captions = "\n".join(c.value for c in at.caption)
    assert "1 active(s)" in captions and "1 archivée(s)" in captions


# --- Actualisation (dialog) ----------------------------------------------------------


def test_refresh_cancel_does_not_run_pipeline() -> None:
    with patch("market_screener.universe_pipeline.run") as mock_run:
        at = _run()
        at.button(key=uv.OPEN_KEY).click().run()
        # Le dialog est ouvert : les boutons Confirmer / Annuler existent.
        assert any(b.key == uv.CONFIRM_KEY for b in at.button)
        at.button(key=uv.CANCEL_KEY).click().run()
    mock_run.assert_not_called()
    assert uv.LAST_RUN_KEY not in at.session_state


def test_refresh_confirm_runs_pipeline_and_shows_recap() -> None:
    result = up.RunResult(
        ok=True,
        db_path="x",
        last_run="2026-01-01T00:00:00",
        new_count=3,
        active_count=17,
        archived_count=1,
        custom_count=1,
        log=["l1", "l2"],
    )
    with patch(
        "market_screener.universe_pipeline.run", return_value=result
    ) as mock_run:
        at = _run()
        at.button(key=uv.OPEN_KEY).click().run()
        at.button(key=uv.CONFIRM_KEY).click().run()
        assert not [error.value for error in at.exception]
    mock_run.assert_called_once()
    assert mock_run.call_args.kwargs["force"] is True
    assert at.session_state[uv.LAST_RUN_KEY] is result
    assert any("Actualisation terminée" in s.value for s in at.success)


# --- Périmètre : cases, appli, core, pills --------------------------------------------


def test_apply_selection_persists() -> None:
    at = _run()
    # Par défaut (sélection curée) seule la liste curée est cochée.
    assert at.checkbox(key=uv.CHECK_PREFIX + universe.CURATED_KEY).value
    at.checkbox(key=uv.CHECK_PREFIX + "CAC 40").check().run()
    at.checkbox(key=uv.CHECK_PREFIX + "DAX").check().run()
    at.button(key=uv.APPLY_KEY).click().run()
    assert not [error.value for error in at.exception]
    assert universe.load_selection() == ("CAC 40", "DAX", universe.CURATED_KEY)


def test_back_to_core_resets_selection_and_checks() -> None:
    at = _run()
    at.checkbox(key=uv.CHECK_PREFIX + "CAC 40").check().run()
    at.button(key=uv.BACK_CORE_KEY).click().run()
    assert not [error.value for error in at.exception]
    assert universe.load_selection() == (universe.CURATED_KEY,)
    # Les cases sont re-seedées sur le Core.
    assert at.checkbox(key=uv.CHECK_PREFIX + "CAC 40").value is False
    assert at.checkbox(key=uv.CHECK_PREFIX + universe.CURATED_KEY).value


def test_pill_pending_applies_preset() -> None:
    at = _run()
    label = universe.preset_label("baseline")
    at.session_state[uv.PRESET_KEY] = [label]
    at.session_state[uv.PRESET_PENDING_KEY] = label
    at.run()
    assert not [error.value for error in at.exception]
    assert universe.load_selection() == ("CAC 40", "DAX", "IBEX 35", "FTSE MIB")
    # Les cases sont re-seedées sur le préréglage appliqué.
    assert at.checkbox(key=uv.CHECK_PREFIX + "CAC 40").value is True
    assert at.checkbox(key=uv.CHECK_PREFIX + universe.CURATED_KEY).value is False


# --- Table « Titres couverts » --------------------------------------------------------


def test_universe_frame_without_db_is_curated() -> None:
    frame = uv._universe_frame((universe.CURATED_KEY,))
    assert len(frame) == 72
    assert list(frame.columns) == [
        "Nom",
        "Ticker",
        "Thème",
        "Secteur",
        "Siège",
        "Indices",
        "Statut",
    ]
    assert set(frame["Statut"]) == {"✓"}


def test_universe_frame_mirrors_scope_and_status() -> None:
    _write_db(list(ROWS))
    frame = uv._universe_frame(("DAX",))
    # XYZ.DE (source DAX) + MYTICK.PA (CUSTOM, toujours inclus) ;
    # OLD.PA archivée masquée.
    assert set(frame["Ticker"]) == {"XYZ.DE", "MYTICK.PA"}
    xyz = frame[frame["Ticker"] == "XYZ.DE"].iloc[0]
    assert xyz["Statut"] == "✓" and xyz["Indices"] == "DAX"
    mytick = frame[frame["Ticker"] == "MYTICK.PA"].iloc[0]
    assert mytick["Statut"] == "⭐"
    assert "OLD.PA" not in set(frame["Ticker"])  # ARCHIVED masquée


def test_universe_frame_archived_opt_in() -> None:
    _write_db(list(ROWS))
    hidden = uv._universe_frame(("SBF 120",))
    assert "OLD.PA" not in set(hidden["Ticker"])
    shown = uv._universe_frame(("SBF 120",), include_archived=True)
    old = shown[shown["Ticker"] == "OLD.PA"].iloc[0]
    assert old["Statut"] == "🗄️" and old["Indices"] == "SBF 120"


def test_universe_frame_dedup_and_order() -> None:
    _write_db(list(ROWS))
    frame = uv._universe_frame((universe.CURATED_KEY, "DAX"))
    tickers = list(frame["Ticker"])
    # Dédoublonnée par ticker : 72 curées + XYZ.DE (DAX) + MYTICK (CUSTOM).
    assert len(tickers) == 74
    assert len(tickers) == len(set(tickers))
    # La liste curée d'abord, les ajouts de base ensuite.
    assert tickers.index("AI.PA") < tickers.index("XYZ.DE")
    # La ligne de base porte l'index source (MC.PA est dans la liste curée
    # mais sa ligne de base n'existe pas ici : pas d'index).
    ai = frame[frame["Ticker"] == "AI.PA"].iloc[0]
    assert ai["Statut"] == "✓" and ai["Indices"] == ""
