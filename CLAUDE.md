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
   affichées dans l'UI, jamais stockées dans `state.db` (dossier de données,
   `paths.py`).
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

# Application macOS (.app + .dmg, macOS uniquement)
./scripts/build_dmg.sh      # → packaging/dist/PEA Radar.dmg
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
├── assets/           # Logo wordmark + icône app / favicon SVG (radar + signaux)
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
├── paths.py          # Dossier de données : PEA_RADAR_DATA_DIR (app) ou ~/.market_screener (dev)
├── data_reset.py     # Réinitialisation des données locales (efface les fichiers connus)
├── cache_policy.py   # Durées de cache, en un seul endroit
├── analysis.py       # Verdicts par horizon et avis portefeuille : règles pures
├── allocation.py     # Domaines, ventilation, absents, profil et toile d'araignée (logique pure)
├── pea.py            # Univers PEA (siège UE/EEE) et liste blanche d'ETF
├── screening.py      # Score composite et séparation renforcement / découverte
├── alerts.py         # Détection d'alertes : mots-clés, créneaux, scan (logique pure)
├── alerts_view.py    # Page « Alertes PEA » : lu/non-lu, actualisation manuelle
├── about_view.py     # Biographie, section « Données locales » + reset à double confirmation
├── docs_view.py      # Documentation intégrée, générée depuis les constantes du code
├── home_view.py      # Page d'accueil : présentation, points de départ, 3 CTA
├── ideas_view.py     # Vue « Idées PEA » : classement contrôlé par l'utilisateur
├── universe.py       # Base de l'univers PEA : périmètres, préselection, cache
├── universe_build.py # Build automatique de l'univers au 1er lancement (thread, garde anti-doublon)
├── universe_pipeline.py # Construction de l'univers : Wikipédia, yfinance, CSV iShares
├── universe_view.py  # Page « Univers PEA » : préréglages, marché, actualisation
├── section_bg.py     # Fonds partagés en data URI : sections (Accueil/À propos) + sidebar
├── watchlist.py      # Liste de suivi, sérialisée dans l'URL (?suivis=AAPL,MC.PA)
├── portfolio.py      # Portefeuilles, import PEA, budget, espèces, tirage, valorisation, plan d'achat (pur)
├── portfolio_store.py# Registre, migration JSON, session active, espèces, snapshots
├── portfolio_view.py # Vues Streamlit : sélecteur, détail, évolution, achat espèces, édition lignes/espèces, import
├── performance.py    # Logique pure de performance : périodes, benchmarks groupés, courbes, table, note /20 (sans Streamlit)
├── performance_view.py # Page « 📊 Performance » : comparaison multi-portefeuilles, indices/ETFs/or/cryptos, note /20
├── llm.py            # Couche LLM générique : clé/modèle, LLMEvent, boucle run_agent (fournisseur agnostique)
├── llm_gemini.py     # Client Gemini (REST/SSE, free tier) sans SDK : stream, ping, erreurs FR
├── ai_tools.py       # Outils du LLM : portefeuille, note /20, références, fondamentaux, news, univers, simulation
├── advanced_view.py  # Page « 🧠 Advanced » : chat, starters, section réglages « Analyse IA »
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
- Le dossier de données central est `paths.data_dir()` : env `PEA_RADAR_DATA_DIR`
  (fixée par le lanceur du bundle sur `~/Library/Application Support/PEA Radar`),
  sinon `~/.market_screener` (dev). Tous les chemins par défaut y passent
  (`state.db`, `portefeuille.json`, `pea_universe.db`, `universe_cache/`,
  `ticker_map.json`) ; les env par-fichier (`MARKET_SCREENER_DB`,
  `PEA_UNIVERSE_DB`, `PEA_UNIVERSE_CACHE`, `PEA_TICKER_MAP`) restent
  prioritaires (tests).
- SQLite (`state.db` du dossier de données) est la source de vérité des
  portefeuilles. Le vieux `portefeuille.json` sert uniquement à la migration
  initiale, puis est copié en `.json.backup`.
- L'éligibilité PEA dépend du siège statutaire, pas de la place de cotation ; les
  ETF passent par une liste blanche manuelle (`pea.ETF_ALLOWLIST`).

## Advanced (analyse du portefeuille par LLM)

