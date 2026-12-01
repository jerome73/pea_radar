"""Tests du dossier de données utilisateur."""

from __future__ import annotations

import pathlib

from market_screener import paths


def test_data_dir_fallback_to_dot_dir(monkeypatch):
    monkeypatch.delenv(paths.ENV_DATA_DIR, raising=False)

    assert paths.data_dir() == pathlib.Path.home() / ".market_screener"


def test_data_dir_env_override_creates_directory(tmp_path, monkeypatch):
    target = tmp_path / "PEA Radar"
    monkeypatch.setenv(paths.ENV_DATA_DIR, str(target))

    assert paths.data_dir() == target
    assert target.is_dir()


def test_data_dir_env_override_expands_user(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv(paths.ENV_DATA_DIR, "~/PEA Radar")

    assert paths.data_dir() == tmp_path / "PEA Radar"
    assert (tmp_path / "PEA Radar").is_dir()
