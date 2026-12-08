"""Read-only Clash Verge Rev & environment inspector for autonomous agent setup.

Outputs strictly sanitized JSON with NO subscription URLs, server hosts, IPs, or secrets.
"""

from collections import Counter
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

import engine  # noqa: E402


def main():
    cfg_path = engine._resolve_config_path()
    clash_config_found = cfg_path.is_file()

    mihomo_path = None
    try:
        mihomo_path = str(engine.kernel())
    except FileNotFoundError:
        pass

    data = {}
    if clash_config_found:
        try:
            data = engine.read_config() or {}
        except Exception:
            data = {}

    proxy_names = [
        p.get("name", "")
        for p in (data.get("proxies") or [])
        if isinstance(p, dict) and isinstance(p.get("name"), str)
    ]

    overseas = [n for n in proxy_names if engine.is_overseas_allowed(n)]
    residential = [n for n in overseas if engine.is_residential(n)]
    auto_candidates = engine.select_candidates(proxy_names, mode="auto")

    region_counts = dict(Counter(engine.node_region(n) for n in auto_candidates))
    recommended_filter_mode = "residential" if len(residential) >= 2 else "all"

    if region_counts.get("TW", 0) > 0 and region_counts.get("US", 0) > 0:
        recommended_region_lock = "TW_US"
    elif region_counts.get("TW", 0) > 0:
        recommended_region_lock = "TW"
    elif region_counts.get("US", 0) > 0:
        recommended_region_lock = "US"
    else:
        recommended_region_lock = "ALL"

    groups = {
        g.get("name"): g
        for g in (data.get("proxy-groups") or [])
        if isinstance(g, dict) and isinstance(g.get("name"), str)
    }

    mihomo_version = ""
    api_running = False
    try:
        api = engine.live_api(data)
        ver = api.request("/version")
        mihomo_version = str(ver.get("version") or "")
        api_running = True
    except Exception:
        pass

    profiles_yaml = cfg_path.parent / "profiles.yaml"
    output = {
        "clash_config_found": clash_config_found,
        "clash_config_dir": "%APPDATA%\\io.github.clash-verge-rev.clash-verge-rev"
        if "io.github.clash-verge-rev" in str(cfg_path)
        else cfg_path.parent.name,
        "profiles_yaml_exists": profiles_yaml.is_file(),
        "mihomo_found": bool(mihomo_path),
        "mihomo_version": mihomo_version,
        "clash_pipe_running": api_running,
        "total_proxies": len(proxy_names),
        "residential_count": len(residential),
        "overseas_count": len(overseas),
        "region_counts": region_counts,
        "recommended_filter_mode": "auto",
        "detected_style": recommended_filter_mode,
        "recommended_region_lock": recommended_region_lock,
        "has_google_group": engine.GEMINI.group in groups,
        "has_chatgpt_group": engine.CHATGPT.group in groups,
        "sample_node_names": auto_candidates[:15],
        "antigravity_installed": (engine.ANTIGRAVITY_ROOT / "resources" / "app.asar").is_file(),
        "node_js_found": bool(engine._find_node()),
    }
    print(json.dumps(output, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
