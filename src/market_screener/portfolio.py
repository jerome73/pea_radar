"""Portefeuille (PEA) : import d'un export de courtier, valorisation, statistiques.

Module sans accès réseau ni Streamlit : les cours (objets :class:`Quote`) et
les taux de change sont fournis par l'appelant (voir :func:`value_portfolio`).

Les exports varient selon les banques (Boursorama, Fortuneo, Bourse Direct,
Crédit Agricole...) : la ligne d'en-tête et les colonnes sont détectées
automatiquement à partir de libellés usuels, et peuvent être corrigées.
"""

from __future__ import annotations

import io
import json
import math
import random
import re
import unicodedata
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any

import pandas as pd

from market_screener.data import Quote
from market_screener.formatting import format_number, format_price
from market_screener.paths import data_dir

BASE_CURRENCY = "EUR"
RANDOM_MAX_WEIGHT = 0.20  # plafond par ligne du tirage aléatoire
RANDOM_MAX_LINES = 8  # nombre maximum de lignes du tirage aléatoire

# Champs reconnus dans un export, avec leurs libellés usuels (normalisés).
FIELDS = ("name", "isin", "symbol", "quantity", "unit_cost")
FIELD_LABELS = {
    "name": "Libellé",
    "isin": "Code ISIN",
    "symbol": "Ticker",
    "quantity": "Quantité",
    "unit_cost": "PRU (prix de revient unitaire)",
}
REQUIRED_FIELDS = ("quantity",)
_SYNONYMS = {
    "name": (
        "libelle",
        "libelle valeur",
        "nom",
        "nom valeur",
        "valeur",
        "titre",
        "designation",
        "instrument",
        "produit",
        "support",
        "name",
    ),
    "isin": ("isin", "code isin", "isin code"),
    "symbol": ("ticker", "symbole", "mnemo", "mnemonique", "code mnemo", "symbol"),
    "quantity": (
        "quantite",
        "qte",
        "qt",
        "nombre",
        "nb",
        "nombre de titres",
        "nb titres",
        "nombre titres",
        "quantity",
    ),
    "unit_cost": (
        "pru",
        "prix de revient",
        "prix de revient unitaire",
        "prix revient",
        "pam",
        "prix moyen",
        "prix moyen d achat",
        "prix d achat",
        "cours moyen",
        "cout moyen",
        "cout unitaire",
        "pr",
        "unit cost",
    ),
}
_ISIN = re.compile(r"^[A-Z]{2}[A-Z0-9]{9}[0-9]$")
_HEADER_SCAN_ROWS = 30
# Lignes de synthèse à ignorer (mot entier : « TotalEnergies » est conservé).
_SKIPPED_ROW = re.compile(r"^(sous total|total|especes|liquidites|solde|cash)\b")
_CASH_ROW = re.compile(r"^(especes|liquidites|solde|cash)\b")
_CASH_COLUMN = re.compile(r"^(valorisation|valeur|montant|solde|amount)\b")

# Valeur affichée dans l'éditeur quand aucun domaine n'est imposé manuellement.
AUTO_DOMAIN = "Auto"

DEFAULT_STORE = data_dir() / "portefeuille.json"


class PortfolioImportError(ValueError):
    """Fichier illisible ou sans colonne exploitable."""


class PortfolioBudgetError(ValueError):
    """Une opération ferait dépasser le budget d'un portefeuille aléatoire."""


class PortfolioKind(str, Enum):
    """Type de portefeuille : réel importé, virtuel éditable, aléatoire budgété."""

    REAL = "reel"
    VIRTUAL = "virtuel"
    RANDOM = "aleatoire"


@dataclass(frozen=True)
class Holding:
    """Ligne du portefeuille telle qu'importée (le ticker peut être corrigé)."""

    name: str
    quantity: float
    isin: str | None = None
    symbol: str | None = None
    unit_cost: float | None = None
    cost_at: datetime | None = None  # PRU figé au cours du jour, si auto
    domain: str | None = None  # domaine imposé manuellement, sinon détection auto


