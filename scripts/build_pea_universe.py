#!/usr/bin/env python
"""CLI de maintenance de la base d'univers PEA (pipeline gratuit).

Exemples
--------
    python scripts/build_pea_universe.py --force-refresh
    python scripts/build_pea_universe.py --force-refresh --verbose
    python scripts/build_pea_universe.py --force-refresh --holdings-csv sxpe.csv

Le pipeline lit les tables Wikipédia des grands indices européens et vérifie
chaque ticker sur yfinance (liquidité, historique). La base
``~/.market_screener/pea_universe.db`` est protégée : intégrité vérifiée
avant écriture, copie ``.bak`` horodatée, aucune suppression.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from market_screener import universe_pipeline  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Mise à jour de la base d'univers PEA (Wikipédia + yfinance)."
    )
    parser.add_argument(
        "--force-refresh",
        action="store_true",
        help="relance le pipeline même si la base a moins de 24 h",
    )
    parser.add_argument(
        "--holdings-csv",
        type=Path,
        default=None,
        metavar="FICHIER",
        help="positions de l'ETF iShares STOXX Europe 600 (export CSV) : "
        "source « complet » du périmètre Europe 600",
    )
    parser.add_argument(
        "--countries",
        type=str,
        default=None,
        metavar="ISO",
        help="sous-ensemble des pays UE/EEE autorisés (codes ISO 2, virgules)",
    )
    parser.add_argument(
        "--verbose", action="store_true", help="affiche le journal détaillé"
    )
    args = parser.parse_args(argv)

    countries = None
    if args.countries:
        countries = frozenset(
            c.strip().upper() for c in args.countries.split(",") if c.strip()
        )
        if not countries:
            parser.error("--countries vide")

    result = universe_pipeline.run(
        force=args.force_refresh,
        holdings_csv=args.holdings_csv,
        countries=countries,
        progress=print if args.verbose else None,
    )

    if not result.ok:
        print(f"\nERREUR : {result.error}")
        if result.skipped_indices:
            print("Indices sautés : " + ", ".join(result.skipped_indices))
        return 1

    if result.skipped:
        print("Base déjà à jour (< 24 h). Utilisez --force-refresh pour relancer.")
        return 0

    print()
    print(f"✅ Base : {result.db_path}")
    print(
        f"   {result.active_count} actives · {result.new_count} nouvelles · "
        f"{result.custom_count} custom · {result.archived_count} archivées"
    )
    if result.excluded:
        count = len(result.excluded)
        print(f"   {count} excluses (REIT, hors UE/EEE, liquidité, historique)")
    if result.to_review:
        print(
            f"   {len(result.to_review)} à revoir : " + ", ".join(result.to_review[:12])
        )
    if result.skipped_indices:
        print("   Indices sautés : " + ", ".join(result.skipped_indices))
    if args.verbose:
        print("\n--- Journal ---")
        for line in result.log:
            print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
