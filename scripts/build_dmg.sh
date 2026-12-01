#!/bin/zsh
# Construit l'application PEA Radar pour macOS : bundle .app (py2app +
# pywebview, Python embarqué) puis .dmg d'installation avec lien Applications.
set -euo pipefail
cd "$(dirname "$0")/.."

PYTHON=$(pwd)/.venv/bin/python
PACKAGING=packaging
DIST=$PACKAGING/dist
APP_NAME="PEA Radar"
OUT=$DIST/$APP_NAME.dmg

# 1. Dépendances de packaging (idempotent)
$PYTHON -m pip install -q py2app pywebview

# 2. Bundle py2app : on installe une copie réelle du paquet (l'install
#    editable n'est pas copiable) et on nettoie les build antérieurs.
$PYTHON -m pip install -q --no-deps --force-reinstall .
rm -rf "$PACKAGING/build" "$DIST"

# 3. Icône .icns depuis le SVG, via les outils système (optionnelle).
#    Générée APRÈS le nettoyage : l'icns vit dans packaging/build, que
#    l'étape 2 vide. S'il n'existe plus au moment du bundle, setup.py
#    retombe silencieusement sur l'icône Python par défaut
#    (PythonApplet.icns) — bug corrigé ici : le Dock montrait Python.
ICON=
ICON_SRC=src/market_screener/assets/pea_radar_icon.svg
if [ -f "$ICON_SRC" ]; then
    mkdir -p "$PACKAGING/build"
    RENDER_DIR=$PACKAGING/build/icon-render
    rm -rf "$RENDER_DIR"; mkdir -p "$RENDER_DIR"
    if qlmanage -t -s 1024 -o "$RENDER_DIR" "$ICON_SRC" >/dev/null 2>&1; then
        SRC_PNG=$(find "$RENDER_DIR" -name '*.png' -print -quit)
        if [ -n "$SRC_PNG" ]; then
            ICONSET=$PACKAGING/build/pea_radar.iconset
            rm -rf "$ICONSET"; mkdir -p "$ICONSET"
            for size in 16 32 128 256 512; do
                sips -z $size $size "$SRC_PNG" --out "$ICONSET/icon_${size}x${size}.png" >/dev/null
                dbl=$((size * 2))
                sips -z $dbl $dbl "$SRC_PNG" --out "$ICONSET/icon_${size}x${size}@2x.png" >/dev/null
            done
            iconutil -c icns "$ICONSET" -o "$PACKAGING/build/pea_radar.icns"
            # Chemin ABSOLU : py2app tourne dans packaging/ (cd), un chemin
            # relatif à la racine du repo rendrait os.path.exists() faux
            # dans setup.py → retomberait sur l'icône Python par défaut.
            ICON=$PWD/$PACKAGING/build/pea_radar.icns
            echo "→ icône : $ICON"
        fi
    else
        echo "→ qlmanage indisponible : bundle sans icône personnalisée"
    fi
    rm -rf "$RENDER_DIR" "$PACKAGING/build/pea_radar.iconset"
fi

# 4. Bundle py2app (lit PEA_RADAR_ICON). Garde-fou dur : si l'icône est
#    annoncée mais absente, échouer plutôt que livrer le défaut Python.
if [ -n "$ICON" ] && [ ! -f "$ICON" ]; then
    echo "❌ icône manquante : $ICON" >&2
    exit 1
fi
( cd "$PACKAGING" && PEA_RADAR_ICON=$ICON $PYTHON setup.py py2app )
$PYTHON -m pip install -q --no-deps --force-reinstall -e .

APP=$DIST/$APP_NAME.app

# 5. Contenu du bundle :
#    - copie réelle du paquet (le zip python39.zip ne contient que des .pyc
#      sans assets ; le code résout ses fichiers via Path(__file__) et a donc
#      besoin de vrais fichiers, prioritaires sur le zip grâce au sys.path du
#      lanceur) ;
#    - images de fond, là où branding.PROJECT_ROOT résout dans le bundle.
APP_PY=$APP/Contents/Resources/lib/python3.9
cp -R src/market_screener "$APP_PY/"
$PYTHON - "$APP_PY/market_screener/branding.py" <<'EOF'
import sys
from pathlib import Path

branding = Path(sys.argv[1])
root = branding.parent.parent.parent
root.mkdir(parents=True, exist_ok=True)
for name in ("cristal-parapente-ia.png", "reseau-neurones.png"):
    (root / name).write_bytes(Path(name).read_bytes())
    print(f"→ {root / name}")
EOF

# 6. Thème Streamlit : le serveur embarqué lit .streamlit/ depuis son cwd
#    (le lanceur le positionne sur Contents/Resources).
mkdir -p "$APP/Contents/Resources/.streamlit"
cp .streamlit/config.toml "$APP/Contents/Resources/.streamlit/config.toml"

# 7. .dmg avec lien Applications (glisser-déposer)
STAGE=$PACKAGING/build/dmg
rm -rf "$STAGE"; mkdir -p "$STAGE"
cp -R "$APP" "$STAGE/"
ln -s /Applications "$STAGE/Applications"
hdiutil create -volname "$APP_NAME" -srcfolder "$STAGE" -ov -format UDZO "$OUT"

echo ""
echo "✅ $OUT"
du -sh "$OUT"
