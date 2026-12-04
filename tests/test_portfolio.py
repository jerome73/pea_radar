"""Tests de l'import et de la valorisation du portefeuille (aucun réseau)."""

import io

import pandas as pd
import pytest
from openpyxl import Workbook

from market_screener import portfolio as pf
from market_screener.data import Quote
from market_screener.portfolio import Holding

# --- Lecture et détection -----------------------------------------------------


def make_xlsx(rows) -> bytes:
    workbook = Workbook()
    for row in rows:
        workbook.active.append(row)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


BANK_EXPORT = [
    ["Mon PEA - Positions au 12/11/2026"],
    [],
    ["Compte : PEA n° 00012345"],
    ["Libellé", "Code ISIN", "Qté", "PRU (€)", "Cours", "Valorisation"],
    ["LVMH", "FR0000121014", 5, 612.40, None, None],
    ["TOTALENERGIES SE", "fr0000120271", 40, "52,30", None, None],
    ["AMUNDI PEA S&P 500", "FR0011871128", "150", "1 028,45 €", None, None],
    ["BNP PARIBAS", "PAS-UN-ISIN", 25, None, None, None],
    ["Ligne vendue", "FR0000120073", 0, 10, None, None],
    ["Espèces", None, None, None, None, "1 254,32"],
    ["Total", None, None, None, None, "12 345,67"],
]


def load(rows):
    raw = pf.read_table(make_xlsx(rows), "export.xlsx")
    header = pf.detect_header_row(raw)
    table = pf.apply_header(raw, header)
    return header, table


def test_full_bank_export_is_parsed():
    header, table = load(BANK_EXPORT)
    mapping = pf.detect_columns(list(table.columns))

    holdings, skipped = pf.extract_holdings(table, mapping)

    assert header == 3
    assert mapping == {
        "name": "Libellé",
        "isin": "Code ISIN",
        "symbol": None,
        "quantity": "Qté",
        "unit_cost": "PRU (€)",
    }
    assert holdings == [
        Holding("LVMH", 5.0, "FR0000121014", None, 612.40),
        # « TotalEnergies » commence par « total » mais n'est pas un total
        Holding("TOTALENERGIES SE", 40.0, "FR0000120271", None, 52.30),
        Holding("AMUNDI PEA S&P 500", 150.0, "FR0011871128", None, 1028.45),
        Holding("BNP PARIBAS", 25.0, None, None, None),  # ISIN invalide écarté
    ]
    assert skipped == ["Ligne vendue : quantité absente ou nulle"]


def test_csv_with_semicolons_french_numbers_and_cp1252():
    content = (
        "Valeur;ISIN;Quantité;Prix de revient;Ticker\n"
        "Schneider Electric;FR0000121972;8;1 180,00;su.pa\n"
    ).encode("cp1252")

    raw = pf.read_table(content, "positions.CSV")
    table = pf.apply_header(raw, pf.detect_header_row(raw))
    holdings, _ = pf.extract_holdings(table, pf.detect_columns(list(table.columns)))

    assert holdings == [
        Holding("Schneider Electric", 8.0, "FR0000121972", "SU.PA", 1180.0)
    ]


def test_unsupported_and_corrupt_files():
    with pytest.raises(pf.PortfolioImportError, match="non pris en charge"):
        pf.read_table(b"%PDF", "releve.pdf")
    with pytest.raises(pf.PortfolioImportError, match="illisible"):
        pf.read_table(b"pas un fichier excel", "export.xlsx")


def test_header_not_found():
    raw = pd.DataFrame([["a", "b"], [1, 2]])
    assert pf.detect_header_row(raw) is None


def test_apply_header_makes_unique_non_empty_names():
    raw = pd.DataFrame([["Nom", None, "Nom"], ["x", 1, 2]], dtype=object)
    assert list(pf.apply_header(raw, 0).columns) == ["Nom", "Colonne 2", "Nom (bis)"]


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        ("Qté.", "qte"),
        ("Prix de revient (€)", "prix de revient"),
        ("  Libellé valeur ", "libelle valeur"),
        ("Prix moyen d'achat", "prix moyen d achat"),
        (None, ""),
    ],
)
def test_normalise_header(header, expected):
    assert pf.normalise_header(header) == expected


