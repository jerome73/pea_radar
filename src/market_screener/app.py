"""Point d'entrée Streamlit de PEA Radar."""

from __future__ import annotations

from datetime import datetime, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import pandas as pd
import streamlit as st

from market_screener import alerts as alerts_logic
from market_screener import db, portfolio_store, universe_build
from market_screener.about_view import render_about_page
from market_screener.advanced_view import render_advanced_page, render_llm_settings
from market_screener.alerts_view import render_alerts_page
from market_screener.analysis import (
    FAVORABLE,
    UNFAVORABLE,
    VERDICT_INSUFFICIENT,
    VERDICT_INTERESTING,
    VERDICT_NEUTRAL,
    VERDICT_UNATTRACTIVE,
    HorizonAssessment,
    assess,
)
from market_screener.branding import (
    ABOUT_LABEL,
    APP_AUTHOR,
    DOCS_LABEL,
    ICON_PATH,
    LOGO_PATH,
    PAGE_TITLE,
)
from market_screener.cache_policy import (
    FUNDAMENTALS_SECONDS,
    HISTORY_SECONDS,
    NEWS_SECONDS,
    QUOTE_SECONDS,
    SEARCH_SECONDS,
)
from market_screener.data import (
    MAX_NEWS_COUNT,
    FundamentalsUnavailableError,
    HistoryUnavailableError,
    NewsArticle,
    NewsUnavailableError,
    Quote,
    QuoteUnavailableError,
    SearchResult,
    SearchUnavailableError,
    Sourced,
    fetch_fundamentals_sourced,
    fetch_history_sourced,
    fetch_news_sourced,
    fetch_quote_sourced,
    search_tickers_sourced,
)
from market_screener.docs_view import render_docs_page
from market_screener.formatting import format_number, format_price, format_signed
from market_screener.home_view import render_home_page
from market_screener.ideas_view import render_ideas_page
from market_screener.navigation import (
    FOCUS_KEY,
    NAV_KEY,
    SEARCH_KEY,
    VIEW_ABOUT,
    VIEW_ADVANCED,
    VIEW_ALERTS,
    VIEW_DOCS,
    VIEW_FROM_LABEL,
    VIEW_HOME,
    VIEW_IDEAS,
    VIEW_IMPORT,
    VIEW_KEY,
    VIEW_LABELS,
    VIEW_PERFORMANCE,
    VIEW_PORTFOLIO,
    VIEW_SCREENER,
    VIEW_UNIVERSE,
    current_view,
    go_to,
    nav_views,
    open_in_screener,
)
from market_screener.performance_view import render_performance_page
from market_screener.portfolio_view import (
    is_held,
    render_import_page,
    render_portfolio_page,
    render_position_details,
    render_sidebar_summary,
    render_ticker_advice,
)
from market_screener.providers import registry
from market_screener.refresh import (
    refresh_all,
    render_refresh_button,
    render_source,
    sources_line,
)
from market_screener.section_bg import sidebar_background_css
from market_screener.sources_view import render_sources_settings
from market_screener.universe_view import render_universe_page
from market_screener.watchlist import (
    QUERY_PARAM,
    parse_watchlist,
    serialize_watchlist,
    set_followed,
)

DEFAULT_QUERY = "Apple"

QUOTE_REFRESH_SECONDS = QUOTE_SECONDS
ANALYSIS_PERIOD = "1y"  # la tendance MM50/MM200 exige au moins 200 séances

SCORE_ICONS = {FAVORABLE: "➕", UNFAVORABLE: "➖"}

PERIOD_LABELS = {
    "5 j": "5d",
    "1 mois": "1mo",
    "6 mois": "6mo",
    "1 an": "1y",
    "5 ans": "5y",
}
DEFAULT_PERIOD_LABEL = "6 mois"

VERDICT_BADGES = {
    VERDICT_INTERESTING: ("green", "🟢"),
    VERDICT_NEUTRAL: ("orange", "🟡"),
    VERDICT_UNATTRACTIVE: ("red", "🔴"),
    VERDICT_INSUFFICIENT: ("gray", "⚪"),
}


@st.cache_data(ttl=HISTORY_SECONDS)
def load_history(ticker: str, period: str) -> Sourced[pd.DataFrame]:
    """Historique et provenance, mis en cache 6 h (il change peu)."""
    return fetch_history_sourced(ticker, period)


