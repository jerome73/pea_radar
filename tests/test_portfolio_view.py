"""Tests d'interface des portefeuilles : sélecteur, défaut et édition des lignes."""

from __future__ import annotations

from datetime import datetime, timezone

import pandas as pd
import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from market_screener import allocation as alloc
from market_screener import pea
from market_screener import portfolio as pf
from market_screener import portfolio_store as store
from market_screener import portfolio_view as pv
from market_screener.data import Sourced
from market_screener.formatting import format_euros
from market_screener.providers.types import Quote

# Les scripts AppTest (ex. sidebar) remplacent pv.compute dans le processus :
# on garde la référence originale pour les tests qui valorisent réellement.
_REAL_COMPUTE = pv.compute

_PICKER_SCRIPT = """
import streamlit as st
from market_screener import portfolio_view as pv
from market_screener import portfolio_store as store
pv._render_picker()
st.caption("active=" + store.active_id())
"""

_MANAGEMENT_SCRIPT = """
import streamlit as st
from market_screener import portfolio_view as pv
from market_screener import portfolio_store as store
pv._render_management()
st.caption("default=" + store.default().id)
"""

_SIDEBAR_SCRIPT = """
import streamlit as st
from datetime import datetime, timezone
from types import SimpleNamespace
from market_screener import portfolio_view as pv
from market_screener import portfolio_store as store
from market_screener.data import Sourced

def fake_compute(holdings, cash=0.0):
    summary = SimpleNamespace(
        total_value=1234.5 + cash,
        holdings_value=1234.5,
        cash=cash,
        day_change=None,
        day_change_percent=None,
        gain=100.0,
        gain_percent=0.1,
        priced_count=len(holdings),
        holdings_count=len(holdings),
        best=None,
        worst=None,
    )
    return [], summary

pv.compute = fake_compute
pv.load_quotes = lambda symbols: Sourced({}, "test", datetime.now(timezone.utc))
with st.sidebar:
    pv.render_sidebar_summary()
st.caption("active=" + store.active_id())
"""


def _editor_script(portfolio_id: str) -> str:
    return f"""
import streamlit as st
from market_screener import portfolio_view as pv
from market_screener import portfolio_store as store
pv._idea_candidates = lambda: []
pv._render_editor(store.get("{portfolio_id}"))
"""


def _cash_script(portfolio_id: str) -> str:
    return f"""
import streamlit as st
from market_screener import portfolio_view as pv
from market_screener import portfolio_store as store
pv._render_cash_editor(store.get("{portfolio_id}"))
"""


_DETAIL_SCRIPT = """
import streamlit as st
from market_screener import portfolio_view as pv
from market_screener import portfolio_store as store
pv._render_valuation = lambda portfolio_id, generation: st.caption("valorisation")
pv._idea_candidates = lambda: []
pv._render_portfolio_detail(store.active_id())
"""

_VALUATION_SCRIPT = """
from market_screener import portfolio as pf
from market_screener import portfolio_view as pv

rows = [
    pf.HoldingValuation(
        pf.Holding("LVMH", 1, symbol="MC.PA"), value=400.0, weight=0.4
    ),
    pf.HoldingValuation(
        pf.Holding("TotalEnergies", 1, symbol="TTE.PA"), value=300.0, weight=0.3
    ),
    pf.HoldingValuation(
        pf.Holding("Sanofi", 1, symbol="SAN.PA"), value=200.0, weight=0.2
    ),
    pf.HoldingValuation(
        pf.Holding("Titre mystère", 1, isin="BE0001234567", symbol="XXX"),
        value=100.0,
        weight=0.1,
    ),
]
pv._render_allocation(rows)
"""

_REFRESH_SCRIPT = """
import streamlit as st
from market_screener import portfolio as pf
from market_screener import portfolio_view as pv

domain = st.session_state.get("test-domain", pf.AUTO_DOMAIN)
rows = [
    pf.HoldingValuation(
        pf.Holding("Ligne importée", 1, isin="TEST00000000", domain=domain),
        value=300.0,
        weight=0.3,
    ),
    pf.HoldingValuation(
        pf.Holding("TotalEnergies", 1, symbol="TTE.PA"), value=400.0, weight=0.4
    ),
    pf.HoldingValuation(
        pf.Holding("Sanofi", 1, symbol="SAN.PA"), value=300.0, weight=0.3
    ),
]
pv._render_allocation(rows)
"""

_VALUATION_LIVE_SCRIPT = """
import streamlit as st
from market_screener import portfolio_view as pv
from market_screener import portfolio_store as store
pv._render_valuation(store.DEFAULT_ID, 0)
"""


@pytest.fixture
def demo_portfolio(tmp_path, monkeypatch):
    """Un portefeuille de test non défaut, avec deux lignes détenues."""
    monkeypatch.setattr(pf, "DEFAULT_STORE", tmp_path / "portefeuille.json")
    st.session_state.clear()
    store.ensure_portfolios()
    store.add_holding(
        store.DEFAULT_ID, pf.Holding("LVMH", 1, symbol="MC.PA", unit_cost=600)
    )
    demo = store.create("Portefeuille démo", pf.PortfolioKind.VIRTUAL, activate=False)
    store.add_holding(
        demo.id, pf.Holding("Air Liquide", 2, symbol="AI.PA", unit_cost=100)
    )
    store.add_holding(demo.id, pf.Holding("Total", 1, symbol="TTE.PA", unit_cost=60))
    return demo


@pytest.fixture
def real_compute(monkeypatch):
    """Rétablit la valorisation réelle (un script AppTest précédent peut l'avoir
    remplacée par un faux, et ce remplacement persiste dans le processus)."""
    monkeypatch.setattr(pv, "compute", _REAL_COMPUTE)


def _assert_no_error(at: AppTest) -> None:
    assert not [error.value for error in at.exception]


def _set_draft(at: AppTest, portfolio_id: str, rows: list[dict]) -> None:
    versions = dict(at.session_state.filtered_state.get(pv.DRAFT_VERSION_KEY, {}))
    versions[portfolio_id] = versions.get(portfolio_id, 0) + 1
    at.session_state[pv.DRAFT_VERSION_KEY] = versions
    at.session_state[pv.DRAFT_KEY] = {portfolio_id: rows}
    at.run()


def _draft_rows(at: AppTest, portfolio_id: str) -> list[dict]:
    return list(at.session_state.filtered_state[pv.DRAFT_KEY][portfolio_id])


