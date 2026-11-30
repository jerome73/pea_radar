"""Taux de change de secours : Frankfurter, gratuit et sans clé."""

from __future__ import annotations

from typing import Any

from . import http
from .base import Capability, CapabilityUnsupportedError, ProviderUnavailableError
from .types import finite_float, normalise_symbol

NAME = "frankfurter"
BASE_URL = "https://api.frankfurter.app"
CAPABILITIES = frozenset({Capability.FX})
CACHEABLE = True


def fetch(capability: Capability, symbol: str, params: dict[str, Any]) -> Any:
    """``symbol`` est la devise source (``"USD"``) ; la cible est toujours l'euro."""
    if capability is not Capability.FX:
        raise CapabilityUnsupportedError(NAME, capability.value)
    currency = normalise_symbol(symbol)
    if currency == "EUR":
        return {"rates": {"EUR": 1.0}}
    return http.get_json(
        NAME,
        f"{BASE_URL}/latest",
        {"from": currency, "to": "EUR"},
    )


def parse(
    capability: Capability, payload: Any, symbol: str, params: dict[str, Any]
) -> Any:
    if capability is not Capability.FX:
        return None
    rates = payload.get("rates") if isinstance(payload, dict) else None
    rate = finite_float((rates or {}).get("EUR"))
    if not rate or rate <= 0:
        raise ProviderUnavailableError(NAME, f"taux {symbol}→EUR introuvable")
    return rate
