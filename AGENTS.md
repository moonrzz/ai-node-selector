# AI Agent Guidelines (`ai-node-selector`)

If a user asks you to install, configure, adapt, build, or troubleshoot **AI Node Selector** on their Windows machine:

1. **Read [`AGENT_DEPLOY.md`](./AGENT_DEPLOY.md) first** — it contains the full autonomous deployment SOP.
2. **Always inspect before assuming node names**: run `python scripts/inspect-clash.py` (strictly read-only and sanitized) so you see the user's actual Clash Verge Rev paths, Mihomo version, and proxy naming convention.
3. **Never expose user secrets**: never echo subscription URLs, server IPs, UUIDs, or private keys in logs or files committed back to git. Run `python scripts/check-sanitized.py` before any `git push`.
4. **Never kill or restart the host IDE/Agent app** (such as Antigravity Desktop or Codex) mid-session if you are running inside it; schedule any `app.asar` patch healing for the next restart or verify on a temporary copy.
5. **Verify changes** with `python tests/test_engine.py`, `python scripts/check-sanitized.py`, and `python src/verify_routing.py`.
