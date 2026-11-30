"""Durées de cache de l'interface, en un seul endroit.

Les valeurs « gratuites » concernent ``yfinance`` (aucun quota). Les valeurs
payantes sont définies dans :mod:`market_screener.providers.registry` et sont
volontairement plus longues : un cours n'est pas réinterrogé toutes les minutes
chez un fournisseur à crédits.
"""

from __future__ import annotations

# Rafraîchissement automatique des cours (fragments Streamlit).
QUOTE_SECONDS = 60

# Durées de validité côté interface (``st.cache_data``).
HISTORY_SECONDS = 6 * 3600
FUNDAMENTALS_SECONDS = 24 * 3600
NEWS_SECONDS = 3600
SEARCH_SECONDS = 24 * 3600
FX_SECONDS = 6 * 3600
ASSESSMENT_SECONDS = 15 * 60

# Actualités : jamais rechargées automatiquement, uniquement à la demande.
NEWS_ON_DEMAND = True
