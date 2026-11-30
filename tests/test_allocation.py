"""Tests de la ventilation par domaine et du profil (aucun réseau)."""

from __future__ import annotations

import pytest

from market_screener import allocation as alloc
from market_screener import pea
from market_screener import portfolio as pf


def row(symbol, weight, name=None, value=None, isin=None, domain=None):
    holding = pf.Holding(
        name or symbol or "Sans ticker",
        1,
        isin=isin,
        symbol=symbol,
        domain=domain,
    )
    return pf.HoldingValuation(
        holding=holding,
        value=weight * 1000 if value is None else value,
        weight=weight,
    )


def test_classify_maps_sectors_etfs_biotech_and_unknown():
    assert alloc.classify("TTE.PA") == "Énergie & Utilities"
    assert alloc.classify("EL.PA") == "Santé"
    assert alloc.classify("DSY.PA") == "Tech & Numérique"
    assert alloc.classify("IPN.PA") == alloc.BIOTECH
    assert alloc.classify(None, "Fonds Biotech Europe") == alloc.BIOTECH
    assert alloc.classify("PSP5.PA") == alloc.DIVERSIFIED
    assert alloc.classify(None, "ETF Monde") == alloc.DIVERSIFIED
    assert alloc.classify("XXX", "Titre inconnu") == alloc.UNCLASSIFIED


def test_domains_cover_all_pea_sectors():
    covered = set().union(*(domain.sectors for domain in alloc.DOMAINS))
    sectors = {candidate.sector for candidate in pea.eligible_universe()}

    assert sectors <= covered


def test_allocate_aggregates_domains_themes_and_unclassified():
    report = alloc.allocate(
        [
            row("MC.PA", 0.4),
            row("TTE.PA", 0.3),
            row("SAN.PA", 0.2),
            row("XXX", 0.1),
        ]
    )

    assert [(item.domain, item.weight) for item in report.allocations] == [
        ("Consommation & Luxe", 0.4),
        ("Énergie & Utilities", 0.3),
        ("Santé", 0.2),
        (alloc.UNCLASSIFIED, 0.1),
    ]
    assert report.allocations[0].lines == 1
    assert report.themes == {"Qualité": 0.4, "Valeur": 0.3, "Défensif": 0.2}
    assert report.families == {"Qualité": 0.4, "Valeur": 0.3, "Défensif": 0.2}
    assert report.classified_weight == pytest.approx(0.9)
    assert report.themed_weight == pytest.approx(0.9)
    assert report.unclassified_weight == pytest.approx(0.1)


def test_allocate_ignores_unpriced_rows_and_groups_duplicate_sectors():
    report = alloc.allocate(
        [
            row("MC.PA", 0.5),
            row("RMS.PA", 0.3),
            pf.HoldingValuation(pf.Holding("Sans cours", 1, symbol="EL.PA")),
        ]
    )

    assert len(report.allocations) == 1
    assert report.allocations[0].lines == 2
    assert report.allocations[0].weight == pytest.approx(0.8)


def test_allocate_collects_line_labels_and_theme_labels():
    report = alloc.allocate(
        [row("MC.PA", 0.4, name="LVMH"), row("RMS.PA", 0.3, name="Hermès")]
    )

    assert len(report.allocations) == 1
    (item,) = report.allocations
    assert item.domain == "Consommation & Luxe"
    assert item.lines == 2
    assert item.labels == ("LVMH (MC.PA)", "Hermès (RMS.PA)")
    # Les libellés de thème suivent le thème du ticker trouvé via pea.find.
    assert pea.find("MC.PA").theme == "Qualité"
    assert report.theme_labels == {"Qualité": ("LVMH (MC.PA)", "Hermès (RMS.PA)")}


def test_allocate_keeps_label_for_line_without_symbol():
    report = alloc.allocate([row(None, 0.5, name="Ligne importée")])

    assert report.allocations[0].labels == ("Ligne importée",)


@pytest.mark.parametrize(
    ("weight", "expected"),
    [
        (0.0, 0.0),
        (0.025, 2.0),
        (0.05, 4.0),
        (0.075, 5.5),
        (0.10, 7.0),
        (0.175, 8.5),
        (0.25, 10.0),
        (0.325, 7.5),
        (0.40, 5.0),
        (0.50, 2.5),
        (0.60, 0.0),
    ],
)
def test_participation_note_is_linear_within_each_zone(weight, expected):
    score, phrase = alloc.participation_note(weight)

    assert score == expected
    assert phrase


