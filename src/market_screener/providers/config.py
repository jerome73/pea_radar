"""Clés d'API : variables d'environnement et ``.streamlit/secrets.toml``.

Les clés ne sont jamais journalisées ni affichées : l'interface ne montre que
la présence ou l'absence d'une clé.
"""

from __future__ import annotations

import os

KEY_ENV = {
    "finnhub": "FINNHUB_API_KEY",
    "fmp": "FMP_API_KEY",
    "twelvedata": "TWELVE_DATA_API_KEY",
    "alphavantage": "ALPHA_VANTAGE_API_KEY",
}

_KEYS: dict[str, str] = {}


def configure(keys: dict[str, str] | None = None) -> None:
    """Enregistre des clés déjà résolues (tests, ou ``st.secrets`` au démarrage)."""
    _KEYS.clear()
    for name, value in (keys or {}).items():
        if isinstance(value, str) and value.strip():
            _KEYS[name] = value.strip()


def reset() -> None:
    _KEYS.clear()


def api_key(provider: str) -> str | None:
    """Clé du fournisseur : configuration explicite, puis variable d'environnement."""
    key = _KEYS.get(provider)
    if key:
        return key
    env_name = KEY_ENV.get(provider)
    if not env_name:
        return None
    from_env = os.environ.get(env_name)
    return from_env.strip() if from_env and from_env.strip() else None


def is_configured(provider: str) -> bool:
    return api_key(provider) is not None


def load_streamlit_secrets() -> dict[str, str]:
    """Clés trouvées dans ``st.secrets``, sans jamais lever d'exception."""
    try:
        import streamlit as st

        secrets = st.secrets
    except Exception:  # hors runtime Streamlit, ou fichier absent
        return {}
    found: dict[str, str] = {}
    for provider, env_name in KEY_ENV.items():
        try:
            value = secrets.get(env_name)
        except Exception:
            continue
        if isinstance(value, str) and value.strip():
            found[provider] = value.strip()
    return found


def configure_from_environment(secrets: dict[str, str] | None = None) -> None:
    """Fusionne ``st.secrets`` et les variables d'environnement."""
    keys: dict[str, str] = {}
    for provider in KEY_ENV:
        value = api_key(provider)
        if value:
            keys[provider] = value
    for provider, value in (secrets or {}).items():
        keys.setdefault(provider, value)
    configure(keys)
