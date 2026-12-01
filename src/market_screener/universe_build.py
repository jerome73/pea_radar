"""Construction automatique de l'univers PEA au 1er lancement.

Si ``pea_universe.db`` est absent (première installation de l'application
native, ou checkout dev vierge), le pipeline tourne en arrière-plan pour
que l'app soit complète dès le second lancement. Garde anti double
déclenchement : Streamlit relance le script à chaque interaction, un seul
build par processus.
"""

from __future__ import annotations

import threading

from market_screener import universe_pipeline

_lock = threading.Lock()
_thread: threading.Thread | None = None
_error: str | None = None


def _build() -> None:
    global _error
    try:
        universe_pipeline.run(force=True)
    except Exception as exc:  # best-effort en arrière-plan
        _error = f"{type(exc).__name__}: {exc}"


def maybe_start_build() -> None:
    """Démarre le build en arrière-plan si l'univers n'existe pas."""
    global _thread
    if universe_pipeline.db_path().exists():
        return
    with _lock:
        if _thread is None:
            _error = None
            _thread = threading.Thread(target=_build, daemon=True)
            _thread.start()


def building() -> bool:
    """Le build automatique est-il encore en cours ?"""
    with _lock:
        return _thread is not None and _thread.is_alive()


def last_error() -> str | None:
    """Erreur du dernier build automatique (``None`` si aucun échec)."""
    with _lock:
        return _error


def _reset_for_tests() -> None:
    """Réinitialise l'état module (usage tests uniquement)."""
    global _thread, _error
    with _lock:
        _thread = None
        _error = None
