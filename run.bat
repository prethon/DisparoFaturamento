@echo off
setlocal enabledelayedexpansion

REM Diretório raiz do projeto (portátil, baseado na localização do script)
set "BASE_DIR=%~dp0"
if "%BASE_DIR:~-1%"=="\" set "BASE_DIR=%BASE_DIR:~0,-1%"
cd /d "%BASE_DIR%"

REM Mantém os navegadores do Playwright dentro da pasta do projeto
set "PLAYWRIGHT_BROWSERS_PATH=%BASE_DIR%\.pw-browsers"
set "VENV_DIR=%BASE_DIR%\.venv"

REM Detecta Python (python ou py -3)
set "PY_CMD="
where python >nul 2>&1
if not errorlevel 1 (
    set "PY_CMD=python"
) else (
    where py >nul 2>&1
    if not errorlevel 1 set "PY_CMD=py -3"
)

if "%PY_CMD%"=="" (
    echo [ERRO] Python 3 nao encontrado no Windows.
    echo Instale em https://www.python.org/downloads/ marcando "Add Python to PATH".
    pause
    exit /b 1
)

REM Cria ambiente virtual local se nao existir
if not exist "%VENV_DIR%\Scripts\python.exe" (
    echo [run.bat] Criando ambiente virtual em %VENV_DIR%...
    %PY_CMD% -m venv "%VENV_DIR%"
    if errorlevel 1 (
        echo [ERRO] Falha ao criar ambiente virtual.
        pause
        exit /b 1
    )
)

call "%VENV_DIR%\Scripts\activate.bat"

REM Instala dependencias caso necessario
python -c "import playwright, yaml, dotenv, pypdf" >nul 2>&1
if errorlevel 1 (
    echo [run.bat] Instalando dependencias de requirements.txt...
    python -m pip install --upgrade pip
    pip install -r "%BASE_DIR%\requirements.txt"
    if errorlevel 1 (
        echo [ERRO] Falha ao instalar dependencias.
        pause
        exit /b 1
    )
)

REM Garante que o Chromium compativel com o Playwright atual esteja instalado
if not exist "%PLAYWRIGHT_BROWSERS_PATH%" mkdir "%PLAYWRIGHT_BROWSERS_PATH%"
python -c "import os, sys; from playwright.sync_api import sync_playwright; p = sync_playwright().start(); exe = p.chromium.executable_path; p.stop(); sys.exit(0 if os.path.exists(exe) else 1)" >nul 2>&1
if errorlevel 1 (
    echo [run.bat] Baixando Chromium do Playwright em %PLAYWRIGHT_BROWSERS_PATH%...
    python -m playwright install chromium
    if errorlevel 1 (
        echo [ERRO] Falha ao baixar o navegador Chromium.
        pause
        exit /b 1
    )
)

REM Executa o orquestrador repassando todos os argumentos recebidos
python "%BASE_DIR%\main.py" %*
exit /b %ERRORLEVEL%