@dataclass(frozen=True)
class HoldingValuation:
    """Valorisation d'une ligne, en euros."""

    holding: Holding
    price: float | None = None  # cours en devise de cotation
    currency: str | None = None
    value: float | None = None  # en EUR
    day_change: float | None = None  # en EUR
    day_change_percent: float | None = None
    gain: float | None = None  # plus/moins-value latente en EUR
    gain_percent: float | None = None
    weight: float | None = None  # part de la valeur des titres (hors espèces)

    @property
    def is_priced(self) -> bool:
        return self.value is not None


@dataclass(frozen=True)
class PortfolioSummary:
    """Statistiques globales (titres valorisés + espèces)."""

    total_value: float  # titres + espèces
    day_change: float | None
    day_change_percent: float | None  # calculé sur les titres seuls
    total_cost: float | None
    gain: float | None
    gain_percent: float | None
    holdings_count: int
    priced_count: int
    holdings_value: float = 0.0  # titres valorisés, hors espèces
    cash: float = 0.0  # espèces disponibles, en euros
    best: HoldingValuation | None = None
    worst: HoldingValuation | None = None
    unpriced: tuple[str, ...] = field(default_factory=tuple)


# --- Portefeuilles multiples --------------------------------------------------


@dataclass(frozen=True)
class CandidatePrice:
    """Candidat noté, avec un prix déjà converti en euros."""

    symbol: str
    name: str
    price: float
    score: float | None = None
    theme: str | None = None  # thème PEA, pour le plan d'achat avec les espèces


@dataclass(frozen=True)
class Portfolio:
    """Un portefeuille nommé : réel importé, virtuel ou aléatoire budgété."""

    id: str
    name: str
    kind: PortfolioKind = PortfolioKind.REAL
    holdings: tuple[Holding, ...] = ()
    budget: float | None = None
    cash: float = 0.0
    seed: int | None = None
    is_default: bool = False
    created_at: datetime | None = None
    updated_at: datetime | None = None

    @property
    def invested(self) -> float:
        return invested_amount(self.holdings)

    @property
    def remaining(self) -> float | None:
        return budget_remaining(self.budget, self.invested)


def invested_amount(holdings: Iterable[Holding]) -> float:
    """Montant investi : somme des quantités × PRU (euros)."""
    return round(
        sum(h.quantity * (h.unit_cost or 0.0) for h in holdings),
        2,
    )


def budget_remaining(budget: float | None, invested: float) -> float | None:
    """Reste à investir dans un tirage, ou ``None`` sans budget.

    Ce montant est distinct des espèces disponibles, qui sont persistantes et
    modifiables dans le détail du portefeuille.
    """
    if budget is None:
        return None
    return round(budget - invested, 2)


def check_budget(
    kind: PortfolioKind, budget: float | None, holdings: Iterable[Holding]
) -> None:
    """Refuse un dépassement pour un portefeuille aléatoire."""
    if kind is not PortfolioKind.RANDOM or budget is None:
        return
    invested = invested_amount(holdings)
    if invested > budget + 0.01:
        raise PortfolioBudgetError(
            f"Dépassement du budget : {format_euros_plain(invested)} investis "
            f"pour un plafond de {format_euros_plain(budget)}."
        )


def format_euros_plain(amount: float) -> str:
    """Format simple, sans dépendance à l'interface (ex. ``4 820,50 €``)."""
    return f"{amount:,.2f} €".replace(",", " ").replace("  ", " ")


def _holding_key(item: Holding | CandidatePrice) -> str:
    symbol = getattr(item, "symbol", None)
    return str(symbol).strip().upper() if symbol else item.name.strip().casefold()


def holding_key(item: Holding | CandidatePrice) -> str:
    """Clé stable d'une ligne (ticker si présent, sinon nom)."""
    return _holding_key(item)


def merge_holding(
    holdings: Iterable[Holding], addition: Holding
) -> tuple[Holding, ...]:
    """Ajoute une ligne ou fusionne un titre déjà présent (PRU pondéré)."""
    current = list(holdings)
    key = _holding_key(addition)
    for index, holding in enumerate(current):
        if _holding_key(holding) != key:
            continue
        quantity = holding.quantity + addition.quantity
        priced = [
            (cost, qty)
            for cost, qty in (
                (holding.unit_cost, holding.quantity),
                (addition.unit_cost, addition.quantity),
            )
            if cost
        ]
        total_qty = sum(qty for _, qty in priced)
        cost = (
            round(sum(c * q for c, q in priced) / total_qty, 4) if total_qty else None
        )
        current[index] = replace(
            holding,
            quantity=quantity,
            unit_cost=cost,
            cost_at=addition.cost_at or holding.cost_at,
        )
        return tuple(current)
    return (*current, addition)


