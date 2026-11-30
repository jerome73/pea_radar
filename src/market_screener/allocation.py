"""Ventilation d'un portefeuille par domaine et déduction d'un profil.

La taxonomie s'appuie sur les secteurs et thèmes de l'univers PEA déjà présents
dans :mod:`market_screener.pea`. La classification est locale et en cascade :
domaine imposé, ticker, nom, alias thématiques, puis « Non classé ». Aucun appel
réseau n'est nécessaire.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass, field
from difflib import SequenceMatcher

from market_screener import pea
from market_screener import portfolio as pf
from market_screener.formatting import format_percent

UNCLASSIFIED = "Non classé"
DIVERSIFIED = "ETF / Diversifié"
BIOTECH = "Biotechnologies"

# Quelques valeurs de l'univers classées à part, leur secteur PEA étant « Santé ».
BIOTECH_SYMBOLS = frozenset({"IPN.PA", "NOVO-B.CO"})

# Noms et expressions repérés même quand le ticker est absent d'un export.
BIOTECH_NAMES = frozenset(
    {
        "moderna",
        "biontech",
        "ipsen",
        "novo nordisk",
        "genmab",
        "argenx",
        "argen x",
        "ucb",
        "biogen",
        "amgen",
        "gilead",
        "vertex",
        "regeneron",
        "crispr",
        "cellectis",
        "galapagos",
        "alnylam",
        "illumina",
        "biomarin",
        "biotech",
        "biotechnologies",
        "biotechnology",
    }
)
BIOTECH_KEYWORDS = frozenset(
    {
        "biopharma",
        "mrna",
        "genomique",
        "genomic",
        "therapie genique",
        "cell therapy",
        "crispr",
        "oncologie",
        "oncology",
        "immunologie",
        "immunotherapy",
        "vaccin",
        "anticorps",
        "antibody",
    }
)
BIOTECH_TERMS = BIOTECH_NAMES | BIOTECH_KEYWORDS

# ISIN de biotech connues : utile quand un export ne contient que l'ISIN.
# Une correction manuelle reste toujours prioritaire sur cette table.
BIOTECH_ISINS = frozenset(
    {
        "FR0000253004",  # Ipsen
        "DK0060534915",  # Novo Nordisk B
        "DK0010268606",  # Genmab
        "BE0000345116",  # UCB
        "LU1172101275",  # ArgenX
        "US60770K1079",  # Moderna
        "DE0005307785",  # BioNTech
        "FR0010425590",  # Cellectis
        "BE0004119491",  # Galapagos
        "US0905722072",  # Biogen
        "US3755581036",  # Gilead
        "US92532F1003",  # Vertex
        "US17107D1004",  # CRISPR Therapeutics
    }
)

# Domaines repérables par le libellé, du plus spécifique au plus général.
DOMAIN_KEYWORDS: tuple[tuple[str, frozenset[str]], ...] = (
    (
        "Tech & Numérique",
        frozenset(
            {
                "tech",
                "technology",
                "software",
                "logiciel",
                "cloud",
                "digital",
                "semiconductor",
                "nasdaq 100",
            }
        ),
    ),
    (
        "Énergie & Utilities",
        frozenset(
            {
                "energy",
                "energie",
                "utilities",
                "oil",
                "petrole",
                "electricite",
                "electric",
            }
        ),
    ),
    (
        "Finance",
        frozenset(
            {"bank", "banque", "insurance", "assurance", "financial", "financier"}
        ),
    ),
    (
        "Défense & Aéronautique",
        frozenset(
            {"defense", "aerospace", "aeronautique", "airbus", "thales", "rheinmetall"}
        ),
    ),
    (
        "Auto & Mobilité",
        frozenset({"automotive", "automobile", "mobility", "renault", "toyota"}),
    ),
    ("Médias & Télécom", frozenset({"telecom", "media", "orange", "deutsche telekom"})),
    (
        "Industrie & Matériaux",
        frozenset(
            {
                "industr",
                "chimie",
                "chemical",
                "construction",
                "logistique",
                "logistics",
                "materials",
            }
        ),
    ),
    (
        "Consommation & Luxe",
        frozenset(
            {
                "luxe",
                "luxury",
                "consumer",
                "consommation",
                "distribution",
                "retail",
                "alimentaire",
            }
        ),
    ),
    (
        "Santé",
        frozenset(
            {
                "sante",
                "health",
                "healthcare",
                "pharma",
                "medical",
                "diagnostic",
                "hospital",
            }
        ),
    ),
)
ETF_KEYWORDS = frozenset(
    {
        "etf",
        "ucits",
        "fonds",
        "tracker",
        "msci",
        "indice",
        "index",
        "world",
        "monde",
        "emerging",
        "sp 500",
        "s p 500",
    }
)
LEGAL_SUFFIXES = frozenset(
    {
        "sa",
        "se",
        "sas",
        "nv",
        "plc",
        "ag",
        "spa",
        "srl",
        "inc",
        "ltd",
        "group",
        "holding",
        "b",
    }
)

# Seuils explicites du profil et de l'avertissement de classification.
RELEVANT_THEME_SHARE = 0.35
BIOTECH_FLAG_SHARE = 0.25
CONCENTRATED_SHARE = 0.40
CONCENTRATED_DOMAINS = 3
DIVERSIFIED_DOMAINS = 8
DIVERSIFIED_MAX_SHARE = 0.20
INDICATIVE_SHARE = 0.25
UNCERTAIN_SHARE = 0.10
NAME_MATCH_CUTOFF = 0.78
# Seuil plus souple : sert uniquement à ne pas recommander un domaine déjà pressenti.
POTENTIAL_CUTOFF = 0.62


@dataclass(frozen=True)
class Domain:
    """Domaine d'investissement et secteurs PEA qui y correspondent."""

    label: str
    sectors: frozenset[str]
    reason: str


