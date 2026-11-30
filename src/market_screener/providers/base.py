"""Contrat commun aux fournisseurs de données de marché."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Generic, TypeVar

T = TypeVar("T")


class Capability(str, Enum):
    """Capacités qu'un fournisseur peut ou non assurer."""

    QUOTE = "quote"
    HISTORY = "history"
    FUNDAMENTALS = "fundamentals"
    NEWS = "news"
    SEARCH = "search"
    FX = "fx"


class ProviderError(Exception):
    """Erreur d'un fournisseur, toujours récupérable par la chaîne de secours."""

    def __init__(self, provider: str, message: str = "") -> None:
        self.provider = provider
        self.message = message or "erreur inconnue"
        super().__init__(f"{provider} : {self.message}")


class ProviderUnavailableError(ProviderError):
    """Panne, timeout ou réponse illisible : on essaie le fournisseur suivant."""


class RateLimitedError(ProviderError):
    """Trop de requêtes (HTTP 429) : backoff, puis fournisseur suivant."""


class AuthError(ProviderError):
    """Clé absente ou refusée (401/403) : fournisseur désactivé pour la session."""


class QuotaExceededError(ProviderError):
    """Quota ou crédits épuisés (402, ou message explicite) : pause prolongée."""


class CapabilityUnsupportedError(ProviderError):
    """Le fournisseur ne sait pas répondre à cette capacité."""


class SymbolNotFoundError(ProviderError):
    """Ticker inconnu : erreur terminale, inutile d'interroger les autres."""


class AllProvidersFailedError(ProviderError):
    """Tous les fournisseurs de la chaîne ont échoué."""

    def __init__(self, capability: Capability, errors: list[ProviderError]) -> None:
        self.capability = capability
        self.errors = errors
        details = " ; ".join(str(error) for error in errors) or "aucun fournisseur"
        super().__init__("chaîne", f"{capability.value} indisponible ({details})")


@dataclass(frozen=True)
class Sourced(Generic[T]):
    """Valeur accompagnée de sa provenance, pour l'afficher dans l'interface."""

    value: T
    source: str
    fetched_at: datetime
    stale: bool = False

    @property
    def label(self) -> str:
        """Libellé lisible : ``"yfinance + finnhub"``, ``"cache (périmée)"``..."""
        label = self.source.replace("+", " + ")
        if self.stale:
            label = f"{label} (périmée)"
        return label
