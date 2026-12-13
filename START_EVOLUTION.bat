@echo off
rem Evolution API v2 (واتساپ) را با Docker اجرا می‌کند: http://127.0.0.1:8085
rem بار اول یک کلید API تصادفی می‌سازد و در evolution\.env و backend\.env (EVOLUTION_API_KEY) می‌نویسد.
rem بعد از اجرا: در داشبورد صفحه «ارسال واتساپ» <- «اتصال شماره» <- QR را با واتساپ گوشی اسکن کنید.
chcp 65001 >nul
cd /d "%~dp0evolution"
docker info >nul 2>&1
if errorlevel 1 (
  echo Docker Desktop is not running. Start Docker Desktop and run this file again.
  pause
  exit /b 1
)
if not exist .env (
  powershell -NoProfile -Command "$k=[guid]::NewGuid().ToString('N')+[guid]::NewGuid().ToString('N'); $db=[guid]::NewGuid().ToString('N'); Set-Content -Encoding ascii .env ('EVOLUTION_API_KEY='+$k+[Environment]::NewLine+'EVOLUTION_DB_PASSWORD='+$db); $b='..\backend\.env'; if(-not (Test-Path $b)){ Set-Content -Encoding utf8 $b '' }; if(-not (Select-String -Quiet -Path $b -Pattern '^EVOLUTION_API_KEY=' -ErrorAction SilentlyContinue)){ Add-Content -Encoding utf8 $b ([Environment]::NewLine+'EVOLUTION_API_KEY='+$k) }; if(-not (Select-String -Quiet -Path $b -Pattern '^WHATSAPP_PROVIDER=' -ErrorAction SilentlyContinue)){ Add-Content -Encoding utf8 $b ([Environment]::NewLine+'WHATSAPP_PROVIDER=evolution') }"
  echo New Evolution API key created in evolution\.env and backend\.env
)
docker compose up -d
echo.
echo Evolution API is running on http://127.0.0.1:8085  (restart the backend once if the key was just created)
pause
