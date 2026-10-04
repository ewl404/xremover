#!/usr/bin/env bash
# Gera IOS/dist/Xremover-<versão>-macOS-<arquitetura>.dmg  — precisa rodar num Mac.
#
# Uso (na raiz do projeto ou em qualquer lugar):
#   bash IOS/build_mac.sh                         # build completo, com ffmpeg embutido
#   XREMOVER_NO_FFMPEG=1 bash IOS/build_mac.sh    # sem ffmpeg (usuário instala com Homebrew)
#
# Opcional — assinatura/notarização com conta paga da Apple (remove o aviso do Gatekeeper):
#   XREMOVER_CODESIGN_ID="Developer ID Application: Seu Nome (TEAMID)"
#   APPLE_ID="voce@exemplo.com" APPLE_TEAM_ID="TEAMID" APPLE_APP_PASSWORD="xxxx-xxxx-xxxx-xxxx"
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(dirname "$HERE")"
cd "$ROOT"

step() { printf '\n\033[1;36m==> %s\033[0m\n' "$*"; }
fail() { printf '\n\033[1;31mERRO: %s\033[0m\n' "$*" >&2; exit 1; }

[[ "$(uname -s)" == "Darwin" ]] || fail "Este script precisa rodar no macOS."

ARCH="$(uname -m)"   # arm64 (Apple Silicon) ou x86_64 (Intel)
case "$ARCH" in
  arm64)  FF_ARCH=arm64 ;;
  x86_64) FF_ARCH=amd64 ;;
  *) fail "Arquitetura não suportada: $ARCH" ;;
esac

BUILD="$HERE/build"
DIST="$HERE/dist"
VENDOR="$HERE/vendor/$ARCH"
VENV="$HERE/.venv-$ARCH"
mkdir -p "$BUILD" "$DIST"

# ------------------------------------------------------------------ 1. Python
step "Python + dependências"
PY="${PYTHON:-}"
if [[ -z "$PY" ]]; then
  for c in python3.13 python3.12 python3.11 python3; do
    if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(sys.version_info < (3, 11))'; then
      PY="$c"; break
    fi
  done
fi
[[ -n "$PY" ]] || fail "Python 3.11+ não encontrado. Instale com: brew install python@3.12"

[[ -x "$VENV/bin/python" ]] || "$PY" -m venv "$VENV"
VPY="$VENV/bin/python"
"$VPY" -m pip install --upgrade pip -q
"$VPY" -m pip install -r "$ROOT/requirements.txt" -q
"$VPY" -c 'import sys, PySide6, PyInstaller; print("Python", sys.version.split()[0], "| PySide6", PySide6.__version__, "| PyInstaller", PyInstaller.__version__)'

VERSION="$("$VPY" -c 'from xremover import APP_VERSION; print(APP_VERSION)')"
APP="$DIST/Xremover.app"
DMG="$DIST/Xremover-$VERSION-macOS-$ARCH.dmg"

# ------------------------------------------------------------------ 2. ffmpeg
FFMPEG_DIR=""
if [[ "${XREMOVER_NO_FFMPEG:-0}" != "1" ]]; then
  step "ffmpeg/ffprobe estáticos para $ARCH (ffmpeg.martin-riedl.de)"
  mkdir -p "$VENDOR"
  for tool in ffmpeg ffprobe; do
    if [[ ! -x "$VENDOR/$tool" ]]; then
      url="https://ffmpeg.martin-riedl.de/redirect/latest/macos/$FF_ARCH/release/$tool.zip"
      echo "Baixando $url"
      curl -fL --retry 3 --retry-delay 5 -o "$BUILD/$tool.zip" "$url"
      rm -rf "$BUILD/$tool-unzip" && mkdir -p "$BUILD/$tool-unzip"
      unzip -q -o "$BUILD/$tool.zip" -d "$BUILD/$tool-unzip"
      found="$(find "$BUILD/$tool-unzip" -type f -name "$tool" | sed -n 1p)"
      [[ -n "$found" ]] || fail "$tool não encontrado dentro do zip"
      mv "$found" "$VENDOR/$tool"
      chmod +x "$VENDOR/$tool"
      xattr -c "$VENDOR/$tool" 2>/dev/null || true
    fi
  done
  "$VENDOR/ffmpeg" -hide_banner -version | sed -n 1p
  encoders="$("$VENDOR/ffmpeg" -hide_banner -encoders 2>/dev/null)"
  for enc in libx264 aac libwebp png mjpeg bmp tiff; do
    grep -q " $enc " <<<"$encoders" || fail "o ffmpeg baixado não tem o encoder $enc"
  done
  FFMPEG_DIR="$VENDOR"