@dataclass(frozen=True)
class HoldingChange:
    """Une ligne de la synthèse des modifications appliquées à un portefeuille."""

    action: str  # "addition", "modification" ou "suppression"
    title: str
    detail: str


def diff_holdings(
    before: Iterable[Holding], after: Iterable[Holding]
) -> tuple[HoldingChange, ...]:
    """Décrit les ajouts, modifications et suppressions entre deux états.

    Fonction pure : l'interface s'en sert pour résumer ce qui va être appliqué.
    """
    previous = {holding_key(item): item for item in before}
    proposed = {holding_key(item): item for item in after}
    changes: list[HoldingChange] = []
    for key, holding in proposed.items():
        if key not in previous:
            cost = format_euros_plain(holding.unit_cost or 0)
            changes.append(
                HoldingChange(
                    "addition",
                    holding.name,
                    f"{holding.quantity:g} × {cost}",
                )
            )
            continue
        old = previous[key]
        details = []
        if old.quantity != holding.quantity:
            details.append(f"quantité {old.quantity:g} → {holding.quantity:g}")
        if old.unit_cost != holding.unit_cost:
            details.append(
                f"PRU {format_euros_plain(old.unit_cost or 0)} → "
                f"{format_euros_plain(holding.unit_cost or 0)}"
            )
        if old.domain != holding.domain:
            details.append(
                f"domaine {old.domain or AUTO_DOMAIN} → {holding.domain or AUTO_DOMAIN}"
            )
        if details:
            changes.append(
                HoldingChange("modification", holding.name, ", ".join(details))
            )
    for key, holding in previous.items():
        if key not in proposed:
            changes.append(HoldingChange("suppression", holding.name, "ligne retirée"))
    return tuple(changes)


def diff_cash(before: float, after: float) -> tuple[HoldingChange, ...]:
    """Décrit la mise à jour des espèces, comme :func:`diff_holdings`.

    ``addition`` correspond à un premier versement, ``suppression`` à un
    retrait total et ``modification`` à un ajustement du solde.
    """
    previous = round(before, 2)
    proposed = round(after, 2)
    if previous == proposed:
        return ()
    action = "modification"
    if previous == 0:
        action = "addition"
    elif proposed == 0:
        action = "suppression"
    return (
        HoldingChange(
            action,
            "Espèces disponibles",
            f"{format_euros_plain(previous)} → {format_euros_plain(proposed)}",
        ),
    )


def draw_portfolio(
    candidates: Iterable[CandidatePrice],
    budget: float,
    *,
    seed: int | None = None,
    max_weight: float = RANDOM_MAX_WEIGHT,
    max_lines: int = RANDOM_MAX_LINES,
    excluded: Iterable[str] = (),
    as_of: datetime | None = None,
) -> tuple[tuple[Holding, ...], float, int]:
    """Tire des titres dans les Idées PEA sans dépasser ``budget``.

    La graine est renvoyée afin que le tirage puisse être rejoué. Le prix est
    supposé exprimé en euros et le PRU est figé à ``as_of``.
    """
    if budget <= 0:
        raise PortfolioBudgetError("Le budget doit être positif.")
    if seed is None:
        seed = random.SystemRandom().randrange(0, 2**31)
    excluded_keys = {symbol.strip().upper() for symbol in excluded}
    pool = [
        candidate
        for candidate in candidates
        if candidate.symbol
        and candidate.price > 0
        and candidate.symbol.strip().upper() not in excluded_keys
    ]
    random.Random(seed).shuffle(pool)
    now = as_of or datetime.now(timezone.utc)
    cap = budget * max_weight
    selected: list[Holding] = []
    remaining = round(budget, 2)
    for candidate in pool:
        if len(selected) >= max_lines or remaining <= 0.01:
            break
        slots = max(1, max_lines - len(selected))
        target = min(cap, remaining / slots)
        quantity = math.floor(target / candidate.price)
        if quantity < 1 and candidate.price <= remaining:
            quantity = 1
        if quantity < 1:
            continue
        cost = round(quantity * candidate.price, 2)
        if cost > remaining + 0.01:
            continue
        selected.append(
            Holding(
                name=candidate.name,
                quantity=float(quantity),
                symbol=candidate.symbol.strip().upper(),
                unit_cost=round_price(candidate.price),
                cost_at=now,
            )
        )
        remaining = round(remaining - cost, 2)
    check_budget(PortfolioKind.RANDOM, budget, selected)
    return tuple(selected), remaining, seed


