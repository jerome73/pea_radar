"""Maintenance de la base d'univers PEA — pipeline 100 % gratuit, sans clé.

Sources de données :
- tables Wikipédia de la composition des grands indices européens
  (une page par index, lue avec ``pandas.read_html`` ; repli sur la liste
  ``<li>`` de la section « Composition » quand la page n'a pas de table) ;
- positions de l'ETF iShares STOXX Europe 600 via export CSV
  (``holdings_csv``) : iShares.com bloque l'accès automatisé, le site n'est
  donc jamais scrapé ;
- yfinance **uniquement** pour la vérification de liquidité (téléchargements
  groupés, par lots de 50 tickers, 1,5 s de pause entre lots,
  ``auto_adjust=True``).

Garde-fous :
- un ticker n'est accepté que s'il est fourni par la source (table d'index)
  ou résolu par un dictionnaire curé / une recherche yfinance : un nom sans
  ticker est loggé « à revoir », rien n'est inventé ;
- le siège doit être dans l'UE/EEE (GB/CH exclus) ; les SIIC/REITs sont
  exclus (non éligibles au PEA) ;
- SEK/DKK/NOK convertis en euros avant le filtre de liquidité ;
- la base existante n'est jamais effacée : une valeur sortie de sa
  composition est marquée ARCHIVED, les valeurs manuelles (CUSTOM) ne sont
  jamais modifiées ;
- intégrité vérifiée avant écriture (volume de lignes, null critiques,
  nombre d'index illisibles), copie ``.bak`` horodatée, écriture atomique ;
- re-runs partiels rapides : les statistiques (âge + liquidité) sont
  mémoïsées 24 h sur disque.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import time
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher
from io import StringIO
from pathlib import Path

import pandas as pd
import requests
import yfinance as yf
from bs4 import BeautifulSoup

from market_screener import pea
from market_screener.paths import data_dir

# --- Chemins (surchargeables par variable d'environnement, pour les tests) ------------

ENV_PATH = "PEA_UNIVERSE_DB"
ENV_CACHE = "PEA_UNIVERSE_CACHE"
ENV_TICKER_MAP = "PEA_TICKER_MAP"

DEFAULT_DB = data_dir() / "pea_universe.db"
DEFAULT_CACHE = data_dir() / "universe_cache"
DEFAULT_TICKER_MAP = data_dir() / "ticker_map.json"

# --- Paramètres d'exécution -----------------------------------------------------------

MIN_VOLUME_EUR = 150_000  # volume moyen quotidien minimal, en euros
MIN_HISTORY_DAYS = 200  # jours d'historique minimum (≈ 1 an de cotation)
MIN_TOTAL_ROWS = 200  # intégrité : nombre minimal de lignes avant écriture
BATCH_SIZE = 50  # tickers par téléchargement groupé yfinance
BATCH_SLEEP = 1.5  # pause entre deux lots (secondes)
CACHE_TTL = timedelta(hours=24)
SEARCH_BUDGET = 30  # recherches yfinance par run (plafond, coût gratuit)
SEARCH_SLEEP = 1.0  # pause entre deux recherches (secondes)
HISTORY_LOOKBACK_DAYS = 420  # fenêtre d'historique téléchargée
WIKI_TIMEOUT = 60  # secondes

USER_AGENT = (
    "PEA-Radar/0.1 (application personnelle, maintenance de listes d'indices "
    "locales ; quelques requêtes par jour)"
)


def db_path() -> Path:
    override = os.environ.get(ENV_PATH)
    return Path(override).expanduser() if override else DEFAULT_DB


def cache_dir() -> Path:
    override = os.environ.get(ENV_CACHE)
    return Path(override).expanduser() if override else DEFAULT_CACHE


def ticker_map_path() -> Path:
    override = os.environ.get(ENV_TICKER_MAP)
    return Path(override).expanduser() if override else DEFAULT_TICKER_MAP


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _sleep(seconds: float) -> None:
    time.sleep(seconds)


# --- Indices (page Wikipédia, marché d'origine, suffixe Yahoo) ------------------------


@dataclass(frozen=True)
class IndexDef:
    """Un index : page Wikipédia, pays par défaut et suffixe Yahoo d'origine."""

    key: str
    url: str
    country: str
    suffix: str
    recommended: bool = False


INDEXES: tuple[IndexDef, ...] = (
    IndexDef("CAC 40", "https://fr.wikipedia.org/wiki/CAC_40", "FR", ".PA", True),
    IndexDef("DAX", "https://de.wikipedia.org/wiki/DAX", "DE", ".DE", True),
    IndexDef("IBEX 35", "https://es.wikipedia.org/wiki/IBEX_35", "ES", ".MC", True),
    IndexDef("FTSE MIB", "https://en.wikipedia.org/wiki/FTSE_MIB", "IT", ".MI", True),
    IndexDef("SBF 120", "https://fr.wikipedia.org/wiki/SBF_120", "FR", ".PA"),
    IndexDef("CAC Mid 60", "https://fr.wikipedia.org/wiki/CAC_Mid_60", "FR", ".PA"),
    IndexDef("AEX", "https://nl.wikipedia.org/wiki/AEX", "NL", ".AS"),
    IndexDef("BEL 20", "https://nl.wikipedia.org/wiki/BEL_20", "BE", ".BR"),
    IndexDef("ATX", "https://de.wikipedia.org/wiki/Austrian_Traded_Index", "AT", ".VI"),
    IndexDef("OMXS30", "https://sv.wikipedia.org/wiki/OMXS30", "SE", ".ST"),
    IndexDef(
        "Helsinki 25", "https://fi.wikipedia.org/wiki/OMX_Helsinki_25", "FI", ".HE"
    ),
    IndexDef(
        "CPH 25",
        "https://da.wikipedia.org/wiki/K%C3%B8benhavns_Fondsb%C3%B8rs",
        "DK",
        ".CO",
    ),
)


def index_def(key: str) -> IndexDef | None:
    return next((i for i in INDEXES if i.key == key), None)


# --- Normalisation de texte -----------------------------------------------------------


def _norm_text(value: object) -> str:
    """Texte brut normalisé : accents décomposés, espaces compressés."""
    text = str(value)
    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", text).strip()


def _clean(value: object) -> str:
    """Contenu d'une cellule : NaN → chaîne vide, sinon texte normalisé."""
    if value is None or (isinstance(value, float) and value != value):
        return ""
    return _norm_text(value)


_SHARE_CLASS = re.compile(r"\s+([ABR]|1V)$")


def name_key(name: str) -> str:
    """Clé de dédoublonnage d'un nom social : « KONE Oyj » → « kone ».

    Les formes juridiques sont retirées ; la classe d'action est conservée
    (« Carlsberg B » reste distinct de « Carlsberg A »).
    """
    text = _clean(name).casefold()
    text = text.replace("b-osake", "b").replace("a-osake", "a").replace("r-osake", "r")
    text = re.sub(
        r"\b(oyj|abp|asa|ab|s\.a|sa|se|s\.p\.a|spa|srl|nv|b\.v|plc|ltd|ag|"
        r"group|holdings)\b",
        " ",
        text,
    )
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _sector_key_variants(name: str) -> tuple[str, ...]:
    """Clé exacte puis clé sans classe d'action (« carlsberg b » → « carlsberg »)."""
    key = name_key(name)
    stripped = _SHARE_CLASS.sub("", key).strip()
    return (key, stripped) if stripped and stripped != key else (key,)


