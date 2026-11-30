"""Registre des portefeuilles : session Streamlit, migration et opérations.

La logique métier reste dans :mod:`portfolio`, la persistance dans :mod:`db`.
Ce module fait le pont et garde une compatibilité avec l'ancien fichier JSON.
"""

from __future__ import annotations

import math
import re
import shutil
from collections.abc import Iterable
from datetime import datetime

import streamlit as st

from market_screener import db
from market_screener import portfolio as pf
from market_screener.portfolio import PortfolioSummary

DEFAULT_ID = "principal"
DEFAULT_NAME = "PEA principal"
ACTIVE_KEY = "active_portfolio_id"


def _holdings_dicts(holdings: Iterable[pf.Holding]) -> list[dict]:
    return [
        {
            "name": h.name,
            "quantity": h.quantity,
            "isin": h.isin,
            "symbol": h.symbol,
            "unit_cost": h.unit_cost,
            "cost_at": h.cost_at,
            "domain": h.domain,
        }
        for h in holdings
    ]


def _to_portfolio(data: dict) -> pf.Portfolio:
    return pf.Portfolio(
        id=data["id"],
        name=data["name"],
        kind=pf.PortfolioKind(data["kind"]),
        holdings=tuple(pf.Holding(**h) for h in data["holdings"]),
        budget=data["budget"],
        cash=data.get("cash", 0.0),
        seed=data["seed"],
        is_default=bool(data["is_default"]),
        created_at=data["created_at"],
        updated_at=data["updated_at"],
    )


def ensure_portfolios() -> None:
    """Crée le portefeuille initial et migre l'ancien JSON, une seule fois."""
    if db.portfolio_list():
        return
    legacy = pf.load_saved()
    db.portfolio_create(
        DEFAULT_ID,
        DEFAULT_NAME,
        pf.PortfolioKind.REAL.value,
        holdings=_holdings_dicts(legacy),
        is_default=True,
    )
    source = pf.DEFAULT_STORE
    backup = source.with_suffix(".json.backup")
    if source.exists() and not backup.exists():
        try:
            shutil.copy2(source, backup)
        except OSError:
            pass


def portfolios() -> list[pf.Portfolio]:
    ensure_portfolios()
    return [_to_portfolio(item) for item in db.portfolio_list()]


def get(portfolio_id: str | None) -> pf.Portfolio | None:
    if not portfolio_id:
        return None
    data = db.portfolio_get(portfolio_id)
    return _to_portfolio(data) if data else None


def default() -> pf.Portfolio | None:
    ensure_portfolios()
    data = db.portfolio_default()
    return _to_portfolio(data) if data else None


def active_id() -> str:
    """Identifiant affiché : session si valide, sinon le défaut."""
    available = {item.id for item in portfolios()}
    current = st.session_state.get(ACTIVE_KEY)
    if current in available:
        return str(current)
    preferred = default()
    return preferred.id if preferred else sorted(available)[0]


def set_active(portfolio_id: str) -> None:
    st.session_state[ACTIVE_KEY] = portfolio_id


def active() -> pf.Portfolio:
    portfolio = get(active_id())
    if portfolio is None:  # pragma: no cover - ensure_portfolios garantit l'existence
        raise RuntimeError("Aucun portefeuille actif.")
    return portfolio


def get_holdings(portfolio_id: str | None = None) -> list[pf.Holding]:
    portfolio = active() if portfolio_id is None else get(portfolio_id)
    return list(portfolio.holdings) if portfolio else []


def get_default_holdings() -> list[pf.Holding]:
    portfolio = default()
    return list(portfolio.holdings) if portfolio else []


def _slug(name: str, used: set[str]) -> str:
    base = (
        re.sub(r"[^a-z0-9]+", "-", pf.normalise_header(name)).strip("-")
        or "portefeuille"
    )
    candidate = base
    suffix = 2
    while candidate in used:
        candidate = f"{base}-{suffix}"
        suffix += 1
    return candidate


