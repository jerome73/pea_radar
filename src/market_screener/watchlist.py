"""Liste de suivi des tickers.

La liste est sérialisée dans l'URL (``?suivis=AAPL,MC.PA``) : elle survit au
rechargement de la page, peut être mise en favori ou partagée, et ne nécessite
aucun stockage côté serveur. Module pur : aucune dépendance à Streamlit.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

QUERY_PARAM = "suivis"
MAX_WATCHLIST = 20
_SEPARATOR = ","
_SYMBOL = re.compile(r"^[A-Z0-9.\-=^]{1,20}$")


def normalise_symbol(symbol: str) -> str | None:
    """Ticker en majuscules, ou ``None`` s'il contient des caractères invalides."""
    candidate = symbol.strip().upper()
    return candidate if _SYMBOL.match(candidate) else None


def parse_watchlist(raw: str | None) -> list[str]:
    """Lit la valeur du paramètre d'URL : ordre conservé, doublons et invalides
    ignorés, au plus ``MAX_WATCHLIST`` tickers."""
    symbols: list[str] = []
    for part in (raw or "").split(_SEPARATOR):
        symbol = normalise_symbol(part)
        if symbol and symbol not in symbols:
            symbols.append(symbol)
    return symbols[:MAX_WATCHLIST]


def serialize_watchlist(symbols: Iterable[str]) -> str:
    return _SEPARATOR.join(symbols)


def set_followed(symbols: list[str], symbol: str, follow: bool) -> list[str]:
    """Renvoie une nouvelle liste où ``symbol`` est suivi (ajouté en fin) ou non."""
    target = normalise_symbol(symbol)
    remaining = [s for s in symbols if s != target]
    if follow and target and len(remaining) < MAX_WATCHLIST:
        remaining.append(target)
    return remaining
