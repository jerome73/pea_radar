"""Documentation intégrée : fonctionnalités, sources, timing et méthodologie.

Les tableaux sont générés depuis les constantes du code (TTLs, chaînes de
fournisseurs, seuils, créneaux, mots-clés) : la documentation ne peut pas
diverger du comportement réel de l'application.
"""

from __future__ import annotations

import pandas as pd
import streamlit as st

from market_screener import (
    ai_tools,
    alerts,
    allocation,
    analysis,
    cache_policy,
    pea,
    performance,
    portfolio_view,
    screening,
)
from market_screener import portfolio as pf
from market_screener.branding import (
    ABOUT_LABEL,
    APP_TAGLINE,
    APP_TITLE,
    AUTHOR_NOTE,
    DOCS_LABEL,
)
from market_screener.navigation import VIEW_ABOUT, VIEW_SCREENER, go_to
from market_screener.providers import registry

_KIND_LABELS = {
    pf.PortfolioKind.REAL: "💼 Réel (import)",
    pf.PortfolioKind.VIRTUAL: "🧪 Virtuel (bac à sable)",
    pf.PortfolioKind.RANDOM: "🎲 Aléatoire (budget)",
}
_KIND_RULES = {
    pf.PortfolioKind.REAL: (
        "Créé par un import ; les lignes sont éditables via la fiche du titre."
    ),
    pf.PortfolioKind.VIRTUAL: (
        "Vide à la création ; titres ajoutés depuis les Idées PEA et éditables."
    ),
    pf.PortfolioKind.RANDOM: (
        "Tiré depuis les Idées PEA, dans la limite du budget ; graine mémorisée "
        "et « 🎲 Redessiner » pour recommencer."
    ),
}

_ROLES = {
    "yfinance": "Source par défaut, gratuite et sans clé",
    "finnhub": "Secours et complément de fondamentaux",
    "twelvedata": "Secours pour les cours et l'historique",
    "frankfurter": "Change gratuit vers l'euro",
    "googlenews": "Presse française pour les alertes (RSS)",
}

_PROVIDER_DATA = {
    "yfinance": "Cours, historique, fondamentaux, news, recherche, change",
    "finnhub": "Cours, fondamentaux, news, recherche",
    "twelvedata": "Cours, historique",
    "frankfurter": "Taux de change vers EUR",
    "googlenews": "Actualités de presse (flux RSS)",
}

_KEYS = {
    "yfinance": "Aucune",
    "finnhub": "FINNHUB_API_KEY",
    "twelvedata": "TWELVE_DATA_API_KEY",
    "frankfurter": "Aucune",
    "googlenews": "Aucune (usage personnel)",
}


def render_docs_page() -> None:
    """Mode d'emploi pleine page, accessible depuis ⚙️ Réglages."""
    back, _ = st.columns([1, 3])
    if back.button("← Retour", key="docs::back", width="stretch"):
        go_to(VIEW_SCREENER)
        st.rerun()
    st.header(DOCS_LABEL)
    st.caption(
        f"{APP_TITLE} — {APP_TAGLINE} · Ce que fait chaque section, d'où viennent "
        "les données et à quelle fréquence elles sont actualisées. Les tableaux "
        "sont générés depuis la configuration réelle de l'application."
    )
    tabs = st.tabs(
        ["🧩 Fonctionnalités", "🔌 Sources", "⏱️ Rafraîchissement", "🧪 Méthodologie"]
    )
    with tabs[0]:
        _render_features()
    with tabs[1]:
        _render_sources()
    with tabs[2]:
        _render_refresh()
    with tabs[3]:
        _render_methodology()