@st.cache_data(ttl=NEWS_SECONDS)
def load_news(ticker: str, count: int) -> Sourced[list[NewsArticle]]:
    """News et provenance, mises en cache 1 h et chargées à la demande.

    Les exceptions ne sont pas mises en cache : une erreur sera retentée.
    """
    return fetch_news_sourced(ticker, count)


@st.cache_data(ttl=FUNDAMENTALS_SECONDS)
def load_fundamentals(ticker: str) -> Sourced[dict[str, float]]:
    """Fondamentaux et provenance, mis en cache 24 h."""
    return fetch_fundamentals_sourced(ticker)


@st.cache_data(ttl=SEARCH_SECONDS)
def load_search(query: str) -> Sourced[list[SearchResult]]:
    """Recherche et provenance, mises en cache 24 h."""
    return search_tickers_sourced(query)


@st.cache_data(ttl=QUOTE_REFRESH_SECONDS)
def load_quote(ticker: str) -> Sourced[Quote | None]:
    """Cours et provenance, mis en cache 60 s."""
    return fetch_quote_sourced(ticker)


# --- Formatage ---------------------------------------------------------------


def search_result_label(result: SearchResult) -> str:
    details = " · ".join(p for p in (result.exchange, result.type_label) if p)
    label = f"{result.name} — {result.symbol}"
    return f"{label} ({details})" if details else label


def market_caption(quote: Quote) -> str:
    """Ligne d'état : marché, heure de dernière cotation (heure locale), délai."""
    parts = []
    if quote.market_state_label:
        parts.append(quote.market_state_label)
    if quote.market_time:
        moment, zone = quote.market_time, "UTC"
        if quote.timezone_name:
            try:
                moment = moment.astimezone(ZoneInfo(quote.timezone_name))
                zone = quote.timezone_name
            except (ZoneInfoNotFoundError, ValueError):
                pass
        parts.append(f"dernière cotation {moment:%d/%m/%Y %H:%M} ({zone})")
    if quote.delay_minutes:
        parts.append(f"données différées de {quote.delay_minutes} min")
    elif quote.delay_minutes == 0:
        parts.append("temps réel")
    return " · ".join(parts)


def watchlist_label(symbol: str, quote: Quote | None) -> str:
    """Libellé Markdown d'un ticker suivi : cours et évolution colorée."""
    if quote is None:
        return f"**{symbol}** · cours indisponible"
    currency = f" {quote.currency}" if quote.currency else ""
    label = f"**{symbol}** · {format_price(quote.price)}{currency}"
    if quote.change_percent is not None:
        colour = "green" if quote.change_percent >= 0 else "red"
        change = format_signed(quote.change_percent * 100, suffix=" %")
        label += f" · :{colour}[{change}]"
    return label


# --- Liste de suivi (persistée dans l'URL) ------------------------------------


def _follow_key(symbol: str) -> str:
    return f"follow::{symbol}"


def get_watchlist() -> list[str]:
    return parse_watchlist(st.query_params.get(QUERY_PARAM))


def save_watchlist(symbols: list[str]) -> None:
    if symbols:
        st.query_params[QUERY_PARAM] = serialize_watchlist(symbols)
    elif QUERY_PARAM in st.query_params:
        del st.query_params[QUERY_PARAM]


def _on_follow_toggle(symbol: str) -> None:
    follow = bool(st.session_state.get(_follow_key(symbol)))
    save_watchlist(set_followed(get_watchlist(), symbol, follow))


def _unfollow(symbol: str) -> None:
    save_watchlist(set_followed(get_watchlist(), symbol, False))
    st.session_state[_follow_key(symbol)] = False


def _open_followed(symbol: str, name: str | None) -> None:
    """Affiche le ticker suivi en pleine page (via le champ de recherche)."""
    open_in_screener(symbol, name)


@st.fragment(run_every=QUOTE_REFRESH_SECONDS)
def render_watchlist() -> None:
    """Tickers suivis (barre latérale), rafraîchis automatiquement."""
    symbols = get_watchlist()
    if not symbols:
        st.caption("Cochez « Suivre » à côté d'une entreprise pour l'ajouter ici.")
        return
    for symbol in symbols:
        try:
            entry = load_quote(symbol)
        except QuoteUnavailableError:
            entry = None
        quote = entry.value if entry else None
        name = quote.name if quote else None
        open_col, remove_col = st.columns([6, 1], vertical_alignment="center")
        opened = open_col.button(
            watchlist_label(symbol, quote),
            key=f"open::{symbol}",
            help=f"Afficher {name or symbol} en pleine page",
            on_click=_open_followed,
            args=(symbol, name),
            width="stretch",
        )
        removed = remove_col.button(
            "✕",
            key=f"unfollow::{symbol}",
            help=f"Ne plus suivre {symbol}",
            on_click=_unfollow,
            args=(symbol,),
            type="tertiary",
        )
        if opened or removed:
            st.rerun()  # rafraîchit toute la page, pas seulement ce fragment


