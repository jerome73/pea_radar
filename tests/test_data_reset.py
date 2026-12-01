"""Tests de la réinitialisation des données locales."""

from __future__ import annotations

from market_screener import data_reset, paths


def test_reset_data_removes_known_files_and_keeps_others(tmp_path, monkeypatch):
    target = tmp_path / "PEA Radar"
    target.mkdir()
    monkeypatch.setenv(paths.ENV_DATA_DIR, str(target))
    for name in data_reset.DATA_FILES:
        (target / name).write_text("données")
    cache = target / data_reset.CACHE_DIR
    cache.mkdir()
    (cache / "composition.html").write_text("cache")
    (target / "autre_fichier.txt").write_text("à conserver")

    result = data_reset.reset_data()

    assert result == target
    assert target.is_dir()
    for name in data_reset.DATA_FILES:
        assert not (target / name).exists()
    assert not cache.exists()
    assert (target / "autre_fichier.txt").exists()


def test_reset_data_without_existing_files_does_not_raise(tmp_path, monkeypatch):
    monkeypatch.setenv(paths.ENV_DATA_DIR, str(tmp_path / "absent"))

    data_reset.reset_data()
