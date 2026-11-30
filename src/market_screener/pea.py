"""Univers PEA : valeurs éligibles et règles d'éligibilité.

L'éligibilité dépend du **siège social** de l'émetteur, pas de la place de
cotation : une société suisse ou britannique cotée à Paris n'est pas éligible,
alors qu'une société néerlandaise ou luxembourgeoise l'est.
"""

from __future__ import annotations

from dataclasses import dataclass

# Pays de l'Union européenne et de l'Espace économique européen.
EEA_COUNTRIES = frozenset(
    {
        "AT",
        "BE",
        "BG",
        "HR",
        "CY",
        "CZ",
        "DK",
        "EE",
        "FI",
        "FR",
        "DE",
        "GR",
        "HU",
        "IE",
        "IT",
        "LV",
        "LT",
        "LU",
        "MT",
        "NL",
        "PL",
        "PT",
        "RO",
        "SK",
        "SI",
        "ES",
        "SE",
        "IS",
        "LI",
        "NO",
    }
)

# ETF éligibles au PEA : liste blanche manuelle, jamais automatique.
ETF_ALLOWLIST = frozenset(
    {
        # ETF synthétiques à siège européen, éligibles PEA.
        "PAEEM.PA",  # Amundi PEA MSCI Emerging Markets
        "PANX.PA",  # Amundi PEA Nasdaq-100
        "PSP5.PA",  # Amundi PEA S&P 500 UCITS ETF (PAE500.PA retiré de Yahoo)
    }
)


@dataclass(frozen=True)
class PeaCandidate:
    """Valeur de l'univers PEA, avec son siège social."""

    symbol: str
    name: str
    country: str
    sector: str
    theme: str
    etf: bool = False