- `llm.py` est le contrat fournisseur-agnostique : `run_agent(system, history,
  tools, executor, client, max_rounds)` émet des `LLMEvent`
  (`text` / `tool_call` / `tool_result` / `sources` / `done`) ; le client
  implémente `stream(system, contents, tools)` et rend des chunks au format
  Gemini (`candidates[0].content.parts` = `text` / `functionCall`). Ajouter un
  fournisseur = un module client qui produit la même forme de chunks : la
  boucle, les outils et la vue ne changent pas. Les capacités propres à un
  fournisseur (recherche web) sont portées par le client et remontent en
  événements génériques (`sources`). Multi-fournisseurs : `provider()` /
  `set_provider()` (`gemini` par défaut / `openai`), `api_key()` / `model()`
  provider-aware, `build_client()` fabrique le client du fournisseur
  configuré, `ping(provider_id, clé, modèle, base_url)` (bouton 🧪) teste la
  configuration **en cours d'édition**.
- `llm_gemini.py` : `POST {model}:streamGenerateContent?alt=sse`, header
  `x-goog-api-key`, chunks SSE `data: {json}`, `data: [DONE]` en fin de flux,
  timeout 90 s. Erreurs traduites en `LLMError` (message FR prêt à afficher) :
  429 → quota (« patientez une minute »), 400/401/403 → « clé ou modèle
  refusés », 404 → modèle introuvable, 5xx → indisponible. Piège : Gemini
  renvoie parfois l'erreur (quota/sécurité) avec HTTP 200 dans la charge
  (`_check_payload_error`). `ping()` teste clé + modèle pour le bouton 🧪.
  Recherche web optionnelle : `GeminiClient(..., web_search=True)` joint
  `{"google_search": {}}` aux déclarations (grounding Google Search) ; si le
  modèle ou le tier la refuse (400/404 dont le corps mentionne la recherche),
  la requête est rejouée sans et `client.search_degraded` est porté. Les
  sources remontent via `candidates[0].groundingMetadata.groundingChunks`.
- `llm_openai.py` : tout endpoint `POST /chat/completions` (protocole
  OpenAI, SSE) — DeepSeek, Qwen (DashScope), OpenRouter, Groq, Ollama local
  (`http://localhost:11434/v1`, **sans clé**), OpenAI. `PRESETS`
  (libellé, base URL, modèle) pré-remplit les réglages au choix du service.
  Conversation Gemini → messages OpenAI : appels d'outils → `tool_calls`
  (ids séquentiels `call_N`), résultats → messages `tool` rattachés dans
  l'ordre ; `tools` OpenAI = déclarations Gemini (schéma déjà compatible).
  Flux : deltas texte rendus à mesure ; `tool_calls` (arguments en
  fragments) accumulés par index → un chunk `functionCall` final. Erreurs :
  401/403 → clé refusée, 404 → modèle/endpoint introuvable, 429 → limite,
  5xx → technique, `ConnectionError` → message amical Ollama ; certains
  fournisseurs renvoient l'erreur avec HTTP 200 dans la charge
  (`_check_payload_error`). Ne porte pas la recherche web
  (`llm.web_search_supported()` = False).
