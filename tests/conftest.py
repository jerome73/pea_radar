"""Configuration commune des tests."""

from unittest.mock import MagicMock

import pytest

from market_screener import db
from market_screener import universe
from market_screener import universe_pipeline
from market_screener.providers import config as provider_config
from market_screener.providers import registry


@pytest.fixture(autouse=True)
def isolated_state(tmp_path, monkeypatch):
    """Chaque test dispose de sa propre base et d'une configuration vierge."""
    monkeypatch.setenv(db.ENV_PATH, str(tmp_path / "state.db"))
    monkeypatch.setenv(
        universe_pipeline.ENV_PATH, str(tmp_path / "pea_universe.db")
    )
    db.reset_cache_state()
    universe.reset_cache()
    provider_config.reset()
    registry.reset()
    yield
    universe.reset_cache()
    registry.reset()


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """Interdit tout appel réseau pendant les tests.

    Un test qui a besoin d'un fournisseur doit le simuler explicitement
    (``@patch("market_screener.providers.yfinance.yf.Ticker")`` ou en injectant
    une charge JSON) ; sinon il échoue au lieu d'appeler silencieusement le
    réseau.
    """
    blocked = MagicMock(side_effect=RuntimeError("Appel réseau interdit en test"))
    monkeypatch.setattr("market_screener.providers.yfinance.yf.Ticker", blocked)
    monkeypatch.setattr("market_screener.providers.yfinance.yf.Search", blocked)
    monkeypatch.setattr("market_screener.providers.yfinance.yf.download", blocked)
    monkeypatch.setattr("market_screener.providers.http.requests.get", blocked)
