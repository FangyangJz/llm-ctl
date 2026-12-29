#!/bin/bash
# Build the Studio desktop AppImage. Installation is explicit to allow testing first.
set -euo pipefail
cd "$(dirname "$0")"
tool=build/appimagetool-x86_64.AppImage
mkdir -p build dist
if [[ ! -x $tool ]]; then
    curl -fL --retry 3 -o "$tool" https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-x86_64.AppImage
    chmod +x "$tool"
fi
if [[ ${1:-} != --repack ]]; then
    (cd web && npm ci && npm run build)
    if [[ ! -x web/.venv/bin/python ]]; then python3 -m venv web/.venv; fi
    web/.venv/bin/python -m pip install -r web/requirements.txt pyinstaller
    bash desktop/package-backend.sh
fi
bash desktop/compile-window.sh
appdir=build/Studio.AppDir
rm -rf "$appdir"
mkdir -p "$appdir/usr/bin" "$appdir/usr/lib"
cp -a dist/llm-ctl-server "$appdir/usr/lib/"
cp build/studio-window "$appdir/usr/bin/llm-ctl"
cp desktop/{AppRun,llm-ctl.desktop,llm-ctl.svg} "$appdir/"
ARCH=x86_64 APPIMAGE_EXTRACT_AND_RUN=1 "$tool" "$appdir" dist/llm-ctl-x86_64.AppImage