def test_picker_groups_portfolios_and_switches_active(demo_portfolio):
    at = AppTest.from_string(_PICKER_SCRIPT).run()
    _assert_no_error(at)
    captions = [caption.value for caption in at.caption]
    assert "💼 Portefeuilles importés (réels)" in captions
    assert "🧪 Portefeuilles de démo (virtuels et aléatoires)" in captions
    assert f"active={store.DEFAULT_ID}" in captions

    pick = [b for b in at.button if b.key == f"pick::{demo_portfolio.id}"]
    assert len(pick) == 1
    pick[0].click().run()
    _assert_no_error(at)
    assert f"active={demo_portfolio.id}" in [c.value for c in at.caption]

    # Un changement externe est reflété sans selectbox à synchroniser.
    at.session_state[store.ACTIVE_KEY] = store.DEFAULT_ID
    at.run()
    _assert_no_error(at)
    assert f"active={store.DEFAULT_ID}" in [c.value for c in at.caption]


def test_eye_button_sets_active_portfolio(demo_portfolio):
    at = AppTest.from_string(_MANAGEMENT_SCRIPT).run()
    _assert_no_error(at)
    button = [b for b in at.button if b.key == f"show::{demo_portfolio.id}"]
    assert len(button) == 1

    button[0].click().run()
    _assert_no_error(at)
    assert f"default={store.DEFAULT_ID}" in [c.value for c in at.caption]


def test_sidebar_value_follows_active_and_names_default(demo_portfolio):
    at = AppTest.from_string(_SIDEBAR_SCRIPT).run()
    _assert_no_error(at)
    assert at.sidebar.metric[0].label == f"Valeur · {store.DEFAULT_NAME}"

    at.session_state[store.ACTIVE_KEY] = demo_portfolio.id
    at.run()
    _assert_no_error(at)
    assert at.sidebar.metric[0].label == f"Valeur · {demo_portfolio.name}"
    captions = "\n".join(caption.value for caption in at.sidebar.caption)
    assert demo_portfolio.name in captions
    assert store.DEFAULT_NAME in captions


def test_sidebar_value_includes_available_cash(demo_portfolio):
    store.set_cash(store.DEFAULT_ID, 50.0)
    at = AppTest.from_string(_SIDEBAR_SCRIPT).run()
    _assert_no_error(at)

    assert at.sidebar.metric[0].value == format_euros(1284.5)
    assert "espèces : 50,00 €" in "\n".join(c.value for c in at.sidebar.caption)


def test_valuation_shows_official_close_when_market_closed(
    demo_portfolio, real_compute, monkeypatch
):
    """Marché fermé : caption 🔒 et valorisation à la clôture officielle."""
    quotes = {
        "MC.PA": Quote(
            symbol="MC.PA",
            price=400.0,
            previous_close=410.0,
            market_state="CLOSED",
            official_close=399.5,
        )
    }
    monkeypatch.setattr(
        pv,
        "load_quotes",
        lambda symbols: Sourced(quotes, "test", datetime.now(timezone.utc)),
    )

    at = AppTest.from_string(_VALUATION_LIVE_SCRIPT).run()
    _assert_no_error(at)

    assert at.metric[0].label == "Valeur du portefeuille"
    assert at.metric[0].value == format_euros(399.5)  # clôture, pas 400,00 €
    captions = [caption.value for caption in at.caption]
    assert "🔒 Marché fermé — valorisation au cours de clôture officielle." in captions


def test_valuation_shows_partial_close_caption(
    demo_portfolio, real_compute, monkeypatch
):
    """Certains marchés encore ouverts : caption réservée aux titres fermés."""
    store.add_holding(
        store.DEFAULT_ID, pf.Holding("Air Liquide", 1, symbol="AI.PA", unit_cost=100)
    )
    quotes = {
        "MC.PA": Quote(
            symbol="MC.PA",
            price=400.0,
            market_state="CLOSED",
            official_close=399.5,
        ),
        "AI.PA": Quote(symbol="AI.PA", price=100.0, market_state="REGULAR"),
    }
    monkeypatch.setattr(
        pv,
        "load_quotes",
        lambda symbols: Sourced(quotes, "test", datetime.now(timezone.utc)),
    )

    at = AppTest.from_string(_VALUATION_LIVE_SCRIPT).run()
    _assert_no_error(at)

    captions = [caption.value for caption in at.caption]
    assert (
        "🔒 Certains marchés fermés — ces titres sont valorisés au cours "
        "de clôture officielle." in captions
    )
    assert (
        "🔒 Marché fermé — valorisation au cours de clôture officielle." not in captions
    )


def test_valuation_no_market_caption_during_session(
    demo_portfolio, real_compute, monkeypatch
):
    quotes = {"MC.PA": Quote(symbol="MC.PA", price=400.0, market_state="REGULAR")}
    monkeypatch.setattr(
        pv,
        "load_quotes",
        lambda symbols: Sourced(quotes, "test", datetime.now(timezone.utc)),
    )

    at = AppTest.from_string(_VALUATION_LIVE_SCRIPT).run()
    _assert_no_error(at)

    captions = [caption.value for caption in at.caption]
    assert not [caption for caption in captions if caption.startswith("🔒")]


def test_default_change_requires_confirmation_and_allows_demo(demo_portfolio):
    at = AppTest.from_string(_MANAGEMENT_SCRIPT).run()
    _assert_no_error(at)
    button = [b for b in at.button if b.key == f"default::{demo_portfolio.id}"][0]

    button.click().run()
    _assert_no_error(at)
    impact = "\n".join(markdown.value for markdown in at.markdown)
    assert demo_portfolio.name in impact
    assert store.DEFAULT_NAME in impact
    assert "portefeuille de démonstration" in impact
    assert store.default().id == store.DEFAULT_ID

    cancel = [b for b in at.button if b.key == f"default-cancel::{demo_portfolio.id}"][
        0
    ]
    cancel.click().run()
    assert store.default().id == store.DEFAULT_ID

    button = [b for b in at.button if b.key == f"default::{demo_portfolio.id}"][0]
    button.click().run()
    confirm = [
        b for b in at.button if b.key == f"default-confirm::{demo_portfolio.id}"
    ][0]
    confirm.click().run()
    _assert_no_error(at)
    assert store.default().id == demo_portfolio.id
    assert f"default={demo_portfolio.id}" in [c.value for c in at.caption]