# --- Normalisation des tickers (garde-fou C) ------------------------------------------

KNOWN_SUFFIXES = frozenset(
    {
        "PA",
        "AS",
        "BR",
        "DE",
        "MI",
        "MC",
        "LU",
        "ST",
        "CO",
        "OL",
        "HE",
        "VI",
        "LN",
        "PS",
        "AT",
        "UK",
    }
)


def _root(text: str) -> str:
    text = re.sub(r"[^A-Z0-9 .&]", "", text).replace("&", "")
    text = text.replace(".", " ")
    return re.sub(r"\s+", "-", text).strip("-")


def to_yahoo_ticker(raw: str, default_suffix: str) -> str:
    """Normalise un symbole de table Wikipédia en ticker Yahoo.

    - suffixe existant conservé (``ENEL.MI``) ;
    - espaces/points convertis en tirets (``NOVO B`` → ``NOVO-B``) ;
    - sinon suffixe du marché d'origine de l'index.
    """
    text = raw.strip().upper()
    if "." in text:
        root, _, suffix = text.partition(".")
        if suffix in KNOWN_SUFFIXES:
            return _root(root) + "." + suffix
        text = text.replace(".", " ")
    return _root(text) + default_suffix


SUFFIX_CURRENCY = {
    ".PA": "EUR",
    ".AS": "EUR",
    ".BR": "EUR",
    ".MI": "EUR",
    ".MC": "EUR",
    ".LU": "EUR",
    ".DE": "EUR",
    ".VI": "EUR",
    ".HE": "EUR",
    ".ST": "SEK",
    ".CO": "DKK",
    ".OL": "NOK",
}

# Dédoublonnage : places Euronext d'abord, puis marchés nordiques.
EXCHANGE_PRIORITY = {
    ".PA": 0,
    ".AS": 1,
    ".BR": 2,
    ".MI": 3,
    ".MC": 4,
    ".LU": 5,
    ".DE": 6,
    ".ST": 7,
    ".CO": 8,
    ".OL": 9,
    ".HE": 10,
    ".VI": 11,
}


# --- Exclusion SIIC/REITs (garde-fou A) -----------------------------------------------

REIT_KEYWORDS = (
    "siic",
    "socimi",
    "reit",
    "real estate",
    "realty",
    "immobili",
    "immobilien",
    "vastgoed",
    "property",
    "vonovia",
    "unibail",
    "klepierre",
    "icade",
    "gecina",
    "eurazeo",
    "nexity",
    "aedifica",
    "cofinimmo",
    "warehouses de pauw",
    "ca immo",
    "digital realty",
)


def is_reit(name: str, sector_raw: str | None) -> bool:
    """Vrai si le nom ou le secteur signale une SIIC/REIT (non éligible PEA)."""
    text = (_clean(name) + " " + _clean(sector_raw)).casefold()
    return any(keyword in text for keyword in REIT_KEYWORDS)


# --- Pays et secteurs -----------------------------------------------------------------

COUNTRY_NAMES = {
    "deutschland": "DE",
    "allemagne": "DE",
    "frankrijk": "FR",
    "france": "FR",
    "italia": "IT",
    "italie": "IT",
    "españa": "ES",
    "espagne": "ES",
    "nederland": "NL",
    "niederlande": "NL",
    "pays-bas": "NL",
    "belgië": "BE",
    "belgique": "BE",
    "österreich": "AT",
    "autriche": "AT",
    "sverige": "SE",
    "danmark": "DK",
    "finland": "FI",
    "finlande": "FI",
    "luxemburg": "LU",
    "luxembourg": "LU",
    # Anglais (exports CSV type iShares).
    "belgium": "BE",
    "germany": "DE",
    "ireland": "IE",
    "italy": "IT",
    "netherlands": "NL",
    "norway": "NO",
    "sweden": "SE",
    "switzerland": "CH",
    "united kingdom": "GB",
    "austria": "AT",
    "denmark": "DK",
    "spain": "ES",
    "poland": "PL",
    "portugal": "PT",
    "greece": "GR",
    "czech republic": "CZ",
    "slovakia": "SK",
    "slovenia": "SI",
    "croatia": "HR",
    "romania": "RO",
    "hungary": "HU",
    "estonia": "EE",
    "latvia": "LV",
    "lithuania": "LT",
    "malta": "MT",
    "cyprus": "CY",
    "bulgaria": "BG",
}

# Secteur curé (fr) → thème, pour dériver le thème d'un nouveau titre.
SECTOR_THEMES = {
    "Tech": "Croissance",
    "Aéronautique": "Qualité",
    "Défense": "Croissance",
    "Banque": "Valeur",
    "Assurance": "Valeur",
    "Énergie": "Valeur",
    "Utilities": "Défensif",
    "Télécom": "Défensif",
    "Santé": "Défensif",
    "Chimie": "Qualité",
    "Luxe": "Qualité",
    "Industrie": "Qualité",
    "Construction": "Qualité",
    "Services": "Qualité",
    "Consommation": "Défensif",
    "Distribution": "Valeur",
    "Auto": "Cyclique",
    "Médias": "Valeur",
    "Logistique": "Qualité",
    "Loisirs": "Valeur",
}

# Secteurs étrangers (anglo-/germano/…) → secteur curé français. La recherche
# se fait d'abord par correspondance exacte, puis par sous-chaîne (plus long
# d'abord). Dictionnaire curé : ce qui n'y est pas reste « à revoir ».
FOREIGN_SECTOR_MAP: dict[str, str] = {
    # Anglais (FTSE MIB ICB, AEX, OMXS30 GICS)
    "technology": "Tech",
    "information technology": "Tech",
    "health care": "Santé",
    "healthcare": "Santé",
    "health & pharma": "Santé",
    "banks": "Banque",
    "banking": "Banque",
    "financial services": "Banque",
    "financials": "Banque",
    "insurance": "Assurance",
    "industrials": "Industrie",
    "industrial goods and services": "Industrie",
    "consumer discretionary": "Distribution",
    "consumer products and services": "Consommation",
    "consumer staples": "Consommation",
    "energy": "Énergie",
    "utilities": "Utilities",
    "materials": "Chimie",
    "basic materials": "Chimie",
    "communication services": "Médias",
    "automobiles and parts": "Auto",
    "food, beverage and tobacco": "Consommation",
    "telecommunications": "Télécom",
    "construction and materials": "Construction",
    "aerospace": "Aéronautique",
    "shipbuilding": "Industrie",
    "logistics": "Logistique",
    "gambling": "Loisirs",
    # Allemand (DAX, ATX)
    "technologie": "Tech",
    "halbleiter": "Tech",
    "software": "Tech",
    "internet": "Tech",
    "hardware und ausrüstung": "Tech",
    "banken": "Banque",
    "bank": "Banque",
    "finanzen": "Banque",
    "versicherungen": "Assurance",
    "industrie": "Industrie",
    "maschinenbau": "Industrie",
    "maschinen- und anlagenbau": "Industrie",
    "autogeräte": "Auto",
    "kfz": "Auto",
    "autos": "Auto",
    "konsumgüter": "Consommation",
    "handel": "Distribution",
    "erdöl und erdgas": "Énergie",
    "stromversorger": "Utilities",
    "energieversorgung": "Utilities",
    "versorgung": "Utilities",
    "versorger": "Utilities",
    "bergbau und metalle": "Chimie",
    "edelmetalle": "Chimie",
    "chemie": "Chimie",
    "chemikalien": "Chimie",
    "luftfahrt": "Aéronautique",
    "verteidigung": "Défense",
    "telekommunikation": "Télécom",
    "medien": "Médias",
    "bau": "Construction",
    "baustoffe": "Construction",
    "transport": "Logistique",
    "lebensmittel, getränke und tabak": "Consommation",
    "verpackungen, papierindustrie": "Industrie",
    # Néerlandais (AEX, BEL 20)
    "zorg": "Santé",
    "gesondheidszorg": "Santé",
    "financiële diensten": "Banque",
    "verzekerings": "Assurance",
    "consumer products": "Consommation",
    "energy & utilities": "Énergie",
    "material resources": "Chimie",
    "automotive": "Auto",
    "telecom": "Télécom",
    "chemie en farma": "Santé",
    "brouwerij": "Consommation",
    "voedingsmiddelen": "Consommation",
    "automobielen": "Auto",
    "non-ferro": "Chimie",
    "sensoren": "Industrie",
    # Espagnol (IBEX 35)
    "tecnología": "Tech",
    "banca": "Banque",
    "seguros": "Assurance",
    "industria": "Industrie",
    "sanidad": "Santé",
    "sanitario": "Santé",
    "consumo": "Consommation",
    "energía": "Énergie",
    "servicios públicos": "Utilities",
    "material": "Chimie",
    "telecomunicaciones": "Télécom",
    # Suédois (OMXS30)
    "industri": "Industrie",
    "hälsovård": "Santé",
    "finans": "Banque",
    "informationsteknik": "Tech",
    "dagligvaror": "Consommation",
    "sällanköpsvaror": "Consommation",
}