PEA_UNIVERSE: tuple[PeaCandidate, ...] = (
    # France — grandes et moyennes capitalisations
    PeaCandidate("AI.PA", "Air Liquide", "FR", "Chimie", "Qualité"),
    PeaCandidate("MC.PA", "LVMH", "FR", "Luxe", "Qualité"),
    PeaCandidate("SU.PA", "Schneider Electric", "FR", "Industrie", "Qualité"),
    PeaCandidate("ENGI.PA", "Engie", "FR", "Utilities", "Défensif"),
    PeaCandidate("SAF.PA", "Safran", "FR", "Aéronautique", "Qualité"),
    PeaCandidate("EL.PA", "EssilorLuxottica", "FR", "Santé", "Qualité"),
    PeaCandidate("RMS.PA", "Hermès", "FR", "Luxe", "Qualité"),
    PeaCandidate("OR.PA", "L'Oréal", "FR", "Consommation", "Qualité"),
    PeaCandidate("DG.PA", "Vinci", "FR", "Construction", "Qualité"),
    PeaCandidate("ORA.PA", "Orange", "FR", "Télécom", "Défensif"),
    PeaCandidate("VIE.PA", "Veolia", "FR", "Utilities", "Défensif"),
    PeaCandidate("LR.PA", "Legrand", "FR", "Industrie", "Qualité"),
    PeaCandidate("DSY.PA", "Dassault Systèmes", "FR", "Tech", "Croissance"),
    PeaCandidate("TTE.PA", "TotalEnergies", "FR", "Énergie", "Valeur"),
    PeaCandidate("BNP.PA", "BNP Paribas", "FR", "Banque", "Valeur"),
    PeaCandidate("CS.PA", "AXA", "FR", "Assurance", "Valeur"),
    PeaCandidate("CAP.PA", "Capgemini", "FR", "Tech", "Croissance"),
    PeaCandidate("SAN.PA", "Sanofi", "FR", "Santé", "Défensif"),
    PeaCandidate("IPN.PA", "Ipsen", "FR", "Santé", "Défensif"),
    PeaCandidate("VU.PA", "Vusion", "FR", "Tech", "Croissance"),
    PeaCandidate("GTT.PA", "GTT", "FR", "Industrie", "Croissance"),
    PeaCandidate("FGR.PA", "Eiffage", "FR", "Construction", "Valeur"),
    PeaCandidate("IPS.PA", "Ipsos", "FR", "Médias", "Valeur"),
    PeaCandidate("FDJU.PA", "FDJ United", "FR", "Loisirs", "Valeur"),
    PeaCandidate("NRO.PA", "Neurones", "FR", "Tech", "Croissance"),
    PeaCandidate("KER.PA", "Kering", "FR", "Luxe", "Valeur"),
    PeaCandidate("RI.PA", "Pernod Ricard", "FR", "Consommation", "Défensif"),
    PeaCandidate("CA.PA", "Carrefour", "FR", "Distribution", "Valeur"),
    PeaCandidate("ML.PA", "Michelin", "FR", "Auto", "Valeur"),
    PeaCandidate("RNO.PA", "Renault", "FR", "Auto", "Valeur"),
    PeaCandidate("HO.PA", "Thales", "FR", "Défense", "Croissance"),
    PeaCandidate("AM.PA", "Dassault Aviation", "FR", "Défense", "Croissance"),
    PeaCandidate("SGO.PA", "Saint-Gobain", "FR", "Industrie", "Valeur"),
    PeaCandidate("BVI.PA", "Bureau Veritas", "FR", "Services", "Qualité"),
    PeaCandidate("GLE.PA", "Société Générale", "FR", "Banque", "Valeur"),
    PeaCandidate("ACA.PA", "Crédit Agricole", "FR", "Banque", "Valeur"),
    PeaCandidate("ALO.PA", "Alstom", "FR", "Industrie", "Valeur"),
    PeaCandidate("RUI.PA", "Rubis", "FR", "Énergie", "Valeur"),
    PeaCandidate("OVH.PA", "OVHcloud", "FR", "Tech", "Croissance"),
    # Siège statutaire au Luxembourg ou aux Pays-Bas (éligibles).
    # Airbus SE et Ferrari N.V. sont des sociétés de droit néerlandais, même si
    # leur siège opérationnel est en France / en Italie.
    PeaCandidate("ERF.PA", "Eurofins Scientific", "LU", "Santé", "Qualité"),
    PeaCandidate("STMPA.PA", "STMicroelectronics", "NL", "Tech", "Cyclique"),
    PeaCandidate("MT.AS", "ArcelorMittal", "LU", "Industrie", "Cyclique"),
    PeaCandidate("TEN.MI", "Tenaris", "LU", "Industrie", "Cyclique"),
    # Pays-Bas
    PeaCandidate("AIR.PA", "Airbus", "NL", "Aéronautique", "Qualité"),
    PeaCandidate("ASML.AS", "ASML", "NL", "Tech", "Croissance"),
    PeaCandidate("ASM.AS", "ASM International", "NL", "Tech", "Croissance"),
    PeaCandidate("ADYEN.AS", "Adyen", "NL", "Tech", "Croissance"),
    PeaCandidate("WKL.AS", "Wolters Kluwer", "NL", "Services", "Qualité"),
    PeaCandidate("HEIA.AS", "Heineken", "NL", "Consommation", "Défensif"),
    PeaCandidate("INGA.AS", "ING", "NL", "Banque", "Valeur"),
    PeaCandidate("AD.AS", "Ahold Delhaize", "NL", "Distribution", "Défensif"),
    PeaCandidate("PRX.AS", "Prosus", "NL", "Tech", "Croissance"),
    # Allemagne
    PeaCandidate("SAP.DE", "SAP", "DE", "Tech", "Qualité"),
    PeaCandidate("RHM.DE", "Rheinmetall", "DE", "Défense", "Croissance"),
    PeaCandidate("SIE.DE", "Siemens", "DE", "Industrie", "Qualité"),
    PeaCandidate("ALV.DE", "Allianz", "DE", "Assurance", "Valeur"),
    PeaCandidate("MUV2.DE", "Munich Re", "DE", "Assurance", "Valeur"),
    PeaCandidate("DTE.DE", "Deutsche Telekom", "DE", "Télécom", "Défensif"),
    PeaCandidate("IFX.DE", "Infineon", "DE", "Tech", "Cyclique"),
    PeaCandidate("MBG.DE", "Mercedes-Benz", "DE", "Auto", "Cyclique"),
    # Italie
    PeaCandidate("UCG.MI", "UniCredit", "IT", "Banque", "Valeur"),
    PeaCandidate("ISP.MI", "Intesa Sanpaolo", "IT", "Banque", "Valeur"),
    PeaCandidate("ENEL.MI", "Enel", "IT", "Utilities", "Défensif"),
    PeaCandidate("RACE.MI", "Ferrari", "NL", "Auto", "Qualité"),
    PeaCandidate("STLAM.MI", "Stellantis", "NL", "Auto", "Valeur"),
    PeaCandidate("MONC.MI", "Moncler", "IT", "Luxe", "Croissance"),
    # Espagne
    PeaCandidate("ITX.MC", "Inditex", "ES", "Distribution", "Qualité"),
    PeaCandidate("IBE.MC", "Iberdrola", "ES", "Utilities", "Défensif"),
    PeaCandidate("SAN.MC", "Banco Santander", "ES", "Banque", "Valeur"),
    # Danemark
    PeaCandidate("NOVO-B.CO", "Novo Nordisk", "DK", "Santé", "Qualité"),
    PeaCandidate("DSV.CO", "DSV", "DK", "Logistique", "Qualité"),
    PeaCandidate("VWS.CO", "Vestas", "DK", "Énergie", "Croissance"),
)