DOMAINS: tuple[Domain, ...] = (
    Domain(
        "Santé",
        frozenset({"Santé"}),
        "exposition défensive et démographique, moins corrélée aux cycles.",
    ),
    Domain(
        BIOTECH,
        frozenset(),
        "relais de croissance à fort potentiel, mais volatil : à doser.",
    ),
    Domain(
        "Tech & Numérique",
        frozenset({"Tech"}),
        "moteur d'innovation, utile pour équilibrer une poche value.",
    ),
    Domain(
        "Énergie & Utilities",
        frozenset({"Énergie", "Utilities"}),
        "couverture de l'inflation et de la transition, avec des flux souvent "
        "réguliers.",
    ),
    Domain(
        "Finance",
        frozenset({"Banque", "Assurance"}),
        "sensibilité aux taux et à la croissance du crédit, souvent à valorisation "
        "modérée.",
    ),
    Domain(
        "Industrie & Matériaux",
        frozenset({"Industrie", "Chimie", "Construction", "Logistique"}),
        "exposition à la production et à la réindustrialisation, plutôt cyclique.",
    ),
    Domain(
        "Consommation & Luxe",
        frozenset({"Consommation", "Luxe", "Distribution", "Loisirs", "Services"}),
        "qualité et pricing power, complément d'une poche plus cyclique.",
    ),
    Domain(
        "Défense & Aéronautique",
        frozenset({"Défense", "Aéronautique"}),
        "visibilité des commandes sur plusieurs années, mais valorisation exigeante.",
    ),
    Domain(
        "Auto & Mobilité",
        frozenset({"Auto"}),
        "cycle automobile et électrification : profil marquément cyclique.",
    ),
    Domain(
        "Médias & Télécom",
        frozenset({"Médias", "Télécom"}),
        "flux récurrents et caractère défensif, en complément de la tech.",
    ),
    Domain(
        DIVERSIFIED,
        frozenset(),
        "exposition large à faible coût, pour diluer le risque propre à chaque titre.",
    ),
)
_DOMAIN_LABELS = frozenset(domain.label for domain in DOMAINS)

# Familles déduites des domaines finaux (correction manuelle incluse), et non
# des thèmes des tickers : Ipsen reste un domaine Biotech même si son thème PEA
# est « Défensif ». L'ETF est neutre, il ne tire le profil vers aucune famille.
NEUTRAL_FAMILY = "Neutre"
DOMAIN_FAMILIES: dict[str, str] = {
    BIOTECH: "Croissance",
    "Tech & Numérique": "Croissance",
    "Défense & Aéronautique": "Croissance",
    "Industrie & Matériaux": "Cyclique",
    "Auto & Mobilité": "Cyclique",
    "Santé": "Défensif",
    "Médias & Télécom": "Défensif",
    "Consommation & Luxe": "Qualité",
    "Énergie & Utilities": "Valeur",
    "Finance": "Valeur",
    DIVERSIFIED: NEUTRAL_FAMILY,
}
FAMILY_LABELS: dict[str, str] = {
    "Croissance": "Dynamique",
    "Cyclique": "Dynamique",
    "Défensif": "Sécuritaire",
    "Qualité": "Sécuritaire",
    "Valeur": "Valeur",
}