# Secteurs/thèmes curés : les 72 de l'univers actuel + ajouts manuels pour les
# grandes valeurs des autres indices.
CURATED_SECTORS: dict[str, tuple[str, str]] = {
    name_key(c.name): (c.sector, c.theme) for c in pea.PEA_UNIVERSE
}
CURATED_SECTORS.update(
    {
        # Autriche (ATX)
        name_key("OMV"): ("Énergie", "Valeur"),
        name_key("Strabag"): ("Construction", "Valeur"),
        name_key("Voestalpine"): ("Industrie", "Cyclique"),
        name_key("Raiffeisen Bank International"): ("Banque", "Valeur"),
        name_key("Erste Group"): ("Banque", "Valeur"),
        name_key("BAWAG"): ("Banque", "Valeur"),
        name_key("Verbund"): ("Utilities", "Défensif"),
        name_key("EVN"): ("Utilities", "Défensif"),
        name_key("Österreichische Post"): ("Services", "Valeur"),
        name_key("Wienerberger"): ("Construction", "Valeur"),
        name_key("Andritz"): ("Industrie", "Valeur"),
        name_key("Uniqa"): ("Assurance", "Valeur"),
        name_key("Vienna Insurance Group"): ("Assurance", "Valeur"),
        name_key("Palfinger"): ("Industrie", "Valeur"),
        name_key("Porr"): ("Construction", "Valeur"),
        name_key("Do & Co"): ("Consommation", "Valeur"),
        name_key("Lenzing"): ("Chimie", "Valeur"),
        name_key("Mayr-Melnhof Karton"): ("Industrie", "Valeur"),
        name_key("SBO"): ("Services", "Valeur"),
        name_key("AT&S"): ("Tech", "Valeur"),
        # Danemark (CPH 25)
        name_key("A.P. Møller-Mærsk"): ("Logistique", "Valeur"),
        name_key("Coloplast"): ("Santé", "Qualité"),
        name_key("Danske Bank"): ("Banque", "Valeur"),
        name_key("NKT"): ("Énergie", "Croissance"),
        name_key("Novonesis"): ("Chimie", "Qualité"),
        name_key("Genmab"): ("Santé", "Croissance"),
        name_key("Demant"): ("Santé", "Valeur"),
        name_key("GN Store Nord"): ("Santé", "Valeur"),
        name_key("Jyske Bank"): ("Banque", "Valeur"),
        name_key("Sydbank"): ("Banque", "Valeur"),
        name_key("Tryg"): ("Assurance", "Valeur"),
        name_key("Rockwool"): ("Industrie", "Valeur"),
        name_key("Royal Unibrew"): ("Consommation", "Valeur"),
        name_key("Ørsted"): ("Énergie", "Croissance"),
        name_key("Bavarian Nordic"): ("Santé", "Croissance"),
        # Belgique (BEL 20)
        name_key("AB InBev"): ("Consommation", "Valeur"),
        name_key("KBC"): ("Banque", "Valeur"),
        name_key("UCB"): ("Santé", "Qualité"),
        name_key("Ageas"): ("Assurance", "Valeur"),
        name_key("Solvay"): ("Chimie", "Valeur"),
        name_key("Syensqo"): ("Chimie", "Valeur"),
        name_key("Galapagos"): ("Santé", "Croissance"),
        name_key("ArgenX"): ("Santé", "Croissance"),
        name_key("Elia"): ("Utilities", "Défensif"),
        name_key("Melexis"): ("Tech", "Croissance"),
        name_key("GBL"): ("Banque", "Valeur"),
        name_key("Sofina"): ("Banque", "Valeur"),
        name_key("Umicore"): ("Chimie", "Valeur"),
        name_key("D'Ieteren"): ("Auto", "Valeur"),
        name_key("Lotus Bakeries"): ("Consommation", "Valeur"),
        name_key("BPost"): ("Services", "Valeur"),
        # Suède (OMXS30)
        name_key("ABB"): ("Industrie", "Qualité"),
        name_key("Assa Abloy"): ("Industrie", "Qualité"),
        name_key("AstraZeneca"): ("Santé", "Qualité"),
        name_key("Atlas Copco"): ("Industrie", "Qualité"),
        name_key("Epiroc"): ("Industrie", "Valeur"),
        name_key("Ericsson"): ("Télécom", "Cyclique"),
        name_key("Essity"): ("Consommation", "Valeur"),
        name_key("Evolution"): ("Tech", "Valeur"),
        name_key("Handelsbanken"): ("Banque", "Valeur"),
        name_key("Hennes & Mauritz"): ("Distribution", "Cyclique"),
        name_key("Hexagon"): ("Tech", "Valeur"),
        name_key("Investor"): ("Services", "Valeur"),
        name_key("Sandvik"): ("Industrie", "Qualité"),
        name_key("SEB"): ("Banque", "Valeur"),
        name_key("Skanska"): ("Construction", "Valeur"),
        name_key("Swedbank"): ("Banque", "Valeur"),
        name_key("Tele2"): ("Télécom", "Valeur"),
        name_key("Telia"): ("Télécom", "Valeur"),
        name_key("Volvo"): ("Auto", "Cyclique"),
        name_key("Boliden"): ("Chimie", "Cyclique"),
        name_key("Alfa Laval"): ("Industrie", "Qualité"),
        # Finlande (Helsinki 25)
        name_key("Fortum"): ("Utilities", "Défensif"),
        name_key("Neste"): ("Énergie", "Valeur"),
        name_key("Nokia"): ("Télécom", "Valeur"),
        name_key("UPM-Kymmene"): ("Industrie", "Valeur"),
        name_key("Stora Enso"): ("Industrie", "Cyclique"),
        name_key("Nokian Renkaat"): ("Auto", "Cyclique"),
    }
)


