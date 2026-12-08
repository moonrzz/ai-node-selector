<#
.SYNOPSIS
  Install permanent self-healing Windows system proxy guard for Antigravity App.
.DESCRIPTION
  Copies runtime patcher & watcher into %LOCALAPPDATA%\AntigravityProxyGuard so it keeps
  working even if the unzipped folder is later deleted, registers current-user logon tasks
  (no admin privileges required), and starts the lightweight background watcher immediately.
#>
param(
    [string]$AppDir = (Join-Path $env:LOCALAPPDATA 'Programs\antigravity'),
    [switch]$NoWatcher
)

$ErrorActionPreference = 'Stop'
$srcRoot = $PSScriptRoot
$installRoot = Join-Path $env:LOCALAPPDATA 'AntigravityProxyGuard'

# 1. Locate Node.js dynamically
$nodeCmd = Get-Command node -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
if (-not $nodeCmd) {
    foreach ($cand in "$env:ProgramFiles\nodejs\node.exe", "$env:LOCALAPPDATA\Programs\nodejs\node.exe") {
        if (Test-Path -LiteralPath $cand -PathType Leaf) { $nodeExe = $cand; break }
    }
} else {
    $nodeExe = $nodeCmd.Source
}
if (-not $nodeExe) { throw '未找到 Node.js，请先安装 Node.js (x64) 并将其加入 PATH。' }

# 2. Validate target Antigravity directory
if (-not (Test-Path -LiteralPath (Join-Path $AppDir 'Antigravity.exe') -PathType Leaf)) {
    throw "未在目标目录找到 Antigravity.exe：$AppDir（可通过 -AppDir 参数指定实际安装目录）"
}
$AppDir = (Resolve-Path -LiteralPath $AppDir).Path

# 3. Stop any previous watcher before updating runtime files
$pidFile = Join-Path $installRoot 'watcher.pid'
if (Test-Path -LiteralPath $pidFile) {
    $oldPid = (Get-Content -LiteralPath $pidFile -ErrorAction SilentlyContinue | Select-Object -First 1)
    if ($oldPid -match '^\d+$') {
        Stop-Process -Id ([int]$oldPid) -Force -ErrorAction SilentlyContinue
        Start-Sleep -Milliseconds 500
    }
}

# 4. Copy portable runtime to %LOCALAPPDATA%\AntigravityProxyGuard
New-Item -ItemType Directory -Force -Path (Join-Path $installRoot 'lib') | Out-Null
Copy-Item -LiteralPath (Join-Path $srcRoot 'deploy.cjs') -Destination (Join-Path $installRoot 'deploy.cjs') -Force
Copy-Item -LiteralPath (Join-Path $srcRoot 'guard-watcher.cjs') -Destination (Join-Path $installRoot 'guard-watcher.cjs') -Force
Copy-Item -LiteralPath (Join-Path $srcRoot 'lib\asar.js') -Destination (Join-Path $installRoot 'lib\asar.js') -Force
Copy-Item -LiteralPath (Join-Path $srcRoot 'lib\windows_system_proxy.js') -Destination (Join-Path $installRoot 'lib\windows_system_proxy.js') -Force
Copy-Item -LiteralPath (Join-Path $srcRoot 'lib\LICENSE') -Destination (Join-Path $installRoot 'lib\LICENSE') -Force

# 5. Generate hidden VBS launchers (zero console window flash)
$deployPath = Join-Path $installRoot 'deploy.cjs'
$watcherPath = Join-Path $installRoot 'guard-watcher.cjs'
$logonVbs = Join-Path $installRoot 'silent-logon-patch.vbs'
$watcherVbs = Join-Path $installRoot 'silent-watcher.vbs'

@"
Set sh = CreateObject("WScript.Shell")
sh.Run """$nodeExe"" ""$deployPath"" apply ""$AppDir"" --quiet", 0, False
"@ | Set-Content -LiteralPath $logonVbs -Encoding ASCII

@"
Set sh = CreateObject("WScript.Shell")
sh.Run """$nodeExe"" ""$watcherPath"" --app-dir ""$AppDir""", 0, False
"@ | Set-Content -LiteralPath $watcherVbs -Encoding ASCII

# 6. Register current-user Logon Scheduled Tasks
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 0)

$guardAction = New-ScheduledTaskAction -Execute 'wscript.exe' -Argument "`"$logonVbs`""
Register-ScheduledTask -TaskName 'Antigravity System Proxy Guard' -Action $guardAction -Trigger $trigger `
    -Settings (New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Minutes 2)) `
    -Force | Out-Null

if (-not $NoWatcher) {
    $watchAction = New-ScheduledTaskAction -Execute 'wscript.exe' -Argument "`"$watcherVbs`""
    Register-ScheduledTask -TaskName 'Antigravity System Proxy Watcher' -Action $watchAction -Trigger $trigger `
        -Settings $settings -Force | Out-Null
    # Start watcher immediately so auto-healing is active right now
    Start-Process -FilePath 'wscript.exe' -ArgumentList "`"$watcherVbs`"" -WindowStyle Hidden
    Start-Sleep -Seconds 2
}

Write-Output "Installed permanent guard runtime to: $installRoot"
Write-Output "Target Antigravity directory:         $AppDir"
Write-Output "Node.js binary:                       $nodeExe"
Write-Output "Scheduled Tasks:"
Get-ScheduledTask -TaskName 'Antigravity System Proxy *' -ErrorAction SilentlyContinue |
    Select-Object TaskName, State | Format-Table -AutoSize
& $nodeExe $deployPath check $AppDir --json