# --- Achat suggéré avec les espèces --------------------------------------------


@dataclass(frozen=True)
class PurchaseProfile:
    """Un cran du levier « Profil d'achat » : mix du panier et définition.

    Le mix répartit la trésorerie entre trois familles qui regrouppent les
    cinq thèmes PEA : Dynamique (Croissance + Cyclique), Valeur, Sécuritaire
    (Défensif + Qualité).
    """

    label: str  # ex. « 🚀 Dynamique »
    mix: tuple[tuple[str, float], ...]  # ((famille, part), ...) — somme 1
    definition: str  # une ligne, affichée dans l'interface


#: Rattache chaque thème PEA à sa famille d'achat.
PURCHASE_BUCKETS: dict[str, str] = {
    "Croissance": "Dynamique",
    "Cyclique": "Dynamique",
    "Défensif": "Sécuritaire",
    "Qualité": "Sécuritaire",
    "Valeur": "Valeur",
}

#: Les cinq crans du levier, du plus prudent au plus agressif.
PURCHASE_PROFILE_STOPS: tuple[PurchaseProfile, ...] = (
    PurchaseProfile(
        "🛡️ Ultra sécurisé",
        (("Dynamique", 0.0), ("Valeur", 0.2), ("Sécuritaire", 0.8)),
        "Quasi tout en défensif/qualité (santé, télécom, leaders établis) : "
        "moins de repli, mais aussi moins de rebond.",
    ),
    PurchaseProfile(
        "🌿 Prudent",
        (("Dynamique", 0.15), ("Valeur", 0.3), ("Sécuritaire", 0.55)),
        "Défensif/qualité d'abord, une part de valeur pour un peu de revenu ; "
        "la part agressive reste marginale.",
    ),
    PurchaseProfile(
        "⚖️ Équilibré",
        (("Dynamique", 0.35), ("Valeur", 0.3), ("Sécuritaire", 0.35)),
        "Aucune famille dominante : défensif, valeur et dynamique partagent le panier.",
    ),
    PurchaseProfile(
        "🚀 Dynamique",
        (("Dynamique", 0.55), ("Valeur", 0.25), ("Sécuritaire", 0.2)),
        "Majorité sur croissance et cyclique (tech, défense, industrie), avec "
        "un socle défensif pour lisser les replis.",
    ),
    PurchaseProfile(
        "⚡ Ultra dynamique",
        (("Dynamique", 0.75), ("Valeur", 0.2), ("Sécuritaire", 0.05)),
        "Quasi tout sur croissance/cyclique : potentiel maximal, volatilité maximale.",
    ),
)

PURCHASE_MAX_LINES = 3
#: Part minimale de la famille dominante pour mériter une ligne bonus.
PURCHASE_BONUS_SHARE = 0.40


@dataclass(frozen=True)
class PurchaseLine:
    """Une ligne du plan d'achat suggéré."""

    name: str
    symbol: str
    theme: str
    bucket: str
    price: float  # PRU, en euros
    quantity: int
    amount: float  # price × quantity, en euros


@dataclass(frozen=True)
class PurchasePlan:
    """Plan d'achat de la trésorerie, avec les lignes retenues et le reste."""

    lines: tuple[PurchaseLine, ...]
    invested: float
    remaining: float
    notes: tuple[str, ...] = ()