def _foreign_sector(text: str) -> str | None:
    norm = _clean(text).casefold()
    if not norm:
        return None
    if norm in FOREIGN_SECTOR_MAP:
        return FOREIGN_SECTOR_MAP[norm]
    for key in sorted(FOREIGN_SECTOR_MAP, key=len, reverse=True):
        if len(key) >= 4 and key in norm:
            return FOREIGN_SECTOR_MAP[key]
    return None


def _classify(name: str, sector_raw: str | None) -> tuple[str | None, str | None]:
    """Secteur et thème curés (dictionnaire), sinon mapping du secteur source."""
    for key in _sector_key_variants(name):
        hit = CURATED_SECTORS.get(key)
        if hit is not None:
            return hit
    if sector_raw:
        sector = _foreign_sector(sector_raw)
        if sector is not None:
            return sector, SECTOR_THEMES.get(sector)
    return None, None


# --- Dictionnaire curé noms → tickers (jamais de ticker inventé) ----------------------

_EXTRA_TICKERS: dict[str, str] = {
    # Autriche (ATX)
    "OMV": "OMV.VI",
    "Strabag": "STG.VI",
    "Voestalpine": "VALE.VI",
    "Raiffeisen Bank International": "RBIM.VI",
    "Erste Group": "BKEA.VI",
    "BAWAG": "BAWAG.VI",
    "Verbund": "VNB.VI",
    "EVN": "EVN.VI",
    "Österreichische Post": "APG.VI",
    "Wienerberger": "WBR.VI",
    "Andritz": "ANDR.VI",
    "Uniqa": "UNIQA.VI",
    "Vienna Insurance Group": "VIG.VI",
    "Palfinger": "PLF.VI",
    "Porr": "PARR.VI",
    "Do & Co": "DOCO.VI",
    "Lenzing": "LENZ.VI",
    "Mayr-Melnhof Karton": "MMK.VI",
    "SBO": "SBO.VI",
    "AT&S": "ATS.VI",
    # Danemark (CPH 25)
    "A.P. Møller-Mærsk A": "MAERSK-A.CO",
    "A.P. Møller-Mærsk B": "MAERSK-B.CO",
    "Coloplast": "COLB.CO",
    "Danske Bank": "DNB.CO",
    "NKT": "NKT.CO",
    "Novonesis": "NOVN.CO",
    "Genmab": "GENM.CO",
    "Demant": "DEMAN.CO",
    "GN Store Nord": "GNS.CO",
    "Jyske Bank": "JKB.CO",
    "Sydbank": "SYDB.CO",
    "Tryg": "TRYG.CO",
    "Rockwool": "RWOOB.CO",
    "Royal Unibrew": "UUBL.CO",
    "Ørsted": "ORE.CO",
    "Bavarian Nordic": "BION.CO",
    # Belgique (BEL 20)
    "AB InBev": "ABI.BR",
    "KBC": "KBC.BR",
    "UCB": "UCB.BR",
    "Ageas": "AGG.BR",
    "Solvay": "SOLVY.BR",
    "Syensqo": "SYENS.BR",
    "Galapagos": "GLPG.BR",
    "ArgenX": "ARGX.BR",
    "Elia": "ELIA.BR",
    "Melexis": "MLX.BR",
    "GBL": "GBL.BR",
    "Sofina": "SOF.BR",
    "Umicore": "UMI.BR",
    "D'Ieteren": "DIT.BR",
    "Lotus Bakeries": "LOT.BR",
    "BPost": "BPOST.BR",
    # Suède (OMXS30)
    "ABB": "ABB.ST",
    "Assa Abloy B": "ASSA-B.ST",
    "AstraZeneca": "AZN.ST",
    "Atlas Copco A": "ATCO-A.ST",
    "Epiroc A": "EPI-A.ST",
    "Ericsson B": "ERIC-B.ST",
    "Essity B": "ESSITY-B.ST",
    "Evolution": "EVOL.ST",
    "Handelsbanken A": "HSBK-A.ST",
    "Hennes & Mauritz B": "HM-B.ST",
    "Hexagon B": "HEXA-B.ST",
    "Industrivärden C": "INDU-C.ST",
    "Investor B": "INVE-B.ST",
    "Lifco B": "LIFCO-B.ST",
    "Nibe Industrier B": "NIBE-B.ST",
    "Saab B": "SAAB-B.ST",
    "Sandvik": "SAND.ST",
    "SCA B": "SCA-B.ST",
    "SEB A": "SEB-A.ST",
    "Skanska B": "SKA-B.ST",
    "SKF B": "SKF-B.ST",
    "Swedbank A": "SWED-A.ST",
    "Tele2 B": "TEL2-B.ST",
    "Telia": "TELIAT.ST",
    "Volvo B": "VOLV-B.ST",
    "Boliden": "BOL.ST",
    "Alfa Laval": "ALFA.ST",
    "Addtech B": "ADDT-B.ST",
    "Nordea Bank Abp": "NDA-SE.ST",
    # Finlande (Helsinki 25)
    "Bittium": "BITTI.HE",
    "Hiab": "HIAB.HE",
    "Elisa": "ELISA.HE",
    "Fortum": "FORTUM.HE",
    "Huhtamäki": "HUH1V.HE",
    "Konecranes": "KCR.HE",
    "Kemira": "KEMIRA.HE",
    "Kesko": "KESKO-B.HE",
    "KONE": "KONE-B.HE",
    "Kojamo": "KOJAMO.HE",
    "Mandatum": "MANTA.HE",
    "Metso": "METSO.HE",
    "Nordea Bank Oyj": "NDA-FI.HE",
    "Neste": "NESTE.HE",
    "Nokia": "NOKIA.HE",
    "Orion": "ORION-BV.HE",
    "Outokumpu": "OUT1V.HE",
    "Qt Group": "QTCOM.HE",
    "Sampo": "SAMPO.HE",
    "Stora Enso": "STERV.HE",
    "Tieto": "TIETO.HE",
    "Nokian Renkaat": "TYRES.HE",
    "UPM-Kymmene": "UPM.HE",
    "Valmet": "VALMT.HE",
    "Wärtsilä": "WRT1V.HE",
}

CURATED_TICKERS: dict[str, str] = {name_key(k): v for k, v in _EXTRA_TICKERS.items()}
# Les 72 curées priment (elles le sont pour le PEA).
CURATED_TICKERS.update({name_key(c.name): c.symbol for c in pea.PEA_UNIVERSE})


def _load_disk_map() -> dict[str, str]:
    """Cache permanent des résolutions nom → ticker réussies."""
    try:
        data = json.loads(ticker_map_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(k): str(v) for k, v in data.items() if isinstance(v, str)}


def _save_disk_map(mapping: dict[str, str]) -> None:
    path = ticker_map_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(mapping, ensure_ascii=False, indent=0), encoding="utf-8"
        )
    except OSError:
        pass


