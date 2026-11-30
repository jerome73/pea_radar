"""Chaîne de fournisseurs : ordre de secours, cache, budget et santé.

Principes :

- ``yfinance`` est toujours essayé en premier et ne coûte rien ;
- un fournisseur payant n'est appelé qu'en cas d'échec du précédent, au plus
  une fois par TTL et par valeur (cours, ticker, période) ;
- le budget journalier est vérifié avant chaque appel payant ;
- une panne ne remonte jamais telle quelle : on sert la dernière valeur connue.
"""

from __future__ import annotations

import importlib
import json
import re
from datetime import datetime, timedelta, timezone
from typing import Any

from .. import db
from . import config
from .base import (
    AllProvidersFailedError,
    AuthError,
    Capability,
    CapabilityUnsupportedError,
    ProviderError,
    ProviderUnavailableError,
    QuotaExceededError,
    RateLimitedError,
    Sourced,
    SymbolNotFoundError,
)
from .types import FUNDAMENTAL_KEYS

CHAINS: dict[Capability, tuple[str, ...]] = {
    Capability.QUOTE: ("yfinance", "finnhub", "twelvedata"),
    Capability.HISTORY: ("yfinance", "twelvedata"),
    Capability.FUNDAMENTALS: ("yfinance", "finnhub"),
    Capability.NEWS: ("yfinance", "finnhub", "googlenews"),
    Capability.SEARCH: ("yfinance", "finnhub"),
    Capability.FX: ("yfinance", "frankfurter"),
}

PROVIDERS = ("yfinance", "finnhub", "twelvedata", "frankfurter", "googlenews")

# Fournisseurs gratuits : ni clé, ni budget.
FREE_PROVIDERS = frozenset({"yfinance", "frankfurter", "googlenews"})

# Durée de validité d'une réponse payante : au-delà, on réinterroge.
CACHE_TTL = {
    Capability.QUOTE: 15 * 60,
    Capability.HISTORY: 24 * 3600,
    Capability.FUNDAMENTALS: 7 * 24 * 3600,
    Capability.NEWS: 6 * 3600,
    Capability.SEARCH: 7 * 24 * 3600,
    Capability.FX: 24 * 3600,
}

# Plafonds journaliers des offres gratuites (ordres de grandeur).
DAILY_LIMITS = {"finnhub": 800, "twelvedata": 700}

# Part du quota réservée aux actions explicites de l'utilisateur.
RESERVE_RATIO = 0.15

# Clés que Finnhub peut compléter quand yfinance en manque.
_FINNHUB_KEYS = frozenset(
    {
        "earningsQuarterlyGrowth",
        "earningsGrowth",
        "revenueGrowth",
        "returnOnEquity",
        "profitMargins",
        "debtToEquity",
        "currentRatio",
        "freeCashflow",
        "forwardPE",
    }
)

_modules: dict[str, Any] = {}
_manual_until: datetime | None = None


# --- Configuration ------------------------------------------------------------


def configure(secrets: dict[str, str] | None = None) -> None:
    """Charge les clés depuis ``st.secrets`` et l'environnement."""
    config.configure_from_environment(secrets)


def reset() -> None:
    """Réinitialise l'état mémoire (tests)."""
    global _manual_until
    _manual_until = None
    _modules.clear()
    config.reset()


def invalidate() -> None:
    """Vide le cache persistant : le prochain rendu réinterroge les sources."""
    global _manual_until
    db.cache_clear()
    _manual_until = datetime.now(timezone.utc) + timedelta(seconds=30)


def _is_manual() -> bool:
    return bool(_manual_until and datetime.now(timezone.utc) <= _manual_until)


def _module(name: str) -> Any:
    module = _modules.get(name)
    if module is None:
        module = importlib.import_module(f".{name}", __package__)
        _modules[name] = module
    return module


def _usable(name: str) -> bool:
    if name in FREE_PROVIDERS:
        return True
    return config.is_configured(name)


def _budget_available(name: str) -> bool:
    limit = DAILY_LIMITS.get(name)
    if not limit:
        return True
    used = db.budget_count(name)
    ceiling = limit if _is_manual() else int(limit * (1 - RESERVE_RATIO))
    return used < ceiling


# --- Cache --------------------------------------------------------------------


def _cache_key(
    provider: str, capability: Capability, symbol: str, params: dict[str, Any]
) -> str:
    suffix = json.dumps(params, sort_keys=True, ensure_ascii=False, default=str)
    return f"{provider}|{capability.value}|{symbol.upper()}|{suffix}"


def _parse(
    provider: str,
    capability: Capability,
    payload: Any,
    symbol: str,
    params: dict[str, Any],
) -> Any:
    return _module(provider).parse(capability, payload, symbol, params)


# --- Appels -------------------------------------------------------------------