- Configuration : par fournisseur dans `db.app_state` — `llm.provider`
  (`gemini` défaut / `openai`) ; Gemini : `llm.gemini.api_key` (repli env
  `GEMINI_API_KEY`) + `llm.gemini.model` (repli **lecture** sur le stockage
  legacy `llm.model`, write-through à l'enregistrement) ; OpenAI :
  `llm.openai.{api_key,model,base_url}` (modèle = nom libre ; base URL
  défaut `api.openai.com/v1`). `set_api_key("")` retire la clé — pour
  OpenAI aussi le modèle : c'est le marqueur « configuré » d'un fournisseur
  local sans clé. `is_configured()` : Gemini = clé présente ; OpenAI = nom
  de modèle non vide. Modèle par défaut Gemini `gemini-3.8-flash` (free
  tier, stable) ; sélecteur `llm.MODELS`. La clé n'est jamais affichée
  (règle « sources ») : champ `password`, placeholder, jamais pré-rempli.
  `llm.web_search` (« 1 »/« 0 », défaut activé) contrôle la recherche web —
  **capacité Gemini seule** (`web_search_supported()`). Règle : **seule la
  section « Advanced » dépend d'un modèle** — aucun appel LLM au démarrage,
  dans la navigation ou dans les autres vues (`nav_views()` ne fait qu'un
  check local) ; un fournisseur en panne ne bloque jamais le reste de
  l'app. Garantie testée par `tests/test_llm_isolation.py` : l'app complète
  est rendue vue par vue avec les points d'entrée du LLM (les deux clients)
  piégés (sans clé) ou en panne (configurés), réseau bloqué.
- `ai_tools.py` : 7 outils enregistrés dans `TOOLS` (fonction + description +
  schéma JSON) — `get_portfolio`, `get_score(period)`, `get_benchmarks(period)`
  (CAC 40, S&P 500 PEA, MSCI World, or GLD, Bitcoin), `get_fundamentals`,
  `get_news` (≤ 10), `get_universe_rank` (l'univers n'a **aucune** donnée
  fondamentale : appartenance, pays/bourse/secteur/thème, nb même secteur),
  `simulate_trade` (ventes = réduction de quantité, achats au cours actuel
  converti + PRU pondéré via `merge_holding`, valeur et note /20 avant/après,
  jamais exécuté). Tous les résultats passent par `_jsonable` (numpy →
  Python, NaN → None) ; `run_tool` ne lève jamais : erreur →
  `{"erreur": …}` renvoyée au modèle. Périodes = codes `EVOLUTION_PERIODS`
  (`1d,5d,1mo,6mo,1y,5y`), défaut `1y`.
- Règle d'or : **le LLM n'interprète que** — il ne connaît aucun chiffre par
  lui-même ; tous les nombres proviennent des outils (logique pure de
  l'application). Les tours d'outils restent internes à `run_agent` : la
  conversation de session ne reçoit que le message utilisateur et la réponse
  finale ; la vue affiche les marqueurs `> 🔧 {label}` pendant la génération
  (`st.empty()` progressif) et append le disclaimer
  « Indication, pas un conseil en investissement. »
- `advanced_view.py` : la section n'est visible dans la navigation que si
  `llm.is_configured()` (`navigation.nav_views()` dynamique, repli Screener) ;
  sinon écran d'accueil pointant vers ⚙️ Réglages → « 🧠 Analyse IA »
  (`render_llm_settings()` dans le popover des réglages, après « Sources &
  quotas »). Starters en `st.button` en colonnes (`st.pills` crash AppTest) :
  à l'état vide sous « Pour démarrer : », et en cours de discussion dans un
  expander « 💡 Questions types » ;
  la conversation est en `st.session_state` (clé `advanced::conversation`)
  **et persistée sur disque** (`state.db`, clé `advanced.conversation`,
  JSON) : chargée à l'entrée de la section si la session est neuve,
  sauvegardée après chaque échange — survie aux redémarrages serveur,
  nouveaux onglets et alternance app installée / serveur dev ;
  « 🧹 Nouvelle conversation » efface session **et** disque.
  La recherche web est régie par un case dans la section réglages ; la
  réponse finale peut porter un bloc « 🌐 Sources web » numéroté (conservé
  dans la conversation — clé `sources` du message — et re-rendu à chaque run).
- Le mode d'emploi in-app (`docs_view.py`, tab « 🧪 Méthodologie ») documente
  la section : architecture de l'agent, tableau des 7 outils **généré depuis
  `ai_tools.TOOLS`** et exemple de traitement du starter « 🩺 État de santé »
  ; la page d'accueil liste la section et un raccourci 🧠 Advanced apparaît
  quand le fournisseur est configuré (`home_view.py`).

## Alertes PEA et documentation

- `alerts.py` est un module pur : classification FR/EN par mots-clés avec
  frontières de mots, sévérités `strong_negative` / `negative` /
  `strong_positive` / `positive`, planification `SCAN_HOURS = (8, 12, 16)`
  (heure locale) et scan parallèle par ticker avec `fetcher` injectable.
  **AK / augmentation de capital = négatif fort**. Signaux modérés opt-in.
  Garde-fou de négation : un mot-clé précédé (fenêtre 15 caractères) de
  `pas / aucun / sans / ni / no / non / rejet / démenti / déboulonné / échec`
  est annulé (« rejet de la mise en garde » n'alerte plus) ; la négation après
  le mot-clé n'est pas gérée.
- Le scan agrège **toutes** les sources NEWS disponibles via
  `registry.fetch_all()` (yfinance + Finnhub si clé + Google News RSS), et non
  la chaîne de secours. Déduplication par titre normalisé, dans le flux et en
  base (`news_alerts.key`). La vue « Actualités » des fiches garde la logique
  de secours `registry.fetch()`.
- Cycles de lecture : `read_at IS NULL` = non lue ; bouton « Lu » ou « Tout
  marquer lu ». Badges sidebar 🔴 (négatives) et 🟢 (positives), disjoints,
  masqués sur la page Alertes et à zéro non lu. Purge des lues après 30 jours,
  les non lues restent. `app_state` conserve `alerts.last_scan` et
  `alerts.last_scan_stats` (bilan du dernier scan : articles analysés,
  alertes, sources, erreurs) — c'est ce qui rend l'auto-scan lisible sur la
  page Alertes au lieu d'être avale en silence.
- Pièges de précision (vérifiés sur le réel, 12/2026) :
  - Google News cherche le nom en quotes : avec un nom générique (« Orange »)
    il ramène des articles sans rapport (commune, patronyme, autre secteur,
    chaîne TV « Orange Actualités »). `googlenews.py` combine donc nom **et**
    ticker dans la requête (`"Orange" OR "OR.PA" when:3d`) ;
  - le filtre d'entité `providers.types.title_mentions_entity` est appliqué
    au niveau `run_scan` sur les articles de **toutes** les sources (yfinance
    confondus, qui associent mal les noms génériques) : le ticker suffit où
    qu'il soit dans le titre ; le nom doit apparaître, hors suffixe
    « - Éditeur », dans un segment (découpage sur « - ») qui contient
    **d'autres mots** — un segment « Orange » seul (chaîne TV, branding de
    sites sportifs répété) ne suffit pas ; sans nom (ticker seul), le filtre
    ne s'applique pas ;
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

- `universe_pipeline.py` construit la base `pea_universe.db` du dossier de
  données sans clé d'API : indices lus sur Wikipédia (pandas `read_html` +
  lxml), tickers vérifiés par lots via `providers/yfinance.py`, positions des
  ETF iShares fournies en CSV (`--holdings-csv`). CLI :
  `scripts/build_pea_universe.py` (cadence 24 h, `--force-refresh` pour forcer).
- Piège Wikipédia (rendu Parsoid, 2024+) : l'en-tête de section est enveloppé
  dans `<div class="mw-heading mw-headingN">` et le contenu de la section est
  dans les **frères** de ce div, pas dans ceux de la balise `<hN>`.
  `_composition_slice()` remonte donc au div parent et s'arrête au prochain
  en-tête de **même rang ou supérieur** (les sous-sections « Composition
  actuelle » etc. restent dans le slice). Si aucun fragment ne contient de
  table (composition en `<ul>`), le fragment avec le plus de `<li>` l'emporte.
  Les `<li>` ne sont collectés que dans la section de composition (sur la page
  entière ils ramasseraient les navboxes). `_col_index()` fait un 2e passage sur
  le mot entier (« Ticker symbol » matche « ticker »).
- `universe_build.py` : si `pea_universe.db` est absent (première installation),
  le pipeline tourne en arrière-plan (thread daemon) au 1er lancement, appelé
  depuis `app.main()` après `maybe_auto_scan()` ; un seul build par processus
  (Streamlit relance le script à chaque interaction). `universe_view.py`
  affiche le bandeau « 🏗️ en construction » et borne le bouton manuel pendant
  le build.
- `data_reset.py` + page À propos : « 🧹 Réinitialiser les données » ouvre un
  `st.dialog` (inventaire des pertes + ce qui n'est pas touché), double
  confirmation (« Confirmer — effacer définitivement » / « Annuler ») ; un seul
  clic n'efface rien.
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
- **Clôture officielle après bourse** : `Quote.official_close` est rempli par
  le provider yfinance uniquement si `marketState` est `CLOSED`/`POSTPOST`
  (dernier `Close` quotidien non vide de `history(period="1mo")` — garde-fou :
  Yahoo renvoie parfois une journée entière de `Close = NaN`) ;
  `Quote.valuation_price` renvoie cette clôture en marché fermé, sinon le prix
  live. `value_portfolio()` valorise sur `valuation_price` (cours affiché,
  poids, total) ; la variation du jour reste `price` − `previous_close`.
  `_render_valuation()` affiche une caption « 🔒 Marché fermé — … » quand au
  moins un cours disponible est fermé (variante « Certains marchés fermés »
  pour un portefeuille mixte FR/US le soir).
- Les espèces sont une colonne `cash` de `portfolios`, migrée dans `db.connect()`.
  `PortfolioSummary.holdings_value` + `cash` donnent `total_value` affiché (sidebar,
  détail, journal) ; poids et variation du jour restent sur les titres seuls.
  `pf.extract_cash()` lit les lignes « Espèces / Liquidités / Solde / Cash » des
  exports (montant modifiable avant création) ; il renvoie toujours un **float**
  (`0.0` sans ligne) : un int ferait lever `StreamlitMixedNumericTypesError`
  par `st.number_input` (step en float) et bloquerait l'import.
  `parse_number()` gère les décimales `.` ou `,` (4 formats, voir tests).
  Le budget aléatoire reste un
  plafond de tirage, libellé « reste à investir », distinct des espèces.
- **Convention de cours (3 décimales)** : Euronext cote en tick de 0,001 €
  les petits cours (Inventiva, Carbios, Prosus). Cours et PRU sont stockés via
  `pf.round_price()` (4 décimales, **jamais** de troncature aux 2 : un PRU
  figé tronqué fausserait le +/- de 0,004 € × quantité). `format_price()`
  affiche 3 décimales **uniquement quand la 3ᵉ est non nulle** (1.234 →
  « 1,234 », 612.4 → « 612,40 ») ; les **montants** (valeur, investi, +/−)
  restent à 2 décimales via `format_number()`. Les champs de saisie PRU
  utilisent `step=0.001` pour permettre une saisie à 3 décimales.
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
  (1 j → **5 ans**, défaut « 1 an ») ; devises via `pf.fx_symbol()` ; lignes
  sans historique ou sans taux exclues et listées ; « N/A » si rien
  d'exploitable. Les espèces ne sont pas dans la courbe (rappelées en note).
  Cette vue est volontairement **synthétique** : la comparaison
  multi-portefeuilles / indices / ETFs vit dans la page « 📊 Performance ».
  - **Facettes en union** (façon moteur de recherche) : trois `st.multiselect`
    (Domaines, Thèmes PEA, Titres « Nom (TICKER) ») rendus **avant le fetch** ;
    `filter_evolution_rows()` retient toute ligne couverte par **au moins un**
    élément coché ; domaine via `allocation.classify()` (même logique que la
    ventilation), thème via `pea.find(ticker).theme`. La caption « 🎯 n lignes
    sur m retenues — X % de la valeur » liste le périmètre et les titres hors
    filtre.
  - **Graphique unique avec overlay** quand un filtre est actif : la courbe du
    **portefeuille complet** (aire + ligne bleue `_evolution_chart()`) reste
    toujours tracée, et la somme de l'union des valeurs sélectionnées est
    superposée en **ligne émeraude** (`_evolution_chart(series, selection=)`).
    Une caption « Titres inclus dans le calcul : Nom (TICKER) · … » liste
    explicitement le périmètre ; si la sélection n'a pas d'historique
    exploitable, seul le portefeuille complet est affiché avec une note. Un
    seul appel `load_history()` par run sur l'union des tickers (périmètre ∪
    portefeuille complet, d'où l'historique des lignes hors périmètre).
  - **Double métriques** quand un filtre est actif : « Valeur des titres ·
    {période} » (portefeuille intégral) **et** « Valeur de la sélection ·
    {période} » (périmètre facettes), chacune avec son « Début de période » et
    sa variation en delta (« — » si la sélection n'est pas valorisable).
  - ⚠️ `build_evolution_series()` renvoie la
    **Date en colonne** (RangeIndex). Toute courbe réutilisée en `pd.Series`
    (l'overlay émeraude, courbes base 100) doit repasser par `set_index("Date")`,
    sinon les index mixtes (int vs Timestamp) cassent silencieusement
    l'alignement des courbes et la sérialisation Arrow.
- La page **📊 Performance** (`performance_view.render_performance_page()`,
  vue `VIEW_PERFORMANCE` placée juste après « Portefeuille » dans la
  navigation) compare des portefeuilles entre eux et avec des références de
  marché, sur le portefeuille entier. La logique pure (périodes, benchmarks,
  courbes, table, note) est dans `performance.py` — **sans Streamlit** ;
  `portfolio_view.py` **ré-exporte** ces noms pour les vues et tests
  existants (aucune duplication).
  - **Comparaison des portefeuilles** : multiselect « Portefeuilles »
    (défaut = portefeuille actif), radio de période (6 crans dont « 5 ans »,
    défaut « 1 an ») ; un fetch `load_history()` par portefeuille.
  - **Références de marché groupées** : **quatre champs** —
    `BENCHMARK_GROUPS` = Indices, ETF, Or, Cryptos (grille 2×2) — options
    dérivées de `EVOLUTION_BENCHMARKS` (28 entrées `(groupe, libellé,
    symbole Yahoo)` : 14 indices dont Nasdaq 100, Russell 2000, Stoxx Europe
    600, FTSE 100, IBEX 35, Nikkei 225, Hang Seng, KOSPI ; 6 ETF dont 4 PEA ;
    2 or `GC=F` / `GLD` ; 6 cryptos BTC, ETH, SOL, XRP, ADA, BNB — tous
    validés Yahoo sur 1 an ; `XAUUSD=X`, `PGGE.PA`, `000300.SS` sont en 404,
    donc exclus) ; défauts `EVOLUTION_BENCHMARK_DEFAULTS` = 4 ETFs PEA +
    CAC 40 (or et cryptos non cochés par défaut).
  - **Disponibilité** : un fetch **groupé** `load_history(benchmark_symbols(),
    period)` d'abord (même cache `HISTORY_SECONDS`, réutilisé par les
    courbes) ; une référence n'est proposée que si `has_enough_history()` est
    vrai sur la période ; la sélection est croisée avec les disponibles et
    une référence cochée sans données est listée « Sans historique ».
  - **Note du portefeuille /20** (`score_portfolio()`) : calculée **sur la
    période sélectionnée**, décomposée en 5 critères notés 0–20 dont
    `SCORE_CRITERIA` est la source unique interface + docs. Performance vs
    référence : 10 points + 0,5 point par pp d'avance sur la première
    référence cochée (CAC 40 si aucune), borné 0–20 ; Diversité :
    10×min(1, titres/10) + 10×min(1, domaines/5) ; Risque (fenêtre) : moyenne
    des barèmes volatilité annualisée (écart-type × √252) et drawdown max,
    N/A si moins de 30 points ; Concentration : poids du plus gros titre
    (≤ 5 % → 20, ≥ 30 % → 0) ; Devises : part en euros (100 % → 20,
    ≤ 50 % → 0). Global = moyenne des critères disponibles, N/A exclus et
    expliqués ; les seuils sont les constantes `SCORE_*`. Rendu : table aux
    cellules toutes strings (piège Arrow) + expander d'explication par
    portefeuille.
  - Toutes les courbes sont normalisées à 100 (`_base_100()`) et tracées
    ensemble (`_comparison_chart()`), puis la table `performance_table()` :
    « Variation période (%) » par série et « Écart vs {référence} (pp) » par
    référence cochée (« — » pour la référence elle-même). Les écarts sont des
    **libellés préformatés** (`format_signed`) : une colonne mélangeant str
    et float est illisible en Arrow.
  - **Historique insuffisant** : courbe avec moins de 2 points non nuls
    (`has_enough_history()`) exclue et listée (« Sans historique : … ») ;
    si plus rien n'est exploitable, « N/A » ; les écarts inconnus restent vides.
  - **Note méthodologique** (affichée dans les deux sections) : reconstruction
    quantités actuelles × cours de clôture, base 100 ; les mouvements
    (achats, ventes, liquidités) ne sont pas pris en compte — l'app ne stocke
    aucun journal de transactions (un tel journal serait une phase 2).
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
  `portfolio_view.EVOLUTION_PERIODS`, les cinq crans d'achat de
  `pf.PURCHASE_PROFILE_STOPS`, le catalogue des références de
  `performance.EVOLUTION_BENCHMARKS` et les critères de la note /20 de
  `performance.SCORE_CRITERIA` : ne pas recopier ces valeurs en dur.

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
- Les assets SVG sont dans `assets/` : `pea_radar.svg` (wordmark, radar avec
  une cloche et deux points 🔴/🟢, en bleu nuit et vert émeraude) et
  `pea_radar_icon.svg` (icône d'application : le glyphe radar du wordmark —
  arcs, balayage dégradé bleu → vert, figurine blanche, points 🔴/🟢 —
  **sans** le texte « PEA Radar », sur fond dégradé bleu nuit → vert). Le
  glyphe est recentré dans le carré 128×128 (groupe `translate(0 -9.25)`)
  car le repère du wordmark le laisse bas. L'icône sert de favicon (onglet)
  et de source du `.icns` du bundle (Dock).
- Les fonds (images de la racine du projet, utilisées **telles quelles** —
  aucun traitement ni découpage — et injectées en data URI) :
  - **Accueil** : `reseau-neurones.png` (`branding.HOME_BG_PATH`, position
    « center », texture plexus uniforme) via
    `section_bg.section_background_css(position, image_path=…)` ;
    `cristal-parapente-ia.png` clôt la page, affichée en pleine largeur
    après les boutons raccourcis.
  - **« À propos de l'auteur »** : `cristal-parapente-ia.png`
    (`branding.ABOUT_BG_PATH`), position « bottom right » : l'art est en
    bas à droite, le contenu reste à gauche.
  - **Barre latérale** : `reseau-neurones.png`
    (`branding.SIDEBAR_BG_PATH`) via
    `section_bg.sidebar_background_css()` sur `[data-testid="stSidebar"]`
    (image sombre : le texte de la sidebar reste lisible sans voile).

## Packaging macOS

- `packaging/launcher.py` est le point d'entrée du bundle : le serveur
  Streamlit tourne **in-process** dans un thread dédié (`bootstrap.run`
  bloquant) et la fenêtre pywebview occupe le thread principal, terminé par
  `os._exit(0)`. L'approche subprocess a été abandonnée : le subprocess est
  invisible de l'analyse statique de py2app (rien n'est empaqueté) et aucun
  interpréteur CLI du bundle n'est utilisable.
- Pièges déjà contournés dans le lanceur, à ne pas « réparer » :
  - le locale est forcé à `en_US.UTF-8` en tête de `main()` : l'applet
    py2app restaure le locale d'origine (« C » au lancement Finder) après
    `Py_Initialize`, sinon les ouvertures texte sans encoding (streamlit lit
    les SVG) tombent sur ASCII → `UnicodeDecodeError` ;
  - `bootstrap._set_up_signal_handler` est neutralisé (les signaux ne peuvent
    pas s'installer hors du thread principal, occupé par la fenêtre) ;
  - le flag `"global.developmentMode": False` est requis : dans le bundle,
    `streamlit/` n'est pas sous `site-packages`, donc Streamlit se croirait en
    mode développement et refuserait `server.port` ;
  - `sys.path.insert(0, Resources/lib/python3.9)` prime sur `python39.zip`
    pour que `market_screener` (et ses assets) soient de vrais fichiers du
    disque, accessibles via `Path(__file__)`.
  - l'env `PEA_RADAR_DATA_DIR` est posée en `setdefault` sur
    `~/Library/Application Support/PEA Radar` : les données de l'app sont
    isolées de la version dev (`~/.market_screener`), une installation démarre
    vierge (portefeuille par défaut + univers auto-construit) et les données
    survivent aux ré-installs/mises à jour. `setdefault` : une env externe
    l'emporte (tests / debug).
- `packaging/setup.py` : py2app avec `site_packages: True` + `includes`
  explicites (streamlit, pandas, numpy, yfinance, altair, bs4, lxml, openpyxl,
  xlrd, requests, market_screener) — l'analyse statique ne voit pas les imports
  faits à l'exécution par `app.py`. Icône `.icns` optionnelle via
  `PEA_RADAR_ICON`.
- `scripts/build_dmg.sh` orchestre : pip (py2app, pywebview), icône SVG → icns
  (qlmanage + sips + iconutil), `pip install --force-reinstall .` (l'install
  editable `pip install -e .` n'est pas copiable par py2app ; `--force-reinstall`
  sinon pip saute en silence), py2app, copie réelle de `src/market_screener`
  dans le bundle, images de fond à la place où `branding.PROJECT_ROOT` résout
  (`lib/`), copie du thème dans `Resources/.streamlit/`, `hdiutil create` avec
  lien Applications. L'editable est restauré à la fin.
- Le bundle n'est pas signé : après transfert, clic droit → « Ouvrir » pour
  contourner Gatekeeper. Les clés API se placent dans
  `~/.streamlit/secrets.toml` (lu par le bundle via le dossier global).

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