def test_editor_shows_summary_then_applies_add_edit_delete(demo_portfolio):
    at = AppTest.from_string(_editor_script(demo_portfolio.id)).run()
    _assert_no_error(at)
    rows = _draft_rows(at, demo_portfolio.id)
    assert len(rows) == 2

    rows[0]["quantity"] = 3.0
    rows[0]["cost"] = 110.0
    rows[0]["domain"] = alloc.BIOTECH
    rows[1]["delete"] = True
    rows.append(pv._draft_row(pf.Holding("Sanofi", 4, symbol="SAN.PA", unit_cost=60)))
    _set_draft(at, demo_portfolio.id, rows)

    apply = [b for b in at.button if b.label == "Appliquer les modifications"][0]
    apply.click().run()
    _assert_no_error(at)
    summary = "\n".join(markdown.value for markdown in at.markdown)
    assert "**Ajouts**" in summary and "**Modifications**" in summary
    assert "**Suppressions**" in summary
    assert "Air Liquide — quantité 2 → 3" in summary
    assert f"domaine {pf.AUTO_DOMAIN} → {alloc.BIOTECH}" in summary
    assert "Sanofi — 4 × 60.00 €" in summary
    assert "Total — ligne retirée" in summary
    assert len(store.get_holdings(demo_portfolio.id)) == 2

    confirm = [b for b in at.button if b.key == "holdings-confirm"][0]
    confirm.click().run()
    _assert_no_error(at)
    holdings = store.get_holdings(demo_portfolio.id)
    assert [h.symbol for h in holdings] == ["AI.PA", "SAN.PA"]
    assert holdings[0].quantity == 3 and holdings[0].unit_cost == 110
    assert holdings[0].domain == alloc.BIOTECH
    assert holdings[1].quantity == 4
    assert pv.PENDING_KEY not in at.session_state.filtered_state
    assert at.session_state.filtered_state.get(pv.VALUATION_GENERATION_KEY, 0) == 1


def test_editor_cancel_keeps_saved_holdings(demo_portfolio):
    at = AppTest.from_string(_editor_script(demo_portfolio.id)).run()
    _assert_no_error(at)
    rows = _draft_rows(at, demo_portfolio.id)
    rows[0]["delete"] = True
    _set_draft(at, demo_portfolio.id, rows)

    apply = [b for b in at.button if b.label == "Appliquer les modifications"][0]
    apply.click().run()
    cancel = [b for b in at.button if b.key == "holdings-cancel"][0]
    cancel.click().run()

    assert [h.symbol for h in store.get_holdings(demo_portfolio.id)] == [
        "AI.PA",
        "TTE.PA",
    ]
    assert pv.PENDING_KEY not in at.session_state.filtered_state


def test_editor_manual_addition_goes_through_the_basket(demo_portfolio):
    at = AppTest.from_string(_editor_script(demo_portfolio.id)).run()
    _assert_no_error(at)
    at.text_input[0].set_value("LVMH")
    at.text_input[1].set_value("MC.PA")
    at.number_input[0].set_value(2.0)
    at.number_input[1].set_value(600.0)
    at.run()

    submit = [
        b for b in at.button if (b.key or "").startswith("FormSubmitter:add-manual")
    ][0]
    submit.click().run()
    _assert_no_error(at)
    added = [row for row in _draft_rows(at, demo_portfolio.id) if row["key"] == "MC.PA"]
    assert len(added) == 1
    assert added[0]["quantity"] == 2 and added[0]["cost"] == 600
    assert len(store.get_holdings(demo_portfolio.id)) == 2


def test_manual_pru_edit_clears_frozen_cost_stamp(demo_portfolio):
    frozen = datetime(2026, 11, 29, 12, tzinfo=timezone.utc)
    store.update_holding(demo_portfolio.id, "AI.PA", cost_at=frozen)
    at = AppTest.from_string(_editor_script(demo_portfolio.id)).run()
    _assert_no_error(at)
    assert any("PRU figé au cours du" in c.value for c in at.caption)

    rows = _draft_rows(at, demo_portfolio.id)
    edited = pd.DataFrame(
        [
            {
                "Titre": rows[0]["name"],
                "Ticker": rows[0]["ticker"],
                "Domaine": rows[0]["domain"],
                "Quantité": rows[0]["quantity"],
                "PRU (€)": 120.0,
                "Investi (€)": 240.0,
                "Supprimer": False,
            },
            {
                "Titre": rows[1]["name"],
                "Ticker": rows[1]["ticker"],
                "Domaine": rows[1]["domain"],
                "Quantité": rows[1]["quantity"],
                "PRU (€)": rows[1]["cost"],
                "Investi (€)": 60.0,
                "Supprimer": False,
            },
        ]
    )
    updated = pv._rows_from_editor(rows, edited)
    assert updated[0]["cost_at"] is None
    assert updated[1]["cost_at"] == rows[1]["cost_at"]
    _set_draft(at, demo_portfolio.id, updated)
    apply = [b for b in at.button if b.label == "Appliquer les modifications"][0]
    apply.click().run()
    confirm = [b for b in at.button if b.key == "holdings-confirm"][0]
    confirm.click().run()

    holding = next(
        h for h in store.get_holdings(demo_portfolio.id) if h.symbol == "AI.PA"
    )
    assert holding.unit_cost == 120
    assert holding.cost_at is None


def test_only_one_confirmation_dialog_can_be_pending(demo_portfolio):
    at = AppTest.from_string(_DETAIL_SCRIPT)
    at.session_state[store.ACTIVE_KEY] = demo_portfolio.id
    at.session_state[pv.PENDING_KEY] = {
        "portfolio_id": demo_portfolio.id,
        "name": demo_portfolio.name,
        "holdings": (),
        "changes": (pf.HoldingChange("addition", "Test", "1 × 1.00 €"),),
    }
    at.session_state[pv.CASH_PENDING_KEY] = {
        "portfolio_id": demo_portfolio.id,
        "name": demo_portfolio.name,
        "cash": 10.0,
        "changes": pf.diff_cash(0, 10),
    }
    at.run()
    _assert_no_error(at)
    assert [b.key for b in at.button if b.key == "holdings-confirm"] == [
        "holdings-confirm"
    ]
    assert [b.key for b in at.button if b.key == "cash-confirm"] == []