def _render_features() -> None:
    """Description de chaque vue et des règles de lecture des alertes."""
    blocks = (
        (
            "🏠 Accueil — page de démarrage",
            "Affichée au premier lancement : ce que fait chaque section, les "
            "étapes pour démarrer et un tour de la navigation en 30 secondes. "
            "Quatre boutons raccourcis mènent aux Idées, au Portefeuille, à la "
            "Performance et aux Alertes ; un cinquième — 🧠 Advanced — "
            "apparaît quand l'analyse IA est configurée. Le fond est la "
            "texture « réseaux de neurones » (commune à la barre latérale), "
            "l'image « cristaux et parapente » clôt la page, et le logo est "
            "partagé avec la page « À propos de l'auteur ».",
        ),
        (
            "🔎 Screener — recherche et fiche d'un titre",
            "Recherche par nom approximatif ou ticker (actions et ETF). La fiche "
            "affiche le cours, la variation du jour, l'historique, l'analyse par "
            "horizon, les actualités et, si le titre est détenu, l'avis "
            "portefeuille. Le bouton « Suivre » ajoute le titre à la liste de la "
            "barre latérale.",
        ),
        (
            "💼 Portefeuille — valorisation et avis",
            "Valorisation en euros des lignes affichées : plus-value latente, "
            "poids par ligne et avis « À renforcer / À garder / À vendre ». Une "
            "ligne dont le poids dépasse le plafond n'est jamais renforcée. Le "
            "menu en deux catégories (portefeuilles importés puis démo) et le "
            "bouton 👁️ choisissent le portefeuille à afficher ; la valeur dans la "
            "barre latérale et la synthèse de droite suivent ce même portefeuille. "
            "Le portefeuille ⭐ par défaut reste celui que suivent les alertes, "
            "les Idées PEA et les avis « détenu ». Une fois le marché fermé, la "
            "valorisation s'appuie sur le cours de clôture officiel de chaque "
            "titre (comme votre courtier), signalé par un rappel 🔒 sous la "
            "valeur ; la variation du jour reste mesurée depuis la veille.",
        ),
        (
            "🧭 Répartition — domaines, thèmes et profil",
            "La rubrique « 📊 Répartition du portefeuille » montre les poids par "
            "titre puis la ventilation par domaine : "
            + ", ".join(domain.label for domain in allocation.DOMAINS)
            + ". La ventilation par domaine est un anneau (donut) dont le survol "
            "donne le domaine, le poids et la valeur en euros. La "
            "classification est locale et en cascade : domaine corrigé "
            "manuellement, ticker PEA, ISIN connu (biotech), libellé et alias "
            "(biotechnologies, ETF thématiques), similarité de nom avec "
            "l'univers PEA, puis "
            "« Non classé ». Les lignes restées non classées sont listées avec "
            "leur nom, leur ticker et leur ISIN ; au-delà de "
            f"{allocation.UNCERTAIN_SHARE:.0%} du portefeuille, la classification "
            "est signalée comme incomplète, à confirmer. Corrigez le domaine "
            "d'une ligne dans « Lignes du portefeuille » : le choix est enregistré "
            "et reconduit aux prochains scans. Les domaines seulement pressentis "
            "ne sont jamais proposés comme absents. Une « ventilation par thème "
            "PEA » reprend ensuite les cinq tags utilisés dans les Idées PEA : "
            "chaque barre porte son pourcentage et, au survol, la définition du "
            "thème. Le profil est déduit des domaines finaux pondérés, met en "
            "évidence une poche biotech au-delà de "
            f"{allocation.BIOTECH_FLAG_SHARE:.0%} des titres, et tient compte "
            "de la concentration. Sous le profil, une toile d'araignée trace "
            "cinq axes famille et l'axe Diversification, avec un texte "
            "synthétique de 2–3 phrases. Le bouton « 🔄 Rafraîchir » relit le "
            "portefeuille et recalcule la rubrique, sans aucun appel réseau. "
            "Analyse indicative, pas un conseil en investissement.",
        ),
        (
            "📈 Évolution du portefeuille",
            "Dans le détail, juste sous la valorisation : la valeur des titres "
            "(hors espèces, rappelées en note) reconstituée à chaque date sur la "
            "période choisie — "
            + ", ".join(label for label, _ in portfolio_view.EVOLUTION_PERIODS)
            + " (défaut « 1 an ») — à partir des quantités actuelles et des "
            "cours de clôture. Les titres en devise étrangère sont convertis au "
            "taux de change historique, ou au taux spot si l'historique manque. "
            "Les lignes sans historique sont exclues et listées. Si rien n'est "
            "exploitable, la section affiche « N/A ». La variation sur la "
            "période est indiquée en delta. Un filtre (domaines, thèmes PEA, "
            "titres) superpose une **courbe émeraude** : la somme de l'union de "
            "toutes les valeurs sélectionnées, sur le même graphique et la même "
            "période que la courbe du portefeuille complet (toujours affichée) ; "
            "une caption liste explicitement les titres inclus dans le calcul. "
            "Indication, pas un conseil en investissement.",
        ),
        (
            "📊 Performance — comparaison et note /20",
            "Comparaison de plusieurs portefeuilles entre eux et avec des "
            "références de marché groupées en quatre champs — "
            + ", ".join(portfolio_view.BENCHMARK_GROUPS)
            + " — sur la période choisie (défaut « 1 an »). Une référence n'est "
            "proposée que si son historique est exploitable sur la période "
            "(au moins deux points de cours) ; une référence cochée sans "
            "données est exclue des courbes et listée « Sans historique ». Les "
            "courbes sont réinitialisées à 100 au début de période ; la table "
            "donne la variation de période et l'écart en points de pourcentage "
            "par référence cochée. Une **note globale /20** par portefeuille, "
            "calculée sur la période sélectionnée, décompose : "
            + ", ".join(name for name, _ in performance.SCORE_CRITERIA)
            + " ; un critère N/A (fenêtre trop courte, données insuffisantes) "
            "est exclu de la moyenne. Indication, pas un conseil en "
            "investissement.",
        ),
        (
            "🧠 Advanced — analyse du portefeuille par IA",
            "Assistant conversationnel qui analyse le portefeuille actif avec "
            "un modèle que vous configurez : Gemini (free tier gratuit) ou une "
            "API compatible OpenAI — DeepSeek, Qwen, OpenRouter, Groq ou un "
            "serveur local comme Ollama (sans clé) ; la clé reste stockée "
            "localement et n'est jamais affichée. Boutons de départ (état de "
            "santé, comparaison aux références, concentrations, arbitrages, "
            "actualités), toujours accessibles en cours de discussion "
            "(expander « 💡 Questions types ») ; la conversation est "
            "conservée sur votre machine (elle survit aux redémarrages et aux "
            "nouveaux onglets) et « 🧹 Nouvelle conversation » repart de zéro. "
            "Le "
            "modèle ne connaît aucun chiffre par lui-même : tous les nombres "
            "proviennent des outils de l'application — portefeuille, note /20, "
            "références de marché, fondamentaux, actualités, univers PEA et "
            "simulation d'arbitrage avant/après — signalés par des marqueurs "
            "🔧 dans la réponse. Une recherche web en direct (Google, "
            "spécifique à Gemini) complète le contexte macro et l'actualité : "
            "les sources consultées sont listées sous la réponse (🌐) ; elle "
            "se désactive dans les réglages et le modèle continue sans elle "
            "s'il ne la supporte pas. Le fournisseur, le modèle et la clé se "
            "règlent dans ⚙️ Réglages → « 🧠 Analyse IA » (avec test de "
            "connexion) ; la section n'apparaît dans la navigation que si le "
            "fournisseur est configuré (clé pour Gemini, nom de modèle pour "
            "un fournisseur local). L'architecture de l'agent, les 7 outils "
            "et un exemple de traitement complet sont décrits dans l'onglet "
            "« 🧪 Méthodologie », rubrique « 🧠 Advanced ». Indication, pas "
            "un conseil en investissement.",
        ),
        (
            "🛒 Achat suggéré avec les espèces",
            "Dans le détail, après « 💶 Espèces disponibles » : si la "
            "trésorerie est positive, une proposition d'achat utilise les titres "
            "du classement Idées PEA (renforcements possibles + découvertes). "
            "Le levier « Profil d'achat » a cinq crans, du plus prudent au plus "
            "agressif (Ultra sécurisé → Ultra dynamique) ; la définition du cran "
            "choisi et le mix visé (dynamique / valeur / sécuritaire) "
            "s'affichent en dessous, et l'encart « ❓ Comparer les 5 crans » "
            "détaille les cinq. Le plan retient un titre par famille du mix, "
            "plus une ligne bonus pour la famille dominante au-delà de "
            f"{pf.PURCHASE_BONUS_SHARE:.0%}, en quantités entières au PRU "
            "converti en euros ; le total investi et le reste en espèces sont "
            "indiqués. Sans classement calculé, un bouton « 📊 Calculer le "
            "classement » précède toute proposition. Suggestion indicative, pas "
            "un conseil en investissement.",
        ),
        (
            "🗂️ Portefeuilles multiples — réel, virtuel, aléatoire",
            "Chaque import crée un nouveau portefeuille réel et laisse les "
            "précédents disponibles ; l'ancien fichier JSON est migré une seule "
            "fois. Le bouton ➕ crée un bac à sable virtuel (vide, éditable) ou "
            "un portefeuille aléatoire : indiquez un budget, l'app tire des "
            f"titres dans les Idées PEA sans le dépasser ({pf.RANDOM_MAX_LINES} "
            f"lignes maximum, {pf.RANDOM_MAX_WEIGHT:.0%} par ligne) et mémorise "
            "la graine du tirage. « 🎲 Redessiner » tire à nouveau. Le changement "
            "de défaut demande une confirmation qui précise en une ligne que les "
            "alertes, les Idées PEA et les avis « détenu » changeront de source ; "
            "un portefeuille de démo peut être promu et génère alors des alertes. "
            "Dans le détail, les lignes sont ajustables pour tous les types, y "
            "compris les portefeuilles réels importés : ajout depuis les Idées PEA "
            "ou saisie manuelle, quantité et PRU éditables, suppression par ligne. "
            "Les changements vont dans un panier unique et ne sont écrits qu'après "
            "une synthèse confirmée. Un PRU laissé vide fige le cours du jour "
            "converti en euros ; le modifier ensuite à la main efface la mention "
            "« figé au cours du … ». Le détail distingue deux sections : "
            "« 📊 Évaluation des titres » et « 💶 Espèces disponibles ». La valeur "
            "affichée est la somme des titres et des espèces ; les poids et la "
            "variation du jour restent calculés sur les titres seuls. Les espèces "
            "suivent le même cycle panier → synthèse → confirmation que les "
            "lignes, et la valeur lue dans les lignes « Espèces / Liquidités / "
            "Solde / Cash » d'un export est modifiable avant l'import. Un journal "
            "quotidien suit la valeur des portefeuilles virtuels et aléatoires.",
        ),
        (
            "💡 Idées PEA — classement et découvertes",
            "Univers de valeurs dont le siège statutaire est dans l'UE/EEE (la "
            "place de cotation ne fait pas l'éligibilité), ETF uniquement via "
            "liste blanche. Score composite pondéré, calculé à la demande puis "
            "mis en cache. Séparation entre titres détenus renforçables et "
            "nouvelles idées, avec filtre par thème. Le tag de thème de chaque "
            "carte affiche sa définition en une ligne au survol de la souris.",
        ),
        (
            "🔔 Alertes PEA — veille sur vos titres",
            "Les actualités des titres détenus sont analysées trois fois par jour "
            "à 08:00, 12:00 et 16:00 (heure locale) et à la demande avec "
            "le bouton « 🔄 Actualiser ». Seuls les signaux forts créent une "
            "alerte par défaut ; l'interrupteur « inclure les signaux modérés "
            "élargit la détection au prochain scan. Chaque alerte explique son "
            "déclenchement par ses mots-clés. Une augmentation de capital (AK) "
            "est classée négatif fort. Le badge 🔴 signale des alertes négatives "
            "non lues, le badge 🟢 des alertes positives non lues ; les deux "
            "peuvent s'afficher ensemble. Une alerte devient lue quand vous "
            "cliquez sur « Lu » ou sur « Tout marquer lu ». Les alertes non lues "
            "restent affichées ; les alertes lues sont grisées puis supprimées "
            "après 30 jours.",
        ),
        (
            "🌍 Univers PEA — périmètre des valeurs éligibles",
            "La liste des valeurs couvertes est construite automatiquement, sans "
            "clé d'API : les indices (CAC 40, DAX, BEL 20…) sont lus sur "
            "Wikipédia, les tickers vérifiés via yfinance et les positions des "
            "ETF iShares fournies en CSV. Critères retenus : siège statutaire "
            "dans l'UE/EEE (la place de cotation ne suffit pas), exclusion des "
            "SIIC/REIT, devise convertie en euros (SEK, DKK, NOK) et liquidité "
            "minimale de 150 k€ par jour sur au moins 200 jours. La base SQLite "
            "(``pea_universe.db`` du dossier de données) est actualisée tous les "
            "24 h "
            "ou à la demande avec « 🔄 Actualiser l'univers ». Trois "
            "préréglements — ⚡ Démarrage rapide, 🇪🇺 Baseline ⭐, 🌍 Complet — "
            "et un marché personnalisé (« ✂️ Faire son marché ») définissent le "
            "périmètre, qui s'applique au classement des Idées PEA "
            "(« Univers : N valeurs ») ; un avertissement signale un périmètre "
            "plus large que le Core.",
        ),
        (
            "⚙️ Réglages — sources, quotas, analyse IA et documentation",
            "Nombre d'actualités affichées sur une fiche, état des fournisseurs "
            "et consommation journalière (sans jamais afficher les clés), test "
            "manuel des sources, vidage du cache, configuration de l'analyse IA "
            "(fournisseur Gemini ou compatible OpenAI, modèle, base URL, clé "
            "d'API, test de connexion) et accès à cette documentation.",
        ),
        (
            "⭐ Suivis — liste de suivi locale",
            "Titres cochés « Suivre », conservés dans l'URL de la page "
            "(?suivis=...). Les titres du portefeuille y figurent par défaut.",
        ),
    )
    for title, body in blocks:
        with st.expander(title):
            st.write(body)
    with st.expander("🧑‍💻 À propos"):
        st.write(AUTHOR_NOTE)
        st.caption(f"{APP_TITLE} · {APP_TAGLINE}")
        st.button(
            ABOUT_LABEL,
            key="open::about-from-docs",
            on_click=go_to,
            args=(VIEW_ABOUT,),
            width="stretch",
        )


