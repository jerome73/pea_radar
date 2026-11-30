"""Client HTTP minimal : timeouts, mapping des erreurs, aucune clé dans les logs."""

from __future__ import annotations

from typing import Any

import requests

from .base import (
    AuthError,
    ProviderUnavailableError,
    QuotaExceededError,
    RateLimitedError,
    SymbolNotFoundError,
)

TIMEOUT_SECONDS = 8

_QUOTA_MARKERS = (
    "quota",
    "credit",
    "limit reached",
    "rate limit",
    "too many requests",
    "not enough",
)


def get_json(
    provider: str,
    url: str,
    params: dict[str, Any] | None = None,
    *,
    timeout: float = TIMEOUT_SECONDS,
) -> Any:
    """Requête GET et décodage JSON, avec classification des erreurs HTTP.

    Raises:
        AuthError: clé invalide (401/403).
        QuotaExceededError: crédits épuisés (402).
        RateLimitedError: trop de requêtes (429).
        SymbolNotFoundError: ressource inexistante (404).
        ProviderUnavailableError: réseau, timeout ou 5xx.
    """
    try:
        response = requests.get(
            url,
            params=params or {},
            timeout=timeout,
            headers={"User-Agent": "market-screener/0.1"},
        )
    except requests.RequestException as exc:
        raise ProviderUnavailableError(provider, f"réseau : {exc}") from exc

    if response.status_code in (401, 403):
        raise AuthError(provider, f"HTTP {response.status_code}")
    if response.status_code == 402:
        raise QuotaExceededError(provider, "HTTP 402")
    if response.status_code == 429:
        raise RateLimitedError(provider, "HTTP 429")
    if response.status_code == 404:
        raise SymbolNotFoundError(provider, "HTTP 404")
    if response.status_code >= 500:
        raise ProviderUnavailableError(provider, f"HTTP {response.status_code}")
    if not response.ok:
        raise ProviderUnavailableError(provider, f"HTTP {response.status_code}")

    try:
        payload = response.json()
    except ValueError as exc:
        raise ProviderUnavailableError(provider, "réponse non JSON") from exc

    _raise_for_payload_error(provider, payload)
    return payload


def _raise_for_payload_error(provider: str, payload: Any) -> None:
    """Certaines API renvoient une erreur avec un code HTTP 200."""
    if not isinstance(payload, dict):
        return
    message = payload.get("message") or payload.get("error")
    if not isinstance(message, str):
        return
    lowered = message.lower()
    if any(marker in lowered for marker in _QUOTA_MARKERS):
        raise QuotaExceededError(provider, message)


def get_text(
    provider: str,
    url: str,
    params: dict[str, Any] | None = None,
    *,
    timeout: float = TIMEOUT_SECONDS,
) -> str:
    """Requête GET et renvoi du corps texte (flux RSS).

    Les erreurs HTTP sont classées comme dans :func:`get_json`.
    """
    try:
        response = requests.get(
            url,
            params=params or {},
            timeout=timeout,
            headers={"User-Agent": "market-screener/0.1"},
        )
    except requests.RequestException as exc:
        raise ProviderUnavailableError(provider, f"réseau : {exc}") from exc

    if response.status_code in (401, 403):
        raise AuthError(provider, f"HTTP {response.status_code}")
    if response.status_code == 402:
        raise QuotaExceededError(provider, "HTTP 402")
    if response.status_code == 429:
        raise RateLimitedError(provider, "HTTP 429")
    if response.status_code == 404:
        raise SymbolNotFoundError(provider, "HTTP 404")
    if response.status_code >= 500:
        raise ProviderUnavailableError(provider, f"HTTP {response.status_code}")
    if not response.ok:
        raise ProviderUnavailableError(provider, f"HTTP {response.status_code}")

    response.encoding = response.encoding or "utf-8"
    return response.text


def masked_url(url: str) -> str:
    """URL affichable : jamais de clé d'API dans les logs ou l'interface."""
    return url.split("?", 1)[0]
