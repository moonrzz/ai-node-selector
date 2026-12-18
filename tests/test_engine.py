"""Unit & regression tests for subscription-agnostic engine logic."""

import http.client
from pathlib import Path
import sys
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

import engine  # noqa: E402


def test_subscription_agnostic_candidate_selection():
    # Case 1: Residential subscription -> auto prefers residential nodes, excludes HK/CN/notice
    res_pool = [
        "Traffic Remaining: 120 GB",
        "Expire Date: 2027-01-01",
        "香港家宽-01 🇭🇰",
        "HK Residential 02",
        "TW-HiNet-Residential-01 🇹🇼",
        "TW-Seednet-Home-02 🇹🇼",
        "US-ATT-Static-ISP-01 🇺🇸",
        "US-LA-Standard-01 🇺🇸",
        "JP-Tokyo-Residential-01 🇯🇵",
    ]
    picked = engine.select_candidates(res_pool, mode="auto")
    assert picked == [
        "TW-HiNet-Residential-01 🇹🇼",
        "TW-Seednet-Home-02 🇹🇼",
        "US-ATT-Static-ISP-01 🇺🇸",
        "JP-Tokyo-Residential-01 🇯🇵",
    ], picked

    # Case 2: Standard subscription without residential labels -> auto falls back to all non-blocked overseas
    std_pool = [
        "官网地址: example.invalid",
        "香港 IEPL 01 🇭🇰",
        "澳门专线 🇲🇴",
        "TW Taipei 01 🇹🇼",
        "US Los Angeles 02 🇺🇸",
        "JP Tokyo 03 🇯🇵",
        "SG Singapore 04 🇸🇬",
    ]
    picked_std = engine.select_candidates(std_pool, mode="auto")
    assert picked_std == [
        "TW Taipei 01 🇹🇼",
        "US Los Angeles 02 🇺🇸",
        "JP Tokyo 03 🇯🇵",
        "SG Singapore 04 🇸🇬",
    ], picked_std

    # Case 3: Explicit 'all' includes both standard and residential overseas nodes
    picked_all = engine.select_candidates(res_pool, mode="all")
    assert "US-LA-Standard-01 🇺🇸" in picked_all
    assert "香港家宽-01 🇭🇰" not in picked_all


def test_region_and_line_tags():
    assert engine.node_region("TW Taipei HiNet 01") == "TW"
    assert engine.node_region("US San Jose Static") == "US"
    assert engine.node_region("SG-01 狮城") == "SG"
    assert engine.node_region("Tokyo-Relay-02 🇯🇵") == "JP"

    assert engine.node_line_tag("【1.5x】中转|台湾家宽") == "1.5x中转"
    assert engine.node_line_tag("【8x】透传专线|美国静态") == "8x专线"
    assert engine.node_line_tag("[01] HY2 TW", "hysteria2") == "HY2"
    assert engine.node_line_tag("CF加速 US Backup") == "CF加速"
    assert engine.node_line_tag("US-LA-01", "vless") == "VLESS"


def test_per_service_default_region_locks_and_loopback_regex():
    assert engine.default_region_lock("gemini") == "TW_US"
    assert engine.default_region_lock("chatgpt") == "US_TW"

    assert engine._LOOPBACK_URL_RE.match("http://127.0.0.1:7897")
    assert engine._LOOPBACK_URL_RE.match("https://localhost:7890/")
    assert engine._LOOPBACK_URL_RE.match("http://[::1]:7897")
    assert not engine._LOOPBACK_URL_RE.match("http://198.51.100.10:8080")
    assert not engine._LOOPBACK_URL_RE.match("http://proxy.corp.invalid:3128")


def test_tiered_failover_and_safe_recovery():
    tw1 = "TW-Home-01 🇹🇼"
    tw2 = "TW-Home-02 🇹🇼"
    us_st = "US-Static-ISP-01 🇺🇸"
    us_bk = "US-Backup-LA-01 🇺🇸"
    names = [tw1, tw2, us_st, us_bk]

    assert engine.PRIMARY_STATIC_NODE == ""
    assert engine.node_priority_tier(tw1, "TW_US") == 0
    assert engine.node_priority_tier(us_st, "TW_US") == 1
    assert engine.node_priority_tier(us_bk, "TW_US") == 2

    rank = engine.Ranking()
    for _ in range(2):
        rank.commit({tw1: 540, tw2: 680, us_st: 210, us_bk: 250})

    # Picks TW_US tier 0 despite higher latency than US
    chosen, _, kind = rank.choose_with_reason(names, engine.PASS, True, 2000.0, "failover", None, "TW_US")
    assert chosen == tw1 and kind == "init", (chosen, kind)

    # Same-region failover TW1 -> TW2
    for _ in range(3):
        rank.commit({tw1: None})
    chosen, reason, kind = rank.choose_with_reason(names, tw1, True, 3000.0, "failover", None, "TW_US")
    assert chosen == tw2 and kind == "failover", (chosen, reason, kind)

    # All TW down -> US Static
    for _ in range(3):
        rank.commit({tw2: None})
    chosen, reason, kind = rank.choose_with_reason(names, tw2, True, 4000.0, "failover", None, "TW_US")
    assert chosen == us_st and kind == "failover", (chosen, reason, kind)

    # All TW + US Static down -> US Backup
    for _ in range(3):
        rank.commit({us_st: None})
    chosen, reason, kind = rank.choose_with_reason(names, us_st, True, 5000.0, "failover", None, "TW_US")
    assert chosen == us_bk and kind == "failover", (chosen, reason, kind)

    # Safe recovery back to TW respects cooldown
    for _ in range(6):
        rank.commit({tw1: 500})
    rank.last_change = 5800.0
    chosen, _, _ = rank.choose_with_reason(names, us_bk, True, 6000.0, "failover", None, "TW_US")
    assert chosen == us_bk

    chosen, _, kind = rank.choose_with_reason(names, us_bk, True, 6500.0, "failover", None, "TW_US")
    assert chosen == tw1 and kind == "recover", (chosen, kind)