@dataclass(frozen=True)
class Allocation:
    """Poids d'un domaine dans la valeur des titres valorisés."""

    domain: str
    weight: float
    value: float
    lines: int
    source: str = "inconnu"  # domaine, ticker, nom, alias
    labels: tuple[str, ...] = ()  # libellés des lignes du domaine


@dataclass(frozen=True)
class UnclassifiedLine:
    """Ligne restée sans domaine, affichée pour permettre sa correction."""

    name: str
    symbol: str | None
    isin: str | None
    weight: float


@dataclass(frozen=True)
class AllocationReport:
    """Ventilation agrégée, avec les parts utiles au profil."""

    allocations: tuple[Allocation, ...]
    themes: dict[str, float]
    families: dict[str, float]  # poids par famille, domaines finaux inclus
    classified_weight: float  # hors « Non classé », ETF inclus
    themed_weight: float  # titres de l'univers PEA avec un thème connu
    unclassified_weight: float
    unclassified_lines: tuple[UnclassifiedLine, ...] = ()
    potential_domains: frozenset[str] = frozenset()
    theme_labels: dict[str, tuple[str, ...]] = field(default_factory=dict)


@dataclass(frozen=True)
class DomainGap:
    """Domaine absent du portefeuille et piste d'exposition associée."""

    domain: str
    reason: str
    examples: tuple[str, ...]


@dataclass(frozen=True)
class Profile:
    """Profil déduit des thèmes et de la concentration du portefeuille."""

    label: str
    detail: str
    qualifier: str | None = None
    note: str | None = None
    sleeve: str | None = None  # ex. « biotech 30,00 % »

    @property
    def headline(self) -> str:
        parts = [self.label]
        if self.qualifier:
            parts.append(self.qualifier)
        if self.sleeve:
            parts.append(self.sleeve)
        return " · ".join(parts)


def _normalise(text: str | None) -> str:
    """Texte sans accents ni ponctuation, pour comparer libellés et alias."""
    value = unicodedata.normalize("NFKD", (text or "").casefold())
    value = "".join(char for char in value if not unicodedata.combining(char))
    value = re.sub(r"[^a-z0-9]+", " ", value)
    tokens = [token for token in value.split() if token not in LEGAL_SUFFIXES]
    return " ".join(tokens)


def _contains(text: str, term: str) -> bool:
    return f" {term} " in f" {text} "


def _soft_domain(name: str | None) -> tuple[str, str] | None:
    """Domaine déduit du seul libellé (alias, puis ETF générique)."""
    text = _normalise(name)
    if not text:
        return None
    if any(_contains(text, term) for term in BIOTECH_TERMS):
        return BIOTECH, "alias"
    for label, keywords in DOMAIN_KEYWORDS:
        if any(keyword in text for keyword in keywords):
            return label, "alias"
    if any(keyword in text for keyword in ETF_KEYWORDS):
        return DIVERSIFIED, "alias"
    return None


def _domain_for_candidate(candidate: pea.PeaCandidate) -> str:
    if candidate.symbol.upper() in BIOTECH_SYMBOLS:
        return BIOTECH
    for domain in DOMAINS:
        if candidate.sector in domain.sectors:
            return domain.label
    return UNCLASSIFIED


def _candidate_roots() -> dict[str, tuple[pea.PeaCandidate, ...]]:
    roots: dict[str, list[pea.PeaCandidate]] = {}
    for candidate in pea.PEA_UNIVERSE:
        root = candidate.symbol.split(".", 1)[0].upper()
        roots.setdefault(root, []).append(candidate)
    return {root: tuple(items) for root, items in roots.items()}


_CANDIDATE_ROOTS = _candidate_roots()
_ETF_ROOTS = {symbol.split(".", 1)[0].upper(): symbol for symbol in pea.ETF_ALLOWLIST}


def _candidate_by_name(name: str | None, cutoff: float = NAME_MATCH_CUTOFF):
    """Titre de l'univers dont le nom est le plus proche du libellé importé."""
    target = _normalise(name)
    if not target:
        return None
    best = None
    best_score = 0.0
    for candidate in pea.PEA_UNIVERSE:
        source = _normalise(candidate.name)
        score = SequenceMatcher(None, target, source).ratio()
        if source in target or target in source:
            score = max(score, 0.9)
        if score > best_score:
            best, best_score = candidate, score
    return best if best_score >= cutoff else None


