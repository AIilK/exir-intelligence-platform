$ErrorActionPreference = 'Stop'

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $ScriptDir

$PyInstaller = Join-Path $ScriptDir '.venv\Scripts\pyinstaller.exe'
if (-not (Test-Path -LiteralPath $PyInstaller)) {
    throw "PyInstaller not found at $PyInstaller. Create .venv and install dependencies first."
}

& $PyInstaller `
    --onefile `
    --windowed `
    --name KadusPdfQrUploader `
    --clean `
    --noconfirm `
    --hidden-import qrcode.image.svg `
    --hidden-import PIL._tkinter_finder `
    app.py

if ($LASTEXITCODE -ne 0) {
    exit $LASTEXITCODE
}

$ExePath = Join-Path $ScriptDir 'dist\KadusPdfQrUploader.exe'
if (-not (Test-Path -LiteralPath $ExePath)) {
    throw "Build finished but $ExePath was not created."
}

Write-Host "Build succeeded: $ExePath"
