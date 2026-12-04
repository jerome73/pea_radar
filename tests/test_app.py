"""Tests des helpers d'affichage de app.py (sans lancer Streamlit)."""

from datetime import datetime, timedelta, timezone

from market_screener.app import (
    format_number,
    format_price,
    format_signed,
    market_caption,
    search_result_label,
    watchlist_label,
)
from market_screener.data import Quote, SearchResult
from market_screener.refresh import data_stamp


def test_view_labels_are_unique_and_reversible():
    from market_screener.navigation import VIEW_FROM_LABEL, VIEW_LABELS, nav_views

    assert len(set(VIEW_LABELS.values())) == len(VIEW_LABELS)
    assert all(VIEW_FROM_LABEL[label] == view for view, label in VIEW_LABELS.items())
    assert "🔔 Alertes" in VIEW_LABELS.values()
    # Les fonctions clés de la navigation sont icônées.
    for label in (
        "🏠 Accueil",
        "🔎 Screener",
        "💼 Portefeuille",
        "📊 Performance",
        "🧠 Advanced",
        "💡 Idées",
        "📥 Importer",
        "🔔 Alertes",
        "📡 Univers PEA",
    ):
        assert label in VIEW_LABELS.values(), label
    nav_labels = [VIEW_LABELS[view] for view in nav_views()]
    assert "Documentation" not in nav_labels
    assert "Mode d'emploi" not in nav_labels
    assert "À propos de l'auteur" not in nav_labels


def test_data_stamp_shortens_today_and_dates_older_entries():
    now = datetime.now().astimezone()
    old = now - timedelta(days=3)

    assert data_stamp(now) == now.strftime("%H:%M")
    assert data_stamp(old) == old.strftime("%d/%m %H:%M")
    assert data_stamp(None) == "—"


# --- Formatage du cours et de la recherche -----------------------------------


def test_format_number_uses_french_conventions():
    assert format_number(12345.6) == "12 345,60"
    assert format_number(0.5, decimals=1) == "0,5"


def test_format_price_uses_three_decimals_only_when_needed():
    # Tick 0,001 € d'Euronext pour les petits cours (Inventiva, Carbios, Prosus).
    assert format_price(1.234) == "1,234"
    assert format_price(2.345) == "2,345"
    # 3ᵉ décimale nulle : affichage classique à 2 décimales.
    assert format_price(612.4) == "612,40"
    assert format_price(0.5) == "0,50"
    assert format_price(4.0) == "4,00"


def test_format_signed_uses_ascii_minus_for_streamlit_colours():
    assert format_signed(-1.52785, suffix=" %") == "-1,53 %"
    assert format_signed(5.34, suffix=" USD") == "+5,34 USD"
    assert format_signed(0.0) == "+0,00"


def test_search_result_label():
    full = SearchResult("MC.PA", "LVMH", "Paris", "Action")
    assert search_result_label(full) == "LVMH — MC.PA (Paris · Action)"
    assert search_result_label(SearchResult("X", "Société X")) == "Société X — X"


def test_market_caption_converts_to_exchange_timezone():
    quote = Quote(
        symbol="AAPL",
        price=1.0,
        market_time=datetime(2026, 11, 5, 21, 0, tzinfo=timezone.utc),
        timezone_name="America/New_York",
        market_state="REGULAR",
        delay_minutes=15,
    )

    assert market_caption(quote) == (
        "Marché ouvert · dernière cotation 05/11/2026 16:00 (America/New_York)"
        " · données différées de 15 min"
    )


def test_market_caption_handles_unknown_timezone_and_realtime():
    quote = Quote(
        symbol="X",
        price=1.0,
        market_time=datetime(2026, 11, 5, 21, 0, tzinfo=timezone.utc),
        timezone_name="Not/AZone",
        delay_minutes=0,
    )

    assert (
        market_caption(quote) == "dernière cotation 05/11/2026 21:00 (UTC) · temps réel"
    )


def test_watchlist_label_colours_day_change():
    up = Quote(symbol="MC.PA", price=404.0, previous_close=400.0, currency="EUR")
    down = Quote(symbol="AAPL", price=344.17, previous_close=349.51, currency="USD")

    assert watchlist_label("MC.PA", up) == "**MC.PA** · 404,00 EUR · :green[+1,00 %]"
    assert watchlist_label("AAPL", down) == "**AAPL** · 344,17 USD · :red[-1,53 %]"


def test_watchlist_label_without_quote_or_previous_close():
    assert watchlist_label("XYZ", None) == "**XYZ** · cours indisponible"
    assert watchlist_label("XYZ", Quote(symbol="XYZ", price=5.0)) == "**XYZ** · 5,00"


def test_euro_and_percent_formatting():
    from market_screener.formatting import format_euros, format_percent

    assert format_euros(17890.931) == "17 890,93 €"
    assert format_euros(-29.15, signed=True) == "-29,15 €"
    assert format_percent(0.0153) == "+1,53 %"
    assert format_percent(0.25, signed=False) == "25,00 %"


