"""Lanceur macOS de PEA Radar (bundle py2app).

Le serveur Streamlit tourne dans un thread dédié, la fenêtre WebKit native
(pywebview) occupe le thread principal. Fermer la fenêtre termine l'application.
"""

from __future__ import annotations

import locale
import os
import socket
import sys
import threading
import time
import urllib.request
from pathlib import Path

import webview

APP_TITLE = "PEA Radar"


def _resources_dir() -> Path:
    default = Path(sys.executable).parent.parent / "Resources"
    return Path(os.environ.get("RESOURCEPATH", str(default)))


def _app_script() -> Path:
    """Chemin de ``app.py`` (copie réelle, extraite dans le bundle)."""
    return _resources_dir() / "lib" / "python3.9" / "market_screener" / "app.py"


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _serve(script: Path, port: int) -> None:
    """Démarre le serveur Streamlit (appel bloquant, à exécuter dans un thread)."""
    from streamlit import config as st_config
    from streamlit.web import bootstrap

    # Le handler de signaux ne s'installe que dans le thread principal, ici
    # occupé par la fenêtre native : on le désactive dans ce thread.
    bootstrap._set_up_signal_handler = lambda _server: None
    st_config._main_script_path = os.path.abspath(str(script))
    flag_options = {
        "server_port": port,
        "server_address": "127.0.0.1",
        "server_headless": True,
        "browser.gatherUsageStats": False,
        # Dans le bundle, streamlit/ n'est pas sous un chemin « site-packages »
        # : Streamlit se croirait en mode développement et refuserait
        # server.port. On force le mode production (priorité flag = 5).
        "global.developmentMode": False,
    }
    bootstrap.load_config_options(flag_options=flag_options)
    bootstrap.run(str(script), False, [], flag_options)


def _wait_for_server(port: int, timeout: float = 120.0) -> None:
    url = f"http://127.0.0.1:{port}"
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2) as response:
                if response.status < 500:
                    return
        except OSError:
            time.sleep(0.5)
    raise RuntimeError(f"Le serveur Streamlit n'a pas démarré sur {url}.")


def main() -> None:
    # L'applet py2app restaure le locale d'origine (souvent « C » quand l'app
    # est lancée depuis le Finder) juste après Py_Initialize : les ouvertures
    # texte sans encoding explicite (ex. streamlit ouvrant les SVG) tomberaient
    # alors sur le codec ASCII. On force UTF-8 pour tout le processus
    # (thread fenêtre + thread serveur).
    locale.setlocale(locale.LC_ALL, "en_US.UTF-8")
    os.environ.setdefault("LANG", "en_US.UTF-8")
    os.environ.setdefault("LC_ALL", "en_US.UTF-8")

    # Données de l'app isolées de la version web (~/.market_screener) :
    # une installation démarre sur des données vierges, conservées aux
    # ré-installs et mises à jour.
    os.environ.setdefault(
        "PEA_RADAR_DATA_DIR", "~/Library/Application Support/PEA Radar"
    )

    # La copie réelle de ``market_screener`` (lib/python3.9/) doit primer sur
    # la version compilée du zip python39.zip, pour que les assets (logo,
    # fonds) soient des fichiers du disque accessibles par le code.
    sys.path.insert(0, str(_resources_dir() / "lib" / "python3.9"))

    script = _app_script()
    if not script.is_file():
        raise RuntimeError(f"Script introuvable dans le bundle : {script}")
    port = _free_port()
    threading.Thread(target=_serve, args=(script, port), daemon=True).start()
    _wait_for_server(port)
    webview.create_window(APP_TITLE, f"http://127.0.0.1:{port}", width=1440, height=900)
    webview.start()
    os._exit(0)


if __name__ == "__main__":
    main()
