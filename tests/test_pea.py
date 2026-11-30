"""Tests de l'univers PEA et de l'éligibilité."""

from __future__ import annotations

from market_screener.pea import (
    EEA_COUNTRIES,
    ETF_ALLOWLIST,
    PEA_UNIVERSE,
    THEME_COLORS,
    THEME_DEFINITIONS,
    THEMES,
    PeaCandidate,
    eligible_universe,
    find,
    is_pea_eligible,
)


def test_universe_has_no_duplicate_symbol():
    symbols = [candidate.symbol for candidate in PEA_UNIVERSE]
    assert len(symbols) == len(set(symbols))


def test_universe_symbols_are_upper_case():
    assert all(
        candidate.symbol == candidate.symbol.upper() for candidate in PEA_UNIVERSE
    )


def test_domicile_outside_eea_is_rejected():
    swiss = PeaCandidate("NESN.SW", "Nestlé", "CH", "Consommation", "Qualité")
    british = PeaCandidate("SHEL.L", "Shell", "GB", "Énergie", "Valeur")

    assert not is_pea_eligible(swiss)
    assert not is_pea_eligible(british)


def test_netherlands_and_luxembourg_are_eligible():
    assert is_pea_eligible(PeaCandidate("ASML.AS", "ASML", "NL", "Tech", "Croissance"))
    assert is_pea_eligible(
        PeaCandidate("MT.AS", "ArcelorMittal", "LU", "Industrie", "Cyclique")
    )


def test_etf_requires_manual_allowlist():
    assert not is_pea_eligible(
        PeaCandidate("CW8.PA", "ETF monde", "FR", "ETF", "Qualité", etf=True)
    )
    allowed = next(iter(ETF_ALLOWLIST))
    assert is_pea_eligible(
        PeaCandidate(allowed, "ETF PEA", "FR", "ETF", "Qualité", etf=True)
    )


def test_eligible_universe_only_contains_eea_seats():
    universe = eligible_universe()
    assert universe
    assert all(candidate.country in EEA_COUNTRIES for candidate in universe)


def test_held_large_caps_are_in_the_universe():
    symbols = {candidate.symbol for candidate in PEA_UNIVERSE}
    assert {"AI.PA", "MC.PA", "SU.PA", "ENGI.PA"} <= symbols


def test_renamed_and_delisted_tickers_are_up_to_date():
    """FDJ.PA et PAE500.PA ne sont plus cotés sur Yahoo (vérifié en 11/2026)."""
    assert "FDJU.PA" in ETF_ALLOWLIST | {candidate.symbol for candidate in PEA_UNIVERSE}
    assert "PSP5.PA" in ETF_ALLOWLIST
    retired = {"FDJ.PA", "PAE500.PA", "EDF.PA"}
    assert not retired & ({c.symbol for c in PEA_UNIVERSE} | ETF_ALLOWLIST)


def test_major_french_caps_are_covered():
    symbols = {candidate.symbol for candidate in PEA_UNIVERSE}
    assert {
        "AIR.PA",
        "CA.PA",
        "ORA.PA",
        "VIE.PA",
        "LR.PA",
        "RNO.PA",
    } <= symbols


def test_find_is_case_insensitive():
    assert find(" asml.as ") is not None
    assert find("INCONNU") is None


def test_theme_definitions_cover_every_theme_once():
    themes = set(THEMES) - {"Toutes"}
    assert set(THEME_DEFINITIONS) == themes
    for theme, definition in THEME_DEFINITIONS.items():
        assert " " in definition, theme
        assert len(definition) < 160, theme


def test_theme_colors_are_hex_and_cover_every_theme():
    themes = set(THEMES) - {"Toutes"}
    assert set(THEME_COLORS) == themes
    for theme, color in THEME_COLORS.items():
        assert color.startswith("#") and len(color) == 7, theme
