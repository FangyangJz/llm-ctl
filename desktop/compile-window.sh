#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
if pkg-config --exists webkit2gtk-4.1; then
    cc -O2 desktop/window.c $(pkg-config --cflags --libs webkit2gtk-4.1) -o build/studio-window
else
    # Ubuntu build without installing development packages system-wide.
    mkdir -p build/gtk-dev
    if [[ ! -f build/gtk-dev/usr/include/glib-2.0/glib.h ]]; then
        (cd build/gtk-dev
         apt download libwebkit2gtk-4.1-dev libjavascriptcoregtk-4.1-dev libgtk-3-dev libglib2.0-dev libatk1.0-dev libpango1.0-dev libcairo2-dev libgdk-pixbuf-2.0-dev libharfbuzz-dev libsoup-3.0-dev libfreetype-dev
         if apt-cache show libgio-2.0-dev >/dev/null 2>&1; then apt download libgio-2.0-dev; fi
         for package in *.deb; do dpkg-deb -x "$package" .; done)
    fi
    cc -O2 desktop/window.c -Ibuild/gtk-dev/usr/lib/x86_64-linux-gnu/glib-2.0/include \
        -Ibuild/gtk-dev/usr/include/{glib-2.0,gtk-3.0,gdk-pixbuf-2.0,atk-1.0,pango-1.0,cairo,harfbuzz,libsoup-3.0,webkitgtk-4.1,freetype2} \
        -l:libwebkit2gtk-4.1.so.0 -l:libgtk-3.so.0 -l:libgio-2.0.so.0 -l:libgobject-2.0.so.0 -l:libglib-2.0.so.0 -o build/studio-window
fi