def _search_yahoo(name: str) -> str | None:
    """Recherche yfinance : ticker seulement s'il correspond bien au nom.

    Préférence : cotation Euronext Paris, puis autres Euronext, puis autres
    marchés européens.
    """
    try:
        result = yf.Search(
            name,
            max_results=12,
            news_count=0,
            lists_count=0,
            enable_fuzzy_query=False,
            raise_errors=True,
        )
    except Exception:
        return None
    wanted = name_key(name)
    best: tuple[int, str] | None = None
    for item in result.quotes or []:
        if not isinstance(item, dict):
            continue
        symbol = _clean(item.get("symbol"))
        if not symbol or item.get("quoteType") not in ("EQUITY", "ES", "MUTUALFUND"):
            continue
        label = _clean(item.get("longname")) or _clean(item.get("shortname"))
        similarity = SequenceMatcher(None, wanted, name_key(label)).ratio()
        if similarity < 0.75:
            continue
        score = int(similarity * 3)
        if symbol.endswith(".PA"):
            score += 4
        elif symbol.endswith((".AS", ".BR", ".MI", ".MC", ".LU")):
            score += 3
        elif symbol.endswith(".DE"):
            score += 2
        elif symbol.endswith((".ST", ".CO", ".OL", ".HE", ".VI")):
            score += 1
        if best is None or score > best[0]:
            best = (score, symbol)
    return best[1] if best else None


# --- Lecture Wikipédia ----------------------------------------------------------------

COMPOSITION_HEADINGS = (
    "liste des entreprises",
    "composants",
    "components",
    "composicion",
    "componentes",
    "bedrijven in index",
    "zusammensetzung",
    "sammansättning",
    "luettelo",
    "aandelen",
    "samenstelling",
    "composition",
)


def _is_section_heading(node, rank: int) -> bool:
    """En-tête de section de rang ≤ ``rank`` (fin de section courante).

    Gère l'ancien HTML (balises ``<h2>``-``<h4>`` en frères directs) et le
    nouveau rendu Parsoid de Wikipédia : l'en-tête est enveloppé dans
    ``<div class="mw-heading mw-headingN">`` et le contenu de la section est
    dans les frères de ce div.
    """
    if node.name in ("h2", "h3", "h4"):
        return int(node.name[1]) <= rank
    for css_class in node.get("class") or []:
        if isinstance(css_class, str):
            match = re.search(r"mw-heading(\d)", css_class)
            if match:
                return int(match.group(1)) <= rank
    return False


def _composition_slice(html: str) -> str | None:
    """Fragment de page de la section « Composition ».

    Depuis l'en-tête reconnu jusqu'au prochain en-tête de **même rang ou
    supérieur** : les sous-sections (« Composition actuelle », « Bedrijven in
    index »…) font partie de la section. Si plusieurs en-têtes matchent, le
    premier fragment contenant une table HTML est préféré.
    """
    soup = BeautifulSoup(html, "html.parser")
    candidates: list[str] = []
    for tag in soup.find_all(re.compile(r"^h[2-4]$")):
        title = tag.get_text(" ", strip=True).casefold()
        if not any(heading in title for heading in COMPOSITION_HEADINGS):
            continue
        rank = int(tag.name[1])
        anchor = tag.find_parent("div", class_=re.compile(r"mw-heading")) or tag
        parts: list[str] = []
        for sibling in anchor.find_next_siblings():
            if _is_section_heading(sibling, rank):
                break
            parts.append(str(sibling))
        candidates.append("".join(parts))
    for fragment in candidates:
        if "<table" in fragment:
            return fragment
    if not candidates:
        return None
    # Sans table (composition en liste), le fragment le plus fourni en
    # éléments de liste est le plus porteur (BEL 20 : « Bedrijven in index »
    # plutôt que l'intro « Samenstelling »).
    return max(candidates, key=lambda fragment: fragment.count("<li"))


def _looks_like_name(text: str) -> bool:
    if not (3 <= len(text) <= 40):
        return False
    if not text[0].isalpha():
        return False
    if re.search(r"\d{4}", text):
        return False
    letters = sum(ch.isalpha() for ch in text)
    return letters / len(text) >= 0.6


def _list_items(fragment: str) -> list[str]:
    soup = BeautifulSoup(fragment, "html.parser")
    items: list[str] = []
    seen: set[str] = set()
    for li in soup.find_all("li"):
        text = li.get_text(" ", strip=True)
        if _looks_like_name(text) and text not in seen:
            seen.add(text)
            items.append(text)
    return items


def _fetch_wiki(url: str) -> tuple[list[pd.DataFrame], list[str]]:
    """Page Wikipédia : tables HTML + éléments de liste de la composition.

    Les ``<li>`` ne sont collectés que dans la section de composition : sur
    la page entière ils ramasseraient les navboxes et liens de navigation
    (centaines de « valeurs » factices sur certaines pages).
    """
    response = requests.get(
        url, timeout=WIKI_TIMEOUT, headers={"User-Agent": USER_AGENT}
    )
    response.raise_for_status()
    html = response.text
    fragment = _composition_slice(html)
    target = fragment if fragment is not None else html
    tables = pd.read_html(StringIO(target)) if "<table" in target else []
    items = _list_items(fragment) if fragment is not None else []
    return tables, items


NAME_COLS = (
    "societe",
    "societas",
    "company",
    "name",
    "entreprise",
    "unternehmen",
    "empresa",
    "aktie",
    "yhtio",
    "bedrijf",
)
SYMBOL_COLS = (
    "mnemo",
    "mne",
    "mnemonic",
    "ticker",
    "symbole",
    "symbol",
    "simbolo",
    "kortnamn",
    "osakkeen tunnus",
)
SECTOR_COLS = (
    "secteur",
    "sector",
    "branche",
    "icb sector",
    "gics-sektor",
    "gics sector",
)
ISIN_COLS = ("isin",)
COUNTRY_COLS = ("sitz (land)", "pays", "country", "land")


def _col_index(columns: list[object], candidates: tuple[str, ...]) -> int | None:
    normed = [_clean(col).casefold() for col in columns]
    for candidate in candidates:
        if candidate in normed:
            return normed.index(candidate)
    # Repli sur le mot entier : « Ticker symbol » doit matcher « ticker ».
    for candidate in candidates:
        pattern = re.compile(rf"\b{re.escape(candidate)}\b")
        for position, column in enumerate(normed):
            if pattern.search(column):
                return position
    return None


@dataclass(frozen=True)
class RawRow:
    """Valeur lue dans une source, avant résolution du ticker."""

    name: str
    raw_symbol: str | None
    sector_raw: str | None
    isin: str | None
    country_raw: str | None
    index: str


def _names_to_rows(names: list[str], index_key: str) -> list[RawRow]:
    """Liste de noms (éventuellement « Nom - secteur ») → lignes brutes."""
    rows: list[RawRow] = []
    for name in names:
        text = name
        sector: str | None = None
        for separator in (" - ", " — "):
            if separator in text:
                text, _, sector = text.partition(separator)
                break
        rows.append(
            RawRow(
                name=_clean(text),
                raw_symbol=None,
                sector_raw=_clean(sector) or None,
                isin=None,
                country_raw=None,
                index=index_key,
            )
        )
    return rows


