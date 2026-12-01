"""Tests du pipeline d'univers PEA (hors réseau : toutes les coutures sont simulées)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

from market_screener import universe_pipeline as up

# --- Fixtures -------------------------------------------------------------------------


def _frame(columns: list[str], rows: list[tuple]) -> pd.DataFrame:
    return pd.DataFrame(rows, columns=columns)


def _fake_history(
    tickers: tuple[str, ...], days: int = 250, turnover: float = 1_000_000
):
    index = pd.date_range(end=pd.Timestamp.now().normalize(), periods=days, freq="D")
    data: dict = {}
    for ticker in tickers:
        data[(ticker, "Close")] = 20.0
        data[(ticker, "Volume")] = turnover / 20.0
    return pd.DataFrame(data, index=index)


@pytest.fixture
def env(tmp_path, monkeypatch):
    """Base, cache et dictionnaire de tickers isolés dans tmp_path."""
    monkeypatch.setenv(up.ENV_PATH, str(tmp_path / "pea_universe.db"))
    monkeypatch.setenv(up.ENV_CACHE, str(tmp_path / "cache"))
    monkeypatch.setenv(up.ENV_TICKER_MAP, str(tmp_path / "ticker_map.json"))
    monkeypatch.setattr(up, "MIN_TOTAL_ROWS", 5)
    return tmp_path


@pytest.fixture
def offline(monkeypatch):
    """Coutures réseau simulées : Wikipédia, yfinance, pauses.

    ``offline.register(index_key, tables, items)`` alimente une page
    Wikipédia ; toute page non enregistrée est « illisible ».
    """
    wiki: dict[str, tuple[list, list]] = {}
    state = SimpleNamespace(wiki_calls=0)

    def fake_fetch(url: str) -> tuple[list, list]:
        state.wiki_calls += 1
        return wiki.get(url, ([], []))

    def fake_history(tickers: tuple[str, ...], start) -> pd.DataFrame:
        return _fake_history(tickers)

    monkeypatch.setattr(up, "_fetch_wiki", fake_fetch)
    monkeypatch.setattr(up, "_download_history", fake_history)
    monkeypatch.setattr(up, "_fx_rates", lambda: {})
    monkeypatch.setattr(up, "_search_yahoo", lambda name: None)
    monkeypatch.setattr(up, "_sleep", lambda seconds: None)

    def register(index_key: str, tables: list, items: list | None = None) -> None:
        index_def = up.index_def(index_key)
        assert index_def is not None
        wiki[index_def.url] = (tables, items or [])

    def clear() -> None:
        wiki.clear()

    return SimpleNamespace(register=register, clear=clear, state=state)


def _read_db(db_file: Path) -> list[dict]:
    import sqlite3

    with sqlite3.connect(str(db_file)) as connection:
        connection.row_factory = sqlite3.Row
        return [dict(row) for row in connection.execute("SELECT * FROM universe")]


# --- Tables de test -------------------------------------------------------------------


def _cac40_table() -> pd.DataFrame:
    return _frame(
        ["Société", "Mnémo", "Secteur"],
        [
            ("LVMH", "MC", "Luxe"),
            ("Air Liquide", "AI", "Chimie"),
            ("STMicroelectronics", "STLAP", "Technologies"),
            ("Euronext", "ENX", "Services"),
            ("Unibail-Rodamco-Westfield", "URW", "Immobilier"),
        ],
    )


def _dax_table() -> pd.DataFrame:
    return _frame(
        ["Name", "Symbol", "Branche", "Sitz (Land)"],
        [
            ("SAP", "SAP", "Technologie", "Deutschland"),
            ("Allianz", "ALV", "Versicherungen", "Deutschland"),
            ("Vonovia", "VNA", "Immobilien", "Deutschland"),
        ],
    )


def _ibex_table() -> pd.DataFrame:
    return _frame(
        ["Ticker", "Empresa", "Sede", "Sector", "ISIN"],
        [
            ("ITX", "Inditex", "Madrid", "Consumo", "ES0109300FJ9"),
            ("SAN", "Banco Santander", "Santander", "Banca", "ES0109166002"),
        ],
    )


def _other_tables() -> dict[str, pd.DataFrame]:
    """Une ligne par « petit » index, pour un monde complet (12 index lisibles).

    Sans eux, 9 index seraient « illisibles » ≥ ½ → le garde-fou d'intégrité
    ferait aborter le run.
    """
    specs = (
        ("FTSE MIB", "Enel", "ENEL.MI"),
        ("SBF 120", "Danone", "BN"),
        ("CAC Mid 60", "Safran", "SAF"),
        ("AEX", "ASML", "ASML"),
        ("BEL 20", "AB InBev", "ABI"),
        ("ATX", "OMV", "OMV"),
        ("OMXS30", "Volvo B", "VOLV B"),
        ("Helsinki 25", "Nokia", "NOKIA"),
        ("CPH 25", "Novo Nordisk B", "NOVO B"),
    )
    return {
        index_key: _frame(["Name", "Ticker", "Sector"], [(name, symbol, "Technology")])
        for index_key, name, symbol in specs
    }


# --- Unitaires ------------------------------------------------------------------------


def test_to_yahoo_ticker() -> None:
    assert up.to_yahoo_ticker("NOVO B", ".CO") == "NOVO-B.CO"
    assert up.to_yahoo_ticker("MUV2", ".DE") == "MUV2.DE"
    assert up.to_yahoo_ticker("ENEL.MI", ".MI") == "ENEL.MI"
    assert up.to_yahoo_ticker("STMMI", ".MI") == "STMMI.MI"
    assert up.to_yahoo_ticker("ATCO A", ".ST") == "ATCO-A.ST"


def test_name_key() -> None:
    assert up.name_key("KONE Oyj") == "kone"
    assert up.name_key("Carlsberg B") == "carlsberg b"
    assert up.name_key("Carlsberg A") == "carlsberg a"
    assert up.name_key("STMicroelectronics") == up.name_key("STMicroelectronics")
    assert up.name_key("L'Oréal") == up.name_key("L'OREAL")


def test_is_reit() -> None:
    assert up.is_reit("Vonovia SE", "Immobilien")
    assert up.is_reit("CA Immo", None)
    assert up.is_reit("Aedifica", "vastgoed")
    assert not up.is_reit("SAP SE", "Technologie")
    assert not up.is_reit("Air Liquide", "Chimie")


def test_foreign_sector_mapping() -> None:
    assert up._foreign_sector("Technologie") == "Tech"
    assert up._foreign_sector("Versicherungen") == "Assurance"
    assert up._foreign_sector("Edelmetalle & Grundstoffe") == "Chimie"
    assert up._foreign_sector("Consumo") == "Consommation"
    assert up._foreign_sector("Secteur inconnu xyz") is None


def test_country_names_includes_english() -> None:
    # Les exports CSV (iShares) listent les pays en anglais.
    assert up.COUNTRY_NAMES["belgium"] == "BE"
    assert up.COUNTRY_NAMES["germany"] == "DE"
    assert up.COUNTRY_NAMES["united kingdom"] == "GB"
    assert up.COUNTRY_NAMES["switzerland"] == "CH"


def test_single_column_names_navbox() -> None:
    frame = pd.DataFrame(
        {
            "": [
                "Novo Nordisk B",
                "DSV",
                "Carlsberg B",
                "Genmab",
                "NKT",
                "Ørsted",
                "Tryg",
                "Coloplast B",
                "Danish Wind",
                "Bavarian Nordic",
            ]
        }
    )
    index_def = up.index_def("CPH 25")
    assert index_def is not None
    rows = up._parse_table(frame, index_def)
    names = [row.name for row in rows]
    assert len(rows) == 10
    assert "Novo Nordisk B" in names


def test_names_with_sector_separator() -> None:
    frame = pd.DataFrame(
        {
            "": [
                "AB Inbev - brouwerij",
                "Ageas - verzekeringen",
                "UCB - chemie en farma",
                "Solvay - chemie",
                "Elia - netbeheer",
                "KBC - financiën",
                "Sofina - holding",
                "Umicore - non-ferro",
                "Melexis - sensoren",
                "Lotus Bakeries - voedingsmiddelen",
            ]
        }
    )
    index_def = up.index_def("BEL 20")
    assert index_def is not None
    rows = up._parse_table(frame, index_def)
    first = next(row for row in rows if row.name == "AB Inbev")
    assert first.sector_raw == "brouwerij"
    # Le secteur néerlandais se mappe : brouwerie → consommation.
    sector, theme = up._classify("AB Inbev", "brouwerij")
    assert sector == "Consommation"


# --- Section de composition (HTML Wikipédia)

_PARSOID_PAGE = """
<html><body>
<div class="mw-heading mw-heading2"><h2>Composition</h2>
<span class="mw-editsection">[modifier]</span></div>
<section>
<p>Introduction de la section.</p>
<div class="mw-heading mw-heading3"><h3>Composition actuelle</h3></div>
<section>
<table><tr><th>Société</th><th>Mnémo</th></tr>
<tr><td>LVMH</td><td>MC</td></tr><tr><td>Air Liquide</td><td>AI</td></tr></table>
</section>
</section>
<div class="mw-heading mw-heading2"><h2>Détention étrangère</h2></div>
<section><p>Autre chose.</p></section>
</body></html>
"""


def test_composition_slice_parsoid_subsection_table() -> None:
    """Le rendu Parsoid enveloppe l'en-tête dans un div : la table de la
    sous-section « Composition actuelle » (H3) doit rester dans le slice."""
    fragment = up._composition_slice(_PARSOID_PAGE)
    assert fragment is not None
    assert "<table" in fragment
    assert "LVMH" in fragment
    assert "Détention étrangère" not in fragment


def test_composition_slice_prefers_fragment_with_table() -> None:
    page = (
        "<h2>Composition</h2><p>intro sans table</p>"
        "<h3>Composition actuelle</h3>"
        "<table><tr><td>A</td></tr></table>"
        "<h2>Autre</h2><p>fin</p>"
    )
    fragment = up._composition_slice(page)
    assert fragment is not None
    assert "<table" in fragment


def test_composition_slice_legacy_flat_html() -> None:
    """Ancien HTML (h2/h3 en frères directs) : le slice couvre les H3 enfants."""
    page = (
        "<h2>Composition</h2><p>intro</p>"
        "<h3>Composition actuelle</h3>"
        "<table><tr><td>B</td></tr></table>"
        "<h2>Historique</h2><p>fin</p>"
    )
    fragment = up._composition_slice(page)
    assert fragment is not None
    assert "Composition actuelle" in fragment
    assert "Historique" not in fragment


def test_col_index_word_boundary() -> None:
    """« Ticker symbol » (AEX) doit matcher le candidat « ticker »."""
    assert up._col_index(["Company", "Sector", "Ticker symbol"], ("ticker",)) == 2
    assert up._col_index(["Poids indiciel", "Secteur"], ("secteur",)) == 1


def test_composition_slice_prefers_richest_list_without_table() -> None:
    """Sans table, le fragment avec le plus de <li> l'emporte sur l'intro."""
    page = (
        "<h2>Samenstelling</h2><p>Intro sans liste.</p>"
        "<h2>Bedrijven in index</h2>"
        "<ul><li>A</li><li>B</li><li>C</li></ul>"
        "<h2>Koersverloop</h2><p>fin</p>"
    )
    fragment = up._composition_slice(page)
    assert fragment is not None
    assert fragment.count("<li") == 3
    assert "Koersverloop" not in fragment


def test_fetch_wiki_items_scoped_to_composition_section(monkeypatch) -> None:
    page = (
        "<html><body>"
        '<ul id="navbox"><li>Forside</li><li>Kategorier</li><li>Opret konto</li></ul>'
        "<h2>Composition</h2><ul><li>Novo Nordisk B</li><li>DSV</li></ul>"
        "</body></html>"
    )

    class FakeResponse:
        text = page

        def raise_for_status(self) -> None:
            return None

    monkeypatch.setattr(up.requests, "get", lambda *a, **k: FakeResponse())

    tables, items = up._fetch_wiki("https://exemple.wikipedia.org/wiki/Indice")
    assert tables == []
    assert items == ["Novo Nordisk B", "DSV"]


def test_fetch_wiki_without_composition_section_has_no_items(monkeypatch) -> None:
    """Sans section de composition, les <li> de la page (navboxes) sont ignorés."""
    page = (
        "<html><body>"
        "<ul><li>Forside</li><li>Kategorier</li><li>Opret konto</li></ul>"
        "</body></html>"
    )

    class FakeResponse:
        text = page

        def raise_for_status(self) -> None:
            return None

    monkeypatch.setattr(up.requests, "get", lambda *a, **k: FakeResponse())

    tables, items = up._fetch_wiki("https://exemple.wikipedia.org/wiki/SansSection")
    assert tables == []
    assert items == []


def test_history_stats_with_fx() -> None:
    frame = _fake_history(("VOLV-B.ST",), days=250, turnover=100_000)
    days, turnover = up._history_stats(frame, "VOLV-B.ST", "SEK", {"SEK": 0.09})
    assert days == 250
    assert turnover == pytest.approx(9_000.0)
    # Taux de change indisponible : volume inconnu (filtre sauté en aval).
    days, turnover = up._history_stats(frame, "VOLV-B.ST", "SEK", {})
    assert (days, turnover) == (250, None)
    # Ticker absent du téléchargement.
    assert up._history_stats(frame, "MISSING.ST", "SEK", {"SEK": 0.09}) is None


# --- Exécution complète (simulée) -----------------------------------------------------


def test_run_end_to_end(env: Path, offline) -> None:
    offline.register("CAC 40", [_cac40_table()])
    offline.register("DAX", [_dax_table()])
    offline.register("IBEX 35", [_ibex_table()])
    for index_key, table in _other_tables().items():
        offline.register(index_key, [table])

    result = up.run(force=True)
    assert result.ok, result.error
    assert result.skipped is False
    assert result.skipped_indices == []
    db_file = Path(up.db_path())
    assert db_file.exists()
    rows = _read_db(db_file)
    by_ticker = {row["ticker_yf"]: row for row in rows}

    # Valeurs des trois index principaux, avec secteurs et ISIN.
    assert by_ticker["MC.PA"]["name"] == "LVMH"
    assert by_ticker["MC.PA"]["sector"] == "Luxe"
    assert by_ticker["MC.PA"]["country"] == "FR"
    assert by_ticker["MC.PA"]["status"] == "ACTIVE"
    assert by_ticker["MC.PA"]["source_index"] == "CAC 40"
    assert by_ticker["AI.PA"]["sector"] == "Chimie"
    assert by_ticker["ENX.PA"]["name"] == "Euronext"
    assert by_ticker["SAP.DE"]["sector"] == "Tech"
    assert by_ticker["ALV.DE"]["sector"] == "Assurance"
    assert by_ticker["ITX.MC"]["isin"] == "ES0109300FJ9"
    assert by_ticker["ITX.MC"]["source_index"] == "IBEX 35"
    # Les index « petits » sont aussi couverts.
    assert by_ticker["ASML.AS"]["country"] == "NL"
    assert by_ticker["NOVO-B.CO"]["name"] == "Novo Nordisk B"

    # REITs exclus, jamais écrites.
    assert not any(t in by_ticker for t in ("URW.PA", "VNA.DE"))
    excluded_names = {name for name, _ in result.excluded}
    assert "Unibail-Rodamco-Westfield" in excluded_names
    assert "Vonovia" in excluded_names

    # 4 (CAC 40) + 2 (DAX) + 2 (IBEX 35) + 9 (petits) = 17 nouvelles.
    assert result.new_count == 17
    assert result.active_count == 17

    # Second run sans force : cache frais, aucun appel Wikipédia.
    wiki_calls = offline.state.wiki_calls
    again = up.run()
    assert again.ok and again.skipped
    assert offline.state.wiki_calls == wiki_calls


def test_run_integrity_abort_keeps_db(env: Path, offline) -> None:
    # Première exécution valide : monde complet (12 index).
    offline.register("CAC 40", [_cac40_table()])
    offline.register("DAX", [_dax_table()])
    offline.register("IBEX 35", [_ibex_table()])
    for index_key, table in _other_tables().items():
        offline.register(index_key, [table])
    first = up.run(force=True)
    assert first.ok, first.error

    # Exécution dégradée : un seul index lisible → ≥ ½ illisibles → abort.
    offline.clear()
    offline.register(
        "CAC 40", [_frame(["Société", "Mnémo", "Secteur"], [("LVMH", "MC", "Luxe")])]
    )
    second = up.run(force=True)
    assert not second.ok
    assert "intégrité" in second.error
    rows = _read_db(Path(up.db_path()))
    assert sum(1 for row in rows if row["status"] == "ACTIVE") == 17


def test_run_archives_and_keeps_custom(env: Path, offline) -> None:
    import sqlite3

    offline.register("CAC 40", [_cac40_table()])
    offline.register("DAX", [_dax_table()])
    offline.register("IBEX 35", [_ibex_table()])
    for index_key, table in _other_tables().items():
        offline.register(index_key, [table])
    first = up.run(force=True)
    assert first.ok, first.error

    # Ajout manuel (CUSTOM) : jamais modifié par le pipeline.
    db_file = Path(up.db_path())
    with sqlite3.connect(str(db_file)) as connection:
        connection.execute(
            "INSERT INTO universe (ticker_yf, name, country, status, last_updated) "
            "VALUES ('XYZ.PA', 'Mon Titre', 'FR', 'CUSTOM', '2026-01-01T00:00:00')"
        )

    # Re-composition : DAX et IBEX 35 disparaissent de la lecture Wikipédia.
    offline.clear()
    offline.register("CAC 40", [_cac40_table()])
    for index_key, table in _other_tables().items():
        offline.register(index_key, [table])
    second = up.run(force=True)
    assert second.ok, second.error
    assert second.archived_count == 4  # SAP, Allianz, Inditex, Santander

    rows = _read_db(db_file)
    statuses = {row["ticker_yf"]: row["status"] for row in rows}
    assert statuses["MC.PA"] == "ACTIVE"
    assert statuses["SAP.DE"] == "ARCHIVED"
    assert statuses["XYZ.PA"] == "CUSTOM"
    # Jamais de suppression : la ligne SAP est encore là, archivée.
    assert any(row["ticker_yf"] == "SAP.DE" for row in rows)

    # Une copie de sauvegarde horodatée a été créée.
    backups = list(db_file.parent.glob("pea_universe.db.bak-*"))
    assert backups


def test_run_no_composition_is_fatal(env: Path, offline) -> None:
    result = up.run(force=True)
    assert not result.ok
    assert not Path(up.db_path()).exists()
    assert "aucune composition" in result.error
    assert len(result.skipped_indices) == len(up.INDEXES)


def test_holdings_csv(env: Path, offline, tmp_path: Path) -> None:
    csv = tmp_path / "positions.csv"
    csv.write_text(
        "Name,ISIN,Country\n"
        "AB InBev,US0008504456,Belgium\n"
        "Vonovia SE,DE000A1ML7T2,Germany\n",
        encoding="utf-8",
    )
    offline.register("CAC 40", [_cac40_table()])
    for index_key, table in _other_tables().items():
        offline.register(index_key, [table])
    result = up.run(force=True, holdings_csv=csv)
    assert result.ok, result.error
    rows = _read_db(Path(up.db_path()))
    by_ticker = {row["ticker_yf"]: row for row in rows}
    # Résolu par le dictionnaire curé, avec l'ISIN et le pays du CSV.
    assert by_ticker["ABI.BR"]["isin"] == "US0008504456"
    assert by_ticker["ABI.BR"]["country"] == "BE"
    # Le ticker est partagé avec l'index BEL 20 : les sources sont fusionnées.
    assert "holdings-csv" in by_ticker["ABI.BR"]["source_index"]
    assert "Vonovia SE" in {name for name, _ in result.excluded}
