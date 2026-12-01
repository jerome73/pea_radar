"""Vue « 🌍 Univers PEA » : titres éligibles, périmètre et actualisation.

Le périmètre (indices activés + liste curée) est persisté dans la base
d'état et pilote la page « Idées PEA ». La base elle-même est construite
par le pipeline :mod:`market_screener.universe_pipeline`, relançable ici
après confirmation explicite.
"""

from __future__ import annotations

import pandas as pd
import streamlit as st

from market_screener import universe, universe_build, universe_pipeline
from market_screener.pea import EEA_COUNTRIES, THEMES
from market_screener.refresh import refresh_all

OPEN_KEY = "universe-refresh-open"
CONFIRM_KEY = "universe-refresh-confirm"
CANCEL_KEY = "universe-refresh-cancel"
REFRESH_REQUESTED_KEY = "universe-refresh-requested"
LAST_RUN_KEY = "universe-last-run"
PRESET_KEY = "universe-preset"
PRESET_PENDING_KEY = "universe-preset-pending"
CHECK_PREFIX = "universe-check::"
CHECKS_SEEDED_FOR = "universe-checks-seeded-for"
APPLY_KEY = "universe-apply"
BACK_CORE_KEY = "universe-back-core"
ARCHIVED_KEY = "universe-show-archived"

_PRESET_BY_LABEL = {preset["label"]: key for key, preset in universe.PRESETS.items()}
_PRESET_ORDER = ("quick", "baseline", "complete")
_STATUS_ICONS = {"ACTIVE": "✓", "CUSTOM": "⭐", "ARCHIVED": "🗄️"}

_COUNTRY_LABELS = {
    "AT": "Autriche",
    "BE": "Belgique",
    "BG": "Bulgarie",
    "CY": "Chypre",
    "CZ": "Tchéquie",
    "DK": "Danemark",
    "EE": "Estonie",
    "ES": "Espagne",
    "FI": "Finlande",
    "FR": "France",
    "GR": "Grèce",
    "HR": "Croatie",
    "HU": "Hongrie",
    "IE": "Irlande",
    "IS": "Islande",
    "IT": "Italie",
    "LI": "Liechtenstein",
    "LV": "Lettonie",
    "LT": "Lituanie",
    "LU": "Luxembourg",
    "MT": "Malte",
    "NL": "Pays-Bas",
    "NO": "Norvège",
    "PL": "Pologne",
    "PT": "Portugal",
    "RO": "Roumanie",
    "SE": "Suède",
    "SI": "Slovénie",
    "SK": "Slovaquie",
}


def render_universe_page() -> None:
    """Périmètre, table des titres couverts, actualisation, titres CUSTOM."""
    _apply_preset_pending()
    selection = universe.current_selection()

    header, actions = st.columns([3, 2], vertical_alignment="center")
    header.header("🌍 Univers PEA")
    with actions:
        st.write("")
        open_clicked = st.button(
            "🔄 Actualiser l'univers",
            key=OPEN_KEY,
            help=(
                "Relance le pipeline Wikipédia + Yahoo Finance (sources "
                "gratuites, sans clé) : compositions d'index, liquidité et "
                "historique. La base en place n'est remplacée que si le "
                "résultat passe les gardes-fous d'intégrité."
            ),
        )

    if open_clicked:
        _refresh_dialog()

    # Le run se fait en-process, juste après la confirmation du dialog :
    # le flag est consommé une seule fois (garde anti double déclenchement).
    _maybe_run_refresh()
    _render_last_run()
    _render_db_status()

    _render_presets(selection)
    _render_customizer(selection)
    if universe.match_preset(selection) != "baseline":
        st.info(
            "💡 Le préréglage **🇪🇺 Baseline ⭐** (CAC 40 + DAX + IBEX 35 + "
            "FTSE MIB, ~150 valeurs) couvre les grandes valeurs des quatre "
            "premiers marchés européens — un clic pour l'activer."
        )
    _render_coverage(selection)
    _render_latency()
    _render_custom_form()


# --- Actualisation (dialog + run en-process) --------------------------------------


