#!/usr/bin/env bash
# Gera dist/AutoKeyPixel-linux-x86_64.AppImage e dist/SHA256SUMS a partir do código.
#
# Requer: Python com as dependências (requirements-dev.txt), libxcb-cursor0 instalada
# (o PyInstaller a embute no pacote) e APPIMAGETOOL apontando para o appimagetool.
# O CI baixa uma versão fixa dele; localmente, baixe você mesmo de
# https://github.com/AppImage/appimagetool/releases e exporte APPIMAGETOOL=/caminho.
# Compile na distro mais antiga que quer suportar: a glibc só é compatível para frente.
set -euo pipefail

cd "$(dirname "$0")/../.."
ROOT="$PWD"
APPID="io.github.bsfraga.AutoKeyPixel"
OUT="dist/AutoKeyPixel-linux-x86_64.AppImage"

rm -rf build dist AutoKeyPixel.AppDir
# pynput e python-xlib escolhem o backend por importação dinâmica (pynput.keyboard._xorg etc.),
# que o PyInstaller não enxerga: sem estes flags as hotkeys falham em X11 com
# "No module named 'pynput.keyboard._xorg'".
python -m PyInstaller --noconfirm --clean --windowed --name AutoKeyPixel \
  --collect-submodules pynput --collect-submodules Xlib \
  --hidden-import pynput.keyboard._xorg --hidden-import pynput.mouse._xorg \
  run.py

# o plugin xcb do Qt precisa da libxcb-cursor: confere que entrou no pacote
if ! find dist/AutoKeyPixel -name 'libxcb-cursor.so*' | grep -q .; then
  echo "ERRO: libxcb-cursor não foi embutida no pacote (instale libxcb-cursor0 e refaça)." >&2
  exit 1
fi

# o pacote precisa passar no próprio selftest antes de virar AppImage
dist/AutoKeyPixel/AutoKeyPixel --selftest

if [ -z "${APPIMAGETOOL:-}" ]; then
  echo "Pacote PyInstaller pronto em dist/AutoKeyPixel; defina APPIMAGETOOL para gerar o AppImage." >&2
  exit 0
fi

APPDIR="$ROOT/AutoKeyPixel.AppDir"
mkdir -p "$APPDIR/usr/lib" "$APPDIR/usr/share/applications"
cp -a dist/AutoKeyPixel "$APPDIR/usr/lib/autokeypixel"
install -m 755 packaging/linux/AppRun "$APPDIR/AppRun"
cp "packaging/linux/$APPID.desktop" "$APPDIR/$APPID.desktop"
cp "packaging/linux/$APPID.desktop" "$APPDIR/usr/share/applications/"
python packaging/linux/make_icon.py "$APPDIR/$APPID.png"

# --appimage-extract-and-run: roda sem FUSE (contêineres e CI)
ARCH=x86_64 "$APPIMAGETOOL" --appimage-extract-and-run "$APPDIR" "$OUT"
chmod +x "$OUT"
(cd dist && sha256sum "$(basename "$OUT")" > SHA256SUMS)
echo "Gerado: $OUT"