def plan_cash_purchase(
    candidates: Iterable[CandidatePrice],
    cash: float,
    profile: PurchaseProfile,
    *,
    max_lines: int = PURCHASE_MAX_LINES,
) -> PurchasePlan:
    """Répartit la trésorerie sur les meilleures idées, selon le mix du cran.

    Une ligne par famille non nulle du mix, plus une ligne bonus pour la
    famille dominante quand sa part dépasse ``PURCHASE_BONUS_SHARE``. Dans
    chaque famille, le titre au meilleur score est retenu, en quantité entière
    (``floor``) : le reste demeure en espèces. Les familles sans titre
    disponible conservent leur part en espèces, avec une note.
    """
    cash = round(max(0.0, cash), 2)
    if cash <= 0:
        return PurchasePlan((), 0.0, 0.0, ("Aucune trésorerie disponible.",))
    pool = [
        candidate
        for candidate in candidates
        if candidate.price
        and candidate.price > 0
        and PURCHASE_BUCKETS.get(candidate.theme or "")
    ]
    if not pool:
        return PurchasePlan(
            (), 0.0, cash, ("Aucun titre proposé : panier sans thème PEA exploitable.",)
        )
    pool.sort(key=lambda candidate: -(candidate.score or 0.0))

    slots: list[tuple[str, float]] = [
        (bucket, cash * share) for bucket, share in profile.mix if share > 0
    ]
    slots.sort(key=lambda slot: -slot[1])
    if slots and slots[0][1] >= PURCHASE_BONUS_SHARE * cash and len(slots) < max_lines:
        dominant, target = slots[0]
        slots[0] = (dominant, target / 2)
        slots.insert(1, (dominant, target / 2))

    used: set[str] = set()
    lines: list[PurchaseLine] = []
    notes: list[str] = []
    for bucket, target in slots:
        picks = [
            candidate
            for candidate in pool
            if candidate.symbol not in used
            and PURCHASE_BUCKETS[candidate.theme] == bucket
        ]
        if not picks:
            notes.append(
                f"{bucket} : aucun titre disponible, "
                f"{format_number(target)} € conservés en espèces."
            )
            continue
        pick = picks[0]
        quantity = math.floor(target / pick.price)
        if quantity < 1:
            notes.append(
                f"{pick.name} : un lot entier ({format_price(pick.price)} €) "
                f"dépasse la part prévue de {format_number(target)} €."
            )
            continue
        amount = round(quantity * pick.price, 2)
        used.add(pick.symbol)
        lines.append(
            PurchaseLine(
                name=pick.name,
                symbol=pick.symbol,
                theme=pick.theme,
                bucket=bucket,
                price=round_price(pick.price),
                quantity=quantity,
                amount=amount,
            )
        )
    invested = round(sum(line.amount for line in lines), 2)
    remaining = round(cash - invested, 2)
    return PurchasePlan(tuple(lines), invested, remaining, tuple(notes))


# --- Lecture du fichier -------------------------------------------------------


def read_table(content: bytes, filename: str) -> pd.DataFrame:
    """Lit un export brut (.xlsx, .xls, .csv) sans interpréter l'en-tête."""
    suffix = Path(filename).suffix.lower()
    try:
        if suffix in (".xlsx", ".xlsm"):
            return pd.read_excel(
                io.BytesIO(content), header=None, dtype=object, engine="openpyxl"
            )
        if suffix == ".xls":
            return pd.read_excel(
                io.BytesIO(content), header=None, dtype=object, engine="xlrd"
            )
        if suffix in (".csv", ".txt"):
            return _read_csv(content)
    except PortfolioImportError:
        raise
    except Exception as exc:  # erreurs openpyxl / xlrd / pandas variées
        raise PortfolioImportError(f"Fichier illisible : {exc}") from exc
    raise PortfolioImportError(f"Format non pris en charge : {suffix or filename}")


def _read_csv(content: bytes) -> pd.DataFrame:
    for encoding in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            text = content.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:  # pragma: no cover - latin-1 décode tout
        raise PortfolioImportError("Encodage du fichier non reconnu.")
    return pd.read_csv(
        io.StringIO(text), sep=None, engine="python", header=None, dtype=object
    )


