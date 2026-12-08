<#
.SYNOPSIS
  Uninstall permanent Antigravity system proxy guard and background watcher.
#>
param(
    [switch]$RestoreAsar,
    [string]$AppDir = (Join-Path $env:LOCALAPPDATA 'Programs\antigravity')
)

$ErrorActionPreference = 'Stop'
$installRoot = Join-Path $env:LOCALAPPDATA 'AntigravityProxyGuard'

# 1. Stop watcher if running
$pidFile = Join-Path $installRoot 'watcher.pid'
if (Test-Path -LiteralPath $pidFile) {
    $oldPid = (Get-Content -LiteralPath $pidFile -ErrorAction SilentlyContinue | Select-Object -First 1)
    if ($oldPid -match '^\d+$') {
        Stop-Process -Id ([int]$oldPid) -Force -ErrorAction SilentlyContinue
        Start-Sleep -Milliseconds 500
    }
}

# 2. Remove Scheduled Tasks
foreach ($name in 'Antigravity System Proxy Guard', 'Antigravity System Proxy Watcher') {
    if (Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue) {
        Unregister-ScheduledTask -TaskName $name -Confirm:$false
        Write-Output "Removed Scheduled Task: $name"
    }
}

# 3. Optionally restore app.asar before removing runtime
if ($RestoreAsar) {
    $deploy = Join-Path $installRoot 'deploy.cjs'
    if (-not (Test-Path -LiteralPath $deploy)) { $deploy = Join-Path $PSScriptRoot 'deploy.cjs' }
    if (Test-Path -LiteralPath $deploy) {
        & node $deploy restore $AppDir
    }
}

# 4. Remove runtime folder
if (Test-Path -LiteralPath $installRoot) {
    Remove-Item -LiteralPath $installRoot -Recurse -Force
    Write-Output "Removed runtime directory: $installRoot"
}
Write-Output 'Uninstall complete.'
