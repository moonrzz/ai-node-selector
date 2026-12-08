<#
.SYNOPSIS
  Build standalone AI-Node-Selector.exe using PyInstaller.
#>
param(
    [string]$OutputName = "AI-Node-Selector",
    [string]$DistDir = ""
)

$ErrorActionPreference = "Stop"
$repoRoot = Split-Path -Parent $PSScriptRoot
$srcDir = Join-Path $repoRoot "src"
if (-not $DistDir) { $DistDir = Join-Path $repoRoot "dist" }
$stage = Join-Path $env:TEMP ("ai-node-selector-build-" + [guid]::NewGuid().ToString("N").Substring(0, 8))
$icon = Join-Path $srcDir "assets\selector.ico"

if (-not (Get-Command python -ErrorAction SilentlyContinue)) {
    throw "Python was not found in PATH."
}
python -c "import PyInstaller" 2>$null
if ($LASTEXITCODE -ne 0) {
    Write-Host "Installing PyInstaller..."
    python -m pip install pyinstaller
}

New-Item -ItemType Directory -Force -Path $stage, $DistDir | Out-Null
try {
    python -m PyInstaller --noconfirm --onefile --windowed --name $OutputName `
        --icon $icon `
        --add-data "$icon;assets" `
        --distpath $DistDir `
        --workpath "$stage\build" `
        --specpath $stage `
        --paths $srcDir `
        --exclude-module tkinter --exclude-module numpy --exclude-module scipy --exclude-module pandas `
        --exclude-module matplotlib --exclude-module PIL --exclude-module IPython --exclude-module notebook `
        --exclude-module PyQt5.QtWebEngineCore --exclude-module PyQt5.QtWebEngineWidgets `
        --exclude-module PyQt5.QtQml --exclude-module PyQt5.QtQuick --exclude-module PyQt5.QtMultimedia `
        --exclude-module PyQt5.QtSql --exclude-module PyQt5.QtSvg --exclude-module PyQt5.QtXml --exclude-module PyQt5.QtOpenGL `
        (Join-Path $srcDir "app.py")
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller build failed." }
    $exePath = Join-Path $DistDir "$OutputName.exe"
    Write-Host "Built standalone executable: $exePath"
} finally {
    if (Test-Path $stage) { Remove-Item -Recurse -Force $stage -ErrorAction SilentlyContinue }
}
