#!/bin/bash
# 一键重建 AppImage：修改 sglang_ctl.py 后跑这个脚本即可
# 产物: ~/Applications/SGLang-ctl-x86_64.AppImage
set -euo pipefail
cd "$(dirname "$0")"

# 打包工具兜底:新克隆的机器自动下载(build/ 不入 git)
TOOL="build/appimagetool-x86_64.AppImage"
if [ ! -x "$TOOL" ]; then
  echo "[0/3] 下载 appimagetool…"
  mkdir -p build
  curl -fL --retry 3 -o "$TOOL" \
    https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-x86_64.AppImage
  chmod +x "$TOOL"
fi

echo "[1/3] PyInstaller 打包单文件二进制…"
python3 -m PyInstaller --onefile --windowed --name sglang-ctl --clean --noconfirm sglang_ctl.py

echo "[2/3] 组装 AppDir…"
rm -rf build/AppDir
mkdir -p build/AppDir/usr/bin
cp dist/sglang-ctl build/AppDir/usr/bin/
cp "$HOME/.local/share/icons/hicolor/scalable/apps/sglang-ctl.svg" build/AppDir/
cp "$HOME/.local/share/applications/sglang-ctl.desktop" build/AppDir/sglang-ctl.desktop
sed -i 's|^Exec=.*|Exec=sglang-ctl|' build/AppDir/sglang-ctl.desktop
cat > build/AppDir/AppRun << 'EOF'
#!/bin/sh
HERE="$(dirname "$(readlink -f "$0")")"
exec "$HERE/usr/bin/sglang-ctl" "$@"
EOF
chmod +x build/AppDir/AppRun

echo "[3/3] 生成 AppImage…"
ARCH=x86_64 APPIMAGE_EXTRACT_AND_RUN=1 ./build/appimagetool-x86_64.AppImage \
  build/AppDir "$HOME/Applications/SGLang-ctl-x86_64.AppImage.new"
mv -f "$HOME/Applications/SGLang-ctl-x86_64.AppImage.new" "$HOME/Applications/SGLang-ctl-x86_64.AppImage"

echo "完成: ~/Applications/SGLang-ctl-x86_64.AppImage"