def _render_sources() -> None:
    """Tableau généré depuis la chaîne de fournisseurs et les quotas."""
    status = registry.status()
    rows = []
    for name in registry.PROVIDERS:
        capabilities = ", ".join(
            cap.value
            for cap, chain in registry.CHAINS.items()
            for provider in chain
            if provider == name
        )
        limit = registry.DAILY_LIMITS.get(name)
        rows.append(
            {
                "Source": name,
                "Données": _PROVIDER_DATA.get(name, capabilities),
                "Rôle": _ROLES.get(name, ""),
                "Capacités": capabilities,
                "Quota": f"{limit} requêtes/jour" if limit else "illimité",
                "Clé": _KEYS.get(name, "Aucune"),
                "État": "prête" if status[name]["configured"] else "non configurée",
            }
        )
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
    st.caption(
        "Chaîne de secours : yfinance est interrogé en premier ; un fournisseur "
        "à clé n'est appelé qu'en cas d'échec, avec un budget journalier et une "
        "pause automatique en cas de panne. Pour les **alertes seulement**, "
        "toutes les sources disponibles sont agrégées (déduplication par titre) "
        "afin de ne manquer aucune nouvelle."
    )
    st.markdown(
        "Clés : variables d'environnement `FINNHUB_API_KEY` / "
        "`TWELVE_DATA_API_KEY` ou clés équivalentes dans `.streamlit/secrets.toml`. "
        "Elles ne sont ni affichées ni enregistrées dans la base locale."
    )
    st.caption(
        "Google News RSS est utilisé dans un but personnel et non commercial, "
        "conformément à la notice du flux. Les flux RSS directs de Boursorama et "
        "La Tribune ne sont plus disponibles (404) : leurs articles sont couverts "
        "par l'agrégation Google News."
    )