def test_repartition_shows_domains_gaps_and_profile():
    at = AppTest.from_string(_VALUATION_SCRIPT).run()
    _assert_no_error(at)

    subheaders = [item.value for item in at.subheader]
    assert "🧭 Ventilation par domaine" in subheaders
    assert "🌱 Domaines absents à considérer" in subheaders
    assert "🎯 Profil d'investisseur" in subheaders

    markdown = "\n".join(item.value for item in at.markdown)
    assert "**Biotechnologies**" in markdown
    assert "IPN.PA" in markdown
    captions = "\n".join(item.value for item in at.caption)
    assert "Part non classée" in captions
    assert "Pas un conseil en investissement." in captions
    assert ("Profil", "Sécuritaire · concentré") in [
        (metric.label, metric.value) for metric in at.metric
    ]

    assert "🏷️ Ventilation par thème PEA" in [item.value for item in at.subheader]
    assert "sans thème PEA" in captions


def test_domain_pie_height_adapts_to_domain_count():
    three = pd.DataFrame(
        {
            "Domaine": ["Santé", "Biotechnologies", "Non classé"],
            "Poids (%)": [50.0, 30.0, 20.0],
            "Valeur (€)": [500.0, 300.0, 200.0],
            "Titres": ["Sanofi (SAN.PA)", "Ipsen (IPN.PA)", "Titre mystère (XXX)"],
            "Note": [7.0, 5.5, 0.8],
        }
    )
    chart = pv._domain_pie(three)
    assert chart.to_dict()["mark"] == {
        "type": "arc",
        "innerRadius": 0.55,
        "cornerRadius": 3,
        "padAngle": 1,
    }
    assert chart.to_dict()["height"] == 240

    many = pd.DataFrame(
        {
            "Domaine": [f"Domaine {index}" for index in range(12)],
            "Poids (%)": [100.0 / 12] * 12,
            "Valeur (€)": [100.0] * 12,
            "Titres": [f"Titre {index} (T{index}.PA)" for index in range(12)],
            "Note": [10.0] * 12,
        }
    )
    assert pv._domain_pie(many).to_dict()["height"] == 380


def test_domain_pie_colors_follow_domain_order():
    frame = pd.DataFrame(
        {
            "Domaine": ["Santé", "Non classé"],
            "Poids (%)": [70.0, 30.0],
            "Valeur (€)": [700.0, 300.0],
            "Titres": ["Sanofi (SAN.PA)", "Titre mystère (XXX)"],
            "Note": [7.0, 0.8],
        }
    )
    spec = pv._domain_pie(frame).to_dict()
    scale = spec["encoding"]["color"]["scale"]
    assert scale["domain"] == ["Santé", "Non classé"]
    assert scale["range"] == [
        pv.DOMAIN_COLORS["Santé"],
        pv.DOMAIN_COLORS[alloc.UNCLASSIFIED],
    ]
    assert [item["field"] for item in spec["encoding"]["tooltip"]] == [
        "Domaine",
        "Poids (%)",
        "Valeur (€)",
        "Titres",
        "Note",
    ]


def test_domain_pie_tooltip_lists_titles_and_note():
    frame = pd.DataFrame(
        {
            "Domaine": ["Consommation & Luxe", "Énergie & Utilities"],
            "Poids (%)": [40.0, 30.0],
            "Valeur (€)": [400.0, 300.0],
            "Titres": ["LVMH (MC.PA), Hermès (RMS.PA)", "TotalEnergies (TTE.PA)"],
            "Note": [8.5, 7.0],
        }
    )

    spec = pv._domain_pie(frame).to_dict()

    assert [item["field"] for item in spec["encoding"]["tooltip"]] == [
        "Domaine",
        "Poids (%)",
        "Valeur (€)",
        "Titres",
        "Note",
    ]


def test_theme_bar_uses_pea_theme_colors_and_order():
    frame = pd.DataFrame(
        {
            "Thème": ["Qualité", "Valeur"],
            "Poids (%)": [60.0, 40.0],
            "Définition": [
                pea.THEME_DEFINITIONS["Qualité"],
                pea.THEME_DEFINITIONS["Valeur"],
            ],
            "Libellé": ["60,0 %", "40,0 %"],
            "Titres": ["LVMH (MC.PA), Hermès (RMS.PA)", "TotalEnergies (TTE.PA)"],
            "Note": [9.0, 7.0],
        }
    )
    spec = pv._theme_bar(frame).to_dict()
    bars, labels = spec["layer"]
    assert bars["mark"] == {"type": "bar", "cornerRadiusEnd": 4}
    assert bars["encoding"]["y"]["sort"] == ["Qualité", "Valeur"]
    scale = bars["encoding"]["color"]["scale"]
    assert scale["domain"] == ["Qualité", "Valeur"]
    assert scale["range"] == [
        pea.THEME_COLORS["Qualité"],
        pea.THEME_COLORS["Valeur"],
    ]
    assert [item["field"] for item in bars["encoding"]["tooltip"]] == [
        "Thème",
        "Poids (%)",
        "Définition",
        "Titres",
        "Note",
    ]
    assert labels["mark"]["type"] == "text"
    assert labels["encoding"]["text"] == {"field": "Libellé", "type": "nominal"}


def test_theme_bar_tooltip_lists_titles_and_note():
    frame = pd.DataFrame(
        {
            "Thème": ["Qualité", "Valeur"],
            "Poids (%)": [60.0, 40.0],
            "Définition": [
                pea.THEME_DEFINITIONS["Qualité"],
                pea.THEME_DEFINITIONS["Valeur"],
            ],
            "Libellé": ["60,0 %", "40,0 %"],
            "Titres": ["LVMH (MC.PA), Hermès (RMS.PA)", "TotalEnergies (TTE.PA)"],
            "Note": [9.0, 7.0],
        }
    )

    spec = pv._theme_bar(frame).to_dict()
    bars = spec["layer"][0]

    assert [item["field"] for item in bars["encoding"]["tooltip"]] == [
        "Thème",
        "Poids (%)",
        "Définition",
        "Titres",
        "Note",
    ]


def test_radar_svg_renders_all_axes():
    axes = (
        ("Croissance", 50.0),
        ("Cyclique", 0.0),
        ("Défensif", 30.0),
        ("Qualité", 20.0),
        ("Valeur", 10.0),
        ("Diversification", 42.9),
    )

    svg = pv._radar_svg(axes)

    assert svg.startswith('<div style="display:flex;justify-content:center;">')
    assert svg.endswith("</svg>\n</div>")
    for name, _ in axes:
        assert f">{name}</text>" in svg, name
    assert svg.count("<circle") == 6
    assert svg.count("<polygon") == 5  # 4 grilles + le polygone de données