@st.dialog("🔄 Actualiser l'univers ?", width="medium")
def _refresh_dialog() -> None:
    st.write("Relance complète du pipeline, en local :")
    st.caption(
        "• Relit les 12 compositions d'index Wikipédia et le CSV de positions\n"
        "• Vérifie liquidité et historique Yahoo (cache disque 24 h)\n"
        "• Gardes-fous : aucune écriture si l'intégrité du résultat est "
        "insuffisante (la base en place est alors conservée)"
    )
    left, right = st.columns(2)
    left.button(
        "✅ Confirmer",
        key=CONFIRM_KEY,
        on_click=_confirm_refresh,
        type="primary",
    )
    right.button("Annuler", key=CANCEL_KEY, on_click=_cancel_refresh)


def _confirm_refresh() -> None:
    st.session_state[REFRESH_REQUESTED_KEY] = True


def _cancel_refresh() -> None:
    st.session_state[REFRESH_REQUESTED_KEY] = False


def _maybe_run_refresh() -> None:
    if not st.session_state.pop(REFRESH_REQUESTED_KEY, False):
        return
    if universe_build.building():
        st.info(
            "Un build de l'univers est déjà en cours en arrière-plan — "
            "relancez « 🔄 Actualiser l'univers » à sa fin."
        )
        return
    with st.status("🔄 Actualisation de l'univers…", expanded=True) as status:
        result = universe_pipeline.run(force=True, progress=status.write)
    st.session_state[LAST_RUN_KEY] = result
    universe.reset_cache()
    refresh_all()
    st.rerun()


def _render_last_run() -> None:
    result = st.session_state.get(LAST_RUN_KEY)
    if result is None:
        return
    if result.skipped:
        st.info(
            f"Base déjà à jour (dernier run : {result.last_run}) — rien à "
            "refaire avant 24 h."
        )
    elif result.ok:
        st.success(
            f"✅ Actualisation terminée : {result.new_count} nouvelle(s), "
            f"{result.active_count} active(s), {result.archived_count} "
            f"archivée(s), {result.custom_count} custom."
        )
    else:
        st.error(f"Échec de l'actualisation : {result.error}")
    if result.log:
        with st.expander("📜 Journal du run"):
            st.code("\n".join(result.log))
            if result.excluded:
                st.caption(
                    "Exclues : "
                    + " · ".join(
                        f"{name} ({reason})" for name, reason in result.excluded
                    )
                )
            if result.to_review:
                st.caption("À vérifier : " + ", ".join(result.to_review))


def _render_db_status() -> None:
    if universe_build.building():
        st.info(
            "🏗️ L'univers PEA se construit en arrière-plan (première "
            "installation) : quelques minutes de Wikipédia + Yahoo Finance. "
            "La page affichera la base au prochain rendu."
        )
        return
    status = universe.db_status()
    if status is None:
        build_error = universe_build.last_error()
        if build_error is not None:
            st.error(
                "La construction automatique de l'univers a échoué : "
                f"{build_error}. Relancez « 🔄 Actualiser l'univers »."
            )
        st.caption(
            "Base vide : la **liste curée (72 valeurs)** fait office "
            "d'univers. Lancez « 🔄 Actualiser l'univers » pour la construire "
            "depuis Wikipédia + Yahoo Finance."
        )
        return
    st.caption(
        f"Base : {status['active']} active(s) · {status['custom']} custom · "
        f"{status['archived']} archivée(s) — dernier run "
        f"{status['last_run'] or 'inconnu'}."
    )


# --- Préréglages et « faire son marché » -------------------------------------------


def _render_presets(selection: tuple[str, ...]) -> None:
    current = universe.match_preset(selection)
    # « multi » pour rester testable avec AppTest 1.50 (le mode single y
    # casse la reconstruction d'état) ; sémantique « dernier cliqué prime ».
    st.pills(
        "Préréglage",
        [universe.preset_label(key) for key in _PRESET_ORDER],
        selection_mode="multi",
        default=[universe.preset_label(current or "quick")],
        key=PRESET_KEY,
        on_change=_on_preset_change,
        help=(
            "Un clic applique le préréglage (le dernier cliqué prime) ; "
            "l'expander « Faire son marché » permet ensuite d'affiner."
        ),
    )


def _on_preset_change() -> None:
    value = st.session_state.get(PRESET_KEY) or []
    st.session_state[PRESET_PENDING_KEY] = value[-1] if value else None


