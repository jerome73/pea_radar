"""État persistant local : cache des fournisseurs, budget et santé.

Base SQLite unique (``state.db`` dans le dossier de données, voir
:mod:`market_screener.paths`), partagée avec les futurs historiques de
scores et alertes. Aucune donnée sensible n'y est stockée : ni clé d'API,
ni identifiant de compte.
"""

from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from market_screener.paths import data_dir

DEFAULT_PATH = data_dir() / "state.db"
ENV_PATH = "MARKET_SCREENER_DB"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS data_cache (
    key TEXT PRIMARY KEY,
    provider TEXT NOT NULL,
    capability TEXT NOT NULL,
    symbol TEXT NOT NULL,
    payload TEXT NOT NULL,
    fetched_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS provider_budget (
    day TEXT NOT NULL,
    provider TEXT NOT NULL,
    requests INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (day, provider)
);
CREATE TABLE IF NOT EXISTS provider_health (
    provider TEXT PRIMARY KEY,
    disabled_until TEXT,
    last_error TEXT,
    last_success TEXT
);
CREATE TABLE IF NOT EXISTS provider_attempts (
    key TEXT PRIMARY KEY,
    attempted_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS app_state (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS news_alerts (
    key TEXT PRIMARY KEY,
    symbol TEXT NOT NULL,
    name TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL,
    url TEXT,
    publisher TEXT,
    published_at TEXT,
    severity TEXT NOT NULL,
    keywords TEXT NOT NULL DEFAULT '[]',
    source TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    read_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_news_alerts_read ON news_alerts(read_at);
CREATE TABLE IF NOT EXISTS portfolios (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    kind TEXT NOT NULL,
    budget REAL,
    cash REAL NOT NULL DEFAULT 0,
    seed INTEGER,
    is_default INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS portfolio_holdings (
    portfolio_id TEXT NOT NULL,
    key TEXT NOT NULL,
    symbol TEXT,
    name TEXT NOT NULL,
    isin TEXT,
    quantity REAL NOT NULL,
    unit_cost REAL,
    cost_at TEXT,
    domain TEXT,
    position INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (portfolio_id, key)
);
CREATE TABLE IF NOT EXISTS portfolio_snapshots (
    portfolio_id TEXT NOT NULL,
    day TEXT NOT NULL,
    created_at TEXT NOT NULL,
    total_value REAL,
    invested REAL,
    gain REAL,
    gain_percent REAL,
    holdings_count INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (portfolio_id, day)
);
"""

_initialised: set[str] = set()


def db_path() -> Path:
    """Chemin de la base : surchargeable par ``MARKET_SCREENER_DB`` (tests)."""
    override = os.environ.get(ENV_PATH)
    return Path(override).expanduser() if override else DEFAULT_PATH


def connect() -> sqlite3.Connection:
    path = db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(str(path), timeout=5)
    connection.row_factory = sqlite3.Row
    key = str(path)
    if key not in _initialised:
        connection.executescript(_SCHEMA)
        columns = {
            row["name"] for row in connection.execute("PRAGMA table_info(portfolios)")
        }
        if "cash" not in columns:
            connection.execute(
                "ALTER TABLE portfolios ADD COLUMN cash REAL NOT NULL DEFAULT 0"
            )
        holding_columns = {
            row["name"]
            for row in connection.execute("PRAGMA table_info(portfolio_holdings)")
        }
        if "domain" not in holding_columns:
            connection.execute("ALTER TABLE portfolio_holdings ADD COLUMN domain TEXT")
        connection.commit()
        _initialised.add(key)
    return connection


@contextmanager
def _connection():
    """Connexion courte, commitée puis fermée (fragments Streamlit multithread)."""
    connection = connect()
    try:
        yield connection
        connection.commit()
    finally:
        connection.close()


def reset_cache_state() -> None:
    """Réinitialise le drapeau d'initialisation (tests avec une base temporaire)."""
    _initialised.clear()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).isoformat()


def _parse(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


# --- Cache des réponses -------------------------------------------------------


def cache_get(key: str, *, now: datetime | None = None) -> tuple[Any, datetime] | None:
    """Charge une entrée encore valide ; ``None`` si absente ou expirée."""
    with _connection() as connection:
        row = connection.execute(
            "SELECT payload, fetched_at, expires_at FROM data_cache WHERE key = ?",
            (key,),
        ).fetchone()
    if row is None:
        return None
    expires_at = _parse(row["expires_at"])
    if expires_at is None or expires_at <= (now or _now()):
        return None
    fetched_at = _parse(row["fetched_at"]) or _now()
    try:
        return json.loads(row["payload"]), fetched_at
    except ValueError:
        return None


def cache_get_stale(key: str) -> tuple[Any, datetime] | None:
    """Charge une entrée même expirée (dernière valeur connue)."""
    with _connection() as connection:
        row = connection.execute(
            "SELECT payload, fetched_at FROM data_cache WHERE key = ?",
            (key,),
        ).fetchone()
    if row is None:
        return None
    try:
        payload = json.loads(row["payload"])
    except ValueError:
        return None
    return payload, _parse(row["fetched_at"]) or _now()


def cache_set(
    key: str,
    *,
    provider: str,
    capability: str,
    symbol: str,
    payload: Any,
    ttl_seconds: int,
) -> None:
    try:
        encoded = json.dumps(payload, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return
    now = _now()
    with _connection() as connection:
        connection.execute(
            "INSERT OR REPLACE INTO data_cache "
            "(key, provider, capability, symbol, payload, fetched_at, expires_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                key,
                provider,
                capability,
                symbol,
                encoded,
                _iso(now),
                _iso(now + timedelta(seconds=max(ttl_seconds, 0))),
            ),
        )
        connection.commit()


def cache_clear() -> None:
    """Vide le cache et les tentatives (le budget n'est jamais remis à zéro)."""
    with _connection() as connection:
        connection.execute("DELETE FROM data_cache")
        connection.execute("DELETE FROM provider_attempts")
        connection.commit()


def cache_count() -> int:
    with _connection() as connection:
        row = connection.execute("SELECT COUNT(*) AS total FROM data_cache").fetchone()
    return int(row["total"]) if row else 0


def cache_purge_expired() -> None:
    with _connection() as connection:
        connection.execute(
            "DELETE FROM data_cache WHERE expires_at <= ?", (_iso(_now()),)
        )
        connection.commit()


# --- Budget journalier --------------------------------------------------------


def budget_count(provider: str, *, day: date | None = None) -> int:
    current = (day or _now().date()).isoformat()
    with _connection() as connection:
        row = connection.execute(
            "SELECT requests FROM provider_budget WHERE day = ? AND provider = ?",
            (current, provider),
        ).fetchone()
    return int(row["requests"]) if row else 0


def budget_increment(provider: str) -> int:
    current = _now().date().isoformat()
    with _connection() as connection:
        connection.execute(
            "INSERT INTO provider_budget (day, provider, requests) VALUES (?, ?, 1) "
            "ON CONFLICT(day, provider) DO UPDATE SET requests = requests + 1",
            (current, provider),
        )
        connection.commit()
        row = connection.execute(
            "SELECT requests FROM provider_budget WHERE day = ? AND provider = ?",
            (current, provider),
        ).fetchone()
    return int(row["requests"]) if row else 1


def budget_report(providers: dict[str, int]) -> dict[str, dict[str, int]]:
    """Consommation du jour et plafond, par fournisseur."""
    return {
        provider: {"used": budget_count(provider), "limit": limit}
        for provider, limit in providers.items()
    }


# --- Santé des fournisseurs ---------------------------------------------------


def health_get(provider: str) -> dict[str, Any]:
    with _connection() as connection:
        row = connection.execute(
            "SELECT disabled_until, last_error, last_success "
            "FROM provider_health WHERE provider = ?",
            (provider,),
        ).fetchone()
    if row is None:
        return {}
    return {
        "disabled_until": _parse(row["disabled_until"]),
        "last_error": row["last_error"],
        "last_success": _parse(row["last_success"]),
    }


def health_set_error(provider: str, message: str, *, disabled_seconds: int = 0) -> None:
    disabled_until = (
        _now() + timedelta(seconds=disabled_seconds) if disabled_seconds else None
    )
    with _connection() as connection:
        connection.execute(
            "INSERT INTO provider_health (provider, disabled_until, last_error) "
            "VALUES (?, ?, ?) "
            "ON CONFLICT(provider) DO UPDATE SET "
            "disabled_until = excluded.disabled_until, "
            "last_error = excluded.last_error",
            (provider, _iso(disabled_until) if disabled_until else None, message[:300]),
        )
        connection.commit()


def health_set_success(provider: str) -> None:
    with _connection() as connection:
        connection.execute(
            "INSERT INTO provider_health "
            "(provider, disabled_until, last_error, last_success) "
            "VALUES (?, NULL, NULL, ?) "
            "ON CONFLICT(provider) DO UPDATE SET "
            "disabled_until = NULL, last_error = NULL, "
            "last_success = excluded.last_success",
            (provider, _iso(_now())),
        )
        connection.commit()


def is_disabled(provider: str) -> bool:
    health = health_get(provider)
    until = health.get("disabled_until")
    return bool(until and until > _now())


# --- Tentatives payantes ------------------------------------------------------


def attempt_recent(key: str, ttl_seconds: int) -> bool:
    """Vrai si une tentative a déjà eu lieu pour cette clé dans le TTL."""
    with _connection() as connection:
        row = connection.execute(
            "SELECT attempted_at FROM provider_attempts WHERE key = ?", (key,)
        ).fetchone()
    if row is None:
        return False
    attempted = _parse(row["attempted_at"])
    return bool(attempted and _now() - attempted < timedelta(seconds=ttl_seconds))


def attempt_mark(key: str) -> None:
    with _connection() as connection:
        connection.execute(
            "INSERT OR REPLACE INTO provider_attempts (key, attempted_at) "
            "VALUES (?, ?)",
            (key, _iso(_now())),
        )
        connection.commit()


# --- État applicatif -----------------------------------------------------------


def state_get(key: str) -> str | None:
    """Lit une valeur de l'état applicatif (ex. ``alerts.last_scan``)."""
    with _connection() as connection:
        row = connection.execute(
            "SELECT value FROM app_state WHERE key = ?", (key,)
        ).fetchone()
    return str(row["value"]) if row else None


def state_set(key: str, value: str) -> None:
    """Écrit une valeur de l'état applicatif, sans toucher au cache des sources."""
    with _connection() as connection:
        connection.execute(
            "INSERT INTO app_state (key, value, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value, "
            "updated_at = excluded.updated_at",
            (key, str(value), _iso(_now())),
        )
        connection.commit()


# --- Alertes actualités -------------------------------------------------------


def alert_insert(
    key: str,
    *,
    symbol: str,
    name: str,
    title: str,
    url: str | None,
    publisher: str | None,
    published_at: datetime | None,
    severity: str,
    keywords: list[str],
    source: str,
    created_at: datetime | None = None,
) -> bool:
    """Insère une alerte ; ``False`` si elle existait déjà (dédupe multi-sources)."""
    with _connection() as connection:
        cursor = connection.execute(
            "INSERT OR IGNORE INTO news_alerts "
            "(key, symbol, name, title, url, publisher, published_at, severity, "
            "keywords, source, created_at, read_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)",
            (
                key,
                symbol.strip().upper(),
                name or "",
                title,
                url,
                publisher,
                _iso(published_at) if published_at else None,
                severity,
                json.dumps(list(keywords), ensure_ascii=False),
                source or "",
                _iso(created_at or _now()),
            ),
        )
        connection.commit()
        return cursor.rowcount > 0


def alert_list(
    *, include_read: bool = True, limit: int | None = None
) -> list[dict[str, Any]]:
    """Alertes, non lues d'abord ; dates converties en ``datetime``."""
    sql = "SELECT * FROM news_alerts"
    if not include_read:
        sql += " WHERE read_at IS NULL"
    sql += " ORDER BY (read_at IS NULL) DESC, created_at DESC"
    if limit:
        sql += " LIMIT ?"
    with _connection() as connection:
        rows = connection.execute(sql, (limit,) if limit else ()).fetchall()
    return [_alert_row(row) for row in rows]


def _alert_row(row: sqlite3.Row) -> dict[str, Any]:
    data = dict(row)
    for field in ("published_at", "created_at", "read_at"):
        data[field] = _parse(data.get(field))
    try:
        data["keywords"] = json.loads(data.get("keywords") or "[]")
    except ValueError:
        data["keywords"] = []
    return data


def alert_unread_counts() -> dict[str, int]:
    """Nombre d'alertes non lues, par polarité (rouge / vert) et au total."""
    counts = {"negative": 0, "positive": 0, "total": 0}
    with _connection() as connection:
        rows = connection.execute(
            "SELECT severity, COUNT(*) AS total FROM news_alerts "
            "WHERE read_at IS NULL GROUP BY severity"
        ).fetchall()
    for row in rows:
        total = int(row["total"])
        severity = str(row["severity"])
        counts["total"] += total
        if severity.endswith("negative"):
            counts["negative"] += total
        elif severity.endswith("positive"):
            counts["positive"] += total
    return counts


def alert_mark_read(key: str, *, when: datetime | None = None) -> bool:
    """Marque une alerte comme lue ; ``False`` si elle était déjà lue."""
    with _connection() as connection:
        cursor = connection.execute(
            "UPDATE news_alerts SET read_at = ? WHERE key = ? AND read_at IS NULL",
            (_iso(when or _now()), key),
        )
        connection.commit()
        return cursor.rowcount > 0


def alert_mark_all_read(*, when: datetime | None = None) -> int:
    """Marque toutes les alertes non lues comme lues ; renvoie leur nombre."""
    with _connection() as connection:
        cursor = connection.execute(
            "UPDATE news_alerts SET read_at = ? WHERE read_at IS NULL",
            (_iso(when or _now()),),
        )
        connection.commit()
        return cursor.rowcount


def alert_prune(*, days: int = 30) -> int:
    """Supprime les alertes lues depuis plus de ``days`` jours (non lues gardées)."""
    cutoff = _iso(_now() - timedelta(days=days))
    with _connection() as connection:
        cursor = connection.execute(
            "DELETE FROM news_alerts WHERE read_at IS NOT NULL AND read_at < ?",
            (cutoff,),
        )
        connection.commit()
        return cursor.rowcount


# --- Portefeuilles ------------------------------------------------------------


def _holding_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "name": row["name"],
        "quantity": float(row["quantity"]),
        "isin": row["isin"],
        "symbol": row["symbol"],
        "unit_cost": row["unit_cost"],
        "cost_at": _parse(row["cost_at"]),
        "domain": row["domain"],
    }


def _portfolio_dict(row: sqlite3.Row, holdings: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "name": row["name"],
        "kind": row["kind"],
        "holdings": holdings,
        "budget": row["budget"],
        "cash": row["cash"] or 0.0,
        "seed": row["seed"],
        "is_default": bool(row["is_default"]),
        "created_at": _parse(row["created_at"]),
        "updated_at": _parse(row["updated_at"]),
    }


def _holdings_for(connection: sqlite3.Connection, portfolio_id: str) -> list[dict]:
    rows = connection.execute(
        "SELECT * FROM portfolio_holdings WHERE portfolio_id = ? "
        "ORDER BY position, name",
        (portfolio_id,),
    ).fetchall()
    return [_holding_dict(row) for row in rows]


def _write_holdings(
    connection: sqlite3.Connection, portfolio_id: str, holdings: list[dict[str, Any]]
) -> None:
    connection.execute(
        "DELETE FROM portfolio_holdings WHERE portfolio_id = ?", (portfolio_id,)
    )
    for position, holding in enumerate(holdings):
        symbol = str(holding.get("symbol") or "").strip().upper()
        name = str(holding.get("name") or "").strip()
        key = symbol or name.casefold()
        if not key:
            continue
        connection.execute(
            "INSERT INTO portfolio_holdings "
            "(portfolio_id, key, symbol, name, isin, quantity, unit_cost, "
            "cost_at, domain, position) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                portfolio_id,
                key,
                symbol or None,
                name,
                holding.get("isin") or None,
                float(holding.get("quantity") or 0),
                holding.get("unit_cost"),
                _iso(holding["cost_at"]) if holding.get("cost_at") else None,
                holding.get("domain") or None,
                position,
            ),
        )


def portfolio_list() -> list[dict[str, Any]]:
    """Tous les portefeuilles, le défaut en premier, avec leurs lignes."""
    with _connection() as connection:
        rows = connection.execute(
            "SELECT * FROM portfolios ORDER BY is_default DESC, created_at, name"
        ).fetchall()
        return [
            _portfolio_dict(row, _holdings_for(connection, row["id"])) for row in rows
        ]


def portfolio_get(portfolio_id: str) -> dict[str, Any] | None:
    with _connection() as connection:
        row = connection.execute(
            "SELECT * FROM portfolios WHERE id = ?", (portfolio_id,)
        ).fetchone()
        if row is None:
            return None
        return _portfolio_dict(row, _holdings_for(connection, portfolio_id))


def portfolio_default() -> dict[str, Any] | None:
    with _connection() as connection:
        row = connection.execute(
            "SELECT * FROM portfolios WHERE is_default = 1 LIMIT 1"
        ).fetchone()
        if row is None:
            return None
        return _portfolio_dict(row, _holdings_for(connection, row["id"]))


def portfolio_create(
    portfolio_id: str,
    name: str,
    kind: str,
    *,
    holdings: list[dict[str, Any]] | None = None,
    budget: float | None = None,
    cash: float = 0.0,
    seed: int | None = None,
    is_default: bool = False,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Crée un portefeuille ; échoue si l'identifiant existe déjà."""
    moment = now or _now()
    with _connection() as connection:
        if connection.execute(
            "SELECT 1 FROM portfolios WHERE id = ?", (portfolio_id,)
        ).fetchone():
            raise ValueError(f"Portefeuille déjà existant : {portfolio_id}")
        if is_default:
            connection.execute("UPDATE portfolios SET is_default = 0")
        connection.execute(
            "INSERT INTO portfolios "
            "(id, name, kind, budget, cash, seed, is_default, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                portfolio_id,
                name,
                kind,
                budget,
                cash,
                seed,
                int(is_default),
                _iso(moment),
                _iso(moment),
            ),
        )
        _write_holdings(connection, portfolio_id, holdings or [])
        connection.commit()
    return portfolio_get(portfolio_id)  # type: ignore[return-value]


def _touch(connection: sqlite3.Connection, portfolio_id: str, now: datetime) -> None:
    connection.execute(
        "UPDATE portfolios SET updated_at = ? WHERE id = ?",
        (_iso(now), portfolio_id),
    )


def portfolio_rename(
    portfolio_id: str, name: str, *, now: datetime | None = None
) -> None:
    with _connection() as connection:
        connection.execute(
            "UPDATE portfolios SET name = ?, updated_at = ? WHERE id = ?",
            (name, _iso(now or _now()), portfolio_id),
        )
        connection.commit()


def portfolio_set_budget(
    portfolio_id: str, budget: float | None, *, now: datetime | None = None
) -> None:
    with _connection() as connection:
        connection.execute(
            "UPDATE portfolios SET budget = ?, updated_at = ? WHERE id = ?",
            (budget, _iso(now or _now()), portfolio_id),
        )
        connection.commit()


def portfolio_set_cash(
    portfolio_id: str, cash: float, *, now: datetime | None = None
) -> None:
    with _connection() as connection:
        connection.execute(
            "UPDATE portfolios SET cash = ?, updated_at = ? WHERE id = ?",
            (cash, _iso(now or _now()), portfolio_id),
        )
        connection.commit()


def portfolio_set_seed(
    portfolio_id: str, seed: int | None, *, now: datetime | None = None
) -> None:
    with _connection() as connection:
        connection.execute(
            "UPDATE portfolios SET seed = ?, updated_at = ? WHERE id = ?",
            (seed, _iso(now or _now()), portfolio_id),
        )
        connection.commit()


def portfolio_set_holdings(
    portfolio_id: str,
    holdings: list[dict[str, Any]],
    *,
    now: datetime | None = None,
) -> None:
    moment = now or _now()
    with _connection() as connection:
        _write_holdings(connection, portfolio_id, holdings)
        _touch(connection, portfolio_id, moment)
        connection.commit()


def portfolio_set_default(portfolio_id: str, *, now: datetime | None = None) -> bool:
    """Désigne le portefeuille par défaut ; ``False`` s'il n'existe pas."""
    moment = now or _now()
    with _connection() as connection:
        if not connection.execute(
            "SELECT 1 FROM portfolios WHERE id = ?", (portfolio_id,)
        ).fetchone():
            return False
        connection.execute("UPDATE portfolios SET is_default = 0")
        connection.execute(
            "UPDATE portfolios SET is_default = 1, updated_at = ? WHERE id = ?",
            (_iso(moment), portfolio_id),
        )
        connection.commit()
        return True


def portfolio_delete(portfolio_id: str) -> bool:
    """Supprime un portefeuille, sauf s'il est par défaut."""
    with _connection() as connection:
        row = connection.execute(
            "SELECT is_default FROM portfolios WHERE id = ?", (portfolio_id,)
        ).fetchone()
        if row is None or row["is_default"]:
            return False
        connection.execute(
            "DELETE FROM portfolio_holdings WHERE portfolio_id = ?", (portfolio_id,)
        )
        connection.execute(
            "DELETE FROM portfolio_snapshots WHERE portfolio_id = ?", (portfolio_id,)
        )
        connection.execute("DELETE FROM portfolios WHERE id = ?", (portfolio_id,))
        connection.commit()
        return True


def portfolio_snapshot(
    portfolio_id: str,
    *,
    total_value: float,
    invested: float | None,
    gain: float | None,
    gain_percent: float | None,
    holdings_count: int,
    day: str | None = None,
    now: datetime | None = None,
) -> bool:
    """Figé quotidien d'un portefeuille ; ``False`` si le jour existe déjà."""
    moment = now or _now()
    with _connection() as connection:
        cursor = connection.execute(
            "INSERT OR IGNORE INTO portfolio_snapshots "
            "(portfolio_id, day, created_at, total_value, invested, gain, "
            "gain_percent, holdings_count) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                portfolio_id,
                day or moment.date().isoformat(),
                _iso(moment),
                total_value,
                invested,
                gain,
                gain_percent,
                holdings_count,
            ),
        )
        connection.commit()
        return cursor.rowcount > 0


def portfolio_snapshots(portfolio_id: str) -> list[dict[str, Any]]:
    with _connection() as connection:
        rows = connection.execute(
            "SELECT * FROM portfolio_snapshots WHERE portfolio_id = ? ORDER BY day",
            (portfolio_id,),
        ).fetchall()
    return [dict(row) for row in rows]