# --- Navigation ---------------------------------------------------------------


def _on_navigate() -> None:
    """Synchronise la vue courante quand le segmented control change."""
    view = VIEW_FROM_LABEL.get(st.session_state.get(NAV_KEY))
    if view:
        st.session_state[VIEW_KEY] = view


def render_navigation() -> None:
    """Navigation principale, toujours visible en haut de la barre latérale."""
    view = current_view()
    views = nav_views()
    # La documentation s'ouvre depuis les réglages : garder une valeur valide.
    label = VIEW_LABELS[view if view in views else VIEW_SCREENER]
    # Synchronise avant l'instanciation du widget (jamais après).
    if st.session_state.get(NAV_KEY) != label:
        st.session_state[NAV_KEY] = label
    st.segmented_control(
        "Navigation",
        [VIEW_LABELS[item] for item in views],
        key=NAV_KEY,
        on_change=_on_navigate,
        label_visibility="collapsed",
        width="stretch",
    )


# --- Alertes ------------------------------------------------------------------


@st.fragment(run_every=30)
def render_alert_flags() -> None:
    """Badges 🔴/🟢 des alertes non lues, absents de la page Alertes."""
    if current_view() == VIEW_ALERTS:
        return
    counts = db.alert_unread_counts()
    if not counts["total"]:
        return
    if counts["negative"]:
        st.badge(f"🔴 {counts['negative']} alerte(s) négative(s)", color="red")
    if counts["positive"]:
        st.badge(f"🟢 {counts['positive']} alerte(s) positive(s)", color="green")
    st.button(
        "🔔 Voir les alertes",
        key="alerts::sidebar-open",
        on_click=go_to,
        args=(VIEW_ALERTS,),
        width="stretch",
    )


def maybe_auto_scan() -> None:
    """Exécute le scan d'un créneau (8 h / 12 h / 16 h) si celui-ci est dû."""
    moment = datetime.now(timezone.utc)
    previous = alerts_logic.last_scan()
    if not alerts_logic.scan_due(moment, previous):
        return
    holdings = portfolio_store.get_default_holdings()
    symbols = sorted({h.symbol for h in holdings if h.symbol})
    if not symbols:
        db.state_set(
            alerts_logic.LAST_SCAN_KEY, moment.astimezone(timezone.utc).isoformat()
        )
        return
    names = {h.symbol: h.name for h in holdings if h.symbol}
    with st.spinner("Recherche d'alertes sur vos titres…"):
        alerts_logic.run_scan(symbols, names=names, previous_scan=previous, now=moment)


# --- Sections ----------------------------------------------------------------


def select_ticker() -> tuple[str, str | None] | None:
    """Recherche par nom ou ticker ; renvoie ``(ticker, nom)`` ou ``None``."""
    st.session_state.setdefault(SEARCH_KEY, DEFAULT_QUERY)
    query = st.text_input(
        "Rechercher une entreprise ou un ticker",
        key=SEARCH_KEY,
        help="Nom, même approximatif (« microsft », « air liquide ») ou ticker "
        "(« MC.PA »). Les actions et ETF les plus proches sont proposés.",
    ).strip()
    if not query:
        st.info("Saisissez un nom d'entreprise ou un ticker.")
        return None

    focus = st.session_state.get(FOCUS_KEY)
    if focus and focus[0] == query.upper():
        # Ticker ouvert depuis la liste de suivi : on l'affiche tel quel.
        return focus

    try:
        search = load_search(query)
        results = search.value
    except SearchUnavailableError:
        st.warning(f"Recherche indisponible : « {query} » est utilisé comme ticker.")
        return query.upper(), None

    if results:
        exact = [i for i, r in enumerate(results) if r.symbol == query.upper()]
        choice = st.selectbox(
            f"{len(results)} résultat(s) — sélectionnez l'entreprise",
            results,
            index=exact[0] if exact else 0,
            format_func=search_result_label,
            key=f"search-results::{query.lower()}",
        )
        return choice.symbol, choice.name

    if " " in query:
        st.warning(f"Aucune entreprise trouvée pour « {query} ».")
        return None
    st.info(f"Aucune entreprise trouvée : « {query.upper()} » est essayé comme ticker.")
    return query.upper(), None