def _parse_table(frame: pd.DataFrame, index: IndexDef) -> list[RawRow]:
    columns = list(frame.columns)
    name_i = _col_index(columns, NAME_COLS)
    rows: list[RawRow] = []
    if name_i is not None:
        sym_i = _col_index(columns, SYMBOL_COLS)
        sec_i = _col_index(columns, SECTOR_COLS)
        isin_i = _col_index(columns, ISIN_COLS)
        ctry_i = _col_index(columns, COUNTRY_COLS)
        names: list[str] = []
        for row in frame.itertuples(index=False):
            name = _clean(row[name_i])
            if not name:
                continue
            if sym_i is not None:
                raw = _clean(row[sym_i])
                if not raw or re.fullmatch(r"[\d\s]+", raw):
                    continue
                rows.append(
                    RawRow(
                        name=name,
                        raw_symbol=raw,
                        sector_raw=(_clean(row[sec_i]) if sec_i is not None else None)
                        or None,
                        isin=(_clean(row[isin_i]) if isin_i is not None else None)
                        or None,
                        country_raw=(
                            _clean(row[ctry_i]) if ctry_i is not None else None
                        )
                        or None,
                        index=index.key,
                    )
                )
            else:
                names.append(name)
        if rows:
            return rows
        if names:
            return _names_to_rows(names, index.key)
        return []
    if len(columns) == 1 and len(frame) >= 8:
        # Colonne unique : liste de noms (navboxes Wikipédia).
        names = [
            _clean(row[0])
            for row in frame.itertuples(index=False)
            if _clean(row[0])
            and not re.fullmatch(r"[\d\s]+", _clean(row[0]))
            and len(_clean(row[0])) <= 40
        ]
        return _names_to_rows(names, index.key)
    return []


def _parse_index(
    tables: list[pd.DataFrame], items: list[str], index: IndexDef
) -> list[RawRow]:
    for frame in tables:
        if frame is None or frame.empty:
            continue
        rows = _parse_table(frame, index)
        if rows:
            return rows
    return _names_to_rows(items, index.key)


def _parse_holdings_csv(path: Path) -> list[RawRow]:
    """Positions d'un ETF (export iShares) : nom + ISIN, sans cotation."""
    frame = pd.read_csv(path, sep=None, engine="python")
    columns = [_clean(c) for c in frame.columns]

    def find(*candidates: str) -> int | None:
        lowered = [c.casefold() for c in columns]
        for candidate in candidates:
            if candidate in lowered:
                return lowered.index(candidate)
        return None

    name_i = find("name", "company", "company name", "issuer", "security name")
    isin_i = find("isin")
    ctry_i = find("country", "land", "pays")
    if name_i is None:
        raise ValueError("colonne « name » introuvable dans le CSV")
    rows: list[RawRow] = []
    for row in frame.itertuples(index=False):
        name = _clean(row[name_i])
        if not name:
            continue
        isin = _clean(row[isin_i]) if isin_i is not None else None
        country_raw = _clean(row[ctry_i]) if ctry_i is not None else None
        rows.append(
            RawRow(name, None, None, isin or None, country_raw or None, "holdings-csv")
        )
    return rows


# --- Vérification de liquidité (yfinance groupé) --------------------------------------


def _download_history(tickers: tuple[str, ...], start: datetime) -> pd.DataFrame:
    return yf.download(
        tickers=" ".join(tickers),
        start=start,
        auto_adjust=True,
        group_by="ticker",
        threads=False,
        progress=False,
    )


def _fx_rates() -> dict[str, float]:
    """Taux SEK/DKK/NOK → EUR (dernier cours), vide si indisponibles."""
    rates: dict[str, float] = {}
    start = _now() - timedelta(days=10)
    for currency, pair in (
        ("SEK", "SEKEUR=X"),
        ("DKK", "DKKEUR=X"),
        ("NOK", "NOKEUR=X"),
    ):
        try:
            data = yf.download(
                tickers=pair, start=start, progress=False, auto_adjust=True
            )
            if data is None or data.empty or "Close" not in data:
                continue
            closes = data["Close"].dropna()
            if not closes.empty:
                rates[currency] = float(closes.iloc[-1])
        except Exception:
            continue
    return rates


def _history_stats(
    frame: pd.DataFrame | None,
    ticker: str,
    currency: str,
    fx: dict[str, float],
) -> tuple[int, float | None] | None:
    """(jours d'historique, volume quotidien moyen en €) pour un ticker.

    Le volume vaut ``None`` si le taux de change est indisponible (le filtre
    monétaire est alors sauté pour ce ticker).
    """
    if frame is None or frame.empty:
        return None
    if isinstance(frame.columns, pd.MultiIndex):
        if ticker not in set(frame.columns.get_level_values(0)):
            return None
        sub = frame[ticker]
    else:
        sub = frame
    if "Close" not in sub:
        return None
    closes = sub["Close"].dropna()
    if closes.empty:
        return None
    days = int(len(closes))
    volume = sub.get("Volume")
    if volume is None:
        return None
    volume = volume.reindex(closes.index).fillna(0.0)
    turnover = float((volume * closes).mean())
    rate = fx.get(currency)
    if currency == "EUR":
        return days, turnover
    if rate is None:
        return days, None
    return days, turnover * rate


def _stats_cache_file(cache: Path) -> Path:
    return cache / f"stats-{_now():%Y%m%d}.json"


def _load_stats(cache: Path) -> dict[str, list[object]]:
    path = _stats_cache_file(cache)
    try:
        if (
            _now() - datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc)
            > CACHE_TTL
        ):
            return {}
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    result: dict[str, list[object]] = {}
    for key, value in data.items():
        if (
            isinstance(value, list)
            and len(value) == 2
            and isinstance(value[0], int)
            and (value[1] is None or isinstance(value[1], (int, float)))
        ):
            result[str(key)] = value
    return result


def _save_stats(cache: Path, stats: dict[str, list[object]]) -> None:
    try:
        cache.mkdir(parents=True, exist_ok=True)
        _stats_cache_file(cache).write_text(json.dumps(stats), encoding="utf-8")
    except OSError:
        pass


# --- Base de données ------------------------------------------------------------------

UNIVERSE_SCHEMA = """
CREATE TABLE IF NOT EXISTS universe (
    isin TEXT,
    ticker_yf TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    country TEXT NOT NULL,
    exchange TEXT,
    sector TEXT,
    theme TEXT,
    source_index TEXT NOT NULL DEFAULT 'curated',
    status TEXT NOT NULL DEFAULT 'ACTIVE',
    last_updated TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


def read_existing(path: Path) -> tuple[list[dict], str]:
    """Lignes existantes de la base (tous statuts) et dernière exécution."""
    if not path.exists():
        return [], ""
    try:
        with sqlite3.connect(str(path)) as connection:
            connection.row_factory = sqlite3.Row
            rows = [
                dict(row)
                for row in connection.execute("SELECT * FROM universe").fetchall()
            ]
            meta = connection.execute(
                "SELECT value FROM meta WHERE key = 'last_run'"
            ).fetchone()
    except sqlite3.Error:
        return [], ""
    return rows, (str(meta["value"]) if meta else "")


def is_fresh(last_run: str) -> bool:
    """Vrai si la dernière exécution date de moins de 24 h."""
    if not last_run:
        return False
    try:
        last = datetime.fromisoformat(last_run)
    except ValueError:
        return False
    if last.tzinfo is None:
        last = last.replace(tzinfo=timezone.utc)
    return (_now() - last) < CACHE_TTL


def _write_atomic(path: Path, rows: list[tuple], last_run_iso: str) -> None:
    """Écriture atomique : base temporaire + ``os.replace``, avec ``.bak``."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        stamp = _now().strftime("%Y%m%d-%H%M%S")
        shutil.copy2(path, path.with_name(f"{path.name}.bak-{stamp}"))
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    with sqlite3.connect(str(tmp)) as connection:
        connection.executescript(UNIVERSE_SCHEMA)
        connection.executemany(
            "INSERT INTO universe (isin, ticker_yf, name, country, exchange, "
            "sector, theme, source_index, status, last_updated) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(ticker_yf) DO UPDATE SET "
            "isin = excluded.isin, name = excluded.name, "
            "country = excluded.country, exchange = excluded.exchange, "
            "sector = excluded.sector, theme = excluded.theme, "
            "source_index = excluded.source_index, "
            "status = excluded.status, last_updated = excluded.last_updated",
            rows,
        )
        connection.execute(
            "INSERT INTO meta (key, value) VALUES ('last_run', ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (last_run_iso,),
        )
    os.replace(tmp, path)