def _potential_domain(name: str | None) -> str | None:
    """Domaine seulement suggéré par un nom proche, sans classer la ligne."""
    candidate = _candidate_by_name(name, POTENTIAL_CUTOFF)
    return _domain_for_candidate(candidate) if candidate else None


def _classify_with_source(
    symbol: str | None = None,
    name: str | None = None,
    isin: str | None = None,
    domain: str | None = None,
) -> tuple[str, str]:
    """Classe une ligne et indique la source de la décision."""
    if domain in _DOMAIN_LABELS:
        return domain, "domaine"
    base = symbol.strip().upper() if symbol else ""
    if base:
        candidate = pea.find(base)
        if candidate is not None:
            return _domain_for_candidate(candidate), "ticker"
    clean_isin = isin.strip().upper() if isin else ""
    if clean_isin in BIOTECH_ISINS:
        return BIOTECH, "alias"
    # Le libellé prime sur l'ETF générique : un ETF santé ou biotech ne doit pas
    # être masqué par son statut d'ETF (sinon la biotech paraît absente).
    soft = _soft_domain(name)
    if soft is not None:
        return soft
    if base:
        if base in pea.ETF_ALLOWLIST:
            return DIVERSIFIED, "ticker"
        root = base.split(".", 1)[0]
        matches = _CANDIDATE_ROOTS.get(root, ())
        if len(matches) == 1:
            return _domain_for_candidate(matches[0]), "ticker"
        if _ETF_ROOTS.get(root):
            return DIVERSIFIED, "ticker"
    candidate = _candidate_by_name(name)
    if candidate is not None:
        return _domain_for_candidate(candidate), "nom"
    return UNCLASSIFIED, "inconnu"


def classify(
    symbol: str | None = None,
    name: str | None = None,
    isin: str | None = None,
    domain: str | None = None,
) -> str:
    """Classe une ligne dans un domaine, avec repli sur « Non classé »."""
    return _classify_with_source(symbol, name, isin, domain)[0]


def examples_for(domain: Domain) -> tuple[str, ...]:
    """Trois tickers PEA représentatifs, sans appel réseau."""
    if domain.label == BIOTECH:
        return tuple(sorted(BIOTECH_SYMBOLS))[:3]
    if domain.label == DIVERSIFIED:
        return tuple(sorted(pea.ETF_ALLOWLIST))[:3]
    return tuple(
        candidate.symbol
        for candidate in pea.eligible_universe()
        if candidate.sector in domain.sectors
    )[:3]


def allocate(rows: Iterable[pf.HoldingValuation]) -> AllocationReport:
    """Agrège les poids des titres valorisés par domaine et par thème PEA."""
    weights: dict[str, float] = {}
    values: dict[str, float] = {}
    lines: dict[str, int] = {}
    sources: dict[str, str] = {}
    labels: dict[str, list[str]] = {}
    themes: dict[str, float] = {}
    theme_labels: dict[str, list[str]] = {}
    families: dict[str, float] = {}
    classified = 0.0
    themed = 0.0
    unclassified = 0.0
    unclassified_lines: list[UnclassifiedLine] = []
    potential: set[str] = set()
    for row in rows:
        if row.weight is None:
            continue
        holding = row.holding
        domain, source = _classify_with_source(
            holding.symbol, holding.name, holding.isin, holding.domain
        )
        weights[domain] = weights.get(domain, 0.0) + row.weight
        values[domain] = values.get(domain, 0.0) + (row.value or 0.0)
        lines[domain] = lines.get(domain, 0) + 1
        sources.setdefault(domain, source)
        libelle = (
            f"{holding.name} ({holding.symbol})" if holding.symbol else holding.name
        )
        labels.setdefault(domain, []).append(libelle)
        if domain == UNCLASSIFIED:
            unclassified += row.weight
            unclassified_lines.append(
                UnclassifiedLine(holding.name, holding.symbol, holding.isin, row.weight)
            )
            suspected = _potential_domain(holding.name)
            if suspected is not None:
                potential.add(suspected)
            continue
        classified += row.weight
        candidate = pea.find(holding.symbol) if holding.symbol else None
        if candidate is not None:
            themes[candidate.theme] = themes.get(candidate.theme, 0.0) + row.weight
            themed += row.weight
            theme_labels.setdefault(candidate.theme, []).append(libelle)

    for domain, weight in weights.items():
        family = DOMAIN_FAMILIES.get(domain)
        if family is None or family == NEUTRAL_FAMILY:
            continue
        families[family] = families.get(family, 0.0) + weight

    allocations = tuple(
        Allocation(
            domain,
            weight,
            values[domain],
            lines[domain],
            sources[domain],
            tuple(labels[domain]),
        )
        for domain, weight in sorted(
            weights.items(), key=lambda item: (-item[1], item[0])
        )
    )
    return AllocationReport(
        allocations,
        themes,
        families,
        classified,
        themed,
        unclassified,
        tuple(unclassified_lines),
        frozenset(potential),
        {k: tuple(v) for k, v in theme_labels.items()},
    )


