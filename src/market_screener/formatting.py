"""Formatage des nombres pour l'affichage (conventions françaises)."""

from __future__ import annotations


def format_number(value: float, decimals: int = 2) -> str:
    """Format français : ``12345.6`` → ``"12 345,60"`` (espace fine insécable)."""
    text = f"{value:,.{decimals}f}"
    return text.replace(",", " ").replace(".", ",")


def format_signed(value: float, decimals: int = 2, suffix: str = "") -> str:
    """Nombre signé avec un ``-`` ASCII, requis par ``st.metric`` pour la couleur."""
    sign = "+" if value >= 0 else "-"
    return f"{sign}{format_number(abs(value), decimals)}{suffix}"


def format_euros(value: float, signed: bool = False) -> str:
    if signed:
        return format_signed(value, suffix=" €")
    return f"{format_number(value)} €"


def format_percent(ratio: float, signed: bool = True) -> str:
    """``0.0153`` → ``"+1,53 %"``."""
    if signed:
        return format_signed(ratio * 100, suffix=" %")
    return f"{format_number(ratio * 100)} %"