def _integrity_problems(
    rows: list[tuple], existing_count: int, skipped: list[str]
) -> list[str]:
    problems: list[str] = []
    if len(rows) < MIN_TOTAL_ROWS:
        problems.append(f"seulement {len(rows)} lignes (< {MIN_TOTAL_ROWS})")
    if existing_count and len(rows) < 0.5 * existing_count:
        problems.append(
            f"seulement {len(rows)} lignes "
            f"(< 50 % des {existing_count} lignes existantes)"
        )
    critical = [r for r in rows if not (r[1] and r[2] and r[3])]
    if critical:
        problems.append(f"{len(critical)} lignes sans ticker/nom/pays")
    if len(skipped) >= len(INDEXES) // 2:
        problems.append(f"{len(skipped)} indices illisibles : {', '.join(skipped)}")
    return problems


@dataclass
class Candidate:
    """Valeur validée, prête à être écrite (ou archivée)."""

    ticker: str
    name: str
    country: str
    suffix: str
    sector: str | None
    theme: str | None
    isin: str | None
    indices: tuple[str, ...] = field(default_factory=tuple)


@dataclass
class RunResult:
    """Récapitulatif d'un run du pipeline (affiché tel quel dans l'app)."""

    ok: bool
    skipped: bool = False
    db_path: str = ""
    last_run: str = ""
    new_count: int = 0
    active_count: int = 0
    archived_count: int = 0
    custom_count: int = 0
    excluded: list[tuple[str, str]] = field(default_factory=list)
    to_review: list[str] = field(default_factory=list)
    skipped_indices: list[str] = field(default_factory=list)
    search_used: int = 0
    log: list[str] = field(default_factory=list)
    error: str = ""


# --- Orchestration --------------------------------------------------------------------


