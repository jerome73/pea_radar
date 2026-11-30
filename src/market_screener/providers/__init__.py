"""Fournisseurs de données de marché et chaîne de secours.

``yfinance`` reste la source par défaut (aucune clé requise). Les fournisseurs
freemium (Finnhub, Twelve Data, Frankfurter) ne sont sollicités qu'en cas
d'échec, dans la limite d'un budget journalier.
"""