def test_participation_note_floors_at_zero_beyond_60_percent():
    score, phrase = alloc.participation_note(0.80)

    assert score == 0.0
    assert "Concentration forte" in phrase


def test_missing_domains_lists_gaps_with_examples_but_not_unclassified():
    report = alloc.allocate(
        [row("MC.PA", 0.4), row("TTE.PA", 0.3), row("SAN.PA", 0.2), row("XXX", 0.1)]
    )

    gaps = alloc.missing_domains(report)
    labels = [gap.domain for gap in gaps]

    assert "Santé" not in labels
    assert alloc.UNCLASSIFIED not in labels
    assert alloc.BIOTECH in labels
    assert "Tech & Numérique" in labels
    biotech = next(gap for gap in gaps if gap.domain == alloc.BIOTECH)
    assert "IPN.PA" in biotech.examples
    assert biotech.reason
    tech = next(gap for gap in gaps if gap.domain == "Tech & Numérique")
    assert "DSY.PA" in tech.examples


def test_profile_is_dynamic_for_growth_themes():
    report = alloc.allocate(
        [row("DSY.PA", 0.5), row("STMPA.PA", 0.2), row("MC.PA", 0.3)]
    )

    profile = alloc.investor_profile(report)

    assert profile.label == "Dynamique"
    assert profile.qualifier == "concentré"
    assert profile.headline == "Dynamique · concentré"
    assert "Famille dominante : Croissance" in profile.detail


def test_profile_is_defensive_for_defensive_and_quality_themes():
    report = alloc.allocate(
        [row("SAN.PA", 0.3), row("MC.PA", 0.3), row("EL.PA", 0.2), row("TTE.PA", 0.2)]
    )

    assert alloc.investor_profile(report).label == "Sécuritaire"


def test_profile_is_value_for_value_themes():
    report = alloc.allocate(
        [row("TTE.PA", 0.4), row("BNP.PA", 0.2), row("MC.PA", 0.2), row("DSY.PA", 0.2)]
    )

    assert alloc.investor_profile(report).label == "Valeur"


def test_profile_is_balanced_when_no_theme_family_dominates():
    report = alloc.allocate(
        [
            row("DSY.PA", 0.18),
            row("STMPA.PA", 0.16),
            row("SAN.PA", 0.17),
            row("AI.PA", 0.16),
            row("TTE.PA", 0.17),
            row("BNP.PA", 0.16),
        ]
    )

    profile = alloc.investor_profile(report)

    assert profile.label == "Équilibré"
    assert profile.qualifier is None
    assert profile.headline == "Équilibré"


def test_profile_flags_diversified_portfolios():
    rows = [
        row("MC.PA", 0.125),
        row("TTE.PA", 0.125),
        row("SAN.PA", 0.125),
        row("DSY.PA", 0.125),
        row("BNP.PA", 0.125),
        row("AIR.PA", 0.125),
        row("ML.PA", 0.125),
        row("ORA.PA", 0.125),
    ]

    profile = alloc.investor_profile(alloc.allocate(rows))

    assert profile.qualifier == "diversifié"
    assert profile.headline == "Équilibré · diversifié"


def test_profile_uses_final_domains_not_pea_themes():
    report = alloc.allocate(
        [
            row("IPN.PA", 0.15),
            row("NOVO-B.CO", 0.15),
            row(None, 0.05, name="Moderna Inc"),
            row("SAN.PA", 0.3),
            row("MC.PA", 0.2),
            row("TTE.PA", 0.15),
        ]
    )

    profile = alloc.investor_profile(report)

    assert profile.label == "Dynamique"
    assert profile.sleeve is not None
    assert "35" in profile.sleeve
    assert profile.headline.endswith(profile.sleeve)


def test_profile_biotech_below_threshold_keeps_defensive_label():
    report = alloc.allocate([row("IPN.PA", 0.2), row("SAN.PA", 0.5), row("MC.PA", 0.3)])

    profile = alloc.investor_profile(report)

    assert profile.label == "Sécuritaire"
    assert profile.sleeve is None
    assert profile.note is None


def test_profile_biotech_at_threshold_flips_value_or_secure_label():
    report = alloc.allocate(
        [
            row("IPN.PA", 0.3),
            row("TTE.PA", 0.4),
            row("BNP.PA", 0.2),
            row("SAN.PA", 0.1),
        ]
    )

    profile = alloc.investor_profile(report)

    assert profile.label == "Équilibré"
    assert profile.sleeve is not None
    assert "30" in profile.sleeve
    assert "à doser" in profile.note