def participation_note(weight: float) -> tuple[float, str]:
    """Note /10 de la participation d'un domaine/thème (zone cible 10–25 %).

    La note mesure la qualité de la participation, et seulement celle-ci :
    une part trop faible ne compte pas, une part trop forte concentre le
    risque. Elle ne juge ni l'attractivité du secteur, ni un conseil en
    investissement. ``weight`` est la part du portefeuille (0..1+).
    """
    if weight < 0.05:
        score = 4.0 * weight / 0.05
        phrase = "Participation marginale : quasi pas d'exposition."
    elif weight < 0.10:
        score = 4.0 + 3.0 * (weight - 0.05) / 0.05
        phrase = (
            "Participation légère : exposition modérée, sous la zone cible de 10–25 %."
        )
    elif weight <= 0.25:
        score = 7.0 + 3.0 * (weight - 0.10) / 0.15
        phrase = "Participation équilibrée : dans la zone cible de 10–25 %."
    elif weight <= 0.40:
        score = 10.0 - 5.0 * (weight - 0.25) / 0.15
        phrase = (
            "Participation dominante : au-dessus de la zone cible, surveiller "
            "la concentration."
        )
    else:
        score = max(0.0, 5.0 - 5.0 * (weight - 0.40) / 0.20)
        phrase = "Concentration forte : risque sectoriel marqué au-delà de 40 %."
    return round(score, 1), phrase


def missing_domains(report: AllocationReport) -> tuple[DomainGap, ...]:
    """Domaines à 0 % pour lesquels l'univers PEA offre des pistes."""
    present = {item.domain for item in report.allocations} | report.potential_domains
    gaps: list[DomainGap] = []
    for domain in DOMAINS:
        if domain.label in present:
            continue
        examples = examples_for(domain)
        if examples:
            gaps.append(DomainGap(domain.label, domain.reason, examples))
    return tuple(gaps)


def investor_profile(report: AllocationReport) -> Profile:
    """Déduit un profil des domaines finaux pondérés et de la concentration."""
    families = {name: weight for name, weight in report.families.items() if weight > 0}
    family_base = sum(families.values())
    if not report.allocations or family_base <= 0:
        return Profile(
            "Non déterminé",
            "Aucun titre classé dans une famille de domaines : le profil ne peut "
            "pas être déduit.",
        )

    leading = sorted(families.items(), key=lambda item: (-item[1], item[0]))
    dominant_family, dominant_weight = leading[0]
    share = dominant_weight / family_base
    if share < RELEVANT_THEME_SHARE:
        label = "Équilibré"
        detail = (
            "Aucune famille de domaines ne dépasse "
            f"{format_percent(RELEVANT_THEME_SHARE, signed=False)} des titres classés."
        )
    else:
        label = FAMILY_LABELS[dominant_family]
        detail = (
            f"Famille dominante : {dominant_family} "
            f"({format_percent(share, signed=False)} des titres classés)."
        )
    detail += (
        " Familles : "
        + ", ".join(
            f"{name} {format_percent(weight / family_base, signed=False)}"
            for name, weight in leading
        )
        + "."
    )

    qualifier = None
    if (
        report.allocations[0].weight >= CONCENTRATED_SHARE
        or len(report.allocations) <= CONCENTRATED_DOMAINS
    ):
        qualifier = "concentré"
    elif (
        len(report.allocations) >= DIVERSIFIED_DOMAINS
        and report.allocations[0].weight <= DIVERSIFIED_MAX_SHARE
    ):
        qualifier = "diversifié"

    notes: list[str] = []
    sleeve = None
    total_weight = sum(item.weight for item in report.allocations)
    biotech_weight = next(
        (item.weight for item in report.allocations if item.domain == BIOTECH), 0.0
    )
    if total_weight > 0 and biotech_weight / total_weight >= BIOTECH_FLAG_SHARE:
        sleeve = (
            f"biotech {format_percent(biotech_weight / total_weight, signed=False)}"
        )
        if report.allocations[0].domain == BIOTECH:
            label = "Dynamique"
        elif label in ("Sécuritaire", "Valeur"):
            detail += (
                " La poche biotech conduit à un profil équilibré plutôt que "
                f"« {label} »."
            )
            label = "Équilibré"
        notes.append("Poche volatile à fort potentiel, à doser.")

    outside = report.unclassified_weight + sum(
        item.weight for item in report.allocations if item.domain == DIVERSIFIED
    )
    if outside >= INDICATIVE_SHARE:
        notes.append(
            f"{format_percent(outside, signed=False)} des titres sont hors familles "
            "de domaines (non classés ou ETF) : profil indicatif."
        )
    return Profile(label, detail, qualifier, " ".join(notes) or None, sleeve)


