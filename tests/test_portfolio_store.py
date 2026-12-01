"""Tests des portefeuilles multiples : migration, CRUD, budget et tirage."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone

import pytest
import streamlit as st

from market_screener import db
from market_screener import portfolio as pf
from market_screener import portfolio_store as store


@pytest.fixture(autouse=True)
def local_legacy(tmp_path, monkeypatch):
    """Isole l'ancien fichier JSON et la session Streamlit."""
    legacy = tmp_path / "portefeuille.json"
    monkeypatch.setattr(pf, "DEFAULT_STORE", legacy)
    st.session_state.clear()
    yield legacy


def test_invested_amount_and_budget_remaining():
    holdings = [
        pf.Holding("A", 2, symbol="A.PA", unit_cost=10),
        pf.Holding("B", 3, symbol="B.PA", unit_cost=5),
    ]

    assert pf.invested_amount(holdings) == 35
    assert pf.budget_remaining(50, 35) == 15
    assert pf.budget_remaining(None, 35) is None


def test_check_budget_rejects_overflow_only_for_random_portfolios():
    holdings = [pf.Holding("A", 10, symbol="A.PA", unit_cost=10)]

    pf.check_budget(pf.PortfolioKind.VIRTUAL, 50, holdings)
    with pytest.raises(pf.PortfolioBudgetError, match="Dépassement"):
        pf.check_budget(pf.PortfolioKind.RANDOM, 50, holdings)


def test_merge_holding_uses_weighted_cost():
    existing = pf.Holding("Air Liquide", 2, symbol="AI.PA", unit_cost=100)
    addition = pf.Holding("Air Liquide", 2, symbol="AI.PA", unit_cost=120)

    merged = pf.merge_holding([existing], addition)

    assert len(merged) == 1
    assert merged[0].quantity == 4
    assert merged[0].unit_cost == 110


def test_diff_holdings_summarises_additions_edits_and_deletions():
    before = [
        pf.Holding("Air Liquide", 2, symbol="AI.PA", unit_cost=100),
        pf.Holding("LVMH", 1, symbol="MC.PA", unit_cost=600),
    ]
    after = [
        pf.Holding("Air Liquide", 3, symbol="AI.PA", unit_cost=110),
        pf.Holding("Total", 4, symbol="TTE.PA", unit_cost=60),
    ]

    changes = pf.diff_holdings(before, after)

    assert [(change.action, change.title) for change in changes] == [
        ("modification", "Air Liquide"),
        ("addition", "Total"),
        ("suppression", "LVMH"),
    ]
    assert "quantité 2 → 3" in changes[0].detail
    assert "PRU 100.00 € → 110.00 €" in changes[0].detail
    assert changes[1].detail == "4 × 60.00 €"
    assert changes[2].detail == "ligne retirée"
    assert pf.diff_holdings(before, before) == ()


def test_diff_cash_summarises_deposit_change_and_withdrawal():
    assert pf.diff_cash(0, 250) == (
        pf.HoldingChange("addition", "Espèces disponibles", "0.00 € → 250.00 €"),
    )
    modification = pf.diff_cash(250, 400)
    assert modification[0].action == "modification"
    assert modification[0].detail == "250.00 € → 400.00 €"
    assert pf.diff_cash(400, 0)[0].action == "suppression"
    assert pf.diff_cash(250, 250) == ()


def test_cash_is_persisted_and_validated():
    store.ensure_portfolios()
    virtual = store.create(
        "Liquidités", pf.PortfolioKind.VIRTUAL, cash=120.5, activate=False
    )

    assert store.get(virtual.id).cash == 120.5
    store.set_cash(virtual.id, 300.25)
    assert store.get(virtual.id).cash == 300.25
    with pytest.raises(ValueError, match="positif"):
        store.set_cash(virtual.id, -1)
    assert store.get(virtual.id).cash == 300.25


