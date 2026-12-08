<#
.SYNOPSIS
  Automated setup for AI Node Selector on Windows (human or AI agent friendly).
.PARAMETER Auto
  Skip interactive prompts and use sensible defaults / inspected recommendations.
.PARAMETER BuildExe
  Build standalone dist\AI-Node-Selector.exe via PyInstaller after setup.
.PARAMETER InstallAntigravityGuard
  Install the permanent Dual-Layer Antigravity Non-TUN System Proxy Guard.
.PARAMETER CreateShortcut
  Create a Desktop shortcut launching AI Node Selector.
#>
param(
    [switch]$Auto,
    [switch]$BuildExe,
    [switch]$InstallAntigravityGuard,
    [switch]$CreateShortcut,
    [ValidateSet("auto", "residential", "all")]
    [string]$FilterMode = "auto",
    [string]$RegionLock = "TW_US",
    [string]$PrimaryNode = "",
    [switch]$ForceConfig
)

$ErrorActionPreference = "Stop"
$repoRoot = Split-Path -Parent $PSScriptRoot
$srcDir = Join-Path $repoRoot "src"
$dataDir = Join-Path $env:LOCALAPPDATA "AINodeSelector"
$profileCfgPath = Join-Path $dataDir "profile_config.json"

Write-Host "=== AI Node Selector Setup ==="

# 1. Verify Python 3.10+
$py = Get-Command python -ErrorAction SilentlyContinue
if (-not $py) { throw "Python 3.10+ not found in PATH." }
$ver = python -c "import sys; print(f'{sys.version_info[0]}.{sys.version_info[1]}')"
Write-Host "Python: $ver ($($py.Source))"

# 2. Install runtime dependencies
Write-Host "Installing Python dependencies from requirements.txt..."
python -m pip install -r (Join-Path $repoRoot "requirements.txt")
if ($LASTEXITCODE -ne 0) { throw "Failed to install requirements." }

# 3. Inspect Clash environment (sanitized)
Write-Host "Inspecting local Clash Verge Rev & node naming style..."
$inspectJson = python (Join-Path $PSScriptRoot "inspect-clash.py")
if ($LASTEXITCODE -ne 0) { throw "inspect-clash.py failed." }
$inspect = $inspectJson | ConvertFrom-Json
Write-Host ("  Clash config: {0} | Proxies: {1} (Residential: {2}, Overseas: {3})" -f `
    $inspect.clash_config_found, $inspect.total_proxies, $inspect.residential_count, $inspect.overseas_count)
Write-Host ("  Groups ready -> Google: {0}, ChatGPT: {1}" -f $inspect.has_google_group, $inspect.has_chatgpt_group)

# 4. Write profile_config.json (preserve custom edits unless -ForceConfig)
New-Item -ItemType Directory -Force -Path $dataDir | Out-Null
if (-not (Test-Path $profileCfgPath) -or $ForceConfig) {
    $example = Get-Content -Raw -Encoding UTF8 (Join-Path $repoRoot "profile_config.example.json") | ConvertFrom-Json
    $example.filter_mode = $FilterMode
    $example.default_region_lock = if ($RegionLock) { $RegionLock } else { $inspect.recommended_region_lock }
    if ($PrimaryNode) { $example.primary_node = $PrimaryNode }
    $example | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $profileCfgPath -Encoding UTF8
    Write-Host "Wrote profile config: $profileCfgPath"
} else {
    Write-Host "Kept existing profile config: $profileCfgPath (use -ForceConfig to overwrite)"
}

# 5. Remind or check Clash extension groups
if (-not $inspect.has_google_group -or -not $inspect.has_chatgpt_group) {
    $extPath = Join-Path $repoRoot "clash\profile-extension.js"
    Write-Warning "Clash proxy groups 'Google 稳定优选' / 'ChatGPT 稳定优选' not yet active."
    Write-Host "  Add $extPath into Clash Verge Rev -> Profiles -> Global Extension Script, then reload profile."
}

# 6. Optional PyInstaller standalone exe build
$exePath = Join-Path $repoRoot "dist\AI-Node-Selector.exe"
if ($BuildExe) {
    & (Join-Path $PSScriptRoot "build-exe.ps1")
}

# 7. Optional Antigravity Non-TUN Guard
if ($InstallAntigravityGuard) {
    $guardInstaller = Join-Path $repoRoot "antigravity-proxy-guard\install-guard.ps1"
    if (Test-Path $guardInstaller) {
        powershell -ExecutionPolicy Bypass -File $guardInstaller
    }
}

# 8. Optional Desktop shortcut
if ($CreateShortcut) {
    $shell = New-Object -ComObject WScript.Shell
    $lnkPath = Join-Path ([Environment]::GetFolderPath("Desktop")) "AI Node Selector.lnk"
    $sc = $shell.CreateShortcut($lnkPath)
    $sc.IconLocation = (Join-Path $srcDir "assets\selector.ico")
    if (Test-Path $exePath) {
        $sc.TargetPath = $exePath
        $sc.WorkingDirectory = (Split-Path -Parent $exePath)
    } else {
        $pyw = Get-Command pythonw -ErrorAction SilentlyContinue
        $sc.TargetPath = if ($pyw) { $pyw.Source } else { $py.Source }
        $sc.Arguments = "`"$(Join-Path $srcDir 'app.py')`""
        $sc.WorkingDirectory = $srcDir
    }
    $sc.Save()
    Write-Host "Created Desktop shortcut: $lnkPath"
}

# 9. Verify routing if Clash groups are active
if ($inspect.clash_pipe_running -and $inspect.has_google_group -and $inspect.has_chatgpt_group) {
    Write-Host "Running verify_routing.py..."
    python (Join-Path $srcDir "verify_routing.py")
}

Write-Host "=== Setup complete. Launch via: python src/app.py ==="