def test_brownout_failover_with_intermittent_drops():
    us_st = "US-Static-ISP-01 🇺🇸"
    us_bk = "US-Backup-02 🇺🇸"
    tw1 = "TW-Home-01 🇹🇼"
    names = [us_st, us_bk, tw1]

    rank = engine.Ranking()
    # Seed 2 healthy checks on backup & TW, and 2/3 (66.7%) on active us_st -> 1 blip stays!
    for _ in range(2):
        rank.commit({us_st: 400, us_bk: 450, tw1: 550})
    rank.commit({us_st: None})
    rank.active_failures = 1
    chosen, _, kind = rank.choose_with_reason(names, us_st, False, 100.0, "failover", None, "US_TW")
    assert chosen == us_st and kind == "", (chosen, kind)

    # Lucky pass resets active_failures to 0, followed by 1 more drop -> 2/4 = 50% (< 65%) triggers brownout failover!
    rank.active_failures = 0
    rank.samples[us_st].append(420)
    rank.active_failures = 1
    rank.samples[us_st].append(None)
    chosen, reason, kind = rank.choose_with_reason(names, us_st, False, 130.0, "failover", None, "US_TW")
    assert chosen == us_bk and kind == "failover" and "丢包不稳定" in reason, (chosen, reason, kind)


def test_strict_payload_delay_requires_all_attempts():
    class FakeApi:
        probe_port = 12345
        probe_lock = engine.threading.Lock()

        def select(self, node, group):
            pass

    class FakeResp:
        def __init__(self, status):
            self.status = status

        def read(self, _n):
            return b""

    def run_with_statuses(statuses):
        idx = {"n": 0}
        lock = engine.threading.Lock()

        class FakeConn:
            def __init__(self, *_a, **_kw):
                with lock:
                    i = idx["n"]
                    idx["n"] += 1
                self._status = statuses[i]

            def set_tunnel(self, *_a):
                pass

            def request(self, *_a, **_kw):
                if self._status == "EXC":
                    raise TimeoutError("handshake timed out")

            def getresponse(self):
                return FakeResp(self._status)

            def close(self):
                pass

        with patch.object(http.client, "HTTPSConnection", FakeConn):
            return engine.payload_delay(FakeApi(), "node-a", "codex_ws")

    # 3 attempts for codex_ws: 1 failure -> None; all 3 pass -> positive int ms
    assert run_with_statuses([405, "EXC", 405]) is None
    res = run_with_statuses([405, 426, 405])
    assert isinstance(res, int) and res >= 1, res


def test_probe_config_has_tcp_concurrent_and_no_dns():
    cfg = {
        "dns": {"enable": True, "enhanced-mode": "fake-ip"},
        "proxies": [
            {"name": "TW-01 🇹🇼", "type": "vless", "server": "tw.example.invalid", "port": 443},
            {"name": "US-01 🇺🇸", "type": "vless", "server": "us.example.invalid", "port": 443},
        ],
    }
    pcfg = engine.probe_config(cfg, ["TW-01 🇹🇼", "US-01 🇺🇸"])
    assert pcfg["tcp-concurrent"] is True
    assert "dns" not in pcfg
    assert pcfg["tun"] == {"enable": False}


if __name__ == "__main__":
    test_subscription_agnostic_candidate_selection()
    test_region_and_line_tags()
    test_per_service_default_region_locks_and_loopback_regex()
    test_tiered_failover_and_safe_recovery()
    test_brownout_failover_with_intermittent_drops()
    test_strict_payload_delay_requires_all_attempts()
    test_probe_config_has_tcp_concurrent_and_no_dns()
    print("ALL_REPO_UNIT_TESTS_PASSED")