def _call(
    provider: str,
    capability: Capability,
    symbol: str,
    params: dict[str, Any],
) -> Any:
    """Appelle un fournisseur, gère budget, cache et santé, et normalise."""
    module = _module(provider)
    cacheable = bool(getattr(module, "CACHEABLE", False))
    key = _cache_key(provider, capability, symbol, params)

    if provider not in FREE_PROVIDERS:
        if db.is_disabled(provider):
            raise ProviderUnavailableError(
                provider, "fournisseur temporairement désactivé"
            )
        if not _budget_available(provider):
            raise QuotaExceededError(provider, "plafond journalier atteint")
        if db.attempt_recent(key, CACHE_TTL[capability]):
            raise RateLimitedError(provider, "déjà tenté récemment")
        db.attempt_mark(key)
        db.budget_increment(provider)

    payload = module.fetch(capability, symbol, params)
    value = _parse(provider, capability, payload, symbol, params)

    if cacheable and value is not None:
        db.cache_set(
            key,
            provider=provider,
            capability=capability.value,
            symbol=symbol.upper(),
            payload=payload,
            ttl_seconds=CACHE_TTL[capability],
        )
    db.health_set_success(provider)
    if value is None:
        raise SymbolNotFoundError(provider, f"aucune donnée pour {symbol}")
    return value


def fetch(
    capability: Capability,
    symbol: str,
    params: dict[str, Any] | None = None,
    *,
    force: bool = False,
) -> Sourced[Any]:
    """Renvoie la valeur et sa source, en parcourant la chaîne de secours.

    Raises:
        AllProvidersFailedError: aucun fournisseur n'a répondu et aucun cache périmé
            n'est disponible.
    """
    params = params or {}
    errors: list[ProviderError] = []
    source = ""
    complement = ""

    for provider in CHAINS[capability]:
        if not _usable(provider):
            continue
        key = _cache_key(provider, capability, symbol, params)
        if getattr(_module(provider), "CACHEABLE", False) and not force:
            hit = db.cache_get(key)
            if hit is not None:
                payload, fetched_at = hit
                try:
                    value = _parse(provider, capability, payload, symbol, params)
                except ProviderError:
                    value = None
                if value is not None:
                    return Sourced(value, provider, fetched_at)

        try:
            value = _call(provider, capability, symbol, params)
        except SymbolNotFoundError as exc:
            # Ticker inconnu : terminal, inutile d'interroger les suivants.
            _record_failure(provider, exc, disabled_seconds=0)
            return Sourced(None, provider, datetime.now(timezone.utc))
        except AuthError as exc:
            _record_failure(provider, exc, disabled_seconds=3600)
            errors.append(exc)
            continue
        except QuotaExceededError as exc:
            _record_failure(provider, exc, disabled_seconds=6 * 3600)
            errors.append(exc)
            continue
        except RateLimitedError as exc:
            _record_failure(provider, exc, disabled_seconds=300)
            errors.append(exc)
            continue
        except CapabilityUnsupportedError as exc:
            errors.append(exc)
            continue
        except ProviderError as exc:
            _record_failure(provider, exc, disabled_seconds=60)
            errors.append(exc)
            continue
        except Exception as exc:  # yfinance lève des exceptions variées
            wrapped = ProviderUnavailableError(provider, str(exc) or type(exc).__name__)
            _record_failure(provider, wrapped, disabled_seconds=60)
            errors.append(wrapped)
            continue

        source = provider
        if capability is Capability.FUNDAMENTALS and isinstance(value, dict):
            value, complement = _fill_fundamentals(symbol, value)
        now = datetime.now(timezone.utc)
        label = f"{source}+{complement}" if complement else source
        return Sourced(value, label, now)

    stale = _stale_fallback(capability, symbol, params)
    if stale is not None:
        return stale
    raise AllProvidersFailedError(capability, errors)


def fetch_all(
    capability: Capability,
    symbol: str,
    params: dict[str, Any] | None = None,
    *,
    force: bool = False,
) -> Sourced[list[Any]]:
    """Interroge TOUTES les sources utilisables et fusionne leurs résultats.

    Contrairement à :func:`fetch` (secours en cascade), aucune source répondante
    n'est laissée de côté : c'est utile aux alertes, où la réactivité prime sur
    l'économie de requêtes. Une source en échec n'empêche pas les autres.
    """
    params = params or {}
    values: list[Any] = []
    sources: list[str] = []
    stamps: list[datetime] = []

    for provider in CHAINS[capability]:
        if not _usable(provider):
            continue
        key = _cache_key(provider, capability, symbol, params)
        if getattr(_module(provider), "CACHEABLE", False) and not force:
            hit = db.cache_get(key)
            if hit is not None:
                payload, fetched_at = hit
                try:
                    cached = _parse(provider, capability, payload, symbol, params)
                except ProviderError:
                    cached = None
                if isinstance(cached, list) and cached:
                    values.extend(cached)
                    sources.append(provider)
                    stamps.append(fetched_at)
                    continue

        try:
            value = _call(provider, capability, symbol, params)
        except SymbolNotFoundError:
            continue
        except AuthError as exc:
            _record_failure(provider, exc, disabled_seconds=3600)
        except QuotaExceededError as exc:
            _record_failure(provider, exc, disabled_seconds=6 * 3600)
        except RateLimitedError as exc:
            _record_failure(provider, exc, disabled_seconds=300)
        except ProviderError as exc:
            _record_failure(provider, exc, disabled_seconds=60)
        except Exception as exc:  # noqa: BLE001 - yfinance lève des exceptions variées
            wrapped = ProviderUnavailableError(provider, str(exc) or type(exc).__name__)
            _record_failure(provider, wrapped, disabled_seconds=60)
        else:
            if isinstance(value, list) and value:
                values.extend(value)
                sources.append(provider)
                stamps.append(datetime.now(timezone.utc))

    if not sources:
        return Sourced([], "indisponible", datetime.now(timezone.utc))
    return Sourced(_merge(values), " + ".join(sources), max(stamps))


