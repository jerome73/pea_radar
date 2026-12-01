# CLAUDE.md

Guide pour Claude Code (et les contributeurs) sur le projet **PEA Radar**
(anciennement « Market Screener »).

## Contraintes non négociables

1. **Interface** : Streamlit uniquement pour l'IHM. Pas de Flask, Dash, FastAPI, etc.
2. **Données** : `yfinance` est la source par défaut et gratuite, sans clé requise.
   Les fournisseurs de secours (Finnhub, Twelve Data, Frankfurter) sont appelés
   **uniquement** via la chaîne de `providers/registry.py`, en cas d'échec de
   yfinance. Pas d'autre API, pas de scraping. Aucune clé n'est obligatoire.
3. **Clés d'API** : uniquement via variables d'environnement ou
   `.streamlit/secrets.toml` (déjà ignoré par git). Jamais journalisées, jamais
   affichées dans l'UI, jamais stockées dans `~/.market_screener/state.db`.
4. **Qualité** : code conforme PEP 8, vérifié par `ruff` (lint + format). Tout code doit
   passer `ruff check` et `ruff format --check` avant d'être commité.

## Commandes

```bash
# Environnement
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
pip install -e .

# Lancer l'application
streamlit run src/market_screener/app.py

# Tests
pytest                      # toute la suite
pytest tests/test_data.py   # un fichier
pytest -k nom_du_test       # un test précis
pytest --cov=market_screener --cov-report=term-missing

# Qualité (PEP 8)
ruff check .                # lint
ruff check . --fix          # corrections automatiques
ruff format .               # formatage
ruff format --check .       # vérification sans modifier (CI)
```

Avant de considérer une tâche terminée : `ruff check . && ruff format --check . && pytest`.

## Configuration des clés API (optionnelle)

L'application fonctionne entièrement sans clé. Pour activer les sources de
secours, Fournir une ou plusieurs des variables suivantes :

| Fournisseur | Variable d'environnement / clé `secrets.toml` | Usage |
|-------------|-----------------------------------------------|-------|
| Finnhub | `FINNHUB_API_KEY` | cours, fondamentaux, news, recherche |
| Twelve Data | `TWELVE_DATA_API_KEY` | cours, historique |
| Frankfurter | — | change (gratuit, sans clé) |

Deux façons de les fournir :

```bash
# 1) variables d'environnement
export FINNHUB_API_KEY="..."
export TWELVE_DATA_API_KEY="..."
streamlit run src/market_screener/app.py
```

```toml
# 2) .streamlit/secrets.toml (ne jamais committer)
FINNHUB_API_KEY = "..."
TWELVE_DATA_API_KEY = "..."
```

Les clés sont chargées au démarrage par `registry.configure(...)` dans
`app.configure_sources()`. La vue « Sources & quotas » (barre latérale) permet
de tester chaque source et de voir la consommation journalière, **sans jamais
afficher la clé**.

## Architecture