def test_existing_database_gets_cash_column(tmp_path):
    path = db.db_path()
    connection = sqlite3.connect(path)
    connection.execute(
        "CREATE TABLE portfolios ("
        "id TEXT PRIMARY KEY, name TEXT NOT NULL, kind TEXT NOT NULL, "
        "budget REAL, seed INTEGER, is_default INTEGER NOT NULL DEFAULT 0, "
        "created_at TEXT NOT NULL, updated_at TEXT NOT NULL)"
    )
    connection.execute(
        "INSERT INTO portfolios "
        "(id, name, kind, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
        ("ancien", "Ancien", "virtuel", "2026-01-01T00:00:00Z", "2026-01-01T00:00:00Z"),
    )
    connection.commit()
    connection.close()

    assert store.get("ancien").cash == 0.0


def test_existing_holdings_get_domain_column(tmp_path):
    path = db.db_path()
    connection = sqlite3.connect(path)
    connection.execute(
        "CREATE TABLE portfolios ("
        "id TEXT PRIMARY KEY, name TEXT NOT NULL, kind TEXT NOT NULL, "
        "budget REAL, seed INTEGER, is_default INTEGER NOT NULL DEFAULT 0, "
        "created_at TEXT NOT NULL, updated_at TEXT NOT NULL)"
    )
    connection.execute(
        "CREATE TABLE portfolio_holdings ("
        "portfolio_id TEXT NOT NULL, key TEXT NOT NULL, symbol TEXT, "
        "name TEXT NOT NULL, isin TEXT, quantity REAL NOT NULL, "
        "unit_cost REAL, cost_at TEXT, position INTEGER NOT NULL DEFAULT 0, "
        "PRIMARY KEY (portfolio_id, key))"
    )
    connection.execute(
        "INSERT INTO portfolios "
        "(id, name, kind, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
        ("ancien", "Ancien", "virtuel", "2026-01-01T00:00:00Z", "2026-01-01T00:00:00Z"),
    )
    connection.execute(
        "INSERT INTO portfolio_holdings "
        "(portfolio_id, key, symbol, name, quantity, unit_cost) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        ("ancien", "mc.pa", "MC.PA", "LVMH", 1, 600),
    )
    connection.commit()
    connection.close()

    assert store.get("ancien").holdings[0].domain is None
    store.update_holding("ancien", "MC.PA", domain="Biotechnologies")
    assert store.get("ancien").holdings[0].domain == "Biotechnologies"


def test_draw_portfolio_is_deterministic_and_respects_budget():
    candidates = [
        pf.CandidatePrice(f"S{index}.PA", f"Société {index}", 50.0, 80 - index)
        for index in range(10)
    ]

    as_of = datetime(2026, 11, 29, 12, 0, tzinfo=timezone.utc)
    first, rest, seed = pf.draw_portfolio(candidates, 500, seed=7, as_of=as_of)
    second, rest_again, seed_again = pf.draw_portfolio(
        candidates, 500, seed=7, as_of=as_of
    )

    assert seed == 7 and seed_again == 7
    assert first == second and rest == rest_again == 0
    assert pf.invested_amount(first) == 500
    assert all(holding.unit_cost == 50 for holding in first)


def test_draw_portfolio_keeps_three_decimal_prices():
    """Les cours à 3 décimales (Inventiva, Carbios) sont figés au PRU tels
    quels, sans troncature aux 2 décimales."""
    candidates = [
        pf.CandidatePrice("INVT.PA", "Inventiva", 1.234, 80),
        pf.CandidatePrice("CBOS.PA", "Carbios", 2.345, 70),
    ]
    as_of = datetime(2026, 11, 29, 12, 0, tzinfo=timezone.utc)

    holdings, rest, seed = pf.draw_portfolio(candidates, 500, seed=7, as_of=as_of)

    by_symbol = {holding.symbol: holding for holding in holdings}
    assert by_symbol["INVT.PA"].unit_cost == 1.234
    assert by_symbol["CBOS.PA"].unit_cost == 2.345
    assert pf.invested_amount(holdings) <= 500