def _merge(values: list[Any]) -> list[Any]:
    """Déduplique par titre normalisé : une news vue par 2 sources compte une fois."""
    merged: list[Any] = []
    seen: set[str] = set()
    for item in values:
        key = _dedupe_key(item)
        if key in seen:
            continue
        seen.add(key)
        merged.append(item)
    return merged


def _dedupe_key(item: Any) -> str:
    """Clé de déduplication, stable et sans ponctuation."""
    title = getattr(item, "title", None)
    if isinstance(title, str):
        return re.sub(r"[^a-z0-9]+", "", title.casefold())
    return str(item)


def _record_failure(
    provider: str, error: ProviderError, *, disabled_seconds: int
) -> None:
    db.health_set_error(provider, str(error), disabled_seconds=disabled_seconds)


def _stale_fallback(
    capability: Capability, symbol: str, params: dict[str, Any]
) -> Sourced[Any] | None:
    """Dernière valeur connue, même expirée, pour ne jamais bloquer l'interface."""
    for provider in CHAINS[capability]:
        if not getattr(_module(provider), "CACHEABLE", False):
            continue
        key = _cache_key(provider, capability, symbol, params)
        entry = db.cache_get_stale(key)
        if entry is None:
            continue
        payload, fetched_at = entry
        try:
            value = _parse(provider, capability, payload, symbol, params)
        except ProviderError:
            continue
        return Sourced(value, provider, fetched_at, stale=True)
    return None


def _fill_fundamentals(
    symbol: str, values: dict[str, float]
) -> tuple[dict[str, float], str]:
    """Complète les ratios manquants avec Finnhub (une requête par ticker)."""
    missing = [key for key in FUNDAMENTAL_KEYS if key not in values]
    if not any(key in _FINNHUB_KEYS for key in missing):
        return values, ""
    provider = "finnhub"
    if not _usable(provider) or db.is_disabled(provider):
        return values, ""
    params = {"metric": "all", "role": "complement"}
    key = _cache_key(provider, Capability.FUNDAMENTALS, symbol, params)
    try:
        hit = db.cache_get(key)
        if hit is not None:
            payload, _ = hit
            extra = _parse(provider, Capability.FUNDAMENTALS, payload, symbol, params)
        else:
            if not _budget_available(provider):
                return values, ""
            payload = _module(provider).fetch(
                Capability.FUNDAMENTALS, symbol, {"metric": "all"}
            )
            extra = _parse(provider, Capability.FUNDAMENTALS, payload, symbol, params)
            db.budget_increment(provider)
            db.attempt_mark(key)
            db.cache_set(
                key,
                provider=provider,
                capability=Capability.FUNDAMENTALS.value,
                symbol=symbol.upper(),
                payload=payload,
                ttl_seconds=CACHE_TTL[Capability.FUNDAMENTALS],
            )
    except (ProviderError, Exception):
        return values, ""
    if not isinstance(extra, dict):
        return values, ""
    merged = dict(extra)
    merged.update(values)  # yfinance reste prioritaire
    return merged, provider if merged != values else ""


# --- État pour l'interface ----------------------------------------------------


def status() -> dict[str, dict[str, Any]]:
    """État de chaque fournisseur, sans jamais exposer de clé."""
    report: dict[str, dict[str, Any]] = {}
    for name in PROVIDERS:
        health = db.health_get(name)
        limit = DAILY_LIMITS.get(name)
        report[name] = {
            "configured": name in FREE_PROVIDERS or config.is_configured(name),
            "free": name in FREE_PROVIDERS,
            "disabled_until": health.get("disabled_until"),
            "last_error": health.get("last_error"),
            "last_success": health.get("last_success"),
            "used": db.budget_count(name) if limit else None,
            "limit": limit,
        }
    return report


def test_provider(provider: str, symbol: str = "AI.PA") -> tuple[bool, str]:
    """Test manuel d'un fournisseur (seul appel réel déclenché depuis l'UI)."""
    try:
        value = _call(provider, Capability.QUOTE, symbol, {})
    except Exception as exc:  # noqa: BLE001 - message destiné à l'utilisateur
        return False, str(exc)
    if value is None:
        return False, "aucun cours renvoyé"
    return True, f"cours {value.price:.2f} {value.currency or ''}".strip()
