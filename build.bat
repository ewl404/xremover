@echo off
setlocal
rem Gera dist\Xremover\Xremover.exe
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    python -m venv .venv || goto :erro
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt || goto :erro
)
rem Evita incluir DLLs de outros programas encontrados no PATH durante o build.
set "PATH=%SystemRoot%\System32;%SystemRoot%;%SystemRoot%\System32\Wbem;%~dp0.venv\Scripts"
".venv\Scripts\python.exe" -m PyInstaller --noconfirm --clean --windowed ^
    --name Xremover ^
    --icon "xremover\assets\icon.ico" ^
    --add-data "xremover\assets;xremover\assets" ^
    --exclude-module PySide6.QtWebEngineCore ^
    --exclude-module PySide6.QtWebEngineWidgets ^
    --exclude-module PySide6.Qt3DCore ^
    --exclude-module PySide6.QtQuick ^
    --exclude-module PySide6.QtQml ^
    --exclude-module PySide6.QtMultimedia ^
    --exclude-module PySide6.QtCharts ^
    --exclude-module PySide6.QtPdf ^
    --exclude-module tkinter ^
    xremover\__main__.py || goto :erro
echo.
echo Pronto: dist\Xremover\Xremover.exe
exit /b 0

:erro
echo Falha no build.
exit /b 1