def create(
    name: str,
    kind: pf.PortfolioKind,
    *,
    budget: float | None = None,
    cash: float = 0.0,
    seed: int | None = None,
    holdings: Iterable[pf.Holding] = (),
    is_default: bool = False,
    activate: bool = True,
) -> pf.Portfolio:
    pf.check_budget(kind, budget, holdings)
    used = {item.id for item in portfolios()}
    portfolio_id = _slug(name, used)
    data = db.portfolio_create(
        portfolio_id,
        name.strip() or DEFAULT_NAME,
        kind.value,
        holdings=_holdings_dicts(holdings),
        budget=budget,
        cash=round(max(0.0, cash), 2),
        seed=seed,
        is_default=is_default,
    )
    if activate:
        set_active(portfolio_id)
    return _to_portfolio(data)


def rename(portfolio_id: str, name: str) -> None:
    if name.strip():
        db.portfolio_rename(portfolio_id, name.strip())


def set_default(portfolio_id: str) -> bool:
    ok = db.portfolio_set_default(portfolio_id)
    if ok:
        set_active(portfolio_id)
    return ok


def delete(portfolio_id: str) -> bool:
    ok = db.portfolio_delete(portfolio_id)
    if ok and st.session_state.get(ACTIVE_KEY) == portfolio_id:
        st.session_state.pop(ACTIVE_KEY, None)
    return ok


def set_budget(portfolio_id: str, budget: float | None) -> None:
    portfolio = get(portfolio_id)
    if portfolio is None:
        return
    pf.check_budget(portfolio.kind, budget, portfolio.holdings)
    db.portfolio_set_budget(portfolio_id, budget)


def set_cash(portfolio_id: str, cash: float) -> None:
    """Met à jour les espèces disponibles, en euros (montant positif)."""
    if not math.isfinite(cash) or cash < 0:
        raise ValueError("Les espèces disponibles doivent être un montant positif.")
    db.portfolio_set_cash(portfolio_id, round(cash, 2))


def set_seed(portfolio_id: str, seed: int | None) -> None:
    db.portfolio_set_seed(portfolio_id, seed)


def save_holdings(portfolio_id: str, holdings: Iterable[pf.Holding]) -> None:
    portfolio = get(portfolio_id)
    if portfolio is None:
        return
    rows = list(holdings)
    pf.check_budget(portfolio.kind, portfolio.budget, rows)
    db.portfolio_set_holdings(portfolio_id, _holdings_dicts(rows))


def add_holding(portfolio_id: str, holding: pf.Holding) -> None:
    portfolio = get(portfolio_id)
    if portfolio is None:
        return
    merged = pf.merge_holding(portfolio.holdings, holding)
    save_holdings(portfolio_id, merged)


def update_holding(portfolio_id: str, key: str, **changes) -> None:
    portfolio = get(portfolio_id)
    if portfolio is None:
        return
    updated = tuple(
        pf.replace(holding, **changes) if pf.holding_key(holding) == key else holding
        for holding in portfolio.holdings
    )
    save_holdings(portfolio_id, updated)


def remove_holding(portfolio_id: str, key: str) -> None:
    portfolio = get(portfolio_id)
    if portfolio is None:
        return
    save_holdings(
        portfolio_id,
        [h for h in portfolio.holdings if pf.holding_key(h) != key],
    )


def snapshot_due(portfolio_id: str) -> bool:
    day = datetime.now().date().isoformat()
    return db.state_get(f"portfolio.snapshot.{portfolio_id}.{day}") is None


def maybe_snapshot(
    portfolio_id: str, summary: PortfolioSummary, *, now: datetime | None = None
) -> bool:
    """Figé quotidien, au plus une fois par jour et par portefeuille."""
    moment = now or datetime.now().astimezone()
    day = moment.date().isoformat()
    state_key = f"portfolio.snapshot.{portfolio_id}.{day}"
    if db.state_get(state_key):
        return False
    invested = pf.invested_amount(get_holdings(portfolio_id))
    created = db.portfolio_snapshot(
        portfolio_id,
        total_value=summary.total_value,
        invested=invested,
        gain=summary.gain,
        gain_percent=summary.gain_percent,
        holdings_count=summary.holdings_count,
        day=day,
        now=moment,
    )
    db.state_set(state_key, "1")
    return created