```
src/market_screener/
├── app.py            # Point d'entrée Streamlit : navigation, badges, auto-scan
├── branding.py       # Identité produit : nom, signature, assets (source de vérité)
├── assets/           # Logo wordmark et favicon SVG (radar + cloche)
├── data.py           # Façade stable : fetch_* / search_tickers + variantes *_sourced
├── providers/        # Chaîne de fournisseurs et types normalisés
│   ├── registry.py   # Ordre de secours, cache, budget, santé, provenance (Sourced)
│   ├── base.py       # Capability, erreurs, Sourced
│   ├── types.py      # Quote, NewsArticle, SearchResult, helpers de normalisation
│   ├── config.py     # Clés (env / st.secrets), jamais journalisées
│   ├── http.py       # Client requests : timeouts, mapping HTTP → erreurs
│   ├── yfinance.py   # Source par défaut, gratuite (aucune clé)
│   ├── finnhub.py    # Secours : cours, fondamentaux, news, recherche
│   ├── twelvedata.py # Secours : cours, historique
│   ├── frankfurter.py# Secours : change vers l'euro, sans clé
│   └── googlenews.py # Flux RSS Google Actualités, gratuit (alertes only)
├── db.py             # SQLite : cache, budget, santé, alertes, portefeuilles, état
├── cache_policy.py   # Durées de cache, en un seul endroit
├── analysis.py       # Verdicts par horizon et avis portefeuille : règles pures
├── allocation.py     # Domaines, ventilation, absents, profil et toile d'araignée (logique pure)
├── pea.py            # Univers PEA (siège UE/EEE) et liste blanche d'ETF
├── screening.py      # Score composite et séparation renforcement / découverte
├── alerts.py         # Détection d'alertes : mots-clés, créneaux, scan (logique pure)
├── alerts_view.py    # Page « Alertes PEA » : lu/non-lu, actualisation manuelle
├── about_view.py     # Biographie pleine page, sans duplication du mode d'emploi
├── docs_view.py      # Documentation intégrée, générée depuis les constantes du code
├── home_view.py      # Page d'accueil : présentation, points de départ, 3 CTA
├── ideas_view.py     # Vue « Idées PEA » : classement contrôlé par l'utilisateur
├── universe.py       # Base de l'univers PEA : périmètres, préselection, cache
├── universe_pipeline.py # Construction de l'univers : Wikipédia, yfinance, CSV iShares
├── universe_view.py  # Page « Univers PEA » : préréglages, marché, actualisation
├── section_bg.py     # Fonds partagés en data URI : sections (Accueil/À propos) + sidebar
├── watchlist.py      # Liste de suivi, sérialisée dans l'URL (?suivis=AAPL,MC.PA)
├── portfolio.py      # Portefeuilles, import PEA, budget, espèces, tirage, valorisation, plan d'achat (pur)
├── portfolio_store.py# Registre, migration JSON, session active, espèces, snapshots
├── portfolio_view.py # Vues Streamlit : sélecteur, détail, évolution, achat espèces, édition lignes/espèces, import
├── navigation.py     # Navigation (segmented control), vue courante et ouverture d'un ticker
├── refresh.py        # Rafraîchissement et horodatage (data_stamp) des panels
├── sources_view.py   # Panneau « Sources & quotas »
└── formatting.py     # Formatage des nombres à la française
tests/                # Tests pytest ; yfinance et requests sont TOUJOURS mockés
```

- Toute interaction avec `yfinance` passe par `providers/yfinance.py` ; l'UI ne
  l'importe jamais directement. Les vues passent par `data.py`, qui renvoie la
  valeur et sa provenance (`Sourced`).
- Les fonctions de `data.py` renvoient des `pandas.DataFrame` / types simples,
  testables sans Streamlit.
- Mettre en cache les appels réseau côté UI avec `@st.cache_data` et les durées
  de `cache_policy.py` ; le cache persistant des fournisseurs à clé est dans
  `db.py` (surchargeable par `MARKET_SCREENER_DB` dans les tests).
- Budget journalier : 800 requêtes Finnhub / 700 Twelve Data, dont 15 % réservés
  aux actions manuelles. Un fournisseur en échec est mis en pause ; une valeur
  expirée peut être servie (« dernière valeur connue ») plutôt que de bloquer l'UI.
- SQLite (`~/.market_screener/state.db`, surchargeable par `MARKET_SCREENER_DB`)
  est la source de vérité des portefeuilles. Le vieux `portefeuille.json` sert
  uniquement à la migration initiale, puis est copié en `.json.backup`.
- L'éligibilité PEA dépend du siège statutaire, pas de la place de cotation ; les
  ETF passent par une liste blanche manuelle (`pea.ETF_ALLOWLIST`).

## Alertes PEA et documentation

- `alerts.py` est un module pur : classification FR/EN par mots-clés avec
  frontières de mots, sévérités `strong_negative` / `negative` /
  `strong_positive` / `positive`, planification `SCAN_HOURS = (8, 12, 16)`
  (heure locale) et scan parallèle par ticker avec `fetcher` injectable.
  **AK / augmentation de capital = négatif fort**. Signaux modérés opt-in.
- Le scan agrège **toutes** les sources NEWS disponibles via
  `registry.fetch_all()` (yfinance + Finnhub si clé + Google News RSS), et non
  la chaîne de secours. Déduplication par titre normalisé, dans le flux et en
  base (`news_alerts.key`). La vue « Actualités » des fiches garde la logique
  de secours `registry.fetch()`.