def _apply_preset_pending() -> None:
    """Applique au rendu le préréglage cliqué depuis les pills (1 run)."""
    label = st.session_state.pop(PRESET_PENDING_KEY, None)
    key = _PRESET_BY_LABEL.get(label) if label is not None else None
    if key is None:
        return
    indices = tuple(universe.PRESETS[key]["indices"])
    universe.save_selection(indices)
    _reseed_checks(indices)
    # Un préréglage à la fois : la pills multi se referme sur le choix.
    st.session_state[PRESET_KEY] = [universe.PRESETS[key]["label"]]


def _reseed_checks(selection: tuple[str, ...]) -> None:
    """(Ré)initialise les cases du périmètre depuis la sélection persistée."""
    for info in universe.INDEX_INFO:
        st.session_state[CHECK_PREFIX + info.key] = info.key in selection
    st.session_state[CHECKS_SEEDED_FOR] = tuple(selection)


def _apply_selection() -> None:
    """Applique les cases cochées (callback, exécuté avant le run)."""
    live = tuple(
        info.key
        for info in universe.INDEX_INFO
        if st.session_state.get(CHECK_PREFIX + info.key)
    )
    universe.save_selection(live)
    _reseed_checks(universe.current_selection())


def _back_to_core() -> None:
    universe.save_selection((universe.CURATED_KEY,))
    _reseed_checks((universe.CURATED_KEY,))


def _render_customizer(selection: tuple[str, ...]) -> None:
    """« ✂️ Faire son marché » : 13 cases, compteur live, appli/Core."""
    if st.session_state.get(CHECKS_SEEDED_FOR) != tuple(selection):
        _reseed_checks(selection)
    expanded = universe.match_preset(selection) is None
    with st.expander("✂️ Faire son marché", expanded=expanded):
        for info in universe.INDEX_INFO:
            if info.recommended:
                marker = "⭐"
            elif info.key == universe.CURATED_KEY:
                marker = "⚡"
            else:
                marker = "➕"
            st.checkbox(
                f"{marker} {info.label}",
                value=info.key in selection,
                key=CHECK_PREFIX + info.key,
            )
            st.caption(info.description)

        live = tuple(
            info.key
            for info in universe.INDEX_INFO
            if st.session_state.get(CHECK_PREFIX + info.key)
        )
        if not live:
            count = universe.universe_count((universe.CURATED_KEY,))
            st.warning(
                "Rien de coché : « Appliquer » retombera sur la liste curée "
                f"({count} valeurs)."
            )
        else:
            count = universe.universe_count(live)
        emoji, latency = universe.latency_estimate(count)
        st.markdown(f"**Compteur :** {count} valeurs · {emoji} {latency}")

        left, right = st.columns(2)
        left.button(
            "💾 Appliquer la sélection",
            key=APPLY_KEY,
            type="primary",
            on_click=_apply_selection,
        )
        right.button(
            "↩️ Revenir au Core",
            key=BACK_CORE_KEY,
            on_click=_back_to_core,
        )


# --- Table des titres couverts -------------------------------------------------------


def _universe_frame(
    selection: tuple[str, ...], include_archived: bool = False
) -> pd.DataFrame:
    """Table « Titres couverts » : miroir de ``effective_universe`` + statuts.

    La liste curée d'abord, puis les lignes de base, dédoublonnées par
    ticker ; les lignes ARCHIVED n'apparaissent que si ``include_archived``.
    """
    candidates = {
        candidate.symbol: candidate
        for candidate in universe.effective_universe(selection)
    }
    rows: dict[str, dict] = {
        symbol: {
            "Nom": candidate.name,
            "Ticker": candidate.symbol,
            "Thème": candidate.theme,
            "Secteur": candidate.sector,
            "Siège": candidate.country,
            "Indices": "",
            "Statut": _STATUS_ICONS["ACTIVE"],
        }
        for symbol, candidate in candidates.items()
    }
    frame = universe.load_universe()
    if frame is not None:
        for row in frame.itertuples(index=False):
            symbol = str(row.ticker_yf)
            status = str(row.status)
            if status == "ARCHIVED":
                if not include_archived:
                    continue
                rows[symbol] = {
                    "Nom": str(row.name),
                    "Ticker": symbol,
                    "Thème": str(row.theme) if row.theme else "",
                    "Secteur": str(row.sector) if row.sector else "",
                    "Siège": str(row.country) if row.country else "",
                    "Indices": str(row.source_index),
                    "Statut": _STATUS_ICONS["ARCHIVED"],
                }
                continue
            if symbol in rows:
                rows[symbol]["Indices"] = str(row.source_index)
                rows[symbol]["Statut"] = _STATUS_ICONS.get(status, "✓")
    return pd.DataFrame(
        [rows[symbol] for symbol in rows],
        columns=["Nom", "Ticker", "Thème", "Secteur", "Siège", "Indices", "Statut"],
    )


