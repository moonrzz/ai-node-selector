# Autonomous AI Agent Deployment Guide

This guide is designed so any AI coding agent (Antigravity, Codex, Claude Code, Cursor, etc.) can inspect a user's Windows environment, adapt to **their specific Clash subscription node naming**, deploy **AI Node Selector**, optionally install the **Antigravity Non-TUN System Proxy Guard**, and verify live routing automatically.

---

## Safety & Privacy Rules for Agents

1. **NEVER read, print, or upload** raw subscription URLs, proxy server hostnames/IPs, UUIDs, passwords, or private keys. Use `scripts/inspect-clash.py`, which strips all sensitive fields.
2. **Back up** any Clash Verge Rev script/config file before modifying it.
3. **Do NOT terminate `Antigravity.exe`** if the user is running this agent session inside Antigravity.

---

## Step 1: Inspect the User's Environment (Read-Only)

Run from the repository root:

```powershell
python scripts/inspect-clash.py
```

Inspect the JSON fields:
- `clash_config_found`, `clash_pipe_running`, `mihomo_found`, `mihomo_version`: confirms Clash Verge Rev & Mihomo core (`verge-mihomo.exe`) availability.
- `total_proxies`, `residential_count`, `overseas_count`:
  - If `residential_count >= 2`: subscription uses residential/ISP tags (`家宽` / `住宅` / `residential` / `ISP` / `static`). Keep `"filter_mode": "auto"` (or `"residential"`).
  - If `residential_count < 2`: subscription uses ordinary region names (`TW-01`, `US-LA`, `JP-Tokyo`, etc.). `"filter_mode": "auto"` automatically falls back to **all non-HK/CN/MO/RU overseas nodes** (`overseas_count`). If the user's airport uses non-standard emoji/abbreviations, extend `profile_config.json` patterns or `src/engine.py` `REGION_PATTERNS`.
- `region_counts` & `recommended_region_lock`: choose `"TW_US"` if both TW and US nodes exist, or `"TW"` / `"US"` / `"JP"` / `"SG"` / `"ALL"` matching `region_counts`.
- `has_google_group` & `has_chatgpt_group`: tells you whether `Google 稳定优选` and `ChatGPT 稳定优选` are already injected into `clash-verge.yaml`.
- `sample_node_names`: examine the user's actual naming scheme so you can optionally set `primary_node` (e.g. if they have a specific static/ISP node they prefer).

---

## Step 2: Integrate Clash Verge Rev Extension Script (If Groups Missing)

If `has_google_group` or `has_chatgpt_group` is `false`:

1. Locate `%APPDATA%\io.github.clash-verge-rev.clash-verge-rev\profiles.yaml` and its active profile's Global Extension Script file (check `script` / `global_extend` item in `profiles.yaml`).
2. Make a timestamped backup of the target `.js` script (or create one if none exists, starting with `function main(config, profileName) { return config; }`).
3. Append or merge the contents of [`clash/profile-extension.js`](./clash/profile-extension.js) into the Global Extension Script.
   - If the user's airport uses custom region names or requires `"all"` vs `"residential"`, adjust `FILTER_MODE` at the top of `clash/profile-extension.js` (default `"auto"` works for almost all subscriptions).
4. Ensure Clash Verge Rev is running in **`rule` (规则)** mode and refresh/reload the active profile (or restart Clash Verge's lightweight profile reload) so `clash-verge.yaml` contains `Google 稳定优选` and `ChatGPT 稳定优选` (each with `PASS` as the first fallback entry).
5. Re-run `python scripts/inspect-clash.py` and confirm `"has_google_group": true` and `"has_chatgpt_group": true`.

---

## Step 3: Write Adapted `profile_config.json` & Install Dependencies

Run the automated setup script (pass parameters discovered in Step 1):

```powershell
powershell -ExecutionPolicy Bypass -File scripts/setup.ps1 -Auto -RegionLock "<recommended_region_lock>" -FilterMode "auto"
```

Optional flags:
- `-PrimaryNode "<exact node name>"`: if the user explicitly wants one specific node prioritized in tier 0/1.
- `-BuildExe`: compiles standalone `dist/AI-Node-Selector.exe` (PyInstaller `--onefile --windowed`).
- `-InstallAntigravityGuard`: installs the Dual-Layer Non-TUN System Proxy Guard (`%LOCALAPPDATA%\AntigravityProxyGuard\`) so Antigravity works with Clash TUN disabled even across future client updates.
- `-CreateShortcut`: creates a Desktop shortcut (`AI Node Selector.lnk`).

This writes `%LOCALAPPDATA%\AINodeSelector\profile_config.json` locally on the user's machine (never inside the git repo unless copied manually).

---

## Step 4: Verify Everything End-to-End

1. Run unit tests & sanitization check:
   ```powershell
   python tests/test_engine.py
   python scripts/check-sanitized.py
   ```
2. Verify Clash Verge live routing (with Clash Verge running in Rule mode):
   ```powershell
   python src/verify_routing.py
   ```
   Confirm exit code `0` and all 5 test endpoints (`gstatic.com`, `daily-cloudcode-pa.googleapis.com`, `chatgpt.com`, `codex-cloud-environments.chatgpt.com`, `api.openai.com`) route cleanly through their assigned groups.
3. Launch the GUI (either `pythonw src/app.py` or `dist/AI-Node-Selector.exe`), enable both **Gemini** and **ChatGPT** selectors, and confirm at least one healthy node achieves `100%` pass rate and is selected cleanly without TUN enabled.

---

## Maintenance & Future Repo Updates

If you modify code in this repository on behalf of the user:
1. Never put personal subscription URLs, paths, or hardcoded node names into tracked files.
2. Run `python tests/test_engine.py` and `python scripts/check-sanitized.py` before committing.
3. Commit and `git push` (`.git/hooks/pre-push` enforces `check-sanitized.py` automatically).