def test_radar_svg_is_explicitly_sized_centered_and_fine():
    axes = (
        ("Croissance", 50.0),
        ("Cyclique", 0.0),
        ("Défensif", 30.0),
        ("Qualité", 20.0),
        ("Valeur", 10.0),
        ("Diversification", 42.9),
    )

    svg = pv._radar_svg(axes)

    assert 'width="460"' in svg
    assert 'height="320"' in svg
    assert "justify-content:center" in svg
    assert 'stroke-width="0.5"' in svg
    assert 'fill-opacity="0.18"' in svg
    assert 'r="2.25"' in svg
    assert 'font-size="11"' in svg


def test_evolution_chart_lays_area_over_line():
    dates = pd.to_datetime(["2026-11-27", "2026-11-28"])
    series = pd.DataFrame({"Date": dates, "Valeur (€)": [100.0, 110.0]})

    spec = pv._evolution_chart(series).to_dict()

    assert [layer["mark"]["type"] for layer in spec["layer"]] == ["area", "line"]
    assert spec["height"] == 280


def test_build_evolution_series_reconstructs_and_excludes():
    from market_screener.data import Sourced

    dates = pd.to_datetime(["2026-11-27", "2026-11-28", "2026-11-29"])
    stamp = datetime(2026, 11, 30, tzinfo=timezone.utc)
    rows = [
        pf.HoldingValuation(
            pf.Holding("LVMH", 2, symbol="MC.PA"), value=1220.0, weight=0.7
        ),
        pf.HoldingValuation(
            pf.Holding("Apple", 1, symbol="AAPL.PA"),
            value=192.0,
            weight=0.3,
            currency="USD",
        ),
        pf.HoldingValuation(
            pf.Holding("Titre sans historique", 1, symbol="MORT.PA"),
            value=50.0,
            weight=0.1,
        ),
    ]
    histories = {
        "MC.PA": Sourced(
            pd.DataFrame({"Close": [590.0, 600.0, 610.0]}, index=dates),
            "yfinance",
            stamp,
        ),
        "AAPL.PA": Sourced(
            pd.DataFrame({"Close": [200.0, 202.0, 204.0]}, index=dates),
            "yfinance",
            stamp,
        ),
    }
    fx_histories = {"USD": pd.DataFrame({"Close": [0.92, 0.93, 0.94]}, index=dates)}

    series, excluded = pv.build_evolution_series(
        rows, histories, fx_histories, {"USD": 0.92}
    )

    assert excluded == ["Titre sans historique"]
    assert series["Valeur (€)"].tolist() == [1364.0, 1387.86, 1411.76]


def test_build_evolution_series_excludes_foreign_line_without_rate():
    from market_screener.data import Sourced

    dates = pd.to_datetime(["2026-11-28", "2026-11-29"])
    stamp = datetime(2026, 11, 30, tzinfo=timezone.utc)
    rows = [
        pf.HoldingValuation(
            pf.Holding("Shell", 1, symbol="SHEL.L"),
            value=30.0,
            weight=1.0,
            currency="GBP",
        ),
    ]
    histories = {
        "SHEL.L": Sourced(
            pd.DataFrame({"Close": [30.0, 31.0]}, index=dates), "yfinance", stamp
        )
    }

    series, excluded = pv.build_evolution_series(rows, histories, {}, {})

    assert series.empty
    assert excluded == ["Shell"]


def test_build_evolution_series_falls_back_to_spot_rate():
    from market_screener.data import Sourced

    dates = pd.to_datetime(["2026-11-28", "2026-11-29"])
    stamp = datetime(2026, 11, 30, tzinfo=timezone.utc)
    rows = [
        pf.HoldingValuation(
            pf.Holding("Apple", 1, symbol="AAPL.PA"),
            value=190.0,
            weight=1.0,
            currency="USD",
        ),
    ]
    histories = {
        "AAPL.PA": Sourced(
            pd.DataFrame({"Close": [200.0, 210.0]}, index=dates), "yfinance", stamp
        )
    }

    series, excluded = pv.build_evolution_series(rows, histories, {}, {"USD": 0.92})

    assert excluded == []
    assert series["Valeur (€)"].tolist() == [184.0, 193.2]


def _facet_rows() -> list:
    """Quatre lignes aux domaines et thèmes PEA connus (voir PEA_UNIVERSE)."""
    return [
        pf.HoldingValuation(
            pf.Holding("LVMH", 1, symbol="MC.PA"), value=400.0, weight=0.4
        ),  # Consommation & Luxe · Qualité
        pf.HoldingValuation(
            pf.Holding("Air Liquide", 2, symbol="AI.PA"), value=200.0, weight=0.2
        ),  # Industrie & Matériaux · Qualité
        pf.HoldingValuation(
            pf.Holding("Total", 1, symbol="TTE.PA"), value=300.0, weight=0.3
        ),  # Énergie & Utilities · Valeur
        pf.HoldingValuation(
            pf.Holding("Ipsen", 10, symbol="IPN.PA"), value=100.0, weight=0.1
        ),  # Biotechnologies · Défensif
    ]


def test_filter_evolution_rows_without_selection_keeps_all():
    rows = _facet_rows()

    selection = pv.filter_evolution_rows(rows)

    assert not selection.active
    assert selection.rows == tuple(rows)
    assert selection.covered_labels == ()
    assert selection.outside_labels == ()
    assert selection.weight_percent == pytest.approx(100.0)


def test_filter_evolution_rows_unions_across_facets():
    selection = pv.filter_evolution_rows(
        _facet_rows(),
        domains=["Biotechnologies"],
        themes=["Valeur"],
        symbols=["MC.PA"],
    )

    assert selection.active
    assert {row.holding.symbol for row in selection.rows} == {
        "MC.PA",
        "TTE.PA",
        "IPN.PA",
    }
    assert selection.outside_labels == ("Air Liquide",)
    assert selection.weight_percent == pytest.approx(80.0)


def test_base_100_normalises_first_value():
    dates = pd.to_datetime(["2026-11-28", "2026-11-29", "2026-11-30"])
    series = pd.Series([50.0, 100.0, 75.0], index=dates)

    assert pv._base_100(series).tolist() == [100.0, 200.0, 150.0]


