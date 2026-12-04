"""Vue « Advanced » : conversation avec l'analyste du portefeuille.

Le modèle ne connaît aucun chiffre par lui-même : tous les nombres sont
fournis par les outils de l'application (``ai_tools``) via la boucle
``llm.run_agent``. La conversation est conservée en session ; la clé et le
modèle se règlent dans la sidebar (« ⚙️ Réglages → 🧠 Analyse IA ») et la clé
n'est jamais affichée.
"""

from __future__ import annotations

import streamlit as st

from market_screener import ai_tools, llm, llm_gemini

CONVERSATION_KEY = "advanced::conversation"
PENDING_KEY = "advanced::pending"

DISCLAIMER = "Indication, pas un conseil en investissement."

SYSTEM_PROMPT = (
    "Tu es l'analyste intégré de PEA Radar, application de gestion de "
    "portefeuille PEA (France). Tu réponds en français, de façon concise et "
    "structurée (petits titres, listes). Tu ne connais aucun chiffre par "
    "toi-même : avant de répondre, tu appelles les outils nécessaires "
    "(portefeuille, note, références, fondamentaux, actualités, univers, "
    "simulation). Tu ne cites jamais de chiffre que les outils n'ont pas "
    "fourni, et tu signales honnêtement les erreurs d'outil sans en tirer de "
    "conclusion. Pour une question d'arbitrage, propose d'abord l'idée puis "
    "simule-la avec l'outil dédié pour donner les valeurs avant/après."
)

WEB_SEARCH_NOTE = (
    " Tu disposes d'une recherche web en direct (Google) : utilise-la pour "
    "le contexte macroéconomique, l'actualité sectorielle et les annonces "
    "récentes. Ne t'en sers jamais pour les chiffres du portefeuille : ceux-"
    "ci viennent exclusivement des outils internes. Résume brièvement ce que "
    "le web t'a apporté ; les sources seront listées automatiquement."
)

STARTERS: tuple[tuple[str, str], ...] = (
    (
        "🩺 État de santé",
        "Fais-moi un bilan de santé de mon portefeuille : note /20, "
        "concentrations, diversification et devises, avec trois "
        "recommandations concrètes.",
    ),
    (
        "📈 Comparaison aux références",
        "Compare la performance de mon portefeuille sur 1 an et 5 ans au "
        "CAC 40, au S&P 500, au MSCI World, à l'or et au Bitcoin, puis "
        "explique les écarts.",
    ),
    (
        "⚖️ Concentrations et risques",
        "Identifie les risques de mon portefeuille (concentration par titre, "
        "par secteur et par devise) et propose des arbitrages pour les "
        "réduire.",
    ),
    (
        "💡 Idées d'arbitrage",
        "Propose deux ou trois arbitrages concrets (ventes et achats) pour "
        "améliorer mon portefeuille, puis simule le plus intéressant avec "
        "les valeurs et notes avant/après.",
    ),
    (
        "📰 Actualités de mes titres",
        "Résume les actualités récentes de mes principales lignes et évalue "
        "leur impact probable sur la valorisation.",
    ),
)


def _sources_block(sources: list[dict[str, str]]) -> str:
    """Bloc « sources web » numéroté, sous la réponse finale."""
    lines = "\n".join(
        f"{index}. [{source['title']}]({source['url']})"
        for index, source in enumerate(sources, start=1)
    )
    return f"🌐 **Sources web :**\n{lines}\n"


def _message_markdown(message: dict[str, str]) -> str:
    """Markdown d'un message conservé (sources web si présentes)."""
    text = message["text"]
    sources = message.get("sources") or []
    if message["role"] == "model" and sources:
        text = f"{text}\n\n{_sources_block(sources)}"
    return text


def _conversation() -> list[dict[str, str]]:
    """Conversation de la session (liste de ``{"role", "text"}``)."""
    conversation = st.session_state.get(CONVERSATION_KEY)
    if not isinstance(conversation, list):
        conversation = []
        st.session_state[CONVERSATION_KEY] = conversation
    return conversation


# --- Page -------------------------------------------------------------------------


def render_advanced_page() -> None:
    """Section « 🧠 Advanced » : setup si non configurée, sinon le chat."""
    st.subheader("🧠 Advanced — analyse du portefeuille")
    if not llm.is_configured():
        _render_setup()
        return
    if _conversation() and st.button("🧹 Nouveau chat", key="advanced::reset"):
        st.session_state[CONVERSATION_KEY] = []
        st.rerun()
    _render_chat()


def _render_setup() -> None:
    """Écran d'accueil : comment activer l'analyse IA."""
    st.info(
        "Activez l'analyse IA : une clé d'API **Gemini** gratuite (free tier) "
        "suffit. Elle se saisit dans la barre latérale, **⚙️ Réglages → "
        "🧠 Analyse IA** (modèle, clé et test de connexion). La clé reste "
        "stockée localement et n'est jamais affichée."
    )
    st.caption(
        "L'assistant n'invente aucun chiffre : il s'appuie sur les outils de "
        "l'application (portefeuille, note /20, références de marché, "
        "fondamentaux, actualités, univers PEA, simulation d'arbitrage) et "
        "sur une recherche web pour le contexte. " + DISCLAIMER
    )


# --- Chat -------------------------------------------------------------------------