def run(
    *,
    force: bool = False,
    progress: Callable[[str], None] | None = None,
    holdings_csv: Path | str | None = None,
    countries: frozenset[str] | None = None,
    db_file: Path | None = None,
    cache_root: Path | None = None,
) -> RunResult:
    """Exécute le pipeline complet ; ``force`` ignore la fraîcheur du cache."""
    db = db_file or db_path()
    cache = cache_root or cache_dir()
    log: list[str] = []

    def say(message: str) -> None:
        log.append(message)
        if progress is not None:
            progress(message)

    existing_rows, last_run = read_existing(db)
    if not force and is_fresh(last_run):
        say("Base à jour (< 24 h) : rien à faire. Relancez avec --force-refresh.")
        return RunResult(
            ok=True, skipped=True, db_path=str(db), last_run=last_run, log=log
        )

    eea = frozenset(countries) if countries else pea.EEA_COUNTRIES
    disk_map = _load_disk_map()
    search_used = 0
    excluded: list[tuple[str, str]] = []
    to_review: list[str] = []
    skipped: list[str] = []

    # 1. Composition des indices (Wikipédia) -------------------------------------
    say("Lecture des compositions d'indices (Wikipédia)…")
    raw_rows: list[RawRow] = []
    for index in INDEXES:
        try:
            tables, items = _fetch_wiki(index.url)
        except Exception as exc:  # page hors ligne, blocage, etc.
            skipped.append(index.key)
            say(f"⚠️ {index.key} : page inaccessible ({exc.__class__.__name__}) — sauté")
            continue
        rows = _parse_index(tables, items, index)
        if not rows:
            skipped.append(index.key)
            say(f"⚠️ {index.key} : composition non reconnue — sauté")
            continue
        say(f"  {index.key} : {len(rows)} valeurs")
        raw_rows.extend(rows)

    if holdings_csv is not None:
        try:
            csv_rows = _parse_holdings_csv(Path(holdings_csv))
            say(f"  iShares (CSV) : {len(csv_rows)} positions")
            raw_rows.extend(csv_rows)
        except Exception as exc:
            say(f"⚠️ iShares (CSV) : fichier illisible ({exc})")

    if not raw_rows:
        return RunResult(
            ok=False,
            db_path=str(db),
            log=log,
            skipped_indices=skipped,
            error="aucune composition lisible : réseau indisponible ou pages "
            "Wikipédia introuvables — base existante inchangée",
        )

    # 2. Filtres pays + REITs ------------------------------------------------------
    candidates: list[tuple[RawRow, str]] = []
    for raw in raw_rows:
        if is_reit(raw.name, raw.sector_raw):
            excluded.append((raw.name, "SIIC/REIT (non éligible PEA)"))
            continue
        idx = index_def(raw.index)
        country = COUNTRY_NAMES.get(_clean(raw.country_raw).casefold())
        if country is None:
            country = idx.country if idx is not None else None
        if not country:
            to_review.append(f"{raw.name} (pays inconnu)")
            continue
        if country not in eea:
            excluded.append((raw.name, f"siège hors UE/EEE ({country})"))
            continue
        candidates.append((raw, country))

    # 3. Résolution des tickers -----------------------------------------------------
    cac40_map: dict[str, str] = {
        name_key(raw.name): to_yahoo_ticker(raw.raw_symbol, ".PA")
        for raw in raw_rows
        if raw.index == "CAC 40" and raw.raw_symbol
    }
    resolved: list[Candidate] = []
    for raw, country in candidates:
        idx = index_def(raw.index)
        default_suffix = idx.suffix if idx else ".PA"
        key = name_key(raw.name)
        # Le dictionnaire curé prime sur le mnémonique Wikipédia : pour les
        # valeurs connues, c'est le ticker Yahoo vérifié (ex. STMicroelectronics :
        # « STLAP » sur Wikipédia mais « STMPA.PA » sur Yahoo).
        ticker = CURATED_TICKERS.get(key)
        if ticker is None and raw.raw_symbol:
            ticker = to_yahoo_ticker(raw.raw_symbol, default_suffix)
        if ticker is None:
            ticker = cac40_map.get(key) or disk_map.get(key)
        if ticker is None:
            if search_used < SEARCH_BUDGET:
                search_used += 1
                _sleep(SEARCH_SLEEP)
                found = _search_yahoo(raw.name)
                if found:
                    disk_map[key] = found
                    ticker = found
        if ticker is None:
            to_review.append(raw.name)
            continue
        sector, theme = _classify(raw.name, raw.sector_raw)
        if sector is None:
            to_review.append(f"{raw.name} (secteur inconnu)")
        suffix = "." + ticker.rsplit(".", 1)[1].upper() if "." in ticker else ""
        resolved.append(
            Candidate(
                ticker=ticker,
                name=raw.name,
                country=country,
                suffix=suffix,
                sector=sector,
                theme=theme,
                isin=raw.isin,
                indices=(raw.index,),
            )
        )

    # 4. Vérification historique + liquidité (batches 50, cache 24 h) --------------
    say(
        f"Vérification historique et liquidité ({len(resolved)} tickers, "
        f"lots de {BATCH_SIZE})…"
    )
    stats = _load_stats(cache)
    missing = [c for c in resolved if c.ticker not in stats]
    fx: dict[str, float] = {}
    currencies = {SUFFIX_CURRENCY.get(c.suffix, "EUR") for c in missing}
    if currencies - {"EUR"}:
        fx = _fx_rates()
        for currency in sorted(currencies - {"EUR"}):
            if currency not in fx:
                say(
                    f"⚠️ taux {currency}→EUR indisponible : filtre de liquidité "
                    f"non appliqué aux tickers {currency}"
                )
    batches = [missing[i : i + BATCH_SIZE] for i in range(0, len(missing), BATCH_SIZE)]
    for number, batch in enumerate(batches, start=1):
        say(f"  lot {number}/{len(batches)} ({len(batch)} tickers)")
        frame: pd.DataFrame | None = None
        if batch:
            try:
                frame = _download_history(
                    tuple(c.ticker for c in batch),
                    _now() - timedelta(days=HISTORY_LOOKBACK_DAYS),
                )
            except Exception as exc:
                say(
                    f"⚠️ lot {number}/{len(batches)} : téléchargement échoué "
                    f"({exc.__class__.__name__})"
                )
        for cand in batch:
            currency = SUFFIX_CURRENCY.get(cand.suffix, "EUR")
            pair = _history_stats(frame, cand.ticker, currency, fx)
            if pair is None:
                excluded.append((cand.name, "historique Yahoo indisponible"))
                continue
            stats[cand.ticker] = [pair[0], pair[1]]
        if number < len(batches):
            _sleep(BATCH_SLEEP)
    _save_stats(cache, stats)

    kept: list[Candidate] = []
    for cand in resolved:
        pair = stats.get(cand.ticker)
        if pair is None:
            excluded.append((cand.name, "historique Yahoo indisponible"))
            continue
        days, turnover = pair
        if days < MIN_HISTORY_DAYS:
            excluded.append((cand.name, f"historique < {MIN_HISTORY_DAYS} j"))
            continue
        if turnover is not None and turnover < MIN_VOLUME_EUR:
            excluded.append((cand.name, f"liquidité < {MIN_VOLUME_EUR // 1000} k€/j"))
            continue
        kept.append(cand)

    # 5. Dédoublonnage (Euronext d'abord, puis liquidité) ---------------------------
    best: dict[str, Candidate] = {}
    for cand in kept:
        key = name_key(cand.name)
        current = best.get(key)
        if current is None:
            best[key] = cand
            continue
        merged = tuple(dict.fromkeys(current.indices + cand.indices))
        cand.indices = merged
        volume = float(stats.get(cand.ticker, [0, 0.0])[1] or 0.0)
        current_volume = float(stats.get(current.ticker, [0, 0.0])[1] or 0.0)
        cand_rank = (volume, -EXCHANGE_PRIORITY.get(cand.suffix, 99))
        current_rank = (current_volume, -EXCHANGE_PRIORITY.get(current.suffix, 99))
        if cand_rank > current_rank:
            cand.isin = cand.isin or current.isin
            if cand.sector is None:
                cand.sector, cand.theme = current.sector, current.theme
            best[key] = cand
        else:
            current.indices = merged
            current.isin = current.isin or cand.isin
            if current.sector is None and cand.sector is not None:
                current.sector, current.theme = cand.sector, cand.theme
    final = list(best.values())

    # 6. Statuts (jamais de suppression) --------------------------------------------
    now_iso = _now().isoformat()
    by_ticker: dict[str, dict] = {
        row["ticker_yf"]: row
        for row in existing_rows
        # Les lignes CUSTOM sont gérées séparément : jamais archivées.
        if row.get("ticker_yf") and row.get("status") != "CUSTOM"
    }
    custom_rows = [row for row in existing_rows if row.get("status") == "CUSTOM"]
    custom_tickers = {row["ticker_yf"] for row in custom_rows}
    existing_active = {
        row["ticker_yf"] for row in existing_rows if row.get("status") == "ACTIVE"
    }
    new_count = sum(1 for cand in final if cand.ticker not in existing_active)

    out_rows: list[tuple] = []
    for row in custom_rows:
        out_rows.append(
            (
                row.get("isin"),
                row["ticker_yf"],
                row["name"],
                row["country"],
                row.get("exchange"),
                row.get("sector"),
                row.get("theme"),
                row.get("source_index") or "custom",
                "CUSTOM",
                row.get("last_updated") or now_iso,
            )
        )
    for cand in final:
        if cand.ticker in custom_tickers:
            say(f"  ℹ️ {cand.name} : déjà présent en CUSTOM — non modifié")
            continue
        by_ticker.pop(cand.ticker, None)
        out_rows.append(
            (
                cand.isin,
                cand.ticker,
                cand.name,
                cand.country,
                cand.suffix,
                cand.sector,
                cand.theme,
                "; ".join(cand.indices),
                "ACTIVE",
                now_iso,
            )
        )
    archived_count = 0
    for row in by_ticker.values():
        archived_count += 1
        out_rows.append(
            (
                row.get("isin"),
                row["ticker_yf"],
                row["name"],
                row["country"],
                row.get("exchange"),
                row.get("sector"),
                row.get("theme"),
                row.get("source_index") or "",
                "ARCHIVED",
                now_iso,
            )
        )

    # 7. Intégrité avant écriture ----------------------------------------------------
    problems = _integrity_problems(out_rows, len(existing_rows), skipped)
    if problems:
        return RunResult(
            ok=False,
            db_path=str(db),
            last_run=last_run,
            excluded=excluded,
            to_review=_dedup(to_review),
            skipped_indices=skipped,
            search_used=search_used,
            log=log,
            error="intégrité insuffisante, écriture annulée, base inchangée : "
            + " ; ".join(problems),
        )

    _write_atomic(db, out_rows, now_iso)
    _save_disk_map(disk_map)
    say(
        f"Base écrite : {len(out_rows)} lignes "
        f"({sum(1 for r in out_rows if r[8] == 'ACTIVE')} actives, "
        f"{len(custom_rows)} custom, {archived_count} archivées)"
    )
    return RunResult(
        ok=True,
        db_path=str(db),
        last_run=now_iso,
        new_count=new_count,
        active_count=sum(1 for r in out_rows if r[8] == "ACTIVE"),
        archived_count=archived_count,
        custom_count=len(custom_rows),
        excluded=excluded,
        to_review=_dedup(to_review),
        skipped_indices=skipped,
        search_used=search_used,
        log=log,
    )


def _dedup(items: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            result.append(item)
    return result