def test_evolution_benchmark_defaults_are_known_labels():
    labels = [label for _, label, _ in pv.EVOLUTION_BENCHMARKS]

    assert len(labels) == len(set(labels))
    assert all(symbol for _, _, symbol in pv.EVOLUTION_BENCHMARKS)
    assert set(pv.EVOLUTION_BENCHMARK_DEFAULTS) <= set(labels)


def test_evolution_benchmarks_cover_major_indices():
    labels = [label for _, label, _ in pv.EVOLUTION_BENCHMARKS]

    assert set(
        [
            "CAC 40",
            "S&P 500",
            "Nasdaq Composite",
            "Dow Jones 30",
            "Nasdaq 100",
            "Russell 2000",
            "Euro Stoxx 50",
            "Nikkei 225",
            "Hang Seng",
            "FTSE 100",
            "MSCI World (ETF)",
            "FTSE All-World (ETF)",
        ]
    ) <= set(labels)
    # Quatre champs distincts : indices, ETF, or, cryptos.
    assert list(pv.BENCHMARK_GROUPS) == ["Indices", "ETF", "Or", "Cryptos"]
    assert "Or (futures COMEX)" in labels
    assert "Bitcoin (BTC)" in labels
    assert set(pv.BENCHMARK_BY_NAME) == set(labels)


def test_evolution_periods_include_five_years():
    labels = [label for label, _ in pv.EVOLUTION_PERIODS]

    assert labels[-1] == "5 ans"
    assert dict(pv.EVOLUTION_PERIODS)["5 ans"] == "5y"


def test_repartition_lists_unclassified_lines_and_warns():
    at = AppTest.from_string(_VALUATION_SCRIPT).run()
    _assert_no_error(at)

    assert "⚠️ Lignes non classées (10,00 %)" in [item.value for item in at.subheader]
    assert any(
        "Classification incomplète, à confirmer" in item.value for item in at.warning
    )
    assert len(at.dataframe) == 1
    table = at.dataframe[0].value
    assert "Titre mystère" in table["Titre"].tolist()
    assert "BE0001234567" in table["ISIN"].tolist()
    captions = "\n".join(item.value for item in at.caption)
    assert "Classification : Consommation & Luxe (ticker)" in captions


def test_allocation_refresh_button_recomputes_profile():
    at = AppTest.from_string(_REFRESH_SCRIPT).run()
    _assert_no_error(at)
    profiles = {metric.label: metric.value for metric in at.metric}
    assert profiles.get("Profil") == "Valeur · concentré"

    at.session_state["test-domain"] = alloc.BIOTECH
    refresh = [b for b in at.button if b.label == "🔄 Rafraîchir"][0]
    refresh.click().run()  # se termine sur le st.rerun() du bouton
    at.run()  # rejoue le script avec le domaine corrigé
    _assert_no_error(at)
    profiles = {metric.label: metric.value for metric in at.metric}
    assert profiles.get("Profil") is not None
    assert profiles["Profil"].startswith("Équilibré")
    assert "biotech" in profiles["Profil"]
    assert at.session_state.filtered_state.get(pv.VALUATION_GENERATION_KEY, 0) == 1


def test_detail_shows_titles_and_cash_sections(demo_portfolio):
    at = AppTest.from_string(_DETAIL_SCRIPT).run()
    _assert_no_error(at)
    assert "valorisation" in [caption.value for caption in at.caption]
    assert "💶 Espèces disponibles" in [item.value for item in at.subheader]
    labels = [button.label for button in at.button]
    assert "Appliquer les modifications" in labels
    assert "Appliquer la modification des espèces" in labels


def test_cash_editor_applies_addition_then_withdrawal(demo_portfolio):
    at = AppTest.from_string(_cash_script(demo_portfolio.id)).run()
    _assert_no_error(at)
    assert store.get(demo_portfolio.id).cash == 0.0

    at.number_input[0].set_value(250.0)
    at.run()
    apply = [b for b in at.button if b.key == f"cash-apply::{demo_portfolio.id}"][0]
    apply.click().run()
    _assert_no_error(at)
    summary = "\n".join(markdown.value for markdown in at.markdown)
    assert "**Ajouts**" in summary
    assert "0.00 € → 250.00 €" in summary
    assert store.get(demo_portfolio.id).cash == 0.0

    [b for b in at.button if b.key == "cash-confirm"][0].click().run()
    _assert_no_error(at)
    assert store.get(demo_portfolio.id).cash == 250.0
    assert at.session_state.filtered_state.get(pv.VALUATION_GENERATION_KEY, 0) == 1

    at.number_input[0].set_value(0.0)
    at.run()
    apply = [b for b in at.button if b.key == f"cash-apply::{demo_portfolio.id}"][0]
    apply.click().run()
    summary = "\n".join(markdown.value for markdown in at.markdown)
    assert "**Retraits**" in summary
    assert "250.00 € → 0.00 €" in summary
    [b for b in at.button if b.key == "cash-confirm"][0].click().run()
    assert store.get(demo_portfolio.id).cash == 0.0
    assert pv.CASH_PENDING_KEY not in at.session_state.filtered_state
    assert at.session_state.filtered_state.get(pv.VALUATION_GENERATION_KEY, 0) == 2


def test_cash_editor_cancel_keeps_saved_cash(demo_portfolio):
    store.set_cash(demo_portfolio.id, 100.0)
    at = AppTest.from_string(_cash_script(demo_portfolio.id)).run()
    _assert_no_error(at)

    at.number_input[0].set_value(400.0)
    at.run()
    apply = [b for b in at.button if b.key == f"cash-apply::{demo_portfolio.id}"][0]
    apply.click().run()
    [b for b in at.button if b.key == "cash-cancel"][0].click().run()

    assert store.get(demo_portfolio.id).cash == 100.0
    assert pv.CASH_PENDING_KEY not in at.session_state.filtered_state


# --- Évolution du portefeuille ----------------------------------------------


_EVOLUTION_SCRIPT = """
from market_screener import portfolio_view as pv
from market_screener import portfolio_store as store
pv._render_evolution(store.get("PORTFOLIO_ID"))
"""

_EVOLUTION_ROWS = [
    pf.HoldingValuation(
        pf.Holding("Air Liquide", 2, symbol="AI.PA"), value=200.0, weight=0.5
    ),
    pf.HoldingValuation(
        pf.Holding("Total", 1, symbol="TTE.PA"), value=60.0, weight=0.5
    ),
]