# --- Achat suggéré avec les espèces ---------------------------------------------


def _idea(symbol, price, theme, score):
    return pf.CandidatePrice(
        symbol=symbol, name=f"Société {symbol}", price=price, score=score, theme=theme
    )


IDEA_POOL = [
    _idea("DSY.PA", 750.0, "Croissance", 90),
    _idea("STMPA.PA", 120.0, "Cyclique", 80),
    _idea("TTE.PA", 60.0, "Valeur", 70),
    _idea("BNP.PA", 55.0, "Valeur", 60),
    _idea("SAN.PA", 90.0, "Défensif", 85),
    _idea("OR.PA", 45.0, "Défensif", 65),
    _idea("MC.PA", 700.0, "Qualité", 75),
]


def test_purchase_profile_stops_are_consistent():
    stops = pf.PURCHASE_PROFILE_STOPS

    assert len(stops) == 5
    assert len({stop.label for stop in stops}) == 5
    for stop in stops:
        assert abs(sum(share for _, share in stop.mix) - 1.0) < 1e-9, stop.label
        assert stop.definition, stop.label
    assert set(pf.PURCHASE_BUCKETS) == {
        "Croissance",
        "Cyclique",
        "Défensif",
        "Qualité",
        "Valeur",
    }
    assert (
        pf.PURCHASE_BUCKETS["Croissance"],
        pf.PURCHASE_BUCKETS["Cyclique"],
        pf.PURCHASE_BUCKETS["Défensif"],
        pf.PURCHASE_BUCKETS["Qualité"],
        pf.PURCHASE_BUCKETS["Valeur"],
    ) == ("Dynamique", "Dynamique", "Sécuritaire", "Sécuritaire", "Valeur")


def test_plan_cash_purchase_splits_cash_across_buckets():
    plan = pf.plan_cash_purchase(IDEA_POOL, 3000.0, pf.PURCHASE_PROFILE_STOPS[2])

    assert [line.bucket for line in plan.lines] == [
        "Dynamique",
        "Sécuritaire",
        "Valeur",
    ]
    assert [line.symbol for line in plan.lines] == ["DSY.PA", "SAN.PA", "TTE.PA"]
    targets = {"Dynamique": 1050.0, "Sécuritaire": 1050.0, "Valeur": 900.0}
    for line in plan.lines:
        assert line.amount <= targets[line.bucket] + 0.01, line
        assert line.quantity == int(line.amount / line.price)
    assert plan.invested == pytest.approx(sum(line.amount for line in plan.lines))
    assert plan.remaining == pytest.approx(3000.0 - plan.invested)


def test_plan_cash_purchase_keeps_three_decimal_prices():
    """Le prix 3 décimales est conservé tel quel : la quantité entière est
    calculée sur le prix exact (324 × 1.234 = 399,82, pas 324 × 1.23)."""
    pool = [_idea("INVT.PA", 1.234, "Défensif", 90)]

    plan = pf.plan_cash_purchase(pool, 1000.0, pf.PURCHASE_PROFILE_STOPS[0])

    assert len(plan.lines) == 1
    line = plan.lines[0]
    assert line.price == 1.234
    assert line.quantity == 324
    assert line.amount == 399.82


def test_plan_cash_purchase_never_reuses_a_symbol():
    plan = pf.plan_cash_purchase(IDEA_POOL, 5000.0, pf.PURCHASE_PROFILE_STOPS[0])

    assert len(plan.lines) == 3  # 2 lignes Sécuritaire (bonus) + 1 Valeur
    assert len({line.symbol for line in plan.lines}) == 3
    assert [line.bucket for line in plan.lines].count("Sécuritaire") == 2
    secure = {line.symbol for line in plan.lines if line.bucket == "Sécuritaire"}
    # Le bucket Sécuritaire couvre Défensif (SAN 85) et Qualité (MC 75).
    assert secure == {"SAN.PA", "MC.PA"}