@st.fragment(run_every=QUOTE_REFRESH_SECONDS)
def render_quote(ticker: str) -> None:
    """Cours actuel et évolution du jour, rafraîchis automatiquement."""
    try:
        entry = load_quote(ticker)
    except QuoteUnavailableError:
        st.warning("Cours en direct indisponible pour le moment.")
        return
    quote = entry.value
    if quote is None:
        st.info("Aucun cours disponible pour ce ticker.")
        return

    currency = f" {quote.currency}" if quote.currency else ""
    delta = (
        format_signed(quote.change_percent * 100, suffix=" %")
        if quote.change_percent is not None
        else None
    )
    with st.container(border=True):
        st.metric("Cours actuel", f"{format_price(quote.price)}{currency}", delta=delta)
        details = []
        if quote.previous_close is not None:
            details.append(
                f"Clôture précédente : {format_price(quote.previous_close)}{currency}"
            )
        if quote.extended_label and quote.extended_price is not None:
            gap = quote.extended_price / quote.price - 1
            details.append(
                f"{quote.extended_label} : "
                f"{format_price(quote.extended_price)}{currency} "
                f"({format_signed(gap * 100, suffix=' %')})"
            )
        if details:
            st.caption(" · ".join(details))
        caption = market_caption(quote)
        if caption:
            st.caption(f"{caption} · actualisé toutes les {QUOTE_REFRESH_SECONDS} s")
        render_source(entry)


def verdict_badge(assessment: HorizonAssessment) -> tuple[str, str]:
    """Couleur et icône du badge d'un verdict d'horizon."""
    return VERDICT_BADGES.get(assessment.verdict, ("gray", "⚪"))


def _signals_table(assessment: HorizonAssessment) -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "Critère": s.criterion,
                "Valeur": s.value,
                "Note": SCORE_ICONS.get(s.score, "＝"),
                "Lecture": s.comment,
            }
            for s in assessment.signals
        ]
    )


def render_assessment_card(assessment: HorizonAssessment) -> None:
    """Carte d'un horizon : verdict, score et signaux marquants."""
    colour, icon = verdict_badge(assessment)
    horizon, _, detail = assessment.horizon.partition(" (")
    with st.container(border=True):
        st.markdown(f"#### {horizon}")
        if detail:
            st.caption(detail.rstrip(")"))
        st.badge(f"{icon} {assessment.verdict}", color=colour)
        if assessment.score is not None:
            st.progress(
                (assessment.score + 1) / 2,
                text=f"Score {format_number(assessment.score, 2)}",
            )
        pros = [s.phrase for s in assessment.signals if s.score == FAVORABLE][:2]
        cons = [s.phrase for s in assessment.signals if s.score == UNFAVORABLE][:2]
        for phrase in pros:
            st.markdown(f":green[✔] {phrase}")
        for phrase in cons:
            st.markdown(f":red[✘] {phrase}")
        if not pros and not cons:
            st.caption("Aucun signal marqué : indicateurs neutres.")
        with st.expander("Détail des critères"):
            if assessment.signals:
                st.dataframe(_signals_table(assessment), hide_index=True)
            if assessment.missing:
                st.caption("Non disponible : " + ", ".join(assessment.missing) + ".")