def _render_chat() -> None:
    conversation = _conversation()
    for message in conversation:
        with st.chat_message("user" if message["role"] == "user" else "assistant"):
            st.markdown(_message_markdown(message))
    if not conversation:
        _render_starters()
    pending = st.session_state.pop(PENDING_KEY, None)
    if not pending:
        pending = st.chat_input(
            "Posez une question sur votre portefeuille…", key="advanced::input"
        )
    if pending and str(pending).strip():
        pending = str(pending).strip()
        conversation.append({"role": "user", "text": pending})
        with st.chat_message("user"):
            st.markdown(pending)
        answer = _run_agent_and_render(conversation)
        if answer:
            final_text, sources = answer
            message: dict[str, str] = {"role": "model", "text": final_text}
            if sources:
                message["sources"] = sources
            conversation.append(message)
        st.session_state[CONVERSATION_KEY] = conversation


def _render_starters() -> None:
    """Boutons de départ (en colonnes : ``st.pills`` n'est pas stable)."""
    st.caption("Pour démarrer :")
    for row in (STARTERS[:3], STARTERS[3:]):
        columns = st.columns(3)
        for column, (label, prompt) in zip(columns, row):
            with column:
                if st.button(label, key=f"advanced::starter::{label}", width="stretch"):
                    st.session_state[PENDING_KEY] = prompt
                    st.rerun()


def _run_agent_and_render(
    conversation: list[dict[str, str]],
) -> tuple[str, list[dict[str, str]]] | None:
    """Lance l'analyste ; affiche les marqueurs d'outils puis la réponse.

    Rend ``(texte_final, sources_web)`` ou ``None`` en cas d'erreur.
    """
    history = [
        {"role": message["role"], "parts": [{"text": message["text"]}]}
        for message in conversation
    ]
    web_search = llm.web_search_enabled()
    client = llm_gemini.GeminiClient(
        llm.api_key() or "", llm.model(), web_search=web_search
    )
    tool_lines: list[str] = []
    buffer: list[str] = []
    sources: list[dict[str, str]] = []
    final_text = ""
    with st.chat_message("assistant"):
        slot = st.empty()
        slot.markdown("…")

        def _render() -> None:
            slot.markdown("".join(tool_lines + buffer) or "…")

        try:
            for event in llm.run_agent(
                system=SYSTEM_PROMPT + (WEB_SEARCH_NOTE if web_search else ""),
                history=history,
                tools=ai_tools.declarations(),
                executor=ai_tools.run_tool,
                client=client,
            ):
                if event.kind == "text":
                    buffer.append(event.text)
                    _render()
                elif event.kind == "tool_call":
                    label = ai_tools.tool_label(event.name, event.arguments)
                    tool_lines.append(f"> 🔧 {label}\n\n")
                    _render()
                elif event.kind == "sources":
                    sources = list(event.result.get("sources") or [])
                elif event.kind == "done":
                    final_text = event.text or "".join(buffer)
        except llm.LLMError as exc:
            if tool_lines:
                slot.markdown("".join(tool_lines))
            slot.error(str(exc))
            return None
        except Exception as exc:  # erreur inattendue : on ne casse pas la session
            slot.error(
                "Erreur inattendue de l'analyste "
                f"({exc.__class__.__name__}). Réessayez."
            )
            return None
    final = "".join(tool_lines) + final_text
    if sources:
        final = f"{final}\n\n{_sources_block(sources)}"
    slot.markdown(f"{final}\n\n_{DISCLAIMER}_")
    if client.search_degraded:
        slot.caption(
            "🌐 Recherche web indisponible pour ce modèle : réponse fondée "
            "sur les données de l'application."
        )
    return final_text, sources


# --- Réglages ---------------------------------------------------------------------


def render_llm_settings() -> None:
    """Section « 🧠 Analyse IA » des réglages : modèle et clé (jamais affichée)."""
    with st.expander("🧠 Analyse IA (Gemini)"):
        st.caption(
            "L'analyse IA (section « Advanced ») utilise le free tier gratuit "
            "de Gemini. La clé est stockée localement dans l'état de "
            "l'application et n'est jamais affichée."
        )
        options = tuple(model_id for model_id, _ in llm.MODELS)
        labels = dict(llm.MODELS)
        current = llm.model()
        index = options.index(current) if current in options else 0
        model_id = st.selectbox(
            "Modèle",
            options,
            index=index,
            format_func=labels.get,
            key="llm::model",
        )
        key = st.text_input(
            "Clé d'API Gemini",
            type="password",
            placeholder="AIza… (laissez vide pour conserver la clé actuelle)",
            key="llm::key",
        )
        web_search = st.checkbox(
            "🌐 Recherche web en direct (contexte macro et actualité)",
            value=llm.web_search_enabled(),
            help=(
                "L'analyste peut consulter le web (Google) pour le contexte "
                "macroéconomique et l'actualité. N'affecte que la section "
                "« Advanced » ; désactivé si le modèle ne la supporte pas."
            ),
            key="llm::web_search",
        )
        column_save, column_test, column_remove = st.columns(3)
        with column_save:
            if st.button("💾 Enregistrer", key="llm::save", width="stretch"):
                llm.set_model(model_id)
                llm.set_web_search(web_search)
                if key.strip():
                    llm.set_api_key(key)
                st.rerun()
        with column_test:
            if st.button(
                "🧪 Tester",
                key="llm::test",
                width="stretch",
                disabled=not llm.is_configured() and not key.strip(),
            ):
                probe_key = key.strip() or llm.api_key()
                if not probe_key:
                    st.warning("Saisissez ou enregistrez d'abord une clé.")
                else:
                    try:
                        st.success(llm_gemini.ping(probe_key, model_id))
                    except llm.LLMError as exc:
                        st.error(str(exc))
        with column_remove:
            if st.button(
                "🗑️ Retirer",
                key="llm::remove",
                width="stretch",
                disabled=not llm.is_configured(),
            ):
                llm.remove_api_key()
                st.rerun()