def test_plan_cash_purchase_keeps_cash_when_a_bucket_is_empty():
    pool = [
        _idea("DSY.PA", 100.0, "Croissance", 90),
        _idea("TTE.PA", 50.0, "Valeur", 70),
    ]

    plan = pf.plan_cash_purchase(pool, 300.0, pf.PURCHASE_PROFILE_STOPS[2])

    assert [line.bucket for line in plan.lines] == ["Dynamique", "Valeur"]
    assert any("Sécuritaire" in note and "aucun titre" in note for note in plan.notes)
    assert plan.remaining >= 105.0  # la part Sécuritaire est conservée


def test_plan_cash_purchase_floors_quantities_to_whole_shares():
    pool = [_idea("DSY.PA", 33.33, "Croissance", 90)]

    plan = pf.plan_cash_purchase(pool, 100.0, pf.PURCHASE_PROFILE_STOPS[4])

    assert plan.lines[0].quantity == 2
    assert plan.lines[0].amount == pytest.approx(66.66)
    assert plan.remaining == pytest.approx(33.34)


def test_plan_cash_purchase_reports_insufficient_cash():
    pool = [_idea("DSY.PA", 1000.0, "Croissance", 90)]

    plan = pf.plan_cash_purchase(pool, 300.0, pf.PURCHASE_PROFILE_STOPS[2])

    assert plan.lines == ()
    assert plan.invested == 0.0 and plan.remaining == 300.0
    assert any("dépasse la part prévue" in note for note in plan.notes)


def test_plan_cash_purchase_reports_empty_pool():
    plan = pf.plan_cash_purchase([], 300.0, pf.PURCHASE_PROFILE_STOPS[2])

    assert plan.lines == ()
    assert "Aucun titre proposé" in plan.notes[0]


def test_plan_cash_purchase_without_cash_is_empty():
    plan = pf.plan_cash_purchase(IDEA_POOL, 0.0, pf.PURCHASE_PROFILE_STOPS[2])

    assert plan.lines == ()
    assert "trésorerie" in plan.notes[0].lower()


def test_plan_cash_purchase_ignores_candidates_without_theme_or_price():
    pool = [
        _idea("DSY.PA", 0.0, "Croissance", 90),
        _idea("STMPA.PA", 100.0, "Inconnu", 80),
        _idea("TTE.PA", 50.0, "Valeur", 70),
    ]

    plan = pf.plan_cash_purchase(pool, 300.0, pf.PURCHASE_PROFILE_STOPS[2])

    assert [line.symbol for line in plan.lines] == ["TTE.PA"]


def test_plan_cash_purchase_respects_max_lines():
    pool = [
        _idea("DSY.PA", 100.0, "Croissance", 90),
        _idea("STMPA.PA", 100.0, "Cyclique", 80),
        _idea("SAN.PA", 100.0, "Défensif", 70),
        _idea("OR.PA", 100.0, "Défensif", 60),
        _idea("TTE.PA", 50.0, "Valeur", 50),
    ]

    with_bonus = pf.plan_cash_purchase(pool, 1000.0, pf.PURCHASE_PROFILE_STOPS[0])
    capped = pf.plan_cash_purchase(
        pool, 1000.0, pf.PURCHASE_PROFILE_STOPS[0], max_lines=2
    )

    # Le cran Ultra sécurisé (80 % sécuritaire) mérite une ligne bonus.
    assert len(with_bonus.lines) == 3
    assert [line.bucket for line in with_bonus.lines].count("Sécuritaire") == 2
    # Avec deux lignes au maximum, la ligne bonus disparaît.
    assert len(capped.lines) == 2
    assert [line.bucket for line in capped.lines] == ["Sécuritaire", "Valeur"]