def render_analysis(ticker: str) -> None:
    """Cartes d'intérêt par horizon ; ne bloque jamais le reste de la page."""
    try:
        history_entry = load_history(ticker, ANALYSIS_PERIOD)
    except HistoryUnavailableError:
        st.warning(
            "Historique indisponible pour le moment : impossible de calculer "
            "les verdicts. Le reste de la fiche reste utilisable."
        )
        return
    history = history_entry.value
    if history.empty or "Close" not in history:
        st.info("Historique insuffisant pour l'analyse.")
        return
    try:
        fundamentals_entry = load_fundamentals(ticker)
        fundamentals = fundamentals_entry.value
    except FundamentalsUnavailableError:
        fundamentals_entry = None
        fundamentals = {}
        st.warning(
            "Données fondamentales indisponibles pour le moment : "
            "seuls les critères techniques sont évalués."
        )

    assessments = assess(history["Close"], fundamentals)
    columns = st.columns(len(assessments))
    for column, assessment in zip(columns, assessments):
        with column:
            render_assessment_card(assessment)

    with st.expander("Méthode de calcul"):
        st.markdown(
            "Chaque critère vaut **+1** (favorable), **0** (neutre) ou **−1** "
            "(défavorable) ; le score est leur moyenne. **≥ 0,25** : intéressante, "
            "**≤ −0,25** : peu intéressante, sinon neutre. Une donnée manquante "
            "est ignorée, jamais pénalisée.\n\n"
            "- **Court terme** : indicateurs techniques uniquement (RSI, position "
            "vs moyenne mobile 20 j, performance 1 mois, volatilité).\n"
            "- **Moyen terme** : tendance MM50/MM200, performance 3 mois, objectif "
            "et consensus des analystes, croissance des bénéfices.\n"
            "- **Long terme** : ROE, marge nette, dette/fonds propres, ratio de "
            "liquidité, free cash flow, croissance du CA, PER prévisionnel."
        )
    line = sources_line(history=history_entry, fundamentals=fundamentals_entry)
    if line:
        st.caption(line)
    st.caption(
        "Indicateur automatique fondé sur des règles simples, fourni à titre "
        "informatif : ce n'est pas un conseil en investissement. Les seuils sont "
        "génériques et peu adaptés à certains secteurs (banques, assurances, "
        "foncières) ou aux ETF."
    )


def _escape_markdown(text: str) -> str:
    for char in ("\\", "[", "]", "*", "_", "`"):
        text = text.replace(char, "\\" + char)
    return text


def render_article(article: NewsArticle) -> None:
    """Affiche un article : vignette, titre cliquable, source, date, résumé."""
    with st.container(border=True):
        if article.thumbnail_url:
            image_col, text_col = st.columns([1, 5])
            image_col.image(article.thumbnail_url, width=160)
        else:
            text_col = st.container()

        title = _escape_markdown(article.title)
        text_col.markdown(f"**[{title}]({article.url})**" if article.url else title)

        meta = [part for part in (article.publisher,) if part]
        if article.published_at:
            meta.append(article.published_at.strftime("%d/%m/%Y %H:%M UTC"))
        if meta:
            text_col.caption(" · ".join(meta))
        if article.summary:
            text_col.write(article.summary)


def render_news(ticker: str, count: int, columns: int = 2) -> None:
    """Grille d'articles ; ne bloque jamais le reste de la page en cas d'erreur."""
    try:
        entry = load_news(ticker, count)
        articles = entry.value
    except NewsUnavailableError:
        st.warning(
            "News indisponibles pour le moment : aucune source ne répond. "
            "Réessayez dans quelques minutes."
        )
        return
    if not articles:
        st.info("Aucune news récente pour ce ticker.")
        return
    render_source(entry)
    grid = st.columns(columns)
    for index, article in enumerate(articles):
        with grid[index % columns]:
            render_article(article)


def render_news_tab(ticker: str) -> None:
    """Onglet actualités : chargement à la demande, puis grille de cartes."""
    key = f"news::{ticker}"
    count = st.session_state.get("news-count", 10)
    if not st.session_state.get(key):
        st.caption(
            "Les actualités sont chargées à la demande pour éviter un appel "
            "réseau à chaque ouverture de fiche."
        )
        if st.button("📰 Charger les actualités", type="primary"):
            st.session_state[key] = True
            st.rerun()
        return
    if st.button("🔄 Actualiser", type="tertiary"):
        refresh_all()
        st.rerun()
    render_news(ticker, count)


