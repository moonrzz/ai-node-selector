<div align="center">

<img src="./docs/assets/hero-banner.svg" alt="AI Node Selector バナー" width="100%"/>

<br/><br/>

[![English](https://img.shields.io/badge/Language-English-1E293B?style=for-the-badge)](./README.md)
[![简体中文](https://img.shields.io/badge/语言-简体中文-1E293B?style=for-the-badge)](./README.zh-CN.md)
[![日本語](https://img.shields.io/badge/言語-日本語-38BDF8?style=for-the-badge)](./README.ja.md)

<br/>

![Platform](https://img.shields.io/badge/Platform-Windows_10%2F11_x64-0EA5E9?style=flat-square&logo=windows)
![Clash Verge](https://img.shields.io/badge/Proxy-Clash_Verge_Rev_%2F_Mihomo-34D399?style=flat-square)
![Python](https://img.shields.io/badge/Python-3.10%2B-3B82F6?style=flat-square&logo=python&logoColor=white)
![Agent Deploy](https://img.shields.io/badge/AI_Agent-自動デプロイ対応-A855F7?style=flat-square)
![License](https://img.shields.io/badge/License-MIT-FBBF24?style=flat-square)

**Windows 環境の Gemini / Antigravity および ChatGPT / Codex 向けアンチリスク制御・実ペイロード検証プロキシセレクター（Clash Verge Rev ルールモード対応・TUN 不要・AI エージェント自動導入対応）。**

</div>

---

## ワンプロンプトで AI エージェント自動デプロイ

リポジトリを取得後、**Antigravity・Codex・Claude Code・Cursor** などに以下のプロンプトをそのまま渡すだけで、ご利用中の Clash Verge 環境と**サブスクリプションのノード命名規則**を自動検出し、設定・ルール統合・動作確認まで完結します。

```text
このリポジトリの AGENT_DEPLOY.md に従い、python scripts/inspect-clash.py で私の Clash Verge Rev 設定とサブスクリプションのノード名を調査した上で、profile_config.json を自動最適化し、clash/profile-extension.js を統合してセットアップと TUN なしでのルーティング検証まで完了してください。
```

> [!TIP]
> **特定のプロバイダーやノード名に依存しません**。デフォルトの `"filter_mode": "auto"` は、Residential/ISP ラベル付きのノードがあればそれを優先し、通常の地域名ノードのみのサブスクリプションでは自動的に**香港・中国・マカオ・ロシア以外の海外ノード全体**へフォールバックします。

---

## UI プレビュー

<table>
  <tr>
    <td width="50%" align="center">
      <b>メイン画面 · 独立監視と階層型優先順位テーブル</b><br/><br/>
      <img src="./docs/assets/ui-dashboard.png" alt="AI Node Selector ダッシュボード" width="100%"/>
    </td>
    <td width="50%" align="center">
      <b>切替履歴 · リスク監査ログ &amp; CSV エクスポート</b><br/><br/>
      <img src="./docs/assets/ui-history.png" alt="切替履歴ログ" width="100%"/>
    </td>
  </tr>
  <tr>
    <td colspan="2" align="center">
      <b>非フォーカス奪取・最前面トースト通知 + Windows トレイ通知</b><br/><br/>
      <img src="./docs/assets/ui-toast.png" alt="トースト通知" width="420"/>
    </td>
  </tr>
</table>

---

## 主な特徴

- **二段階実ペイロード検証**：Mihomo 隔離コア（`tcp-concurrent: true` 有効）による第 1 段階テストに加え、第 2 段階では Antigravity 向け **16 KB POST**、Codex 向け **3 並列 WebSocket Upgrade 厳格検証**、および `/cdn-cgi/trace` による実出口国コード検証を実施します（`Gemini` は `TW_US`、`ChatGPT` は `US_TW` がデフォルト）。
- **スティッキー・アンチリスク制御**：正常時は IP を切り替えず、連続失敗時のみ同地域→フォールバック地域の順で切替。復帰時は **10 分間のクールダウン** でチャタリングを防止し、ノード固定（Pin）にも対応します。
- **完全独立ルーティング**：`Google 稳定优选` と `ChatGPT 稳定优选` を個別に制御・検証します。
- **二層式 Antigravity 非 TUN ガード同梱**：クライアント更新でプロキシ設定が無視される問題に対し、`HKCU\Environment` 動的同期と柔軟なアンカー方式の `app.asar` パッチで恒久対策します。

---

## システムアーキテクチャ

<div align="center">
  <img src="./docs/assets/architecture.svg" alt="システムアーキテクチャ" width="100%"/>
</div>

---

## 手動クイックスタート & `.exe` ビルド

```powershell
git clone https://github.com/moonrzz/ai-node-selector.git
cd ai-node-selector

# 依存パッケージのインストール・環境検出・profile_config.json 生成
powershell -ExecutionPolicy Bypass -File scripts/setup.ps1 -Auto

# 単一 .exe のビルド + デスクトップショートカット + Antigravity 非 TUN ガード導入
powershell -ExecutionPolicy Bypass -File scripts/setup.ps1 -Auto -BuildExe -CreateShortcut -InstallAntigravityGuard

# GUI 起動
python src/app.py
```

[`clash/profile-extension.js`](./clash/profile-extension.js) を **Clash Verge Rev → プロファイル → グローバル拡張スクリプト** に追加してプロファイルを再読み込みすると、`Google 稳定优选` / `ChatGPT 稳定优选` グループが有効になります。

---

## プライバシーとセキュリティ

- **完全ローカル動作**：すべてのプローブは一時的な名前付きパイプと `127.0.0.1` 限定のループバックポート経由でのみ実行されます。
- **機密情報の完全除外**：サブスクリプション URL、サーバー IP、個人パス等は一切含まれません。`python scripts/check-sanitized.py` および `python tests/test_engine.py` でプッシュ前の自動検査が可能です。

<div align="center">
  <sub>MIT License · <a href="./AGENT_DEPLOY.md">AI エージェント自動デプロイ手順書</a></sub>
</div>
