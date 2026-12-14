@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

set "VENV_PY=%~dp0.venv\Scripts\python.exe"
if not exist "%VENV_PY%" (
    echo Virtual environment .venv not found. Please run RUN_ALL.bat once or create .venv first.
    pause
    exit /b 1
)

set "COLLECTIONS_BACKEND=%~dp0collections\backend"
set "COLLECTIONS_FRONTEND=%~dp0collections\frontend"

rem ---- Start standalone Collections Backend on 127.0.0.1:8020
netstat -ano | findstr /R /C:":8020 .*LISTENING" >nul
if not errorlevel 1 goto :backend_up
echo Starting Collections API (127.0.0.1:8020)...
start "Collections API" /min /d "%COLLECTIONS_BACKEND%" cmd /k ""%VENV_PY%" -m uvicorn main:app --host 127.0.0.1 --port 8020"
:backend_up

rem ---- Build frontend if dist\index.html does not exist
if exist "%COLLECTIONS_FRONTEND%\dist\index.html" goto :front_built
if not exist "%COLLECTIONS_FRONTEND%\node_modules" (
    echo Installing collections frontend packages...
    pushd "%COLLECTIONS_FRONTEND%"
    call npm.cmd install --no-audit --no-fund
    popd
)
echo Building collections frontend...
pushd "%COLLECTIONS_FRONTEND%"
call npx.cmd vite build --logLevel warn
popd
if errorlevel 1 (
    echo Frontend build failed.
    pause
    exit /b 1
)
:front_built

rem ---- Wait briefly for backend port 8020
set /a WAITED=0
:wait_api
netstat -ano | findstr /R /C:":8020 .*LISTENING" >nul
if not errorlevel 1 goto :serve
if %WAITED% GEQ 30 goto :serve
timeout /t 2 /nobreak >nul
set /a WAITED+=2
goto :wait_api

:serve
netstat -ano | findstr /R /C:":5190 .*LISTENING" >nul
if not errorlevel 1 (
    start "" http://localhost:5190
    goto :eof
)
start "" http://localhost:5190
node "%~dp0collections\server.mjs"