def test_evolution_shows_na_when_history_is_missing(demo_portfolio, monkeypatch):
    monkeypatch.setattr(
        pv, "compute", lambda holdings, cash=0.0: (_EVOLUTION_ROWS, None)
    )
    monkeypatch.setattr(pv, "load_history", lambda symbols, period: {})

    at = AppTest.from_string(
        _EVOLUTION_SCRIPT.replace("PORTFOLIO_ID", demo_portfolio.id)
    ).run()
    _assert_no_error(at)

    assert "📈 Évolution du portefeuille" in [item.value for item in at.subheader]
    assert any("N/A" in info.value for info in at.info)
    assert any("Lignes sans historique" in caption.value for caption in at.caption)


def test_evolution_renders_series_metrics_and_period(demo_portfolio, monkeypatch):
    from market_screener.data import Sourced

    monkeypatch.setattr(
        pv, "compute", lambda holdings, cash=0.0: (_EVOLUTION_ROWS, None)
    )
    dates = pd.to_datetime(["2026-11-28", "2026-11-29", "2026-11-30"])
    stamp = datetime(2026, 11, 30, tzinfo=timezone.utc)

    def fake_history(symbols, period):
        assert period == "1y"  # défaut « 1 an » des pills
        return {
            "AI.PA": Sourced(
                pd.DataFrame({"Close": [100.0, 101.0, 102.0]}, index=dates),
                "yfinance",
                stamp,
            ),
            "TTE.PA": Sourced(
                pd.DataFrame({"Close": [60.0, 59.0, 58.0]}, index=dates),
                "yfinance",
                stamp,
            ),
        }

    monkeypatch.setattr(pv, "load_history", fake_history)

    at = AppTest.from_string(
        _EVOLUTION_SCRIPT.replace("PORTFOLIO_ID", demo_portfolio.id)
    ).run()
    _assert_no_error(at)

    metrics = [(metric.label, metric.value, metric.delta) for metric in at.metric]
    assert ("Valeur des titres · 1 an", "262,00 €", "+0,77 %") in metrics
    assert ("Début de période", "260,00 €", "") in metrics
    captions = " ".join(caption.value for caption in at.caption)
    assert "espèces (0,00 €) non incluses" in captions


def _evolution_histories():
    from market_screener.data import Sourced

    dates = pd.to_datetime(["2026-11-28", "2026-11-29", "2026-11-30"])
    stamp = datetime(2026, 11, 30, tzinfo=timezone.utc)
    return {
        "AI.PA": Sourced(
            pd.DataFrame({"Close": [100.0, 101.0, 102.0]}, index=dates),
            "yfinance",
            stamp,
        ),
        "TTE.PA": Sourced(
            pd.DataFrame({"Close": [60.0, 59.0, 58.0]}, index=dates),
            "yfinance",
            stamp,
        ),
        "^FCHI": Sourced(
            pd.DataFrame({"Close": [8000.0, 8050.0, 8100.0]}, index=dates),
            "yfinance",
            stamp,
        ),
        "^GSPC": Sourced(
            pd.DataFrame({"Close": [7000.0, 7100.0, 7050.0]}, index=dates),
            "yfinance",
            stamp,
        ),
    }


def test_evolution_facets_render_and_filter_by_symbol(demo_portfolio, monkeypatch):
    monkeypatch.setattr(
        pv, "compute", lambda holdings, cash=0.0: (_EVOLUTION_ROWS, None)
    )
    histories = _evolution_histories()
    fetched: list[tuple] = []

    def fake_history(symbols, period):
        fetched.append(tuple(symbols))
        return histories

    monkeypatch.setattr(pv, "load_history", fake_history)

    at = AppTest.from_string(
        _EVOLUTION_SCRIPT.replace("PORTFOLIO_ID", demo_portfolio.id)
    ).run()
    _assert_no_error(at)

    assert [item.key for item in at.multiselect] == [
        "evolution-facet-domains",
        "evolution-facet-themes",
        "evolution-facet-symbols",
    ]
    assert [item.key for item in at.selectbox] == []
    assert [item.key for item in at.radio] == ["evolution-period"]
    assert at.radio[0].value == "1 an"

    at.multiselect[2].set_value(["Air Liquide (AI.PA)"]).run()
    _assert_no_error(at)

    captions = " ".join(caption.value for caption in at.caption)
    assert "🎯 1 lignes sur 2 retenues — 77 % de la valeur" in captions
    assert "Air Liquide (Industrie & Matériaux · Qualité)" in captions
    assert "hors filtre : Total" in captions
    # Liste explicite des titres du périmètre filtré.
    assert "Titres inclus dans le calcul : Air Liquide (AI.PA)." in captions
    assert "Valeur de la sélection · 1 an" in [metric.label for metric in at.metric]
    # Un seul fetch : le périmètre + les lignes hors périmètre (la courbe du
    # portefeuille complet reste tracée en référence).
    assert fetched[-1] == ("AI.PA", "TTE.PA")
    assert "Ligne émeraude = périmètre filtré" in captions


def test_evolution_facets_union_across_domain_and_symbol(demo_portfolio, monkeypatch):
    """Domaines et titres cochés ensemble → union, pas intersection."""
    monkeypatch.setattr(
        pv, "compute", lambda holdings, cash=0.0: (_EVOLUTION_ROWS, None)
    )
    monkeypatch.setattr(
        pv, "load_history", lambda symbols, period: _evolution_histories()
    )

    at = AppTest.from_string(
        _EVOLUTION_SCRIPT.replace("PORTFOLIO_ID", demo_portfolio.id)
    ).run()
    _assert_no_error(at)

    # L'union « Énergie & Utilities » ∪ « Air Liquide » couvre les deux lignes :
    # pas de N/A, la sélection est pleine.
    at.multiselect[0].set_value(["Énergie & Utilities"]).run()
    at.multiselect[2].set_value(["Air Liquide (AI.PA)"]).run()
    _assert_no_error(at)

    captions = " ".join(caption.value for caption in at.caption)
    assert "🎯 2 lignes sur 2 retenues — 100 % de la valeur" in captions
    assert "Valeur de la sélection · 1 an" in [metric.label for metric in at.metric]