def normalise_header(value: Any) -> str:
    """``"Qté."`` → ``"qte"`` ; ``"Prix de revient (€)"`` → ``"prix de revient"``."""
    if not isinstance(value, str):
        return ""
    text = unicodedata.normalize("NFKD", value)
    text = "".join(c for c in text if not unicodedata.combining(c)).lower()
    text = re.sub(r"\(.*?\)", " ", text)
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return " ".join(text.split())


def _field_for(header: str) -> str | None:
    if not header:
        return None
    for name, synonyms in _SYNONYMS.items():
        if header in synonyms:
            return name
    return None


def detect_header_row(raw: pd.DataFrame) -> int | None:
    """Première ligne contenant une colonne quantité et un libellé ou un ISIN."""
    for index in range(min(len(raw), _HEADER_SCAN_ROWS)):
        fields = {_field_for(normalise_header(v)) for v in raw.iloc[index]}
        if "quantity" in fields and fields & {"name", "isin", "symbol"}:
            return index
    return None


def apply_header(raw: pd.DataFrame, header_row: int) -> pd.DataFrame:
    """Utilise ``header_row`` comme en-tête ; noms de colonnes uniques et non vides."""
    names: list[str] = []
    for position, value in enumerate(raw.iloc[header_row]):
        label = str(value).strip() if isinstance(value, str) and value.strip() else ""
        label = label or f"Colonne {position + 1}"
        while label in names:
            label += " (bis)"
        names.append(label)
    table = raw.iloc[header_row + 1 :].copy()
    table.columns = names
    return table.dropna(how="all").reset_index(drop=True)


def detect_columns(columns: list[str]) -> dict[str, str | None]:
    """Associe chaque champ à la première colonne dont le libellé correspond."""
    mapping: dict[str, str | None] = dict.fromkeys(FIELDS)
    for column in columns:
        name = _field_for(normalise_header(column))
        if name and mapping[name] is None:
            mapping[name] = column
    return mapping