def test_missing_required_columns():
    table = pd.DataFrame({"Libellé": ["LVMH"]})
    with pytest.raises(pf.PortfolioImportError, match="Quantité"):
        pf.extract_holdings(table, pf.detect_columns(list(table.columns)))

    table = pd.DataFrame({"Quantité": [3]})
    with pytest.raises(pf.PortfolioImportError, match="Libellé, Code ISIN ou Ticker"):
        pf.extract_holdings(table, pf.detect_columns(list(table.columns)))


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (12, 12.0),
        (3.5, 3.5),
        ("1 234,56 €", 1234.56),
        ("1 234,56", 1234.56),
        ("1.234,56", 1234.56),
        ("1,234.56", 1234.56),
        ("52,3", 52.3),
        ("−12,5", -12.5),
        ("—", None),
        ("", None),
        (None, None),
        (True, None),
        (float("nan"), None),
    ],
)
def test_parse_number(value, expected):
    assert pf.parse_number(value) == expected


def test_pick_symbol_prefers_paris():
    assert pf.pick_symbol(["IWDA.L", "IWDA.AS", "CW8.PA"]) == "CW8.PA"
    assert pf.pick_symbol(["IWDA.L", "IWDA.AS"]) == "IWDA.L"
    assert pf.pick_symbol([]) is None


# --- Valorisation -------------------------------------------------------------


def quote(symbol, price, previous, currency="EUR"):
    return Quote(symbol=symbol, price=price, previous_close=previous, currency=currency)


def test_value_portfolio_totals_weights_and_extremes():
    holdings = [
        Holding("LVMH", 5, symbol="MC.PA", unit_cost=600.0),
        Holding("Total", 40, symbol="TTE.PA", unit_cost=50.0),
        Holding("Inconnu", 3, symbol="XXX"),
        Holding("Sans ticker", 2),
    ]
    quotes = {
        "MC.PA": quote("MC.PA", 400.0, 410.0),  # -10 €/titre
        "TTE.PA": quote("TTE.PA", 55.0, 54.0),  # +1 €/titre
        "XXX": None,
    }

    rows, summary = pf.value_portfolio(holdings, quotes)

    lvmh, total, unknown, no_symbol = rows
    assert lvmh.value == 2000.0 and lvmh.day_change == -50.0
    assert lvmh.gain == -1000.0 and lvmh.gain_percent == pytest.approx(-1 / 3)
    assert total.value == 2200.0 and total.day_change == 40.0
    assert lvmh.weight + total.weight == pytest.approx(1.0)
    assert not unknown.is_priced and not no_symbol.is_priced

    assert summary.total_value == 4200.0
    assert summary.day_change == -10.0
    assert summary.day_change_percent == pytest.approx(-10 / 4210)
    assert summary.total_cost == 5000.0
    assert summary.gain == -800.0
    assert summary.gain_percent == pytest.approx(-0.16)
    assert (summary.holdings_count, summary.priced_count) == (4, 2)
    assert summary.best is total and summary.worst is lvmh
    assert summary.unpriced == ("Inconnu", "Sans ticker")


def test_value_portfolio_keeps_three_decimal_prices():
    """Cours à 3 décimales (Inventiva, Carbios, Prosus) : pas de troncature —
    1.237 × 1000 = 1 237,00 et le +/- sur le PRU 3 décimales est exact."""
    holdings = [Holding("Inventiva", 1000, symbol="INVT.PA", unit_cost=1.234)]
    quotes = {"INVT.PA": quote("INVT.PA", 1.237, 1.234)}

    rows, summary = pf.value_portfolio(holdings, quotes)

    row = rows[0]
    assert row.price == 1.237
    assert row.value == pytest.approx(1237.0)
    assert row.gain == pytest.approx(3.0)  # (1.237 − 1.234) × 1000
    assert summary.total_value == 1237.0


def test_value_portfolio_uses_official_close_after_market_close():
    """Marché fermé : la valorisation repose sur la clôture officielle."""
    holdings = [Holding("Vinci", 10, symbol="DG.PA", unit_cost=100.0)]
    closed = Quote(
        symbol="DG.PA",
        price=101.2,
        previous_close=100.0,
        currency="EUR",
        market_state="CLOSED",
        official_close=100.5,
    )

    rows, summary = pf.value_portfolio(holdings, {"DG.PA": closed})

    row = rows[0]
    assert row.price == 100.5
    assert row.value == pytest.approx(1005.0)
    assert summary.total_value == 1005.0
    # La variation du jour reste calculée sur le dernier trade Yahoo
    # (1,2 € par titre × 10 titres).
    assert row.day_change == pytest.approx(12.0)


