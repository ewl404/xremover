# -*- mode: python ; coding: utf-8 -*-
# PyInstaller spec do Xremover para macOS (gera Xremover.app).
# Use pelo script:  ./IOS/build_mac.sh
#
# Variáveis de ambiente (definidas pelo build_mac.sh):
#   XREMOVER_FFMPEG_DIR   pasta com os binários ffmpeg/ffprobe a embutir no .app (opcional)
#   XREMOVER_ICNS         caminho do ícone .icns (opcional)
#   XREMOVER_CODESIGN_ID  identidade "Developer ID Application: ..." (opcional; sem ela = ad-hoc)
import os
import sys
from pathlib import Path

HERE = Path(SPECPATH)          # .../IOS
ROOT = HERE.parent             # raiz do projeto
sys.path.insert(0, str(ROOT))
from xremover import APP_SHORT_NAME, APP_VERSION  # noqa: E402

binaries = []
ffmpeg_dir = os.environ.get("XREMOVER_FFMPEG_DIR")
if ffmpeg_dir:
    for tool in ("ffmpeg", "ffprobe"):
        path = Path(ffmpeg_dir) / tool
        if not path.is_file():
            raise SystemExit(f"Binário não encontrado: {path}")
        binaries.append((str(path), "."))   # vai para Contents/Frameworks (= sys._MEIPASS)

icns = os.environ.get("XREMOVER_ICNS") or None
codesign_id = os.environ.get("XREMOVER_CODESIGN_ID") or None
entitlements = str(HERE / "entitlements.plist") if codesign_id else None

a = Analysis(
    [str(ROOT / "xremover" / "__main__.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=[(str(ROOT / "xremover" / "assets"), "xremover/assets")],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.Qt3DCore",
        "PySide6.QtQuick", "PySide6.QtQml", "PySide6.QtMultimedia", "PySide6.QtCharts",
        "PySide6.QtPdf", "tkinter",
    ],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=APP_SHORT_NAME,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,                 # UPX quebra a assinatura no macOS
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,      # arquivos soltos no ícone chegam via QFileOpenEvent
    target_arch=None,          # arquitetura da máquina que compila (arm64 ou x86_64)
    codesign_identity=codesign_id,
    entitlements_file=entitlements,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name=APP_SHORT_NAME,
)
app = BUNDLE(
    coll,
    name=f"{APP_SHORT_NAME}.app",
    icon=icns,
    bundle_identifier="com.for404.xremover",
    version=APP_VERSION,
    info_plist={
        "CFBundleName": APP_SHORT_NAME,
        "CFBundleDisplayName": APP_SHORT_NAME,
        "CFBundleShortVersionString": APP_VERSION,
        "CFBundleVersion": APP_VERSION,
        "LSMinimumSystemVersion": "13.0",   # Qt 6 recente (PySide6 6.9+) exige macOS 13 Ventura
        "LSApplicationCategoryType": "public.app-category.video",
        "NSHighResolutionCapable": True,
        "NSRequiresAquaSystemAppearance": False,
        "NSHumanReadableCopyright": "© forever404.exe",
        # Permite soltar vídeos/imagens/pastas no ícone do Dock e usar "Abrir com".
        # "Alternate" = nunca vira o app padrão desses arquivos.
        "CFBundleDocumentTypes": [
            {
                "CFBundleTypeName": "Vídeos e imagens",
                "CFBundleTypeRole": "Viewer",
                "LSHandlerRank": "Alternate",
                "LSItemContentTypes": ["public.movie", "public.image"],
            },
            {
                "CFBundleTypeName": "Pasta",
                "CFBundleTypeRole": "Viewer",
                "LSHandlerRank": "Alternate",
                "LSItemContentTypes": ["public.folder"],
            },
        ],
        # Textos mostrados quando o macOS pede permissão para acessar estas pastas.
        "NSDesktopFolderUsageDescription": "O Xremover precisa ler e salvar os arquivos que você escolher.",
        "NSDocumentsFolderUsageDescription": "O Xremover precisa ler e salvar os arquivos que você escolher.",
        "NSDownloadsFolderUsageDescription": "O Xremover precisa ler e salvar os arquivos que você escolher.",
        "NSRemovableVolumesUsageDescription": "O Xremover precisa ler e salvar arquivos em discos externos.",
        "NSNetworkVolumesUsageDescription": "O Xremover precisa ler e salvar arquivos em pastas de rede.",
    },
)