# --- Toile d'araignée ----------------------------------------------------------

RADAR_FAMILIES = ("Croissance", "Cyclique", "Défensif", "Qualité", "Valeur")
RADAR_DIVERSIFICATION = "Diversification"


def radar_axes(report: AllocationReport) -> tuple[tuple[str, float], ...]:
    """Six axes 0–100 de la toile d'araignée du portefeuille.

    Les cinq axes famille sont la part de chaque famille dans les titres
    classés (les ETF neutres et les non classés ne faussent pas la forme).
    La diversification combine l'équilibre entre domaines (indice de
    Herfindahl) et la largeur : un seul domaine vaut 0, et 100 est atteint
    avec au moins ``DIVERSIFIED_DOMAINS`` domaines d'égale part.
    """
    families = {name: weight for name, weight in report.families.items() if weight > 0}
    base = sum(families.values())
    axes: list[tuple[str, float]] = [
        (family, round(families.get(family, 0.0) / base * 100, 1) if base else 0.0)
        for family in RADAR_FAMILIES
    ]
    total = sum(item.weight for item in report.allocations)
    domains = len(report.allocations)
    if total <= 0 or domains <= 1:
        axes.append((RADAR_DIVERSIFICATION, 0.0))
        return tuple(axes)
    shares = [item.weight / total for item in report.allocations]
    hhi = sum(share * share for share in shares)
    balance = (1 - hhi) / (1 - 1 / domains)
    breadth = min(1.0, (domains - 1) / (DIVERSIFIED_DOMAINS - 1))
    axes.append(
        (RADAR_DIVERSIFICATION, round(min(100.0, max(0.0, balance * 100 * breadth)), 1))
    )
    return tuple(axes)


def radar_summary(report: AllocationReport, profile: Profile) -> str:
    """Texte synthétique (2–3 phrases) décrivant la toile d'araignée."""
    if not report.allocations or not any(
        weight > 0 for weight in report.families.values()
    ):
        return (
            "Aucun titre classé dans une famille de domaines : la toile ne peut "
            "pas être décrite."
        )
    families = {name: weight for name, weight in report.families.items() if weight > 0}
    base = sum(families.values())
    leading = sorted(families.items(), key=lambda item: (-item[1], item[0]))
    dominant, weight = leading[0]
    share = weight / base
    if profile.label != "Équilibré" and share >= RELEVANT_THEME_SHARE:
        parts = [
            f"Profil {profile.label} : la famille {dominant} domine la toile "
            f"({format_percent(share, signed=False)} des titres classés)."
        ]
    else:
        parts = [
            "Profil équilibré : aucune famille ne domine, la toile reste régulière."
        ]
    if profile.sleeve:
        parts.append(f"La poche {profile.sleeve} accentue le pôle dynamique.")
    diversification = dict(radar_axes(report))[RADAR_DIVERSIFICATION]
    domains = len(report.allocations)
    level = (
        "élevée"
        if diversification >= 66
        else "moyenne"
        if diversification >= 33
        else "limitée"
    )
    tail = f"Diversification {level} : {domains} domaine" + ("s" if domains > 1 else "")
    if profile.qualifier:
        tail += f", profil « {profile.qualifier} »"
    parts.append(tail + ".")
    return " ".join(parts)