else
  echo "(XREMOVER_NO_FFMPEG=1: o app vai procurar o ffmpeg do Homebrew)"
fi

# ------------------------------------------------------------------ 3. ícone
step "Ícone .icns"
SRC_ICON="$ROOT/xremover/assets/icon.png"
ICONSET="$BUILD/Xremover.iconset"
ICNS="$BUILD/Xremover.icns"
rm -rf "$ICONSET" && mkdir -p "$ICONSET"
for s in 16 32 128 256 512; do
  sips -z "$s" "$s" "$SRC_ICON" --out "$ICONSET/icon_${s}x${s}.png" >/dev/null
  d=$((s * 2))
  sips -z "$d" "$d" "$SRC_ICON" --out "$ICONSET/icon_${s}x${s}@2x.png" >/dev/null
done
iconutil -c icns "$ICONSET" -o "$ICNS"

# ------------------------------------------------------------------ 4. .app
step "PyInstaller → Xremover.app"
rm -rf "$APP" "$DIST/Xremover"
XREMOVER_FFMPEG_DIR="$FFMPEG_DIR" XREMOVER_ICNS="$ICNS" \
  "$VPY" -m PyInstaller --noconfirm --clean \
    --distpath "$DIST" --workpath "$BUILD/pyinstaller" \
    "$HERE/Xremover-mac.spec"
rm -rf "$DIST/Xremover"   # pasta intermediária (onedir); só o .app interessa
[[ -d "$APP" ]] || fail "Xremover.app não foi gerado"

# ------------------------------------------------------------------ 5. assinatura
SIGN_ID="${XREMOVER_CODESIGN_ID:--}"
if [[ "$SIGN_ID" == "-" ]]; then
  step "Assinatura ad-hoc (sem conta de desenvolvedor Apple)"
  codesign --force --deep --sign - "$APP"
else
  step "Assinatura com: $SIGN_ID"
  codesign --force --deep --options runtime --timestamp \
    --entitlements "$HERE/entitlements.plist" --sign "$SIGN_ID" "$APP"
fi
codesign --verify --deep --strict "$APP"

# ------------------------------------------------------------------ 6. autoteste
step "Autoteste do app empacotado"
set +e
QT_QPA_PLATFORM=offscreen "$APP/Contents/MacOS/Xremover" --selftest
code=$?
set -e
if [[ $code -ne 0 ]]; then
  if [[ $code -eq 2 && -z "$FFMPEG_DIR" ]]; then
    echo "(ffmpeg não encontrado nesta máquina — esperado no modo sem ffmpeg embutido)"
  else
    fail "o autoteste do Xremover.app falhou (código $code)"
  fi
fi

# ------------------------------------------------------------------ 7. DMG
step "Criando DMG"
STAGE="$BUILD/dmg"
rm -rf "$STAGE" && mkdir -p "$STAGE"
ditto "$APP" "$STAGE/Xremover.app"
ln -s /Applications "$STAGE/Applications"
cp "$HERE/LEIA-ME.txt" "$STAGE/LEIA-ME (como abrir).txt"
rm -f "$DMG"
for i in 1 2 3 4 5; do
  if hdiutil create -volname "Xremover" -srcfolder "$STAGE" -fs HFS+ \
       -format UDZO -imagekey zlib-level=9 -ov "$DMG"; then
    break
  fi
  if [[ $i -eq 5 ]]; then fail "hdiutil não conseguiu criar o DMG"; fi
  echo "hdiutil ocupado, tentando de novo em 5 s…"
  sleep 5
done

if [[ "$SIGN_ID" != "-" ]]; then
  codesign --force --timestamp --sign "$SIGN_ID" "$DMG"
  if [[ -n "${APPLE_ID:-}" && -n "${APPLE_TEAM_ID:-}" && -n "${APPLE_APP_PASSWORD:-}" ]]; then
    step "Notarização na Apple (pode levar alguns minutos)"
    xcrun notarytool submit "$DMG" --apple-id "$APPLE_ID" --team-id "$APPLE_TEAM_ID" \
      --password "$APPLE_APP_PASSWORD" --wait
    xcrun stapler staple "$DMG"
  fi
fi

step "Pronto: $DMG ($(du -h "$DMG" | cut -f1))"