def test_ensure_portfolios_migrates_legacy_json_once(local_legacy):
    legacy = [pf.Holding("LVMH", 5, "FR0000121014", "MC.PA", 612.4)]
    pf.save(legacy, local_legacy)

    store.ensure_portfolios()
    default = store.default()
    assert default is not None
    assert default.id == store.DEFAULT_ID
    assert default.kind is pf.PortfolioKind.REAL
    assert default.is_default
    assert default.holdings == tuple(legacy)
    assert local_legacy.with_suffix(".json.backup").exists()

    store.ensure_portfolios()
    assert len(store.portfolios()) == 1


def test_store_crud_default_and_delete_protection():
    store.ensure_portfolios()
    virtual = store.create("Bac à sable", pf.PortfolioKind.VIRTUAL, activate=False)
    random = store.create(
        "Pari", pf.PortfolioKind.RANDOM, budget=300, seed=12, activate=False
    )

    assert virtual.id == "bac-a-sable"
    assert [item.id for item in store.portfolios()] == [
        store.DEFAULT_ID,
        virtual.id,
        random.id,
    ]

    store.add_holding(
        virtual.id,
        pf.Holding("Air Liquide", 2, symbol="AI.PA", unit_cost=100),
    )
    assert [h.symbol for h in store.get_holdings(virtual.id)] == ["AI.PA"]

    store.update_holding(virtual.id, "AI.PA", quantity=3, unit_cost=90)
    holding = store.get_holdings(virtual.id)[0]
    assert holding.quantity == 3 and holding.unit_cost == 90

    with pytest.raises(pf.PortfolioBudgetError):
        store.add_holding(
            random.id,
            pf.Holding("LVMH", 10, symbol="MC.PA", unit_cost=100),
        )

    assert not store.delete(store.DEFAULT_ID)
    assert store.set_default(virtual.id)
    assert store.default() is not None and store.default().id == virtual.id
    assert store.delete(random.id)
    assert store.get(random.id) is None


def test_snapshots_are_written_once_per_day():
    store.ensure_portfolios()
    virtual = store.create("Suivi", pf.PortfolioKind.VIRTUAL, activate=False)
    summary = pf.PortfolioSummary(
        total_value=1000,
        day_change=None,
        day_change_percent=None,
        total_cost=900,
        gain=100,
        gain_percent=100 / 900,
        holdings_count=1,
        priced_count=1,
    )
    now = datetime(2026, 11, 29, 16, 0, tzinfo=timezone.utc)

    assert store.maybe_snapshot(virtual.id, summary, now=now)
    assert not store.maybe_snapshot(virtual.id, summary, now=now)
    snapshots = db.portfolio_snapshots(virtual.id)
    assert len(snapshots) == 1
    assert snapshots[0]["total_value"] == 1000


def test_diff_holdings_reports_manual_domain_correction():
    before = [pf.Holding("Ipsen", 2, symbol="IPN.PA", unit_cost=30)]
    after = [pf.Holding("Ipsen", 2, symbol="IPN.PA", unit_cost=30, domain="Santé")]

    changes = pf.diff_holdings(before, after)

    assert len(changes) == 1
    assert changes[0].action == "modification"
    assert f"domaine {pf.AUTO_DOMAIN} → Santé" in changes[0].detail
    assert pf.diff_holdings(after, after) == ()


def test_manual_domain_is_persisted_and_survives_a_merge():
    store.ensure_portfolios()
    virtual = store.create("Domaines", pf.PortfolioKind.VIRTUAL, activate=False)
    store.add_holding(
        virtual.id,
        pf.Holding("Moderna", 2, symbol="MRNA", unit_cost=30, domain="Biotechnologies"),
    )

    assert store.get_holdings(virtual.id)[0].domain == "Biotechnologies"

    store.add_holding(
        virtual.id,
        pf.Holding("Moderna", 1, symbol="MRNA", unit_cost=40, domain="Santé"),
    )
    holding = store.get_holdings(virtual.id)[0]
    assert holding.quantity == 3
    assert holding.domain == "Biotechnologies"
    assert pf.Holding("Sanofi", 1).domain is None