def test_value_portfolio_keeps_live_price_during_session():
    """En séance : la clôture officielle éventuelle est ignorée."""
    holdings = [Holding("Vinci", 10, symbol="DG.PA", unit_cost=100.0)]
    live = Quote(
        symbol="DG.PA",
        price=101.2,
        previous_close=100.0,
        currency="EUR",
        market_state="REGULAR",
        official_close=100.5,
    )

    rows, summary = pf.value_portfolio(holdings, {"DG.PA": live})

    assert rows[0].price == 101.2
    assert rows[0].value == pytest.approx(1012.0)
    assert summary.total_value == 1012.0


def test_round_price_keeps_three_decimals():
    assert pf.round_price(1.234) == 1.234
    assert pf.round_price(2.3456) == 2.3456
    assert pf.round_price(1.23456) == 1.2346
    assert pf.round_price(612.4) == 612.4


def test_value_portfolio_adds_cash_to_total_without_changing_weights():
    holdings = [Holding("LVMH", 5, symbol="MC.PA", unit_cost=600.0)]
    quotes = {"MC.PA": quote("MC.PA", 400.0, 410.0)}

    rows, summary = pf.value_portfolio(holdings, quotes, cash=250.5)

    assert summary.holdings_value == 2000.0
    assert summary.cash == 250.5
    assert summary.total_value == 2250.5
    assert rows[0].weight == pytest.approx(1.0)
    assert summary.day_change_percent == pytest.approx(-50 / 2050)


def test_extract_cash_reads_especes_row():
    _, table = load(BANK_EXPORT)
    mapping = pf.detect_columns(list(table.columns))

    assert pf.extract_cash(table, mapping) == 1254.32


def test_extract_cash_without_cash_row_returns_float_zero():
    """Sans ligne « Espèces », il faut un ``0.0`` float (et non un int ``0``) :
    le widget st.number_input (min_value/step en floats) rejetait l'int
    (StreamlitMixedNumericTypesError) et bloquait l'import."""
    table = pd.DataFrame(
        {
            "Libellé": ["LVMH"],
            "Qté": [5],
            "PRU (€)": [612.40],
        }
    )
    mapping = pf.detect_columns(list(table.columns))

    cash = pf.extract_cash(table, mapping)
    assert cash == 0.0
    assert isinstance(cash, float)


def test_value_portfolio_converts_currencies_and_pence():
    holdings = [
        Holding("ETF US", 10, symbol="SPY", unit_cost=400.0),
        Holding("ETF Londres", 100, symbol="IWDA.L"),
        Holding("Sans taux", 1, symbol="CHF1"),
    ]
    quotes = {
        "SPY": quote("SPY", 500.0, 490.0, "USD"),
        "IWDA.L": quote("IWDA.L", 8000.0, 8000.0, "GBp"),  # 80 GBP
        "CHF1": quote("CHF1", 10.0, 10.0, "CHF"),
    }

    rows, summary = pf.value_portfolio(holdings, quotes, {"USD": 0.9, "GBP": 1.2})

    assert rows[0].value == pytest.approx(4500.0)
    assert rows[0].day_change == pytest.approx(90.0)
    assert rows[0].gain == pytest.approx(500.0)
    assert rows[1].value == pytest.approx(9600.0)  # 100 × 80 GBP × 1,2
    assert not rows[2].is_priced
    assert summary.unpriced == ("Sans taux",)


def test_fx_symbol():
    assert pf.fx_symbol("USD") == "USDEUR=X"
    assert pf.fx_symbol("GBp") == "GBPEUR=X"


def test_empty_portfolio():
    rows, summary = pf.value_portfolio([], {})
    assert rows == []
    assert summary.total_value == 0
    assert summary.day_change is None and summary.gain is None
    assert summary.best is None

    _, with_cash = pf.value_portfolio([], {}, cash=100)
    assert with_cash.holdings_value == 0
    assert with_cash.cash == 100
    assert with_cash.total_value == 100


# --- Sauvegarde ---------------------------------------------------------------


def test_save_load_forget(tmp_path):
    path = tmp_path / "sub" / "portefeuille.json"
    holdings = [Holding("LVMH", 5, "FR0000121014", "MC.PA", 612.4)]

    assert pf.load_saved(path) == []
    pf.save(holdings, path)
    assert pf.load_saved(path) == holdings
    pf.forget(path)
    assert not path.exists()
    pf.forget(path)  # idempotent


def test_holdings_from_json_ignores_invalid_entries():
    text = (
        '[{"name": "OK", "quantity": 2}, {"name": "", "quantity": 1},'
        ' {"name": "Zéro", "quantity": 0}, "x", {"quantity": 3}]'
    )
    assert pf.holdings_from_json(text) == [Holding("OK", 2.0)]
    assert pf.holdings_from_json("pas du json") == []
    assert pf.holdings_from_json('{"name": "pas une liste"}') == []