def render_screener_page() -> None:
    """Recherche, fiche du titre et onglets d'analyse."""
    selection = select_ticker()
    if selection is None:
        return
    ticker, name = selection

    title_col, refresh_col, follow_col = st.columns(
        [4, 2, 1], vertical_alignment="center"
    )
    title_col.title(f"{name} ({ticker})" if name else ticker)
    with refresh_col:
        render_refresh_button(f"refresh::{ticker}")
    follow_key = _follow_key(ticker)
    if follow_key not in st.session_state:
        st.session_state[follow_key] = ticker in get_watchlist()
    follow_col.checkbox(
        "Suivre",
        key=follow_key,
        on_change=_on_follow_toggle,
        args=(ticker,),
        help=(
            "Ajoute ce ticker à la liste de suivi manuelle. Les titres du "
            "portefeuille sont déjà listés dans la barre latérale."
        ),
    )

    if is_held(ticker):
        quote_col, advice_col = st.columns([3, 2], gap="medium")
        with quote_col:
            render_quote(ticker)
        with advice_col:
            render_ticker_advice(ticker)
    else:
        render_quote(ticker)

    overview, analysis, news, position = st.tabs(
        ["Vue d'ensemble", "Analyse", "Actualités", "Portefeuille"]
    )
    with overview:
        label = st.segmented_control(
            "Période",
            list(PERIOD_LABELS),
            default=DEFAULT_PERIOD_LABEL,
            key=f"period::{ticker}",
            label_visibility="collapsed",
        )
        period = PERIOD_LABELS.get(label or DEFAULT_PERIOD_LABEL, "1mo")
        try:
            entry = load_history(ticker, period)
        except HistoryUnavailableError:
            st.warning("Historique indisponible pour le moment. Réessayez plus tard.")
            entry = None
        history = entry.value if entry else None
        if history is None or history.empty:
            st.warning(f"Aucune donnée pour « {ticker} ».")
        else:
            st.area_chart(history["Close"], height=320)
            with st.popover("📄 Données"):
                st.dataframe(history.tail(10), width="stretch")
            render_source(entry)
            st.caption(
                f"{len(history)} séances · cours de clôture, souvent différés "
                "de 15 min."
            )
    with analysis:
        render_analysis(ticker)
    with news:
        render_news_tab(ticker)
    with position:
        render_position_details(ticker)


def main() -> None:
    """Construit l'interface utilisateur."""
    st.set_page_config(page_title=PAGE_TITLE, page_icon=str(ICON_PATH), layout="wide")
    portfolio_store.ensure_portfolios()
    configure_sources()
    maybe_auto_scan()
    # 1re installation (univers absent) : build automatique en arrière-plan.
    universe_build.maybe_start_build()

    sidebar_css = sidebar_background_css()
    if sidebar_css is not None:
        st.markdown(sidebar_css, unsafe_allow_html=True)

    with st.sidebar:
        st.image(str(LOGO_PATH), width="stretch")
        st.caption(f"par {APP_AUTHOR}")
        st.button(
            ABOUT_LABEL,
            key="open::about",
            on_click=go_to,
            args=(VIEW_ABOUT,),
            width="stretch",
        )
        render_navigation()
        render_alert_flags()
        st.divider()
        st.markdown("#### 💼 Portefeuille")
        render_sidebar_summary()
        st.divider()
        st.markdown("#### ⭐ Suivis")
        render_watchlist()
        st.divider()
        with st.popover("⚙️ Réglages", width="stretch"):
            st.slider(
                "Nombre d'actualités",
                min_value=1,
                max_value=MAX_NEWS_COUNT,
                value=10,
                key="news-count",
            )
            st.button(
                DOCS_LABEL,
                key="open::docs",
                on_click=go_to,
                args=(VIEW_DOCS,),
                width="stretch",
            )
            render_sources_settings()
            render_llm_settings()

    view = current_view()
    if view == VIEW_HOME:
        render_home_page()
        return
    if view == VIEW_PORTFOLIO:
        render_portfolio_page()
        return
    if view == VIEW_PERFORMANCE:
        render_performance_page()
        return
    if view == VIEW_IMPORT:
        render_import_page()
        return
    if view == VIEW_IDEAS:
        render_ideas_page()
        return
    if view == VIEW_ALERTS:
        render_alerts_page()
        return
    if view == VIEW_UNIVERSE:
        render_universe_page()
        return
    if view == VIEW_ADVANCED:
        render_advanced_page()
        return
    if view == VIEW_DOCS:
        render_docs_page()
        return
    if view == VIEW_ABOUT:
        render_about_page()
        return
    if view == VIEW_SCREENER:
        render_screener_page()


def configure_sources() -> None:
    """Charge les clés une seule fois par session, sans jamais les afficher."""
    if st.session_state.get("sources-configured"):
        return
    from market_screener.providers import config as provider_config

    registry.configure(provider_config.load_streamlit_secrets())
    st.session_state["sources-configured"] = True


if __name__ == "__main__":
    main()