def _render_coverage(selection: tuple[str, ...]) -> None:
    count = universe.universe_count(selection)
    st.subheader(f"📋 Titres couverts ({count})")
    include_archived = st.checkbox(
        "🗄️ Afficher les valeurs archivées",
        key=ARCHIVED_KEY,
        value=False,
    )
    frame = _universe_frame(selection, include_archived)
    if frame.empty:
        st.warning("Aucune valeur dans ce périmètre.")
        return
    st.data_editor(frame, hide_index=True, width="stretch", disabled=True)
    counts: dict[str, int] = {}
    for country in frame["Siège"]:
        code = str(country)
        counts[code] = counts.get(code, 0) + 1
    st.caption(
        "Répartition par pays : "
        + " · ".join(f"{code} ×{n}" for code, n in sorted(counts.items()))
    )


# --- Latence -------------------------------------------------------------------------


def _render_latency() -> None:
    with st.expander("⏱️ Latence du classement Idées selon le périmètre"):
        table = pd.DataFrame(
            [
                ("⚡ Démarrage rapide", "~72", "≈ 30 s", "🟢"),
                ("🇪🇺 Baseline ⭐", "~150", "≈ 1–1,5 min", "🟠"),
                ("🌍 Complet", "~600", "≈ 4–6 min", "🔴"),
            ],
            columns=["Périmètre", "Valeurs", "1er calcul", "Coût"],
        )
        st.dataframe(table, hide_index=True, width="stretch")
        st.caption(
            "Seul le 1er calcul est coûteux (historique + fondamentaux par "
            "valeur) : le classement est ensuite en cache 24 h. Touché : "
            "classement Idées et ses dérivés. Non touché : Portefeuille, "
            "Screener, Alertes."
        )


# --- Ajout CUSTOM ---------------------------------------------------------------------


def _render_custom_form() -> None:
    with st.expander("➕ Ajouter un titre (CUSTOM)"):
        st.caption(
            "Un titre CUSTOM est toujours dans l'univers, même hors périmètre "
            "d'indices. Le pipeline ne le modifie jamais."
        )
        with st.form("universe-custom", clear_on_submit=True):
            ticker = st.text_input(
                "Ticker Yahoo *",
                placeholder="Exemple.SA",
                help=(
                    "Format Yahoo Finance : mnémonique + suffixe de place "
                    "(.PA, .DE, .MI…)."
                ),
            )
            name = st.text_input("Nom de la société *", placeholder="Exemple S.A.")
            countries = sorted(
                EEA_COUNTRIES,
                key=lambda code: _COUNTRY_LABELS.get(code, code),
            )
            country = st.selectbox(
                "Siège social *",
                options=countries,
                index=countries.index("FR"),
                format_func=lambda code: f"{code} — {_COUNTRY_LABELS.get(code, code)}",
            )
            sector = st.text_input("Secteur", placeholder="Tech, Santé, Luxe…")
            theme = st.selectbox(
                "Thème",
                options=[t for t in THEMES if t != "Toutes"],
            )
            isin = st.text_input("ISIN", placeholder="FR0000121972")
            submitted = st.form_submit_button("➕ Ajouter à l'univers")
        if submitted:
            if not ticker.strip() or not name.strip():
                st.error("Le ticker et le nom sont obligatoires.")
            else:
                universe.add_custom(
                    ticker=ticker.strip(),
                    name=name,
                    country=country,
                    sector=sector.strip() or None,
                    theme=theme,
                    isin=isin.strip() or None,
                )
                st.rerun()
