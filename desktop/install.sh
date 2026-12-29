#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
src=dist/llm-ctl-x86_64.AppImage
target="$HOME/Applications/llm-ctl-x86_64.AppImage"
entry="$HOME/.local/share/applications/llm-ctl.desktop"
test -x "$src"
mkdir -p "$(dirname "$target")" "$(dirname "$entry")"
install -Dm644 desktop/llm-ctl.svg "$HOME/.local/share/icons/hicolor/scalable/apps/llm-ctl.svg"
install -m755 "$src" "$target.new"
mv -f "$target.new" "$target"
sed "s|^Exec=.*|Exec=env APPIMAGE_EXTRACT_AND_RUN=1 \"$target\"|" desktop/llm-ctl.desktop >"$entry.new"
mv -f "$entry.new" "$entry"
if command -v kbuildsycoca6 >/dev/null; then kbuildsycoca6; fi