- Cycles de lecture : `read_at IS NULL` = non lue ; bouton « Lu » ou « Tout
  marquer lu ». Badges sidebar 🔴 (négatives) et 🟢 (positives), disjoints,
  masqués sur la page Alertes et à zéro non lu. Purge des lues après 30 jours,
  les non lues restent. `app_state` conserve `alerts.last_scan`.
- L'auto-scan ne tourne que si l'application est ouverte (pas de rattrapage
  des créneaux manqués) ; le bouton « Actualiser » force un scan. Le paramètre
  `slot` dans la clé de cache force une nouvelle lecture par créneau.
- Google News RSS est réservé à un **usage personnel non commercial** (notice
  du flux). Les flux RSS directs Boursorama / La Tribune sont morts (404) ;
  leurs articles sont couverts par Google News.
- `docs_view.py` génère ses tableaux depuis `cache_policy`, `registry`,
  `alerts`, `analysis`, `screening` et `pea` : ne pas y recopier de valeurs en
  dur. `refresh.data_stamp()` fournit l'horodatage de chaque panel.

## Univers PEA (pipeline 100 % gratuit)

- `universe_pipeline.py` construit la base `~/.market_screener/pea_universe.db`
  sans clé d'API : indices lus sur Wikipédia (pandas `read_html` + lxml), tickers
  vérifiés par lots via `providers/yfinance.py`, positions des ETF iShares
  fournies en CSV (`--holdings-csv`). CLI : `scripts/build_pea_universe.py`
  (cadence 24 h, `--force-refresh` pour forcer).
- Critères : siège statutaire dans l'UE/EEE (la cotation ne fait pas
  l'éligibilité), exclusion SIIC/REIT, SEK/DKK/NOK convertis en EUR,
  normalisation des tickers, `auto_adjust=True`, liquidité ≥ 150 k€/jour et
  ≥ 200 jours cotés. Le dictionnaire curé prime sur le mnémonique Wikipédia
  (ex. `STLAP` → `STMPA.PA`).
- Garde-fous : intégrité ≥ 200 lignes, au moins 50 % du périmètre existant
  conservé, abort si la moitié des index est illisible, écriture atomique +
  `.bak`, batches de 50 tickers + sleep 1,5 s, budget de recherche
  `SEARCH_BUDGET = 30` par run (similarité ≥ 0,75).
- `universe.py` expose les périmètres (préréglages ⚡ / 🇪🇺 Baseline ⭐ / 🌍
  Complet, sélection « ✂️ Faire son marché » persistée) et le périmètre effectif
  ; repli sur l'univers curé de `pea.py` si la base est absente ou vide.
- Liaison Idées ↔ Univers : la clé du cache du classement est `(version,
  scope)` ; la page Idées affiche « Univers : N valeurs (périmètre X) » et
  avertit quand le périmètre dépasse le Core.

## Portefeuilles multiples

- `portfolio.py` reste **pur** (aucun Streamlit, aucun réseau) : `PortfolioKind`
  (`reel` / `virtuel` / `aleatoire`), `Portfolio`, `Holding.cost_at` pour le PRU
  figé, `invested_amount`, `budget_remaining`, `check_budget`, `merge_holding`,
  `holding_key`, `diff_holdings` et `draw_portfolio`. Les limites du tirage sont
  `RANDOM_MAX_LINES` et `RANDOM_MAX_WEIGHT` ; la graine est renvoyée pour rejouer
  le tirage.
- `db.py` possède les tables `portfolios`, `portfolio_holdings` (clé = ticker ou
  nom) et `portfolio_snapshots` (un point par jour) ; un seul portefeuille a
  `is_default = 1`, non supprimable.
- `portfolio_store.py` est le **seul pont** UI ↔ métier ↔ DB : `ensure_portfolios()`
  migre le JSON legacy vers `principal` au premier lancement ; `active_id()` suit
  `st.session_state["active_portfolio_id"]` et retombe sur le défaut si la session
  est périmée. Il n'existe plus d'état d'aperçu parallèle : 👁️ et le sélecteur
  positionnent le même identifiant actif.