def parse_number(value: Any) -> float | None:
    """Nombre au format français ou anglais : ``"1 234,56 €"``, ``"1,234.56"``..."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value) if math.isfinite(value) else None
    if not isinstance(value, str):
        return None
    text = re.sub(r"[^\d,.\-]", "", value.replace("−", "-"))
    if not re.search(r"\d", text):
        return None
    if "," in text and "." in text:
        # Le dernier séparateur est le séparateur décimal.
        if text.rfind(",") > text.rfind("."):
            text = text.replace(".", "").replace(",", ".")
        else:
            text = text.replace(",", "")
    elif "," in text:
        text = text.replace(",", ".")
    try:
        number = float(text)
    except ValueError:
        return None
    return number if math.isfinite(number) else None


def round_price(value: float) -> float:
    """Convention de cours : 4 décimales, sans troncature aux 2.

    Euronext cote en tick de 0,001 € les petits cours (Inventiva, Carbios,
    Prosus…) : un arrondi à 2 décimales fausserait PRU figés, tirage
    aléatoire et +/- (0,004 € × quantité).
    """
    return round(value, 4)


def _clean_cell(value: Any) -> str | None:
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return None
    text = str(value).strip()
    return text or None


def extract_holdings(
    table: pd.DataFrame, mapping: dict[str, str | None]
) -> tuple[list[Holding], list[str]]:
    """Construit les lignes du portefeuille ; renvoie aussi les lignes ignorées."""
    missing = [FIELD_LABELS[f] for f in REQUIRED_FIELDS if not mapping.get(f)]
    if missing:
        raise PortfolioImportError(
            "Colonne obligatoire absente : " + ", ".join(missing)
        )
    if not any(mapping.get(f) for f in ("name", "isin", "symbol")):
        raise PortfolioImportError(
            "Il faut au moins une colonne Libellé, Code ISIN ou Ticker."
        )

    def cell(row: pd.Series, name: str) -> Any:
        column = mapping.get(name)
        return row[column] if column else None

    holdings: list[Holding] = []
    skipped: list[str] = []
    for position, row in table.iterrows():
        name = _clean_cell(cell(row, "name"))
        isin = _clean_cell(cell(row, "isin"))
        isin = isin.upper().replace(" ", "") if isin else None
        isin = isin if isin and _ISIN.match(isin) else None
        symbol = _clean_cell(cell(row, "symbol"))
        symbol = symbol.upper() if symbol else None
        quantity = parse_number(cell(row, "quantity"))
        label = name or isin or symbol or f"ligne {position + 1}"

        if name and _SKIPPED_ROW.match(normalise_header(name)):
            continue  # totaux, espèces...
        if not (name or isin or symbol):
            continue
        if quantity is None or quantity <= 0:
            skipped.append(f"{label} : quantité absente ou nulle")
            continue
        unit_cost = parse_number(cell(row, "unit_cost"))
        holdings.append(
            Holding(
                name=name or symbol or isin or label,
                quantity=quantity,
                isin=isin,
                symbol=symbol,
                unit_cost=unit_cost if unit_cost and unit_cost > 0 else None,
            )
        )
    return holdings, skipped


def extract_cash(table: pd.DataFrame, mapping: dict[str, str | None]) -> float:
    """Lit les lignes « espèces » d'un export et renvoie le solde en euros.

    Ces lignes sont exclues des titres par :func:`extract_holdings`. Le montant
    est cherché dans une colonne de valorisation, puis dans le PRU et enfin dans
    la quantité.
    """
    sources = [
        column
        for column in table.columns
        if _CASH_COLUMN.match(normalise_header(column))
    ]
    sources.extend(
        source
        for source in (mapping.get("unit_cost"), mapping.get("quantity"))
        if source
    )
    amounts: list[float] = []
    for _, row in table.iterrows():
        column = mapping.get("name")
        name = _clean_cell(row[column]) if column else None
        if not name or not _CASH_ROW.match(normalise_header(name)):
            continue
        for source in sources:
            amount = parse_number(row[source])
            if amount is not None and amount > 0:
                amounts.append(amount)
                break
    # ``0.0`` (float) et non ``0`` (int) : sans ligne « espèces », un int
    # serait rejeté par st.number_input (min_value/step en floats).
    return round(sum(amounts, 0.0), 2)


def pick_symbol(candidates: list[str]) -> str | None:
    """Choisit le ticker le plus probable pour un PEA : cotation Paris en priorité."""
    for symbol in candidates:
        if symbol.endswith(".PA"):
            return symbol
    return candidates[0] if candidates else None


# --- Valorisation -------------------------------------------------------------


def fx_symbol(currency: str) -> str:
    """Ticker yfinance du taux de change ``currency`` → EUR (ex. ``USDEUR=X``)."""
    return f"{_major_currency(currency)}{BASE_CURRENCY}=X"


def _major_currency(currency: str) -> str:
    # Londres cote souvent en pence (GBp / GBX) : 100 GBp = 1 GBP.
    return "GBP" if currency in ("GBp", "GBX") else currency.upper()


def _to_eur(amount: float, currency: str | None, fx: dict[str, float]) -> float | None:
    if not currency or currency.upper() == BASE_CURRENCY:
        return amount
    if currency in ("GBp", "GBX"):
        amount /= 100
    rate = fx.get(_major_currency(currency))
    return amount * rate if rate else None


def to_eur(amount: float, currency: str | None, fx: dict[str, float]) -> float | None:
    """Conversion publique d'un montant vers l'euro (utilisée par l'édition)."""
    return _to_eur(amount, currency, fx)


def value_portfolio(
    holdings: list[Holding],
    quotes: dict[str, Quote | None],
    fx: dict[str, float] | None = None,
    cash: float = 0.0,
) -> tuple[list[HoldingValuation], PortfolioSummary]:
    """Valorise chaque ligne en euros et calcule les statistiques globales.

    Args:
        holdings: Lignes du portefeuille.
        quotes: Cours par ticker (``None`` si indisponible).
        fx: Taux de conversion vers l'euro par devise (``{"USD": 0.92}``).
        cash: Espèces disponibles, ajoutées à la valeur des titres.

    Le PRU est supposé exprimé en euros (cas des PEA). Une ligne sans cours ou
    sans taux de change est listée dans ``PortfolioSummary.unpriced``. Les poids
    et la variation du jour restent calculés sur les titres seuls.
    """
    fx = fx or {}
    cash = round(max(0.0, cash), 2)
    rows: list[HoldingValuation] = []
    for holding in holdings:
        quote = quotes.get(holding.symbol) if holding.symbol else None
        value = (
            _to_eur(quote.valuation_price * holding.quantity, quote.currency, fx)
            if quote
            else None
        )
        if value is None:
            rows.append(HoldingValuation(holding=holding))
            continue
        day_change = None
        if quote.change is not None:
            day_change = _to_eur(quote.change * holding.quantity, quote.currency, fx)
        cost = holding.unit_cost * holding.quantity if holding.unit_cost else None
        rows.append(
            HoldingValuation(
                holding=holding,
                price=quote.valuation_price,
                currency=quote.currency,
                value=value,
                day_change=day_change,
                day_change_percent=quote.change_percent,
                gain=value - cost if cost else None,
                gain_percent=value / cost - 1 if cost else None,
            )
        )

    priced = [r for r in rows if r.is_priced]
    total = sum(r.value for r in priced)
    rows = [
        replace(r, weight=r.value / total) if r.is_priced and total else r for r in rows
    ]
    priced = [r for r in rows if r.is_priced]

    changes = [r.day_change for r in priced if r.day_change is not None]
    day_change = sum(changes) if changes else None
    previous_value = total - day_change if day_change is not None else None
    with_cost = [r for r in priced if r.gain is not None]
    total_cost = sum(r.value - r.gain for r in with_cost) if with_cost else None
    gain = sum(r.gain for r in with_cost) if with_cost else None
    ranked = sorted(
        (r for r in priced if r.day_change_percent is not None),
        key=lambda r: r.day_change_percent,
    )

    summary = PortfolioSummary(
        total_value=round(total + cash, 2),
        day_change=day_change,
        day_change_percent=day_change / previous_value if previous_value else None,
        total_cost=total_cost,
        gain=gain,
        gain_percent=gain / total_cost if total_cost else None,
        holdings_count=len(rows),
        priced_count=len(priced),
        holdings_value=total,
        cash=cash,
        best=ranked[-1] if ranked else None,
        worst=ranked[0] if ranked else None,
        unpriced=tuple(r.holding.name for r in rows if not r.is_priced),
    )
    return rows, summary


# --- Sauvegarde locale (optionnelle) -----------------------------------------


def _parse_date(value: Any) -> datetime | None:
    """Relit un horodatage ISO, sans lever d'erreur sur une valeur sale."""
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _holding_dict(holding: Holding) -> dict[str, Any]:
    data = asdict(holding)
    data["cost_at"] = (
        holding.cost_at.astimezone(timezone.utc).isoformat()
        if holding.cost_at
        else None
    )
    return data


def holdings_to_json(holdings: list[Holding]) -> str:
    return json.dumps(
        [_holding_dict(h) for h in holdings], ensure_ascii=False, indent=2
    )


def holdings_from_json(text: str) -> list[Holding]:
    """Relit une sauvegarde ; les entrées invalides sont ignorées."""
    try:
        items = json.loads(text)
    except json.JSONDecodeError:
        return []
    holdings = []
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict):
            continue
        quantity = parse_number(item.get("quantity"))
        name = _clean_cell(item.get("name"))
        if not name or not quantity or quantity <= 0:
            continue
        holdings.append(
            Holding(
                name=name,
                quantity=quantity,
                isin=_clean_cell(item.get("isin")),
                symbol=_clean_cell(item.get("symbol")),
                unit_cost=parse_number(item.get("unit_cost")),
                cost_at=_parse_date(item.get("cost_at")),
            )
        )
    return holdings


def load_saved(path: Path | None = None) -> list[Holding]:
    store = path or DEFAULT_STORE
    try:
        return holdings_from_json(store.read_text(encoding="utf-8"))
    except OSError:
        return []


def save(holdings: list[Holding], path: Path | None = None) -> None:
    store = path or DEFAULT_STORE
    store.parent.mkdir(parents=True, exist_ok=True)
    store.write_text(holdings_to_json(holdings), encoding="utf-8")


def forget(path: Path | None = None) -> None:
    (path or DEFAULT_STORE).unlink(missing_ok=True)