def test_evolution_facets_keep_full_portfolio_as_reference(demo_portfolio, monkeypatch):
    """Facettes actives : portefeuille complet toujours tracé + ligne émeraude."""
    monkeypatch.setattr(
        pv, "compute", lambda holdings, cash=0.0: (_EVOLUTION_ROWS, None)
    )
    monkeypatch.setattr(
        pv, "load_history", lambda symbols, period: _evolution_histories()
    )

    at = AppTest.from_string(
        _EVOLUTION_SCRIPT.replace("PORTFOLIO_ID", demo_portfolio.id)
    ).run()
    _assert_no_error(at)

    at.multiselect[2].set_value(["Air Liquide (AI.PA)"]).run()
    _assert_no_error(at)

    # Les deux périmètres sont chiffrés : portefeuille intégral + sélection.
    labels = [metric.label for metric in at.metric]
    assert "Valeur des titres · 1 an" in labels
    assert "Valeur de la sélection · 1 an" in labels
    captions = " ".join(caption.value for caption in at.caption)
    assert "Ligne émeraude = périmètre filtré" in captions
    assert "portefeuille complet (même période)" in captions
    assert "Sans historique" not in captions


def test_evolution_selection_missing_history_keeps_chart(demo_portfolio, monkeypatch):
    """Régression : un titre sélectionné sans historique ne fait pas
    disparaître le graphique."""
    from market_screener.data import Sourced

    dates = pd.to_datetime(["2026-11-28", "2026-11-29", "2026-11-30"])
    stamp = datetime(2026, 11, 30, tzinfo=timezone.utc)
    histories = {
        "AI.PA": Sourced(
            pd.DataFrame({"Close": [100.0, 101.0, 102.0]}, index=dates),
            "yfinance",
            stamp,
        )
    }

    monkeypatch.setattr(
        pv, "compute", lambda holdings, cash=0.0: (_EVOLUTION_ROWS, None)
    )
    monkeypatch.setattr(pv, "load_history", lambda symbols, period: histories)

    at = AppTest.from_string(
        _EVOLUTION_SCRIPT.replace("PORTFOLIO_ID", demo_portfolio.id)
    ).run()
    _assert_no_error(at)

    # Sélection des deux titres ; Total n'a pas d'historique.
    at.multiselect[2].set_value(["Air Liquide (AI.PA)", "Total (TTE.PA)"]).run()
    _assert_no_error(at)

    assert not [info.value for info in at.info if "N/A" in info.value]
    captions = " ".join(caption.value for caption in at.caption)
    # Le graphique reste affiché (portefeuille complet sur le titre disponible).
    assert "Titres inclus dans le calcul : Air Liquide (AI.PA) · Total (TTE.PA)." in (
        captions
    )
    assert "Lignes sans historique exclues : Total." in captions
    assert "Valeur de la sélection · 1 an" in [metric.label for metric in at.metric]


# --- Achat suggéré avec les espèces ------------------------------------------


_CASH_SUGGESTIONS_SCRIPT = """
from market_screener import portfolio_view as pv
from market_screener import portfolio_store as store
pv._render_cash_suggestions(store.get("PORTFOLIO_ID"))
"""

_SUGGESTION_POOL = [
    pf.CandidatePrice(
        symbol="DSY.PA", name="Dassault", price=100.0, score=90, theme="Croissance"
    ),
    pf.CandidatePrice(
        symbol="SAN.PA", name="Sanofi", price=50.0, score=80, theme="Défensif"
    ),
    pf.CandidatePrice(
        symbol="TTE.PA", name="TotalEnergies", price=10.0, score=70, theme="Valeur"
    ),
]


def test_cash_suggestions_wait_for_ranking_then_compute(demo_portfolio, monkeypatch):
    store.set_cash(demo_portfolio.id, 1000.0)
    monkeypatch.setattr(pv, "_purchase_candidates", lambda portfolio: [])

    at = AppTest.from_string(
        _CASH_SUGGESTIONS_SCRIPT.replace("PORTFOLIO_ID", demo_portfolio.id)
    ).run()
    _assert_no_error(at)

    assert "🛒 Achat suggéré avec les espèces" in [item.value for item in at.subheader]
    assert any("000,00 €" in caption.value for caption in at.caption)
    assert any("n'est pas encore calculé" in info.value for info in at.info)
    button = [b for b in at.button if b.key == "cash-rank"][0]
    assert button.label == "📊 Calculer le classement"

    button.click().run()
    _assert_no_error(at)
    assert at.session_state.filtered_state.get("ideas-ready") is True
    assert any(
        "Aucune idée notée disponible" in warning.value for warning in at.warning
    )


def test_cash_suggestions_table_totals_and_profile_slider(demo_portfolio, monkeypatch):
    store.set_cash(demo_portfolio.id, 1000.0)
    monkeypatch.setattr(
        pv, "_purchase_candidates", lambda portfolio: list(_SUGGESTION_POOL)
    )

    at = AppTest.from_string(
        _CASH_SUGGESTIONS_SCRIPT.replace("PORTFOLIO_ID", demo_portfolio.id)
    )
    at.session_state["ideas-ready"] = True
    at.run()
    _assert_no_error(at)

    # L'encart « Comparer les 5 crans » liste tous les crans, mix et définition.
    comparison = at.dataframe[0].value
    assert len(comparison) == 5
    assert comparison["Cran"].tolist() == [
        stop.label for stop in pf.PURCHASE_PROFILE_STOPS
    ]

    # Cran « Équilibré » par défaut : 35/30/35 sur 1 000 €.
    table = at.dataframe[1].value
    assert table["Ticker"].tolist() == ["DSY.PA", "SAN.PA", "TTE.PA"]
    assert table["Quantité à acheter"].tolist() == [3, 7, 30]
    metrics = [(metric.label, metric.value) for metric in at.metric]
    assert ("Total de l'investissement", "950,00 €") in metrics
    assert ("Reste en espèces", "50,00 €") in metrics
    captions = " ".join(caption.value for caption in at.caption)
    assert "Mix visé" in captions
    assert "⚖️ Équilibré" in captions
    assert "Aucune famille dominante" in captions

    # Le levier « Profil d'achat » change la ligne dominante.
    at.slider[0].set_value(4).run()
    _assert_no_error(at)
    dynamic = at.dataframe[1].value
    assert dynamic.loc[0, "Ticker"] == "DSY.PA"
    assert dynamic.loc[0, "Quantité à acheter"] == 7  # 750 € dynamiques
    assert ("Total de l'investissement", "950,00 €") in [
        (metric.label, metric.value) for metric in at.metric
    ]
