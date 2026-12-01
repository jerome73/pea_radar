"""Tests du build automatique de l'univers au 1er lancement."""

from __future__ import annotations

import time
from unittest.mock import patch

import pytest

from market_screener import universe_build
from market_screener import universe_pipeline as up


@pytest.fixture(autouse=True)
def fresh_state():
    universe_build._reset_for_tests()
    yield
    universe_build._reset_for_tests()


def _wait_build() -> None:
    while universe_build.building():
        time.sleep(0.01)


def test_no_build_when_db_exists(tmp_path, monkeypatch):
    db_file = tmp_path / "pea_universe.db"
    db_file.write_text("")
    monkeypatch.setenv(up.ENV_PATH, str(db_file))

    with patch.object(up, "run") as run:
        universe_build.maybe_start_build()

    run.assert_not_called()
    assert not universe_build.building()


def test_build_starts_when_db_missing(tmp_path, monkeypatch):
    monkeypatch.setenv(up.ENV_PATH, str(tmp_path / "pea_universe.db"))

    with patch.object(up, "run") as run:
        universe_build.maybe_start_build()
        _wait_build()

    run.assert_called_once()
    assert not universe_build.building()


def test_double_call_starts_single_build(tmp_path, monkeypatch):
    monkeypatch.setenv(up.ENV_PATH, str(tmp_path / "pea_universe.db"))

    with patch.object(up, "run", side_effect=lambda **kwargs: time.sleep(0.05)) as run:
        universe_build.maybe_start_build()
        universe_build.maybe_start_build()
        _wait_build()

    assert run.call_count == 1


def test_build_error_is_recorded(tmp_path, monkeypatch):
    monkeypatch.setenv(up.ENV_PATH, str(tmp_path / "pea_universe.db"))

    with patch.object(up, "run", side_effect=RuntimeError("boom")):
        universe_build.maybe_start_build()
        _wait_build()

    assert "boom" in (universe_build.last_error() or "")
