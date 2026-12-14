@echo off
setlocal EnableExtensions
chcp 65001 >nul
cd /d "%~dp0"
title Macro Quant Terminal FX - FastAPI Launcher

set "PORT=8000"
set "URL=http://127.0.0.1:%PORT%"

echo ========================================================================
echo   MACRO QUANT TERMINAL FX // FASTAPI + CFTC COT 52W + PRE-NY FILTER
echo ========================================================================
echo.

REM 1. Detectar interprete Python disponible
set "PY_CMD="
where py >nul 2>&1
if %ERRORLEVEL%==0 (
    py -3 --version >nul 2>&1
    if %ERRORLEVEL%==0 set "PY_CMD=py -3"
)
if not defined PY_CMD (
    where python >nul 2>&1
    if %ERRORLEVEL%==0 set "PY_CMD=python"
)

if not defined PY_CMD (
    echo [ERROR] No se encontro Python 3 en el sistema.
    echo Instala Python 3.11+ desde https://www.python.org/downloads/ marcando "Add Python to PATH".
    pause
    exit /b 1
)

REM 2. Crear entorno virtual .venv si no existe
if not exist ".venv\Scripts\python.exe" (
    echo [1/4] Creando entorno virtual Python en .venv ...
    %PY_CMD% -m venv .venv
    if errorlevel 1 (
        echo [ERROR] No se pudo crear el entorno virtual .venv.
        pause
        exit /b 1
    )
)

set "VENV_PY=.venv\Scripts\python.exe"

REM 3. Verificar e instalar dependencias si faltan
"%VENV_PY%" -c "import fastapi, uvicorn, pandas, numpy, yfinance, requests" >nul 2>&1
if errorlevel 1 (
    echo [2/4] Instalando dependencias desde requirements.txt ...
    "%VENV_PY%" -m pip install --upgrade pip
    "%VENV_PY%" -m pip install -r requirements.txt
    if errorlevel 1 (
        echo [ERROR] Fallo la instalacion de dependencias. Revisa tu conexion a internet.
        pause
        exit /b 1
    )
) else (
    echo [2/4] Dependencias verificadas en .venv.
)

REM 4. Comprobar si el servidor ya esta corriendo en el puerto 8000
powershell -NoProfile -ExecutionPolicy Bypass -Command "try { $r = Invoke-WebRequest -UseBasicParsing -Uri '%URL%/api/health' -TimeoutSec 2; if ($r.StatusCode -eq 200) { exit 0 } else { exit 1 } } catch { exit 1 }" >nul 2>&1
if %ERRORLEVEL%==0 (
    echo [3/4] El servidor ya estaba activo en %URL%. Abriendo navegador...
    start "" "%URL%"
    exit /b 0
)

REM 5. Lanzar apertura automatica del navegador cuando FastAPI responda HTTP 200
echo [3/4] Preparando apertura automatica en %URL% ...
start "" /b powershell -NoProfile -ExecutionPolicy Bypass -Command "for ($i = 0; $i -lt 40; $i++) { try { $r = Invoke-WebRequest -UseBasicParsing -Uri '%URL%/api/health' -TimeoutSec 1; if ($r.StatusCode -eq 200) { Start-Process '%URL%'; exit 0 } } catch {}; Start-Sleep -Milliseconds 500 }; Start-Process '%URL%'"

REM 6. Iniciar servidor FastAPI con auto-refresh inicial no bloqueante
echo [4/4] Iniciando FastAPI + Uvicorn en %URL% (Ctrl+C para detener)...
echo.
set "MACRO_AUTO_REFRESH=1"
"%VENV_PY%" -m uvicorn server:app --host 127.0.0.1 --port %PORT% --log-level info

if errorlevel 1 (
    echo.
    echo [ERROR] El servidor termino con errores.
    pause
)
endlocal