def test_profile_biotech_top_domain_is_dynamic():
    report = alloc.allocate(
        [
            row("IPN.PA", 0.3),
            row("TTE.PA", 0.25),
            row("BNP.PA", 0.25),
            row("SAN.PA", 0.2),
        ]
    )

    profile = alloc.investor_profile(report)

    assert profile.label == "Dynamique"
    assert profile.sleeve is not None
    assert "30" in profile.sleeve


def test_profile_manual_domain_override_changes_families():
    report = alloc.allocate(
        [
            row("TTE.PA", 0.4, domain=alloc.BIOTECH),
            row("SAN.PA", 0.3),
            row("MC.PA", 0.2),
            row("BNP.PA", 0.1),
        ]
    )

    profile = alloc.investor_profile(report)

    assert profile.label == "Dynamique"
    assert profile.sleeve is not None
    assert "40" in profile.sleeve


def test_profile_is_not_determined_for_neutral_etf_only():
    report = alloc.allocate([row("PSP5.PA", 1.0)])

    profile = alloc.investor_profile(report)

    assert profile.label == "Non déterminé"
    assert profile.sleeve is None


def test_profile_flags_outside_universe_as_indicative():
    report = alloc.allocate([row("PSP5.PA", 0.5), row("XXX", 0.3), row("SAN.PA", 0.2)])

    profile = alloc.investor_profile(report)

    assert profile.note is not None
    assert "indicatif" in profile.note


def test_empty_portfolio_has_no_profile_and_all_gaps():
    report = alloc.allocate([])

    profile = alloc.investor_profile(report)
    assert profile.label == "Non déterminé"
    assert profile.headline == "Non déterminé"
    assert len(alloc.missing_domains(report)) == len(alloc.DOMAINS)


def test_biotech_names_are_detected_without_a_ticker():
    for name in (
        "Moderna Inc",
        "BioNTech SE",
        "Ipsen SA",
        "Novo Nordisk",
        "Genmab",
        "ArgenX",
        "UCB SA",
        "CRISPR Therapeutics",
        "Fonds mRNA Europe",
        "ETF Biotechnologies",
    ):
        assert alloc.classify(None, name) == alloc.BIOTECH, name


def test_biotech_isin_is_detected_without_ticker_or_name():
    for isin in ("FR0000253004", "DK0060534915", "US60770K1079"):
        assert alloc.classify(None, "Ligne importée", isin=isin) == alloc.BIOTECH
    assert alloc.classify(None, "Ligne importée", isin="BE0001234567") == (
        alloc.UNCLASSIFIED
    )


def test_thematic_etf_is_not_hidden_by_generic_etf_rule():
    assert alloc.classify(None, "ETF Santé Europe") == "Santé"
    assert alloc.classify(None, "ETF Tech & Numérique") == "Tech & Numérique"
    assert alloc.classify("PSP5.PA", "Amundi PEA ETF Biotech") == alloc.BIOTECH
    assert alloc.classify("PSP5.PA") == alloc.DIVERSIFIED


def test_manual_domain_overrides_detection_and_is_reported():
    domain, source = alloc._classify_with_source(
        "TTE.PA", "TotalEnergies", domain=alloc.BIOTECH
    )

    assert domain == alloc.BIOTECH
    assert source == "domaine"
    report = alloc.allocate([row("TTE.PA", 1.0, domain=alloc.BIOTECH)])
    assert report.allocations[0].domain == alloc.BIOTECH
    assert report.allocations[0].source == "domaine"
    assert alloc.BIOTECH not in [gap.domain for gap in alloc.missing_domains(report)]


def test_unclassified_lines_are_listed_with_identifiers():
    report = alloc.allocate(
        [row(None, 0.29, name="Titre mystère", isin="BE0001234567")]
    )

    assert report.unclassified_weight == pytest.approx(0.29)
    assert len(report.unclassified_lines) == 1
    line = report.unclassified_lines[0]
    assert line.name == "Titre mystère"
    assert line.isin == "BE0001234567"
    assert line.symbol is None
    assert line.weight == pytest.approx(0.29)
    assert alloc.UNCERTAIN_SHARE == 0.10


def test_potential_domain_is_not_recommended_as_missing():
    # Libellé volontairement corrompu : trop éloigné pour classer, assez proche
    # pour soupçonner un domaine déjà détenu.
    report = alloc.allocate([row(None, 0.3, name="engixyze"), row("MC.PA", 0.7)])

    assert report.unclassified_weight == pytest.approx(0.3)
    assert "Énergie & Utilities" in report.potential_domains
    assert "Énergie & Utilities" not in [
        gap.domain for gap in alloc.missing_domains(report)
    ]


