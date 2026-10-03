@echo off
rem Abre o Xremover direto do codigo-fonte (sem janela de console).
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
    echo Preparando ambiente pela primeira vez...
    python -m venv .venv || goto :erro
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt || goto :erro
)
start "" ".venv\Scripts\pythonw.exe" -m xremover
exit /b 0

:erro
echo Falha ao preparar o ambiente. Verifique se o Python 3.11+ esta instalado.
pause
exit /b 1