def _render_refresh() -> None:
    """TTLs et créneaux, lus dans les constantes du code."""
    st.subheader("Données de marché (interface)")
    ui_rows = [
        {
            "Données": "Cours (fragment auto)",
            "Fréquence": f"{cache_policy.QUOTE_SECONDS} s",
        },
        {
            "Données": "Historique",
            "Fréquence": _hours(cache_policy.HISTORY_SECONDS),
        },
        {
            "Données": "Fondamentaux",
            "Fréquence": _hours(cache_policy.FUNDAMENTALS_SECONDS),
        },
        {"Données": "News (fiche)", "Fréquence": _hours(cache_policy.NEWS_SECONDS)},
        {
            "Données": "Recherche",
            "Fréquence": _hours(cache_policy.SEARCH_SECONDS),
        },
        {"Données": "Change", "Fréquence": _hours(cache_policy.FX_SECONDS)},
        {
            "Données": "Avis portefeuille",
            "Fréquence": f"{cache_policy.ASSESSMENT_SECONDS} s",
        },
        {"Données": "Classement Idées", "Fréquence": _hours(24 * 3600)},
    ]
    st.dataframe(pd.DataFrame(ui_rows), hide_index=True, width="stretch")

    st.subheader("Cache persistant des fournisseurs")
    cache_rows = [
        {"Capacité": cap.value, "Validité": _hours(seconds)}
        for cap, seconds in sorted(
            registry.CACHE_TTL.items(), key=lambda item: item[0].value
        )
    ]
    st.dataframe(pd.DataFrame(cache_rows), hide_index=True, width="stretch")
    st.caption(
        "Une valeur expirée peut être servie (« dernière valeur connue », "
        "signalée ⚠️) plutôt que de bloquer l'affichage. Le bouton "
        "« Rafraîchir » vide le cache ; il ne remet pas les quotas à zéro."
    )

    st.subheader("Alertes")
    st.markdown(
        "Scans automatiques à **"
        + ", ".join(f"{hour:02d}:00" for hour in alerts.SCAN_HOURS)
        + "** (heure locale), plus un scan manuel avec « 🔄 Actualiser ». "
        "L'auto-scan s'exécute au prochain rendu de l'application : s'il n'y a "
        "personne devant l'interface, le créneau manqué n'est pas rattrapé. "
        "Chaque panel affiche la date/heure de sa dernière actualisation "
        "(« HH:MM » aujourd'hui, « JJ/MM HH:MM » sinon)."
    )