- Règle d'or : le **défaut** (`portfolio_store.get_default_holdings()`) pilote
  l'auto-scan, la page Alertes, la page Idées et l'avis « détenu » ; le portefeuille
  **actif** pilote l'affichage (menu, valeur latérale, synthèse de droite). **Seul
  le défaut génère des alertes, même s'il est virtuel ou aléatoire.** La sidebar
  rappelle le nom du défaut quand l'actif est différent.
- Le sélecteur est un `st.popover` à deux sections : portefeuilles `reel` puis
  portefeuilles de démo. Cliquer une ligne appelle `store.set_active()` ; il n'y a
  ni selectbox ni clé de widget à synchroniser. `👁️` fait la même chose.
- Changer le défaut passe par `DEFAULT_DIALOG_KEY` et `_confirm_default_dialog()` :
  le bouton ne fait que mémoriser l'identifiant visé, la fenêtre affiche une ligne
  d'impact, puis `store.set_default()` n'est appelé qu'après « Confirmer ». La
  promotion d'un portefeuille de démo est autorisée.
- Un import crée toujours **un nouveau** portefeuille réel (ancien conservé), avec
  nom personnalisé ; le définir par défaut demande la confirmation ci-dessus.
  Le PRU laissé à 0 lors d'un ajout est figé au cours courant converti en euros via
  `pf.to_eur(..., load_fx(...).value)` ; `Holding.cost_at` conserve l'horodatage.
- Le détail remplace l'ancien onglet « ✏️ Lignes » : la valorisation reste dans
  `_render_valuation()` (fragment auto-rafraîchi), tandis que les deux éditeurs
  sont hors fragment dans `_render_portfolio_detail()`. Le panier lignes vit dans
  `DRAFT_KEY` / `DRAFT_SOURCE_KEY` / `DRAFT_VERSION_KEY` ; `_rows_from_editor()`
  compare le PRU édité au PRU d'origine et efface `cost_at` s'il diffère.
- Les espèces sont une colonne `cash` de `portfolios`, migrée dans `db.connect()`.
  `PortfolioSummary.holdings_value` + `cash` donnent `total_value` affiché (sidebar,
  détail, journal) ; poids et variation du jour restent sur les titres seuls.
  `pf.extract_cash()` lit les lignes « Espèces / Liquidités / Solde / Cash » des
  exports (montant modifiable avant création). Le budget aléatoire reste un
  plafond de tirage, libellé « reste à investir », distinct des espèces.
- Les espèces suivent le même cycle que les lignes : `CASH_DRAFT_KEY` /
  `CASH_SOURCE_KEY` / `CASH_VERSION_KEY`, `pf.diff_cash()`, puis
  `_confirm_cash_dialog()` qui n'appelle `store.set_cash()` qu'après « Confirmer ».
  Un seul panier peut être en attente : appliquer l'un remplace l'autre, car
  Streamlit interdit deux dialogues ouverts dans le même run (priorité aux lignes
  si les deux états existent).
- La répartition est rendue par `_render_allocation()` (fonction ordinaire,
  appelée par le fragment `_render_valuation(portfolio_id, generation)`) ; la
  logique pure est dans `allocation.py`. La taxonomie regroupe les secteurs de
  `pea.PEA_UNIVERSE` en domaines curés, avec `Biotechnologies` et
  `ETF / Diversifié` en cas particuliers et `Non classé` pour le reste. La
  ventilation par domaine est un **donut** Altair (`mark_arc(innerRadius,
  cornerRadius, padAngle)`, couleurs `DOMAIN_COLORS`, hauteur adaptée au nombre
  de domaines, tooltip Domaine/Poids/Valeur €) et une « ventilation par thème
  PEA » reprend `AllocationReport.themes` (tags de `pea.THEME_*`) : barres
  arrondies, étiquette de % et définition en tooltip via `pea.THEME_DEFINITIONS`.
  Sous le profil, `_radar_svg()` trace la toile d'araignée (SVG pur, rendu via
  `st.components.v1.html`) à partir de `allocation.radar_axes()` ; le texte
  synthétique vient de `allocation.radar_summary()`. Aucun appel réseau ni
  lecture du classement Idées PEA depuis cette rubrique.
