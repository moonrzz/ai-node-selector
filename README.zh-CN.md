<div align="center">

<img src="./docs/assets/hero-banner.svg" alt="AI Node Selector 横幅" width="100%"/>

<br/><br/>

[![English](https://img.shields.io/badge/Language-English-1E293B?style=for-the-badge)](./README.md)
[![简体中文](https://img.shields.io/badge/语言-简体中文-38BDF8?style=for-the-badge)](./README.zh-CN.md)
[![日本語](https://img.shields.io/badge/言語-日本語-1E293B?style=for-the-badge)](./README.ja.md)

<br/>

![Platform](https://img.shields.io/badge/Platform-Windows_10%2F11_x64-0EA5E9?style=flat-square&logo=windows)
![Clash Verge](https://img.shields.io/badge/Proxy-Clash_Verge_Rev_%2F_Mihomo-34D399?style=flat-square)
![Python](https://img.shields.io/badge/Python-3.10%2B-3B82F6?style=flat-square&logo=python&logoColor=white)
![Agent Deploy](https://img.shields.io/badge/AI_Agent-自动部署就绪-A855F7?style=flat-square)
![License](https://img.shields.io/badge/License-MIT-FBBF24?style=flat-square)

**专为 Windows 下的 Gemini / Antigravity 与 ChatGPT / Codex 打造的防风控实流节点优选桌面软件 —— 基于 Clash Verge Rev「规则模式」，无需开启 TUN，支持任意订阅名称并可由 AI 智能体全自动部署。**

</div>

---

## 一句话让 AI Agent 自动部署（支持任意订阅）

下载或克隆本仓库后，只需将下面这段提示词直接发给你正在使用的 **Antigravity、Codex、Claude Code 或 Cursor**，智能体会自动扫描你的 Clash Verge 环境与**你当前订阅的节点命名规则**，完成脚本注入、配置生成、依赖安装与全链路路由验证：

```text
请严格按照仓库中的 AGENT_DEPLOY.md，在我的 Windows 电脑上自动部署 AI Node Selector：先运行 python scripts/inspect-clash.py 检查我的 Clash Verge Rev 配置和实际订阅节点名称，自动生成适配我订阅节点规则的 profile_config.json，把 clash/profile-extension.js 集成到 Clash 全局扩展脚本，执行安装并验证 Gemini/Antigravity 与 ChatGPT/Codex 在非 TUN 模式下的实时分流连通性。
```

> [!TIP]
> **不绑定任何机场与节点名称**：默认 `"filter_mode": "auto"` 会优先识别订阅中的家宽/ISP/静态住宅节点；如果别人的订阅全是普通地区节点（如 `TW-01`、`US-LA`、`JP-Tokyo` 等没有“家宽”字样），程序会自动回退到**全部非港/澳/俄/中地区的海外节点**，开箱即用。

---

## 界面效果预览

<table>
  <tr>
    <td width="50%" align="center">
      <b>主界面 · 双端独立监控与梯级优先级列表</b><br/><br/>
      <img src="./docs/assets/ui-dashboard.png" alt="AI 节点优选主界面" width="100%"/>
    </td>
    <td width="50%" align="center">
      <b>切换记录 · 风控审计与 CSV 导出</b><br/><br/>
      <img src="./docs/assets/ui-history.png" alt="切换记录与风控审计" width="100%"/>
    </td>
  </tr>
  <tr>
    <td colspan="2" align="center">
      <b>及时双重通知 · 不抢键盘焦点的右下角置顶浮窗 + Windows 系统托盘提醒</b><br/><br/>
      <img src="./docs/assets/ui-toast.png" alt="切换浮窗通知" width="420"/>
    </td>
  </tr>
</table>

---

## 为什么传统 Clash 测速救不了 Codex / Antigravity？

普通 `url-test` / `generate_204` 只测最小握手包，很多“延迟很绿”的节点依然会导致 **Codex 提示「正在重新连接」** 或 **Antigravity 报错「模型暂不可用」**。

| 传统测速 / 自动切组的痛点 | **AI 节点优选** 的解决方案 |
| :--- | :--- |
| 延迟波动 20ms 就频繁跳 IP，极易触发 OpenAI / Google 风控 | **防风控粘性策略**：默认 `failover` 模式下健康节点永不乱跳；跨区回切强制 **10 分钟冷却防抖**，支持一键「固定（Pin）」 |
| 只测小包 204，无法发现大请求体 TLS EOF 断开或 Cloudflare 403 WAF | **两阶段实流探测**：阶段 1 通过隔离 Mihomo 内核（开启 `tcp-concurrent: true`）初筛；阶段 2 发送 **16 KB POST 实流**（Antigravity）与 **并发 3 路 WebSocket Upgrade 严苛校验**（Codex，丢包丢弃率高即自动转移） |
| 中转标注地区与实际落地 IP 不符（例如误落香港/受限地区） | **真实出口地区核验**：通过隔离代理请求 `/cdn-cgi/trace`，自动标示真实 `loc`/`colo`，屏蔽受限落地出口 |
| 同一组切节点导致 Gemini 与 ChatGPT 互相牵连 | **双端完全独立分流**：分别接管 `Google 稳定优选` 与 `ChatGPT 稳定优选`，互不干扰 |
| Antigravity 更新后在非 TUN 模式下失效 | **内置双层 Antigravity 非 TUN 代理守护**：动态同步 `HKCU\Environment` 系统代理变量 + 弹性 `app.asar` 补丁，升级免疫 |

---

## 核心架构

<div align="center">
  <img src="./docs/assets/architecture.svg" alt="系统架构图" width="100%"/>
</div>

---

## 如何适配不同用户的订阅名称？

本仓库**不包含任何订阅链接、个人路径或机场特定名称**。所有个性化适配全部集中在用户本地的 `%LOCALAPPDATA%\AINodeSelector\profile_config.json`（模板见 [`profile_config.example.json`](./profile_config.example.json)）：

| 配置项 | 默认值 | 作用说明 |
| :--- | :--- | :--- |
| `filter_mode` | `"auto"` | `"auto"` 优先筛家宽/ISP 节点（至少 2 个时生效），否则自动接纳所有非受限海外节点；也可强制设为 `"residential"` 或 `"all"` |
| `default_region_locks` | `Gemini: TW_US`<br>`ChatGPT: US_TW` | 分服务默认梯级：**Gemini** 默认 `台湾优先→美静→美备`，**ChatGPT** 默认 `美静优先→美备→台兜底`；亦可选 `TW`、`US`、`JP`、`SG`、`CA`、`ALL` |
| `primary_node` | `""` | 可选填你自己订阅中最想优先使用的单个静态/主用节点全名（留空则完全按地区与实测得分自动选择） |
| `primary_pattern` | 通用正则 | 识别主用静态/ISP 节点的关键词正则（默认 `static\|静态\|家宽\|isp\|residential\|att\|at&t`） |
| `backup_pattern` | 通用正则 | 识别备用线路的关键词正则（默认 `backup\|备用\|los angeles\|san jose\|seattle`） |

---

## 手动快速部署与打包 `.exe`

### 运行环境
- **Windows 10 / 11 (x64)**
- **Clash Verge Rev**（开启**规则模式**与系统代理，无需 TUN）
- **Python 3.10+**（如需启用 Antigravity 非 TUN 自动守护，另需 **Node.js LTS**）

### 安装与运行
```powershell
git clone https://github.com/moonrzz/ai-node-selector.git
cd ai-node-selector

# 一键安装依赖、检测 Clash 并写入适配配置
powershell -ExecutionPolicy Bypass -File scripts/setup.ps1 -Auto

# 如需额外打包单文件 .exe、生成桌面快捷方式并安装 Antigravity 非 TUN 守护：
powershell -ExecutionPolicy Bypass -File scripts/setup.ps1 -Auto -BuildExe -CreateShortcut -InstallAntigravityGuard

# 直接源码启动界面
python src/app.py
```

首次使用请将 [`clash/profile-extension.js`](./clash/profile-extension.js) 添加到 **Clash Verge Rev → 订阅 → 全局扩展脚本** 并刷新配置（或交由 AI Agent 自动写入），即可加载 `Google 稳定优选` 与 `ChatGPT 稳定优选` 策略组。

---

## 隐私安全与防泄露保障

- **纯本地回环运行**：探测内核仅通过 Windows 命名管道通信，本地探测代理严格绑定在 `127.0.0.1` 随机端口，绝不对外监听。
- **零订阅/零密钥**：代码仓库已剥离一切订阅链接、服务器 IP 与用户本地目录。
- **自动防泄露门禁**：内置 [check-sanitized.py](./scripts/check-sanitized.py) 扫描脚本与 `.git/hooks/pre-push` 检查机制，后续开发推送前自动校验并拦截任何敏感信息误提交；推送前建议运行：
  ```powershell
  python tests/test_engine.py
  python scripts/check-sanitized.py
  ```

<div align="center">
  <sub>MIT License · 详见 <a href="./AGENT_DEPLOY.md">AI Agent 自动部署标准流程</a></sub>
</div>