def _render_methodology() -> None:
    """Seuils et règles, générés depuis les modules métier."""
    st.subheader("Types de portefeuille")
    kinds = pd.DataFrame(
        [
            {
                "Type": _KIND_LABELS[kind],
                "Identifiant": kind.value,
                "Règle": _KIND_RULES[kind],
            }
            for kind in pf.PortfolioKind
        ]
    )
    st.dataframe(kinds, hide_index=True, width="stretch")
    st.caption(
        "Le portefeuille par défaut (⭐) pilote les alertes et les avis « détenu » ; "
        "le menu de page ne change que le portefeuille affiché. Le budget des "
        "portefeuilles aléatoires est un plafond de tirage distinct des espèces ; "
        "celles-ci s'ajoutent à la valeur des titres et sont vérifiées à chaque "
        "application du panier."
    )

    st.subheader("Répartition et profil")
    st.caption(
        "Cascade de classification (premier résultat retenu) : domaine imposé, "
        "ticker de l'univers PEA, ISIN biotech connu, alias du libellé — "
        "biotechnologies puis "
        "secteurs et ETF thématiques —, liste blanche d'ETF, similarité de nom "
        f"(seuil {allocation.NAME_MATCH_CUTOFF:.2f}), sinon « Non classé ». Un nom "
        "voisin mais sous ce seuil ("
        f"{allocation.POTENTIAL_CUTOFF:.2f}) marque un domaine pressenti : il "
        "n'est pas affiché comme absent. Les domaines sont corrigibles ligne par "
        "ligne et la correction est persistée."
    )
    families = [
        f"{family} : "
        + ", ".join(
            domain
            for domain, fam in allocation.DOMAIN_FAMILIES.items()
            if fam == family
        )
        for family in ("Croissance", "Cyclique", "Défensif", "Qualité", "Valeur")
    ]
    st.caption(
        "Familles déduites des domaines finaux (correction manuelle incluse), "
        "les ETF étant neutres : "
        + " · ".join(families)
        + ". Une famille domine au-delà de "
        f"{allocation.RELEVANT_THEME_SHARE:.0%} des titres classés et donne le "
        "profil (Croissance ou Cyclique → « Dynamique », Défensif ou Qualité → "
        "« Sécuritaire », Valeur → « Valeur ») ; sinon le profil est "
        "« Équilibré ». Au-delà de "
        f"{allocation.BIOTECH_FLAG_SHARE:.0%} de titres en biotechnologies, la "
        "poche est signalée dans le titre du profil : elle impose « Dynamique » "
        "si c'est le plus gros domaine, et exclut « Sécuritaire » et « Valeur » "
        "sinon. Le portefeuille est « concentré » "
        f"si un domaine dépasse {allocation.CONCENTRATED_SHARE:.0%} ou compte "
        f"au plus {allocation.CONCENTRATED_DOMAINS} domaines, et « diversifié » "
        f"avec au moins {allocation.DIVERSIFIED_DOMAINS} domaines dont aucun ne "
        f"dépasse {allocation.DIVERSIFIED_MAX_SHARE:.0%}. Au-delà de "
        f"{allocation.INDICATIVE_SHARE:.0%} de titres non classés ou en ETF, "
        "le profil est signalé comme indicatif."
    )
    st.caption(
        "La « ventilation par thème PEA » affiche les mêmes cinq tags que les "
        "Idées PEA — leurs définitions en une ligne sont dérivées de "
        "`pea.THEME_DEFINITIONS` et s'affichent en infobulle au survol des tags "
        "des cartes et au survol des barres de la ventilation. Ces tags "
        "suivent le ticker de l'univers PEA, pas la correction manuelle du "
        "domaine."
    )

    st.subheader("Évolution du portefeuille")
    st.caption(
        "Périodes proposées : "
        + ", ".join(label for label, _ in portfolio_view.EVOLUTION_PERIODS)
        + " (défaut « 1 an »). À chaque date, la valeur des titres est la "
        "somme des quantités actuelles × cours de clôture, convertie en euros : "
        "devise de la ligne → historique du taux de change (ex. USDEUR=X), "
        "sinon taux spot, sinon ligne exclue et listée. Les espèces ne sont pas "
        "incluses dans la courbe ; la variation affichée est celle entre le "
        "premier et le dernier point disponibles. Les historiques utilisent le "
        f"cache de {_hours(cache_policy.HISTORY_SECONDS)} (même TTL que les "
        "autres historiques)."
    )
    st.caption(
        "Avec un filtre actif, une courbe émeraude superpose la somme de "
        "l'union des valeurs sélectionnées (`build_evolution_series()` sur les "
        "lignes retenues, même graphique et même période) ; la courbe du "
        "portefeuille complet (aire + ligne bleue) reste toujours tracée, une "
        "caption liste explicitement les titres inclus dans le calcul et la "
        "double métrique porte les deux périmètres. Sans historique exploitable "
        "pour la sélection, seul le portefeuille complet est affiché, avec une "
        "note."
    )

    st.subheader("Références de comparaison")
    benchmark_rows = [
        {"Groupe": group, "Libellé": label, "Symbole Yahoo": symbol}
        for group, label, symbol in performance.EVOLUTION_BENCHMARKS
    ]
    st.dataframe(pd.DataFrame(benchmark_rows), hide_index=True, width="stretch")
    st.caption(
        "Références cochées par défaut : "
        + ", ".join(performance.EVOLUTION_BENCHMARK_DEFAULTS)
        + ". Une référence n'est proposée dans son champ que si son historique "
        "sur la période choisie est exploitable (au moins deux points non nuls, "
        "`has_enough_history()`) ; tous les symboles du catalogue sont fetchés "
        f"en un seul appel `load_history()` (cache de "
        f"{_hours(cache_policy.HISTORY_SECONDS)}), réutilisé par les courbes."
    )

    st.subheader("Note du portefeuille /20")
    score_rows = [
        {"Critère": name, "Règle": rule} for name, rule in performance.SCORE_CRITERIA
    ]
    st.dataframe(pd.DataFrame(score_rows), hide_index=True, width="stretch")
    st.caption(
        "Note globale = moyenne des critères disponibles, calculée sur la "
        "période sélectionnée. Un critère N/A (fenêtre trop courte pour le "
        "risque, historique insuffisant) est exclu de la moyenne et expliqué "
        "dès le détail. La performance est mesurée contre la première "
        "référence cochée (CAC 40 si aucune n'est cochée)."
    )
    st.caption(
        "Toile d'araignée : les cinq axes famille sont la part des titres "
        "classés dans chaque famille (les ETF neutres et les non classés "
        "sortent de la base). « Diversification » = équilibre entre domaines "
        "(1 − indice de Herfindahl, normalisé par le nombre de domaines) × "
        "largeur : 0 pour un seul domaine, 100 dès "
        f"{allocation.DIVERSIFIED_DOMAINS} domaines d'égale part. Le texte "
        "synthétique cite le profil dominant, la poche biotech éventuelle et "
        "le niveau de diversification (élevée ≥ 66, moyenne ≥ 33, limitée "
        "en dessous)."
    )

    st.subheader("Achat suggéré avec les espèces")
    stops = pd.DataFrame(
        [
            {
                "Cran": stop.label,
                "Mix dynamique / valeur / sécuritaire": (
                    f"{stop.mix[0][1]:.0f} / {stop.mix[1][1]:.0f} / "
                    f"{stop.mix[2][1]:.0f}"
                ),
                "Définition": stop.definition,
            }
            for stop in pf.PURCHASE_PROFILE_STOPS
        ]
    )
    st.dataframe(stops, hide_index=True, width="stretch")
    st.caption(
        "Buckets d'achat dérivés des thèmes PEA : "
        + " · ".join(
            f"{theme} → {bucket}" for theme, bucket in pf.PURCHASE_BUCKETS.items()
        )
        + f". Une ligne par famille non nulle du mix, dans l'ordre de part "
        f"décroissante ; plus une ligne bonus pour la famille dominante si sa "
        f"part est ≥ {pf.PURCHASE_BONUS_SHARE:.0%} et que le plan compte moins "
        f"de {pf.PURCHASE_MAX_LINES} lignes. Dans chaque famille, le titre au "
        "meilleur score du classement est retenu, en quantités entières au PRU "
        "converti en euros ; le reste de la trésorerie et les parts de famille "
        "sans titre disponible restent en espèces, avec une note. Le pool "
        "d'idées est le même que la page Idées PEA (renforcements possibles + "
        "découvertes, cache 24 h) : sans classement calculé, aucun appel réseau "
        "n'est lancé tant que « 📊 Calculer le classement » n'est pas cliqué."
    )

    st.subheader("Verdicts par horizon")
    st.markdown(
        "Chaque critère vaut **+1**, **0** ou **−1** ; une donnée absente est "
        "ignorée, jamais pénalisée. Le score est la moyenne des critères "
        "disponibles. **Intéressante** si le score ≥ "
        f"**{analysis.SCORE_THRESHOLD}**, **Peu intéressante** si ≤ "
        f"**−{analysis.SCORE_THRESHOLD}**, sinon **Neutre** ; au moins "
        f"**{analysis.MIN_SIGNALS}** critères sont nécessaires pour trancher. "
        "Court terme = technique, moyen terme = tendance/consensus, long terme "
        "= santé financière et valorisation."
    )

    st.subheader("Score composite des idées PEA")
    dimensions = pd.DataFrame(
        [
            {
                "Dimension": name,
                "Poids": f"{weight:.0%}",
                "Critères": ", ".join(sorted(keys)),
            }
            for name, weight, keys in screening.DIMENSIONS
        ]
    )
    st.dataframe(dimensions, hide_index=True, width="stretch")
    st.caption(
        "Éligibilité PEA : siège statutaire dans l'UE/EEE ("
        f"{len(pea.EEA_COUNTRIES)} pays), ETF via liste blanche manuelle ("
        f"{len(pea.ETF_ALLOWLIST)} ETF). Un avis « À renforcer » n'est retenu "
        f"que si le poids reste sous {analysis.MAX_WEIGHT:.0%} du portefeuille."
    )

    st.subheader("Détection des alertes")
    st.markdown(
        "Le titre et le résumé de chaque article sont analysés par mots-clés "
        "français et anglais. Priorité : **négatif fort > positif fort > "
        "négatif modéré > positif modéré**. Une augmentation de capital (AK) "
        "est un **négatif fort**. Les signaux modérés ne génèrent une alerte "
        "que si l'option est activée."
    )
    keyword_rows = []
    for severity, words in alerts.keywords_by_severity().items():
        keyword_rows.append({"Sévérité": severity, "Mots-clés": ", ".join(words)})
    st.dataframe(pd.DataFrame(keyword_rows), hide_index=True, width="stretch")
    st.caption(
        "Les articles vus par plusieurs sources sont dédupliqués par titre "
        "normalisé. Indicateurs automatiques, fournis à titre informatif : "
        "ce ne sont pas des conseils en investissement."
    )

    st.subheader("🧠 Advanced — agent LLM et outils")
    st.caption(
        "L'analyse est assurée par un modèle que vous choisissez — Gemini "
        "(free tier gratuit) ou une API compatible OpenAI (DeepSeek, Qwen, "
        "OpenRouter, Groq, Ollama local sans clé) — réglé dans ⚙️ Réglages "
        "→ « 🧠 Analyse IA ». La conversation est conservée sur votre "
        "machine (elle survit aux redémarrages et aux nouveaux onglets) ; "
        "« 🧹 Nouvelle conversation » repart de zéro."
    )
    st.caption(
        "**Boucle modèle → outils → modèle** : pour répondre, le modèle "
        "demande les données qu'il lui faut, l'application les fournit, le "
        "modèle compose sa réponse (six tours d'outils maximum par réponse). "
        "Chaque appel s'affiche en direct au-dessus de la réponse sous la "
        "forme d'un marqueur « > 🔧 {outil} ». Une erreur d'outil est "
        "renvoyée au modèle : il la signale honnêtement et n'en tire aucune "
        "conclusion."
    )
    st.caption(
        "**Règle d'or** : le modèle ne connaît aucun chiffre par lui-même — "
        "tous les nombres proviennent des outils ci-dessous, c'est-à-dire de "
        "la même logique de calcul que le reste de l'application. "
        "**Isolation** : aucun appel au modèle au démarrage, dans la "
        "navigation ou dans les autres vues ; un fournisseur en panne ne "
        "bloque jamais le reste de l'application, et la section n'apparaît "
        "dans la navigation que si le fournisseur est configuré."
    )
    st.caption(
        "**Recherche web (Gemini uniquement)** : contexte macroéconomique et "
        "actualité récente, jamais pour les chiffres du portefeuille ; les "
        "pages consultées sont listées sous la réponse (« 🌐 Sources web ») "
        "et conservées avec la conversation ; elle se désactive dans les "
        "réglages, et le modèle continue sans elle s'il ne la supporte pas."
    )
    tool_rows = [
        {
            "Outil": entry["label"],
            "Ce qu'il fournit": entry["description"],
            "Paramètres": (", ".join(entry["parameters"]["properties"]) or "aucun"),
        }
        for entry in ai_tools.TOOLS.values()
    ]
    st.dataframe(pd.DataFrame(tool_rows), hide_index=True, width="stretch")
    st.caption(
        "Résultats en JSON (valeurs numpy et NaN converties) ; une erreur "
        "(paramètre manquant, fournisseur indisponible, univers PEA non "
        "construit…) est renvoyée au modèle comme « erreur : … ». La période "
        "est libre ("
        + ", ".join(code for _, code in ai_tools.EVOLUTION_PERIODS)
        + f", défaut {ai_tools.DEFAULT_PERIOD}) ; la simulation d'arbitrage "
        "n'est jamais exécutée : elle calcule seulement la valeur et la note "
        "/20 avant et après."
    )
    st.markdown(
        "**Exemple de traitement — starter « 🩺 État de santé »** : le clic "
        "envoie la question « Fais-moi un bilan de santé de mon portefeuille "
        ": note /20, concentrations, diversification et devises, avec trois "
        "recommandations concrètes. » Séquence type :"
    )
    st.markdown(
        "1. `> 🔧 💼 Portefeuille` — la valorisation complète : chaque ligne "
        "(quantité, cours, valeur en euros, poids, plus-value), espèces et "
        "valeur totale.\n"
        "2. `> 🔧 🎯 Note /20 · 1y` — la note par critère (performance, "
        "concentration, devises, drawdown…) avec son détail, comparée à la "
        "référence la plus exploitable ; éventuellement `> 🔧 📈 Références "
        "· 1y` pour situer la performance (CAC 40, S&P 500 PEA, MSCI World, "
        "or, Bitcoin).\n"
        "3. Approfondissement — `> 🔧 🔬 Fondamentaux · MC.PA` sur la ligne "
        "la plus concentrée, `> 🔧 🌍 Univers PEA · IWDA.L` pour le contexte "
        "pays/secteur/thème, ou `> 🔧 ⚖️ Simulation d'arbitrage` pour "
        "chiffrer avant/après une recommandation.\n"
        "4. Le modèle rédige la réponse finale (petits titres, listes) : la "
        "note globale et sa décomposition, les concentrations par titre, "
        "secteur et devise, le niveau de diversification, trois "
        "recommandations concrètes — suivies du rappel « Indication, pas un "
        "conseil en investissement. », et du bloc « 🌐 Sources web » si la "
        "recherche web a été utilisée.\n\n"
        "La séquence exacte varie d'un modèle à l'autre ; chaque chiffre "
        "affiché est celui de l'outil qui l'a fourni."
    )


def _hours(seconds: int) -> str:
    """Durée lisible à partir de secondes."""
    if seconds % 3600 == 0:
        return f"{seconds // 3600} h"
    return f"{seconds} s"
