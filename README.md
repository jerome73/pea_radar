# 📡 PEA Radar

**Vos titres. Vos signaux. Vos décisions.**

Créé par **Jérôme ARNOU · IA boosted** — développement assisté par IA, données
indicatives, décisions humaines.

![Logo PEA Radar](src/market_screener/assets/pea_radar.svg)

Screener et veille PEA open-source construits avec [Streamlit](https://streamlit.io)
et [yfinance](https://github.com/ranaroussi/yfinance). Gratuit et sans clé d'API
par défaut.

## Prérequis

- Python 3.9 ou plus récent

## Installation

```bash
git clone <url-du-depot> market-screener
cd market-screener
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
pip install -e .
```

## Utilisation

```bash
streamlit run src/market_screener/app.py
```

L'application s'ouvre sur http://localhost:8501, directement sur la page
**🏠 Accueil** : logo, présentation des sections, premières étapes et tour de la
navigation en 30 secondes. Le même logo figure en tête de la barre latérale.

La navigation principale (**Accueil / Screener / Portefeuille / Idées /
Importer / Alertes / Univers PEA**) est en haut de la barre latérale. Les titres
du portefeuille affiché y sont listés :
un clic sur un titre (ou sur une cellule du tableau) ouvre sa fiche, avec l'avis
« À garder / À renforcer / À vendre », son explication et le détail par horizon. La
fiche du titre regroupe le cours, l'avis et les onglets Vue d'ensemble, Analyse,
Actualités et Portefeuille.

La page **Idées** classe les valeurs éligibles au PEA par score composite et sépare
les titres déjà détenus pouvant être renforcés des nouvelles idées. Le classement
n'est calculé qu'à la demande, puis mis en cache 24 h.

La page **Alertes** veille sur les actualités de vos titres détenus. Les signaux
négatifs forts (ex. **augmentation de capital / AK**, profit warning, enquête) et
positifs forts (OPA, acquisition, résultats record…) génèrent une alerte ; l'option
« inclure les signaux modérés » élargit la détection au prochain scan. Chaque alerte
indique pourquoi elle a été retenue (mots-clés). Un badge **🔴** signale des alertes
négatives non lues, un badge **🟢** des alertes positives non lues, et les deux
peuvent apparaître ensemble dans la barre latérale. Cliquez sur **Lu** (ou sur
**Tout marquer lu**) pour les faire disparaître. Les alertes non lues restent
affichées ; les alertes lues sont grisées puis effacées après 30 jours.

Les alertes sont actualisées automatiquement à **08:00, 12:00 et 16:00** (heure
locale, uniquement lorsque l'application est ouverte) et à la demande avec
**🔄 Actualiser**. Elles agrègent yfinance, Finnhub (si clé) et Google News RSS
(presse française du SBF120, usage personnel). Une même news vue par plusieurs
sources ne compte qu'une fois.

La page **🌍 Univers PEA** construit et maintient la liste des valeurs éligibles
à partir de sources gratuites sans clé d'API : les indices (CAC 40, DAX, BEL 20…)
sont lus sur Wikipédia, les tickers vérifiés via yfinance et les positions des ETF
iShares fournies en CSV. Critères retenus : siège statutaire dans l'UE/EEE (la
place de cotation ne suffit pas), exclusion des SIIC/REIT, devise convertie en
euros (SEK, DKK, NOK) et liquidité minimale (150 k€ par jour, au moins 200
jours). La base SQLite (`pea_universe.db` du dossier de données) est actualisée
tous les 24 h, ou à la demande avec **🔄 Actualiser l'univers**. Si la base est
absente (première installation), elle se **construit automatiquement** en
arrière-plan au 1er lancement (quelques minutes, bandeau « 🏗️ en cours »). Trois
préréglements
(⚡ Démarrage rapide, 🇪🇺 Baseline ⭐, 🌍 Complet) et un marché personnalisé
(« ✂️ Faire son marché ») définissent le périmètre, qui s'applique au classement
des Idées PEA (« Univers : N valeurs »).

La section **🧠 Advanced** (visible dans la navigation dès que l'analyse IA est
configurée) fait analyser le portefeuille actif par un assistant conversationnel.
Le modèle est au choix : **Gemini** (free tier gratuit, clé Google) ou une **API
compatible OpenAI** — DeepSeek, Qwen, OpenRouter, Groq ou un serveur local comme
**Ollama** (sans clé) — réglé dans ⚙️ Réglages → « 🧠 Analyse IA » (test de
connexion inclus). Le modèle ne connaît aucun chiffre par lui-même : il s'appuie
sur les **outils de l'application** (valorisation, note /20, références de
marché, fondamentaux, actualités, univers PEA, simulation d'arbitrage
avant/après), signalés par des marqueurs 🔧 dans la réponse ; une recherche web
en direct (Gemini) apporte le contexte macro et l'actualité, sources listées. La
conversation est conservée sur la machine (elle survit aux redémarrages et aux
nouveaux onglets), et aucun appel au modèle n'est effectué hors de cette section :
le reste de l'application fonctionne toujours, même fournisseur en panne.
Indication, pas un conseil en investissement.

Chaque cours, historique ou jeu de données affiche sa provenance et son heure de
récupération (« HH:MM » aujourd'hui, « JJ/MM HH:MM » sinon). Le bouton
**Rafraîchir** force une nouvelle lecture ; les actualités et les alertes ont
leur propre bouton.

## 🍎 Application macOS (.app / .dmg)

L'application peut être empaquetée en application native macOS : un bundle
`.app` avec Python embarqué (py2app) qui démarre le serveur Streamlit en local
et l'affiche dans une fenêtre WebKit (pywebview). Aucune installation de
Python n'est nécessaire chez l'utilisateur.

```bash
./scripts/build_dmg.sh    # génère packaging/dist/PEA Radar.dmg
```

Ouvrir le .dmg puis glisser **PEA Radar** dans le dossier Applications. À
premier lancement, l'app démarre le serveur local puis ouvre la fenêtre
(fermer la fenêtre arrête le serveur).

**Données de l'app** : elles sont isolées dans
`~/Library/Application Support/PEA Radar/`, séparées de la version web
(`~/.market_screener/`) — une installation démarre sur des données **vierges**
(un seul portefeuille par défaut, l'univers se construit seul en arrière-plan),
et vos données dev restent intactes. Les données de l'app sont **conservées aux
ré-installations et mises à jour**. Pour repartir de zéro : page **👤 À propos**
→ « 🧹 Réinitialiser les données » (double confirmation avec inventaire exact de
ce qui est effacé et de ce qui ne l'est pas).

Notes :

- Le bundle n'est **pas signé** : si le .dmg est transféré (AirDrop, mail…),
  macOS propose d'ouvrir via clic droit → « Ouvrir » (l'app n'est pas
  identifiée comme approuvée).
- Les clés API optionnelles se placent dans `~/.streamlit/secrets.toml`
  (dossier global, lu par le bundle) ou dans l'environnement.
- Le code source du bundle est consultable dans
  `PEA Radar.app/Contents/Resources/lib/python3.9/` (le reste, pur-Python,
  est compilé dans `Contents/Resources/lib/python39.zip`).

## 🗂️ Portefeuilles

Le sélecteur en haut de la page **Portefeuille** s'ouvre en menu à deux sections :
**💼 Portefeuilles importés (réels)** puis **🧪 Portefeuilles de démo (virtuels et
aléatoires)**. Il choisit le portefeuille affiché ; le portefeuille marqué ⭐ est le
**portefeuille par défaut**. Ce sont ses titres que suivent les alertes, les Idées
PEA et les avis « détenu » — même s'il s'agit d'un portefeuille de démonstration.

| Type | Création | Usage |
|------|----------|-------|
| 💼 Réel | import Excel/CSV | positions importées, nom personnalisé, défaut soumis à confirmation |
| 🧪 Virtuel | bouton ➕ | bac à sable vide, lignes ajoutées puis éditables |
| 🎲 Aléatoire | bouton ➕ avec budget | tirage dans les Idées PEA (8 lignes max, 20 % par ligne), graine mémorisée et « 🎲 Redessiner » |

Un import **crée toujours un nouveau portefeuille** et conserve les précédents.
Chaque portefeuille peut être renommé, dupliqué, affiché avec 👁️ (le menu, la
valeur dans la barre latérale et la synthèse suivent alors le même portefeuille),
défini par défaut ou supprimé — sauf le défaut, qui est protégé. Changer le défaut
demande une confirmation : une ligne rappelle que les alertes, les Idées PEA et les
avis « détenu » suivront le nouveau portefeuille. Afficher un portefeuille de test
ne change pas le ⭐ défaut.

Le **📊 Détail du portefeuille** distingue deux sections : **📊 Évaluation des
titres** et **💶 Espèces disponibles**. La valeur affichée est la somme des titres
et des espèces ; les poids et la variation du jour restent calculés sur les titres
seuls. Les lignes sont ajustables pour **tous les types**, y compris les réels
importés : ajout depuis les Idées PEA ou par saisie manuelle (nom et ticker),
quantité et PRU éditables directement dans la table, suppression par ligne. Les
espèces se règlent de la même manière. Ajouts, modifications et suppressions sont
regroupés dans un panier : **Appliquer les modifications** affiche une synthèse
avant écriture. Un PRU laissé à 0 lors d'un ajout fige le cours du jour converti en
euros ; modifier ce PRU à la main efface la mention « figé au cours du … ».

Lors d'un import, les lignes « Espèces / Liquidités / Solde / Cash » sont lues et
le montant détecté peut être corrigé avant création du portefeuille. Le budget des
portefeuilles aléatoires reste un plafond de tirage, distinct des espèces.

La section **📈 Évolution du portefeuille** reconstitue la valeur des titres
(hors espèces, rappelées en note) sur la période choisie — 1 j, 5 j, 1 mois,
6 mois ou 1 an, défaut 1 an — à partir des quantités actuelles et des cours de
clôture, en euros : devise de la ligne → taux de change historique (ex.
`USDEUR=X`), sinon taux spot, sinon ligne exclue et listée. La variation sur la
période est indiquée en delta ; si aucun historique n'est exploitable, la
section affiche « N/A ».

La rubrique **📊 Répartition du portefeuille** montre les poids par titre, puis la
**🧭 Ventilation par domaine** en anneau (donut, couleur stable par domaine,
hauteur adaptée au nombre de domaines, au survol : domaine, poids et valeur en
euros) : Santé, Biotechnologies, Tech & Numérique, Énergie
& Utilities, Finance, Industrie & Matériaux, Consommation & Luxe, Défense &
Aéronautique, Auto & Mobilité, Médias & Télécom, ETF / Diversifié et Non classé.
La détection est locale et en cascade : domaine corrigé manuellement, ticker PEA,
ISIN biotech connu, libellé et alias (**biotech** : Moderna, BioNTech, Ipsen, Novo Nordisk, Genmab,
ArgenX, UCB, CRISPR, « mRNA », « oncologie »… ; ETF santé/tech/énergie avant
l'ETF générique), similarité de nom, puis « Non classé ». Le détail affiche la
source de chaque classification, les **⚠️ Lignes non classées** (nom, ticker,
ISIN, poids) et un avertissement de classification incomplète au-delà de 10 %.
Corrigez le **Domaine** d'une ligne dans l'éditeur du détail : le choix est
enregistré et évite ensuite de recommander un secteur déjà détenu. Les domaines
seulement pressentis sont exclus des domaines absents. La **🏷️ Ventilation par
thème PEA** reprend les cinq tags des Idées PEA (Croissance, Cyclique, Défensif,
Qualité, Valeur) : chaque barre porte son pourcentage et, au survol, la
définition du thème. Le **🎯 Profil d'investisseur** est déduit des domaines
finaux pondérés (correction manuelle incluse) : familles croissance/cyclique →
Dynamique, défensif/qualité → Sécuritaire, valeur → Valeur, sinon Équilibré ; une
poche biotech de plus de 25 % des titres est signalée dans le titre du profil et
exclut « Sécuritaire » / « Valeur » à moins d'être le plus gros domaine ; la
concentration (concentré / diversifié) est conservée. Sous le profil, la
**🕸️ Toile d'araignée du profil** trace cinq axes famille et l'axe
Diversification (équilibre des domaines par indice de Herfindahl × nombre de
domaines : 0 pour un seul domaine, 100 dès huit domaines d'égale part), avec un
texte synthétique de 2–3 phrases. Le bouton **🔄 Rafraîchir**
relit le portefeuille et recalcule la rubrique sans appel réseau. L'analyse est
indicative et ne déclenche aucun appel réseau.

La section **🛒 Achat suggéré avec les espèces** (détail, après « 💶 Espèces
disponibles ») propose, si la trésorerie est positive, des titres du classement
Idées PEA (renforcements possibles + découvertes) avec leur PRU en euros et la
quantité entière à acheter. Le levier **Profil d'achat** offre cinq crans
(🛡️ Ultra sécurisé → ⚡ Ultra dynamique) ; la définition du cran choisi et le mix
visé (dynamique / valeur / sécuritaire) s'affichent sous le levier, et l'encart
« ❓ Comparer les 5 crans » détaille les cinq. Le total investi et le reste en
espèces sont indiqués. Sans classement calculé, un bouton « 📊 Calculer le
classement » précède toute proposition. Suggestion indicative, pas un conseil en
investissement.

Les portefeuilles virtuels et aléatoires disposent d'un journal quotidien (valeur,
investi, plus-value). L'ancien fichier `portefeuille.json` (dossier de données)
est migré une seule fois vers `principal` et conservé en `.json.backup`.

## 📖 Mode d'emploi

Le bouton **📖 Mode d'emploi** dans **⚙️ Réglages** ouvre une documentation
intégrée : fonctionnalité par fonctionnalité, sources de données et leur rôle,
fréquences de rafraîchissement et méthodologie (verdicts, score PEA, règles
d'alerte), ainsi qu'une section « À propos » sur la création de l'application.
Les tableaux sont générés depuis la configuration réelle du code.

La page **👤 À propos de l'auteur** donne la biographie complète de Jérôme ARNOU.
Elle s'ouvre depuis le bouton placé sous la signature dans la barre latérale, ou
depuis l'expander « À propos » du Mode d'emploi.

## Clés API (optionnel)

Aucune clé n'est nécessaire : `yfinance` suffit. Si une source temporairement en
échec doit être remplacée, l'application peut utiliser des fournisseurs de secours.
Définir une ou plusieurs clés **parmi** :

| Fournisseur | Variable | Données |
|-------------|----------|---------|
| Finnhub | `FINNHUB_API_KEY` | cours, fondamentaux, news, recherche |
| Twelve Data | `TWELVE_DATA_API_KEY` | cours, historique |
| Frankfurter | aucune clé | taux de change vers l'euro |

Deux façons de les indiquer :

```bash
# Variables d'environnement
export FINNHUB_API_KEY="votre-cle"
export TWELVE_DATA_API_KEY="votre-cle"
streamlit run src/market_screener/app.py
```

```toml
# Ou dans .streamlit/secrets.toml (fichier ignoré par git, ne jamais le committer)
FINNHUB_API_KEY = "votre-cle"
TWELVE_DATA_API_KEY = "votre-cle"
```

Les clés ne sont jamais affichées ni enregistrées dans la base locale. Le panneau
**🔌 Sources & quotas** de la barre latérale indique l'état de chaque fournisseur,
la consommation journalière (Finnhub : 800 requêtes/jour, Twelve Data : 700) et
permet de tester les sources à la demande. Une source non configurée ou en échec
est simplement ignorée : le reste de l'application continue de fonctionner.

Le cache persistant, l'état des fournisseurs et les portefeuilles sont stockés
dans le **dossier de données** (`state.db`, `pea_universe.db`…) : par défaut
`~/.market_screener/` en dev, `~/Library/Application Support/PEA Radar/` dans
l'app native macOS (env `PEA_RADAR_DATA_DIR` du lanceur). Surchargeable pour les
tests via `MARKET_SCREENER_DB` / `PEA_UNIVERSE_DB`. Aucune clé d'API n'y est
sauvegardée.

## Développement

```bash
pytest                   # tests (yfinance et requests mockés, pas de réseau)
ruff check .             # lint PEP 8
ruff format --check .    # vérification du formatage
ruff format .            # formatage
```

## Structure

```
market-screener/
├── src/market_screener/
│   ├── about_view.py      # Page « À propos de l'auteur » (fond cristal-parapente)
│   ├── alerts.py          # Alertes : mots-clés, créneaux, scan (logique pure)
│   ├── alerts_view.py     # Page « Alertes PEA » (lu/non-lu, actualisation)
│   ├── allocation.py      # Répartition : domaines, thèmes, profil, toile d'araignée
│   ├── analysis.py        # Santé financière, verdicts par horizon et avis portefeuille
│   ├── app.py             # Interface Streamlit : navigation, badges, auto-scan
│   ├── assets/            # Logo wordmark + favicon (SVG)
│   ├── branding.py        # Nom, signature et chemins des assets
│   ├── cache_policy.py    # Durées de cache
│   ├── data.py            # Façade d'accès aux données (+ provenance)
│   ├── db.py              # SQLite local : cache, budget, santé, alertes, portefeuilles
│   ├── docs_view.py       # Documentation intégrée (générée depuis le code)
│   ├── formatting.py      # Formatage des montants et pourcentages
│   ├── home_view.py       # Page d'accueil (logo, présentation, points de départ)
│   ├── ideas_view.py      # Page « Idées PEA »
│   ├── navigation.py      # Navigation entre les vues
│   ├── paths.py           # Dossier de données (PEA_RADAR_DATA_DIR, défaut ~/.market_screener)
│   ├── pea.py             # Univers PEA et éligibilité (siège UE/EEE)
│   ├── data_reset.py      # Réinitialisation des données locales (page À propos)
│   ├── portfolio.py       # Portefeuilles, import, budget, tirage, valorisation
│   ├── portfolio_store.py # Registre des portefeuilles, migration, session, snapshots
│   ├── portfolio_view.py  # Pages portefeuille (sélecteur, synthèse, édition, import)
│   ├── providers/         # yfinance, Finnhub, Twelve Data, Frankfurter, Google News RSS
│   ├── refresh.py         # Rafraîchissement, provenance et horodatage des panels
│   ├── screening.py       # Score composite des idées PEA
│   ├── section_bg.py      # Fond de section partagé (image en data URI)
│   ├── sources_view.py    # Panneau Sources & quotas
│   ├── universe.py        # Base de l'univers PEA : lecture, périmètres, cache
│   ├── universe_build.py  # Build automatique de l'univers au 1er lancement
│   ├── universe_pipeline.py # Construction de l'univers (Wikipédia, yfinance, CSV)
│   ├── universe_view.py   # Page « Univers PEA » (préréglages, actualisation)
│   └── watchlist.py       # Liste de suivi (persistée dans l'URL)
├── scripts/build_pea_universe.py  # Maintenance de l'univers (CLI, 24 h / --force-refresh)
├── scripts/build_dmg.sh           # Bundle macOS .app + .dmg (py2app + pywebview)
├── packaging/                     # Lanceur pywebview et config py2app
├── tests/                 # Tests pytest
├── cristal-parapente-ia.png # Image en bas de l'Accueil, fond de « À propos de l'auteur »
├── reseau-neurones.png      # Fond de la barre latérale et de l'Accueil
├── pyproject.toml         # Métadonnées du paquet et config ruff/pytest
├── requirements.txt
└── LICENSE
```

## Avertissement

Les données proviennent de Yahoo Finance via yfinance et, en secours, des fournisseurs
optionnels configurés ; elles sont fournies à titre informatif uniquement. Ce projet ne
constitue pas un conseil en investissement. yfinance n'est ni affilié ni approuvé par
Yahoo ; consultez leurs conditions d'utilisation. L'éligibilité PEA et les scores sont
indicatifs : vérifiez-les auprès de votre établissement financier.

## Licence

Distribué sous licence MIT. Voir [LICENSE](LICENSE).