def test_held_biotech_is_never_recommended_as_missing():
    report = alloc.allocate([row(None, 0.3, name="Moderna"), row("MC.PA", 0.7)])
    domains = {item.domain for item in report.allocations}

    assert alloc.BIOTECH in domains
    assert alloc.BIOTECH not in [gap.domain for gap in alloc.missing_domains(report)]


def test_unknown_name_without_hint_stays_unclassified():
    assert alloc.classify(None, "Titre mystère") == alloc.UNCLASSIFIED


# --- Toile d'araignée -----------------------------------------------------------


def test_radar_axes_have_five_families_and_diversification():
    report = alloc.allocate(
        [row("MC.PA", 0.4), row("TTE.PA", 0.3), row("SAN.PA", 0.2), row("XXX", 0.1)]
    )

    axes = dict(alloc.radar_axes(report))

    assert tuple(axes) == (
        *alloc.RADAR_FAMILIES,
        alloc.RADAR_DIVERSIFICATION,
    )
    # Parts relatives aux titres classés (le non classé sort de la base).
    assert axes["Qualité"] == pytest.approx(44.4)
    assert axes["Valeur"] == pytest.approx(33.3)
    assert axes["Défensif"] == pytest.approx(22.2)
    assert axes["Croissance"] == 0.0
    assert axes["Cyclique"] == 0.0


def test_radar_family_axes_ignore_etfs_and_unclassified():
    report = alloc.allocate(
        [
            row("PSP5.PA", 0.4),  # ETF neutre
            row("XXX", 0.3),  # non classé
            row("TTE.PA", 0.2),
            row("MC.PA", 0.1),
        ]
    )

    axes = dict(alloc.radar_axes(report))

    assert axes["Valeur"] == pytest.approx(66.7)
    assert axes["Qualité"] == pytest.approx(33.3)


def test_radar_diversification_scales_with_breadth_and_balance():
    concentrated = dict(
        alloc.radar_axes(alloc.allocate([row("TTE.PA", 0.9), row("SAN.PA", 0.1)]))
    )
    even4 = dict(
        alloc.radar_axes(
            alloc.allocate(
                [
                    row("MC.PA", 0.25),
                    row("TTE.PA", 0.25),
                    row("SAN.PA", 0.25),
                    row("DSY.PA", 0.25),
                ]
            )
        )
    )
    even8 = dict(
        alloc.radar_axes(
            alloc.allocate(
                [
                    row("MC.PA", 0.125),
                    row("TTE.PA", 0.125),
                    row("SAN.PA", 0.125),
                    row("DSY.PA", 0.125),
                    row("BNP.PA", 0.125),
                    row("AIR.PA", 0.125),
                    row("ML.PA", 0.125),
                    row("ORA.PA", 0.125),
                ]
            )
        )
    )

    key = alloc.RADAR_DIVERSIFICATION
    assert concentrated[key] < 10
    assert even4[key] == pytest.approx(42.9, abs=0.1)
    assert even8[key] == pytest.approx(100.0)


def test_radar_diversification_is_zero_with_a_single_domain():
    report = alloc.allocate([row("TTE.PA", 1.0)])

    assert dict(alloc.radar_axes(report))[alloc.RADAR_DIVERSIFICATION] == 0.0


def test_radar_summary_describes_dominant_family_and_diversification():
    report = alloc.allocate(
        [row("DSY.PA", 0.5), row("SAN.PA", 0.3), row("TTE.PA", 0.2)]
    )
    profile = alloc.investor_profile(report)

    summary = alloc.radar_summary(report, profile)

    assert "Profil Dynamique" in summary
    assert "Croissance" in summary
    assert "Diversification" in summary
    assert "3 domaine" in summary


def test_radar_summary_mentions_biotech_sleeve():
    report = alloc.allocate(
        [row("IPN.PA", 0.3), row("TTE.PA", 0.4), row("BNP.PA", 0.2), row("SAN.PA", 0.1)]
    )
    profile = alloc.investor_profile(report)

    summary = alloc.radar_summary(report, profile)

    assert "biotech" in summary
    assert "pôle dynamique" in summary


def test_radar_summary_is_empty_portfolio_friendly():
    report = alloc.allocate([row("PSP5.PA", 1.0)])
    profile = alloc.investor_profile(report)

    assert "ne peut" in alloc.radar_summary(report, profile)
