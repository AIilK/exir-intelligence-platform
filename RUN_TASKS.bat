@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

set "VENV_PY=%~dp0.venv\Scripts\python.exe"
if not exist "%VENV_PY%" (
    echo Virtual environment .venv not found. Please create .venv first.
    pause
    exit /b 1
)

set "TASKS_BACKEND=%~dp0tasks\backend"
set "TASKS_FRONTEND=%~dp0tasks\frontend"

rem ---- Start standalone EXIR Tasks Backend on 127.0.0.1:8030
netstat -ano | findstr /R /C:":8030 .*LISTENING" >nul
if not errorlevel 1 goto :backend_up
echo Starting EXIR Tasks API (127.0.0.1:8030)...
start "EXIR Tasks API" /min /d "%TASKS_BACKEND%" cmd /k ""%VENV_PY%" -m uvicorn main:app --host 127.0.0.1 --port 8030"
:backend_up

rem ---- Build frontend if dist\index.html does not exist
if exist "%TASKS_FRONTEND%\dist\index.html" goto :front_built
if not exist "%TASKS_FRONTEND%\node_modules" (
    echo Installing tasks frontend packages...
    pushd "%TASKS_FRONTEND%"
    call npm.cmd install --no-audit --no-fund
    popd
)
echo Building tasks frontend...
pushd "%TASKS_FRONTEND%"
call npx.cmd vite build --logLevel warn
popd
if errorlevel 1 (
    echo Frontend build failed.
    pause
    exit /b 1
)
:front_built

rem ---- Wait briefly for backend port 8030
set /a WAITED=0
:wait_api
netstat -ano | findstr /R /C:":8030 .*LISTENING" >nul
if not errorlevel 1 goto :serve
if %WAITED% GEQ 30 goto :serve
timeout /t 2 /nobreak >nul
set /a WAITED+=2
goto :wait_api

:serve
netstat -ano | findstr /R /C:":5200 .*LISTENING" >nul
if not errorlevel 1 (
    start "" http://localhost:5200
    goto :eof
)
start "" http://localhost:5200
node "%~dp0tasks\server.mjs"