- La **📈 Évolution du portefeuille** est rendue par `_render_evolution()` dans
  le détail. La reconstruction est pure dans `build_evolution_series()`
  (quantités actuelles × clôture, `ffill` puis somme) ; `load_history()` /
  `load_fx_history()` (même TTL `HISTORY_SECONDS` que l'historique) fournissent
  les séries, `load_fx()` le repli spot. Périodes `EVOLUTION_PERIODS`
  (défaut « 1 an ») ; devises via `pf.fx_symbol()` ; lignes sans historique ou
  sans taux exclues et listées ; « N/A » si rien d'exploitable. Les espèces ne
  sont pas dans la courbe (rappelées en note).
- La **🛒 Achat suggéré avec les espèces** est rendue par
  `_render_cash_suggestions()` (détail, après le cash, si `portfolio.cash > 0`).
  Les candidats viennent de `_purchase_candidates()` = renforcements possibles +
  découvertes (`screening.split_ideas()`), prix converti en euros, thème PEA
  porté par `CandidatePrice.theme`. Le plan est pur : `pf.plan_cash_purchase()`
  répartit la trésorerie selon `pf.PURCHASE_PROFILE_STOPS` (5 crans, source
  unique interface + docs, mix dynamique/valeur/sécuritaire), buckets
  `pf.PURCHASE_BUCKETS`, quantités entières, bonus de ligne
  (`PURCHASE_BONUS_SHARE`, plafonné par `PURCHASE_MAX_LINES`). Sans
  `ideas_view.READY_KEY`, un bouton « 📊 Calculer le classement » précède toute
  lecture du classement (pas d'appel réseau avant le clic).
- Le bouton « 🔄 Rafraîchir » en tête de la rubrique incrémente
  `VALUATION_GENERATION_KEY` (session_state) puis `st.rerun()` ; le compteur est
  passé en argument du fragment pour forcer sa rejouée. `save_holdings` /
  `set_cash` (paniers et redessin aléatoire) incréments aussi ce compteur.
  Le cache des cours (`load_quotes`/`load_fx`) n'est jamais invalidé d'ici.
- `allocation._classify_with_source()` applique la cascade : `Holding.domain`
  (correction manuelle), ticker exact PEA, ISIN de `BIOTECH_ISINS`, alias du
  libellé (biotech en priorité, puis thèmes et ETF thématiques), liste blanche
  d'ETF, root de ticker,
  similarité de nom (`NAME_MATCH_CUTOFF`), sinon `UNCLASSIFIED`. Un nom proche
  mais sous le seuil (`POTENTIAL_CUTOFF`) alimente `potential_domains`, ce qui
  retire le domaine des suggestions `missing_domains()`. Les lignes non classées
  sont exposées dans `AllocationReport.unclassified_lines` et affichées avec
  un avertissement au-dessus de `UNCERTAIN_SHARE`.
- `Holding.domain` est une colonne `domain` de `portfolio_holdings`, migrée dans
  `db.connect()` comme `portfolios.cash`. L'éditeur utilise `pf.AUTO_DOMAIN` et
  `allocation.DOMAINS` ; `pf.diff_holdings()` mentionne le changement de domaine
  dans la synthèse. Toute nouvelle écriture doit passer par `_holdings_dicts()`
  et `_write_holdings()` pour ne pas perdre cette colonne.
- Le profil vient des **domaines finaux** (correction manuelle incluse), groupés
  en familles via `allocation.DOMAIN_FAMILIES` (ETF neutres) : Croissance/
  Cyclique → Dynamique, Défensif/Qualité → Sécuritaire, Valeur → Valeur, sinon
  Équilibré sous le seuil `allocation.RELEVANT_THEME_SHARE`. Au-delà de
  `allocation.BIOTECH_FLAG_SHARE` de biotechnologies, `Profile.sleeve` ajoute
  « biotech XX % » au titre : « Dynamique » si c'est le plus gros domaine, sinon
  plus jamais « Sécuritaire » ni « Valeur ». Les qualificatifs « concentré » et
  « diversifié » utilisent les autres constantes d'`allocation`. `docs_view.py`
  dérive ces seuils et la liste des domaines du module, sans les recopier.
- `pea.THEME_DEFINITIONS` (définition en une ligne des 5 thèmes PEA) et
  `pea.THEME_COLORS` (couleur par thème) sont la source unique des tags : les
  cartes Idées PEA les rendent en badge HTML avec infobulle au survol
  (`ideas_view._theme_badge()`), la ventilation par thème de la répartition
  (tooltip des barres) et la documentation dérivent de ces constantes.
- `docs_view.py` dérive les types de portefeuille de `pf.PortfolioKind`, les
  limites du tirage de `pf.RANDOM_MAX_*`, les périodes d'évolution de
  `portfolio_view.EVOLUTION_PERIODS` et les cinq crans d'achat de
  `pf.PURCHASE_PROFILE_STOPS` : ne pas recopier ces valeurs en dur.

## Identité produit

- Le nom affiché est **PEA Radar** (« Vos titres. Vos signaux. Vos décisions. »),
  avec la signature **Jérôme ARNOU · IA boosted**. Ne pas renommer les modules
  techniques pour autant : seules les constantes de `branding.py` portent
  l'identité visuelle.
- `branding.py` fournit `PAGE_TITLE`, `DOCS_LABEL`, `ABOUT_LABEL`, `ALERTS_HEADING`,
  `APP_AUTHOR`, `AUTHOR_NOTE`, `AUTHOR_BIO`, `AUTHOR_CHILDREN` et les chemins
  `LOGO_PATH` / `ICON_PATH`. L'UI, le mode d'emploi, `about_view.py` et les tests
  doivent les réutiliser au lieu de recopier des libellés ou le texte biographique.
- `navigation.py` garde `VIEW_DOCS` et `VIEW_ABOUT` hors de `NAV_VIEWS` : ce sont
  des vues contextuelles ouvertes depuis la sidebar, pas des onglets de travail.
  `VIEW_HOME` est en tête de `VIEW_LABELS` et `current_view()` retombe sur
  l'accueil au premier lancement (la sidebar affiche le logo en tête).
- Les assets SVG sont dans `assets/` : `pea_radar.svg` (wordmark) et
  `pea_radar_icon.svg` (favicon / sidebar repliée). Le logo est un radar avec
  une cloche et deux points 🔴/🟢, en bleu nuit et vert émeraude.
- Le fond des pages Accueil et « À propos de l'auteur » est
  `cristal-parapente-ia.png` (racine du projet, `branding.ABOUT_BG_PATH`) et
  le fond de la barre latérale est `reseau-neurones.png`
  (`branding.SIDEBAR_BG_PATH`) : les images sont utilisées **telles quelles**
  (aucun traitement ni découpage), injectées en data URI par
  `section_bg.section_background_css()` (position « bottom right » : l'art est
  en bas à droite, le contenu reste à gauche) et
  `section_bg.sidebar_background_css()` sur `[data-testid="stSidebar"]`
  (image sombre : le texte de la sidebar reste lisible sans voile).

## Conventions

- Python >= 3.9, annotations de type sur les fonctions publiques.
- Longueur de ligne : 88 (configurée dans `pyproject.toml`).
- Docstrings sur les modules et fonctions publiques.
- Les tests ne doivent jamais dépendre du réseau : mocker les appels
  (`unittest.mock`). `tests/conftest.py` bloque tout appel non mocké.

## Points d'attention yfinance

- `Ticker.get_news` est cassé en yfinance 1.2 : Yahoo a retiré l'endpoint `/xhr/ncp` (404).
  `data.fetch_news` se rabat sur `yf.Search(...).news` (ticker, puis nom de l'entreprise :
  indispensable pour les valeurs européennes). La correction officielle (yfinance >= 1.8)
  exige Python >= 3.10 ; `get_news` reste tenté en premier pour en profiter après mise à jour.
- `fast_info.previousClose` est incohérent : utiliser `info["regularMarketPreviousClose"]`.
- Certains tickers disparaissent lors de changements de nom (ex. `FDJ.PA` →
  `FDJU.PA`, `PAE500.PA` → `PSP5.PA`) : vérifier tout ajout à `pea.PEA_UNIVERSE`
  avec un appel réel avant de l'ajouter.
