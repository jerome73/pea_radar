"""Fournisseur de secours Twelve Data (cours et historique)."""

from __future__ import annotations

from typing import Any

import pandas as pd

from . import config, http
from .base import (
    AuthError,
    Capability,
    CapabilityUnsupportedError,
    ProviderUnavailableError,
    QuotaExceededError,
    RateLimitedError,
    SymbolNotFoundError,
)
from .types import Quote, clean_text, finite_float, normalise_symbol

NAME = "twelvedata"
BASE_URL = "https://api.twelvedata.com"
CAPABILITIES = frozenset({Capability.QUOTE, Capability.HISTORY})
CACHEABLE = True
DAILY_LIMIT = 700

# Période yfinance → nombre de séances demandées.
OUTPUT_SIZE = {
    "1d": 2,
    "5d": 7,
    "1mo": 22,
    "3mo": 66,
    "6mo": 130,
    "1y": 260,
    "2y": 520,
    "5y": 1300,
    "max": 5000,
}


def fetch(capability: Capability, symbol: str, params: dict[str, Any]) -> Any:
    if capability not in CAPABILITIES:
        raise CapabilityUnsupportedError(NAME, capability.value)
    key = _token()
    symbol = normalise_symbol(symbol)

    if capability is Capability.QUOTE:
        payload = http.get_json(
            NAME, f"{BASE_URL}/quote", {"symbol": symbol, "apikey": key}
        )
    else:
        period = params.get("period", "1mo")
        payload = http.get_json(
            NAME,
            f"{BASE_URL}/time_series",
            {
                "symbol": symbol,
                "interval": "1day",
                "outputsize": OUTPUT_SIZE.get(period, 66),
                "apikey": key,
            },
        )
    _raise_if_error(payload)
    return payload


def parse(
    capability: Capability, payload: Any, symbol: str, params: dict[str, Any]
) -> Any:
    if capability is Capability.QUOTE:
        return _parse_quote(payload, symbol)
    if capability is Capability.HISTORY:
        return _parse_history(payload)
    return None


def _token() -> str:
    key = config.api_key(NAME)
    if not key:
        raise AuthError(NAME, "clé absente")
    return key


def _raise_if_error(payload: Any) -> None:
    if not isinstance(payload, dict) or payload.get("status") != "error":
        return
    message = str(payload.get("message") or "erreur Twelve Data")
    code = payload.get("code")
    if code == 429:
        raise RateLimitedError(NAME, message)
    elif code in (401, 403):
        raise AuthError(NAME, message)
    elif code == 404:
        raise SymbolNotFoundError(NAME, message)
    elif code == 402 or "quota" in message.lower() or "limit" in message.lower():
        raise QuotaExceededError(NAME, message)
    else:
        raise ProviderUnavailableError(NAME, message)


def _parse_quote(payload: Any, symbol: str) -> Quote | None:
    if not isinstance(payload, dict):
        return None
    price = finite_float(payload.get("close"))
    if not price or price <= 0:
        return None
    return Quote(
        symbol=normalise_symbol(symbol),
        price=price,
        previous_close=finite_float(payload.get("previous_close")),
        currency=clean_text(payload.get("currency")),
        name=clean_text(payload.get("name")),
    )


def _parse_history(payload: Any) -> pd.DataFrame:
    values = payload.get("values") if isinstance(payload, dict) else None
    if not isinstance(values, list) or not values:
        return pd.DataFrame()

    rows = []
    for item in values:
        if not isinstance(item, dict):
            continue
        moment = item.get("datetime")
        if not isinstance(moment, str):
            continue
        rows.append(
            {
                "Date": moment,
                "Open": finite_float(item.get("open")),
                "High": finite_float(item.get("high")),
                "Low": finite_float(item.get("low")),
                "Close": finite_float(item.get("close")),
                "Volume": finite_float(item.get("volume")),
            }
        )
    if not rows:
        return pd.DataFrame()

    frame = pd.DataFrame(rows)
    frame["Date"] = pd.to_datetime(frame["Date"], errors="coerce")
    frame = frame.dropna(subset=["Date", "Close"]).sort_values("Date")
    return frame.set_index("Date")
