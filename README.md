<div align="center">

<img src="./docs/assets/hero-banner.svg" alt="AI Node Selector Banner" width="100%"/>

<br/><br/>

[![English](https://img.shields.io/badge/Language-English-38BDF8?style=for-the-badge)](./README.md)
[![简体中文](https://img.shields.io/badge/语言-简体中文-1E293B?style=for-the-badge)](./README.zh-CN.md)
[![日本語](https://img.shields.io/badge/言語-日本語-1E293B?style=for-the-badge)](./README.ja.md)

<br/>

![Platform](https://img.shields.io/badge/Platform-Windows_10%2F11_x64-0EA5E9?style=flat-square&logo=windows)
![Clash Verge](https://img.shields.io/badge/Proxy-Clash_Verge_Rev_%2F_Mihomo-34D399?style=flat-square)
![Python](https://img.shields.io/badge/Python-3.10%2B-3B82F6?style=flat-square&logo=python&logoColor=white)
![Agent Deploy](https://img.shields.io/badge/AI_Agent-Auto--Deploy_Ready-A855F7?style=flat-square)
![License](https://img.shields.io/badge/License-MIT-FBBF24?style=flat-square)

**Anti-risk-control, real-payload egress selector for Gemini / Antigravity and ChatGPT / Codex on Windows — designed for Clash Verge Rev (`Rule` mode, zero TUN needed) and subscription-agnostic AI Agent deployment.**

</div>

---

## One-Prompt AI Agent Auto-Deployment

Downloaded or cloned this repo? Hand it directly to **Antigravity, Codex, Claude Code, or Cursor** on Windows with the prompt below — the agent will inspect your Clash Verge setup, adapt to **your exact subscription node naming**, configure rules, build/install dependencies, and verify live routing end-to-end:

```text
Follow AGENT_DEPLOY.md in this repository to inspect my Clash Verge Rev configuration and node names (using scripts/inspect-clash.py), adapt profile_config.json to match my subscription automatically, integrate clash/profile-extension.js, run setup, and verify live routing for Gemini/Antigravity & ChatGPT/Codex without enabling TUN mode.
```

> [!TIP]
> Works with **any proxy provider or node naming convention**. In `"auto"` mode, the engine prioritizes residential/ISP nodes when present (`>= 2` matches) and automatically falls back to all non-HK/CN/MO/RU overseas nodes when using ordinary region-named subscriptions.

---

## Visual Showcase

<table>
  <tr>
    <td width="50%" align="center">
      <b>Live Node Monitor &amp; Tiered Priority Dashboard</b><br/><br/>
      <img src="./docs/assets/ui-dashboard.png" alt="AI Node Selector Dashboard" width="100%"/>
    </td>
    <td width="50%" align="center">
      <b>Switch History &amp; Risk-Control Audit</b><br/><br/>
      <img src="./docs/assets/ui-history.png" alt="Switch History Audit" width="100%"/>
    </td>
  </tr>
  <tr>
    <td colspan="2" align="center">
      <b>Non-Intrusive Topmost Failover &amp; Recovery Toast Alert + Windows Tray Notification</b><br/><br/>
      <img src="./docs/assets/ui-toast.png" alt="Switch Toast Notification" width="420"/>
    </td>
  </tr>
</table>

---

## Why Standard Clash Delay Tests Fail AI Tools

Simple ICMP or HTTP `204` pings pass nodes that still cause **`Reconnecting...` in Codex** or **`Model temporarily unavailable` in Antigravity**.

| Problem in Standard Selectors | How **AI Node Selector** Solves It |
| :--- | :--- |
| Blind HTTP 204 / URL-Test switches IP whenever latency fluctuates slightly | **Sticky Anti-Risk-Control Engine**: never switches a healthy active node (`failover` mode); enforces a 10-minute cooldown before auto-recovery |
| Probes only tiny packets that miss WAF blocks or mid-stream TLS resets | **Two-Stage Real Payload Probe**: Stage 1 parallel Mihomo check (`tcp-concurrent: true`), Stage 2 sends a **16 KB POST** (Antigravity) & **concurrent 3-way WebSocket Upgrade** (Codex, requiring 100% pass + brownout failover) + `/cdn-cgi/trace` geo check |
| HK / Macau / Mainland / RU exits trigger instant account blocks | **Hard Egress Geo Fence**: parses actual `/cdn-cgi/trace` `loc` codes and drops masked/relayed restricted exits automatically |
| Single global node pool couples Google & OpenAI traffic | **Independent Routing Groups**: manages `Google 稳定优选` and `ChatGPT 稳定优选` side-by-side without blocking each other |
| Requires Clash TUN mode whenever Antigravity updates on Windows | **Bundled Dual-Layer Non-TUN Guard**: keeps Windows `HKCU\Environment` proxy vars synchronized and applies an anchor-resilient `app.asar` patch |

---

## Architecture

<div align="center">
  <img src="./docs/assets/architecture.svg" alt="System Architecture" width="100%"/>
</div>

---

## Subscription-Agnostic Adaptation

Different users have different proxy subscriptions. **AI Node Selector** never embeds subscription URLs or private provider names. Instead, behavior is driven cleanly by [`profile_config.json`](./profile_config.example.json) (stored in `%LOCALAPPDATA%\AINodeSelector\profile_config.json`):

| Setting | Default | Behavior |
| :--- | :--- | :--- |
| `filter_mode` | `"auto"` | Picks residential/ISP nodes when `>= 2` exist; otherwise automatically includes **all non-HK/CN/MO/RU overseas nodes** (`"residential"` / `"all"` also supported) |
| `default_region_locks` | `Gemini: TW_US`<br>`ChatGPT: US_TW` | Per-service tiered sticky defaults (**Gemini**: Taiwan → US Static → US Backup; **ChatGPT**: US Static → US Backup → Taiwan Fallback); supports `TW`, `US`, `JP`, `SG`, `CA`, `ALL` |
| `primary_node` | `""` | Optional exact node name from *your* subscription to prioritize first (configured automatically or manually without touching source code) |
| `primary_pattern` | Generic ISP regex | Regex matching preferred static/ISP lines (`static\|静态\|家宽\|isp\|residential\|att\|at&t`) |
| `backup_pattern` | Generic US backup regex | Regex prioritizing reliable secondary US cities (`backup\|备用\|los angeles\|san jose\|seattle`) |

---

## Manual Quick Start & Standalone `.exe` Build

### Prerequisites
- **Windows 10 / 11 (x64)**
- **Clash Verge Rev** (running in **`Rule`** mode)
- **Python 3.10+** (and optionally **Node.js LTS** if installing the Antigravity Non-TUN Proxy Guard)

### Install & Run
```powershell
git clone https://github.com/moonrzz/ai-node-selector.git
cd ai-node-selector

# Automated setup (installs deps, inspects Clash, creates profile_config.json)
powershell -ExecutionPolicy Bypass -File scripts/setup.ps1 -Auto

# Optional: build standalone single-file executable & Desktop shortcut
powershell -ExecutionPolicy Bypass -File scripts/setup.ps1 -Auto -BuildExe -CreateShortcut -InstallAntigravityGuard

# Launch GUI directly
python src/app.py
```

Add [`clash/profile-extension.js`](./clash/profile-extension.js) into **Clash Verge Rev → Profiles → Global Extension Script** and reload your profile so `Google 稳定优选` and `ChatGPT 稳定优选` appear.

### Bundled Antigravity Non-TUN Proxy Guard (Optional)

In Windows non-TUN mode, Antigravity's `language_server.exe` often ignores Windows System Proxy after client updates. Inside [`antigravity-proxy-guard/`](./antigravity-proxy-guard/), we bundle a **Dual-Layer Guard**:
1. **Layer 1 (Update-Immune)**: dynamically syncs Windows `HKCU\Environment` (`HTTP_PROXY`, `HTTPS_PROXY`, `NO_PROXY`) only when Windows System Proxy is active and the loopback proxy port (`127.0.0.1:7897`) is reachable.
2. **Layer 2 (Fallback)**: anchor-resilient `app.asar` patch compatible with Antigravity `v2.36`–`v2.38+`.

Install permanently via:
```powershell
powershell -ExecutionPolicy Bypass -File antigravity-proxy-guard/install-guard.ps1
```

---

## Privacy, Zero-Leak Guard & Tests

- **100% Local Processing**: All probes connect only to an ephemeral local Mihomo named pipe and a loopback port bound strictly to `127.0.0.1`.
- **Zero Subscriptions / Secrets**: No subscription URLs, server IPs, or personal settings exist in this repository.
- **Built-in Pre-Push Audit**: Run `python scripts/check-sanitized.py` and `python tests/test_engine.py` before pushing changes.

<div align="center">
  <sub>Made with precision · MIT License · <a href="./AGENT_DEPLOY.md">Agent Deployment SOP</a></sub>
</div>
