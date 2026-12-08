# Claude Code Instructions (`ai-node-selector`)

See [`AGENTS.md`](./AGENTS.md) and follow the complete autonomous setup procedure in [`AGENT_DEPLOY.md`](./AGENT_DEPLOY.md).

Key rules:
- Run `python scripts/inspect-clash.py` first to adapt `filter_mode`, region lock, and optional `primary_node` to the user's own Clash subscription.
- Never assume fixed provider node names; `auto` mode adapts between residential-labeled subscriptions and standard overseas subscriptions automatically.
- Before pushing any repository edits, verify `python tests/test_engine.py` and `python scripts/check-sanitized.py` both pass with exit code `0`.