THEMES = ("Toutes", "Qualité", "Valeur", "Croissance", "Défensif", "Cyclique")

# Définition en une ligne par thème : affichée en infobulle sur les tags des
# cartes Idées PEA et dérivée par la documentation intégrée.
THEME_DEFINITIONS: dict[str, str] = {
    "Croissance": (
        "Croissance des revenus et bénéfices supérieure au marché (tech, "
        "défense) : fort potentiel, valorisations exigeantes."
    ),
    "Cyclique": (
        "Secteurs qui suivent la conjoncture (semi-conducteurs, industrie, "
        "auto) : montent avec le cycle, corrigent en récession."
    ),
    "Défensif": (
        "Demande stable et résiliente en crise (santé, télécom, utilities) : "
        "moins de volatilité, moins de rebond."
    ),
    "Qualité": (
        "Leaders établis avec pouvoir de fixation des prix et bilans solides : "
        "croissance durable, prime de valorisation."
    ),
    "Valeur": (
        "Secteurs rentables et modérément valorisés (énergie, banques, auto) : "
        "dividendes et potentiel de revalorisation."
    ),
}

# Couleur d'affichage par thème, identique sur les tags et la ventilation.
THEME_COLORS: dict[str, str] = {
    "Croissance": "#43a047",
    "Cyclique": "#ef6c00",
    "Défensif": "#1565c0",
    "Qualité": "#8e24aa",
    "Valeur": "#c62828",
}


def is_pea_eligible(candidate: PeaCandidate) -> bool:
    """Vrai si le siège est dans l'UE/EEE ; les ETF passent par la liste blanche."""
    if candidate.etf:
        return candidate.symbol.upper() in ETF_ALLOWLIST
    return candidate.country.upper() in EEA_COUNTRIES


def eligible_universe(
    scope: tuple[str, ...] | None = None,
) -> tuple[PeaCandidate, ...]:
    """Valeurs éligibles du périmètre choisi (section « Univers PEA »).

    ``scope`` est le tuple des clés d'indices activées (ex. ``("CAC 40",
    "DAX")``) ; sans argument, le périmètre persisté est utilisé. Sans base
    (pipeline jamais lancé), c'est la liste curée de 72 valeurs.
    """
    from market_screener import universe

    return universe.effective_universe(scope)


def find(symbol: str) -> PeaCandidate | None:
    wanted = symbol.strip().upper()
    found = next((c for c in PEA_UNIVERSE if c.symbol == wanted), None)
    if found is not None:
        return found
    from market_screener import universe

    return universe.find_in_db(wanted)