def test_portfolio_dataframe_columns_and_styling():
    from market_screener.portfolio import Holding, value_portfolio
    from market_screener.portfolio_view import holdings_dataframe, style_holdings

    rows, _ = value_portfolio(
        [Holding("LVMH", 5, symbol="MC.PA", unit_cost=600.0), Holding("X", 1.5)],
        {"MC.PA": Quote(symbol="MC.PA", price=400.0, previous_close=410.0)},
    )
    df = holdings_dataframe(rows)

    assert list(df["Ticker"]) == ["MC.PA", ""]
    assert df.loc[0, "Valeur (€)"] == 2000.0
    html = style_holdings(df).to_html()
    assert "2 000,00" in html
    assert "-1 000,00" in html  # plus-value latente
    assert "1,5000" in html  # quantité fractionnaire
    assert "color: #cf222e" in html  # baisse en rouge
    assert "None" not in html and "nan" not in html
    assert "—" in html  # valeurs manquantes


def test_portfolio_dataframe_shows_advice_and_reasoning():
    from market_screener.analysis import ACTION_STRENGTHEN, Recommendation
    from market_screener.portfolio import Holding, value_portfolio
    from market_screener.portfolio_view import holdings_dataframe, style_holdings

    rows, _ = value_portfolio(
        [Holding("LVMH", 5, symbol="MC.PA", unit_cost=600.0), Holding("X", 1.5)],
        {"MC.PA": Quote(symbol="MC.PA", price=400.0, previous_close=410.0)},
    )
    recommendations = {
        "MC.PA": Recommendation(ACTION_STRENGTHEN, "Long terme favorable.")
    }

    df = holdings_dataframe(rows, recommendations)

    assert df.loc[0, "Avis"] == "🟢 À renforcer"
    assert df.loc[0, "Pourquoi"] == "Long terme favorable."
    # Ligne sans ticker : repli sur « À garder », jamais de vente sans données.
    assert "À garder" in df.loc[1, "Avis"]
    assert "Données insuffisantes" in df.loc[1, "Pourquoi"]
    html = style_holdings(df).to_html()
    assert "🟢 À renforcer" in html
    assert "color: #1a7f37" in html


def test_filter_holdings_by_query_and_advice():
    from market_screener.analysis import ACTION_KEEP, ACTION_STRENGTHEN, Recommendation
    from market_screener.portfolio import Holding, value_portfolio
    from market_screener.portfolio_view import filter_holdings, holdings_dataframe

    rows, _ = value_portfolio(
        [
            Holding("LVMH", 5, symbol="MC.PA", unit_cost=600.0),
            Holding("TotalEnergies", 10, symbol="TTE.PA", unit_cost=50.0),
        ],
        {
            "MC.PA": Quote(symbol="MC.PA", price=400.0, previous_close=410.0),
            "TTE.PA": Quote(symbol="TTE.PA", price=55.0, previous_close=54.0),
        },
    )
    recommendations = {
        "MC.PA": Recommendation(ACTION_STRENGTHEN, "Favorable."),
        "TTE.PA": Recommendation(ACTION_KEEP, "Mitigé."),
    }
    df = holdings_dataframe(rows, recommendations)

    by_name, name_df = filter_holdings(rows, df, "lvmh", "Tous")
    assert [r.holding.symbol for r in by_name] == ["MC.PA"]
    assert len(name_df) == 1

    by_ticker, ticker_df = filter_holdings(rows, df, "tte", "Tous")
    assert [r.holding.symbol for r in by_ticker] == ["TTE.PA"]
    assert len(ticker_df) == 1

    kept, kept_df = filter_holdings(rows, df, "", "🟡 À garder")
    assert [r.holding.symbol for r in kept] == ["TTE.PA"]
    assert len(kept_df) == 1

    none_rows, none_df = filter_holdings(rows, df, "inconnu", "Tous")
    assert none_rows == []
    assert none_df.empty


def test_position_summary_aggregates_multiple_lines():
    from market_screener.portfolio import Holding, HoldingValuation
    from market_screener.portfolio_view import _position_summary

    rows = [
        HoldingValuation(
            Holding("LVMH", 2, symbol="MC.PA", unit_cost=600.0),
            value=1000.0,
            weight=0.25,
            gain=-200.0,
        ),
        HoldingValuation(
            Holding("LVMH", 3, symbol="MC.PA", unit_cost=700.0),
            value=1500.0,
            weight=0.25,
            gain=-600.0,
        ),
    ]

    summary = _position_summary(rows)

    assert summary.quantity == 5
    assert summary.pru == 660.0  # (2 × 600 + 3 × 700) / 5
    assert summary.value == 2500.0
    assert summary.weight == 0.5
    assert summary.gain == -800.0
