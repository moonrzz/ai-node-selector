"""Shared private Mihomo probe engine and anti-risk-control selector logic."""

from collections import defaultdict, deque
from concurrent.futures import ThreadPoolExecutor, as_completed
import ctypes
from dataclasses import dataclass
from hashlib import sha256
import http.client
import io
from itertools import takewhile
import json
import math
import os
from pathlib import Path
import re
import shutil
import socket
import ssl
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from urllib.parse import quote, urlencode, urlsplit
from uuid import uuid4
import winreg

import pywintypes
import win32api
import win32con
import win32event
import win32file
import win32job
import win32pipe
import yaml


GROUP = "Google 稳定优选"
PASS = "PASS"
PRIMARY = "https://www.gstatic.com/generate_204"
BACKEND = "https://daily-cloudcode-pa.googleapis.com/"
DATA_DIR = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "AINodeSelector"
SETTINGS_PATH = DATA_DIR / "settings.json"
HISTORY_PATH = DATA_DIR / "history.json"
PROXY_GUARD_LOG = DATA_DIR / "proxy_guard.log"
PROFILE_CONFIG_PATH = DATA_DIR / "profile_config.json"
ANTIGRAVITY_ROOT = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "Programs" / "antigravity"
_LOCAL_GUARD_DEPLOY = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "AntigravityProxyGuard" / "deploy.cjs"
_BUNDLED_DEPLOY = Path(__file__).resolve().parent.parent / "antigravity-proxy-guard" / "deploy.cjs"
DEPLOY_SCRIPT = _LOCAL_GUARD_DEPLOY if _LOCAL_GUARD_DEPLOY.is_file() else _BUNDLED_DEPLOY
MAX_HISTORY = 500

_DEFAULT_PROFILE_CONFIG = {
    "filter_mode": "auto",
    "primary_node": "",
    "primary_pattern": r"static|静态|住宅|家宽|isp|at&t",
    "backup_pattern": r"backup|备用|los\s*angeles|洛杉矶|san\s*jose|圣何塞|seattle|西雅图",
    "default_region_lock": "",
    "default_region_locks": {"gemini": "TW_US", "chatgpt": "US_TW"},
    "clash_config_path": "",
    "mihomo_path": "",
}


def load_profile_config():
    """Load optional user/agent profile_config.json overrides with safe subscription-agnostic defaults."""
    cfg = dict(_DEFAULT_PROFILE_CONFIG)
    candidates = [PROFILE_CONFIG_PATH]
    exe_dir = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent.parent
    candidates.append(exe_dir / "profile_config.json")
    candidates.append(Path(__file__).resolve().parent / "profile_config.json")
    for path in candidates:
        try:
            if path.is_file():
                raw = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    for key in _DEFAULT_PROFILE_CONFIG:
                        if key in raw and raw[key] is not None:
                            cfg[key] = raw[key]
                break
        except Exception:
            pass
    return cfg


def _resolve_config_path():
    cfg = load_profile_config()
    custom = str(cfg.get("clash_config_path") or "").strip()
    if custom and Path(custom).is_file():
        return Path(custom)
    candidates = [
        Path(os.environ.get("APPDATA", str(Path.home()))) / "io.github.clash-verge-rev.clash-verge-rev" / "clash-verge.yaml",
        Path.home() / ".config" / "clash-verge" / "clash-verge.yaml",
    ]
    for path in candidates:
        if path.is_file():
            return path
    return candidates[0]


CONFIG = _resolve_config_path()

ALL_INTERVAL = 300       # 5 min between full scans to avoid excessive probing noise
ACTIVE_INTERVAL = 30     # 30s active node real-payload check
SMART_COOLDOWN = 600     # 10 min minimum cooldown in smart mode / tier recovery to reduce IP churn
FAILOVER_THRESHOLD = 3   # 3 consecutive active failures before failover
HTTP_SIZE_LIMIT = 16 * 1024 * 1024
PROBE_GROUP = "PROBE_SELECT"
AG_POST_PAYLOAD = b'{"probe":"' + (b"a" * 16384) + b'"}'
PROBE_SSL_CONTEXT = ssl.create_default_context()

_PROFILE_CFG = load_profile_config()
PRIMARY_STATIC_NODE = str(_PROFILE_CFG.get("primary_node") or "").strip()
PRIMARY_STATIC_PATTERN = re.compile(
    str(_PROFILE_CFG.get("primary_pattern") or _DEFAULT_PROFILE_CONFIG["primary_pattern"]),
    re.IGNORECASE,
)
US_BACKUP_PATTERN = re.compile(
    str(_PROFILE_CFG.get("backup_pattern") or _DEFAULT_PROFILE_CONFIG["backup_pattern"]),
    re.IGNORECASE,
)


def default_region_lock(service_key="gemini"):
    locks = _PROFILE_CFG.get("default_region_locks")
    if isinstance(locks, dict) and service_key in locks:
        val = str(locks[service_key] or "").strip().upper()
    else:
        val = str(_PROFILE_CFG.get("default_region_lock") or "").strip().upper()
    if not val:
        val = "US_TW" if service_key == "chatgpt" else "TW_US"
    return val if val in ("TW_US", "US_TW", "TW", "US", "JP", "SG", "CA", "GB", "ALL") else "TW_US"


# Regions disallowed or high-risk for OpenAI / Google AI services
BLOCKED_EGRESS_LOCS = frozenset({"CN", "HK", "MO", "RU", "BY", "IR", "KP", "CU", "SY"})

SUBSCRIPTION_NOTICE = re.compile(
    r"^(?:剩余流量|距离下次重置|套餐到期|流量剩余|下次重置|剩余时间|订阅到期|到期时间|"
    r"官网地址|官网|群组|频道|更新订阅|教程|Traffic|Expire|Reset|Official|Website|Notice)|"
    r"(?:官网地址|官网|防失联|剩余流量|距离下次重置|套餐到期|订阅到期|到期时间|更新订阅|t\.me/|https?://|traffic\s*remaining|expire\s*date)",
    re.IGNORECASE,
)
RESIDENTIAL_LABEL = re.compile(
    r"家宽|家寬|家庭宽带|家庭寬帶|住宅宽带|住宅寬帶|\bisp\b|\bstatic\b|静态|靜態|"
    r"\bresidential\b|\bhome(?:[ -]+(?:ip|isp|net|broadband|node)|[ -]*\d+)\b",
    re.IGNORECASE,
)
NOT_RESIDENTIAL = re.compile(r"非(?:家宽|家寬|住宅)")
HONG_KONG = re.compile(r"香港|hong[ -]*kong|🇭🇰|(?<![a-z])hk(?![a-z])", re.IGNORECASE)
BLOCKED_NAME_REGION = re.compile(
    r"香港|hong[ -]*kong|🇭🇰|(?<![a-z])hk(?![a-z])|"
    r"澳门|澳門|macau|🇲🇴|"
    r"俄罗斯|俄羅斯|russia|🇷🇺|"
    r"(?:中国|中國|\bchina\b)(?!.*(?:台湾|臺灣|台灣|taiwan))",
    re.IGNORECASE,
)
ALLOWED_REGION = re.compile(
    r"台湾|臺灣|台灣|美国|美國|洛杉矶|洛杉磯|圣何塞|西雅图|纽约|芝加哥|达拉斯|硅谷|"
    r"加拿大|温哥华|多伦多|英国|英國|伦敦|日本|东京|大阪|韩国|韓國|首尔|"
    r"新加坡|狮城|澳大利亚|澳大利亞|澳洲|悉尼|新西兰|紐西蘭|德国|德國|法兰克福|"
    r"法国|法國|巴黎|荷兰|荷蘭|阿姆斯特丹|菲律宾|菲律賓|马来西亚|馬來西亞|泰国|泰國|"
    r"印度|印尼|越南|意大利|義大利|"
    r"taiwan|taipei|kaohsiung|hinet|seednet|"
    r"united\s*states|\busa\b|los\s*angeles|san\s*jose|seattle|silicon\s*valley|new\s*york|dallas|chicago|ashburn|miami|"
    r"canada|toronto|vancouver|united\s*kingdom|london|japan|tokyo|osaka|korea|seoul|"
    r"singapore|australia|sydney|germany|frankfurt|france|paris|netherlands|amsterdam|"
    r"🇹🇼|🇺🇸|🇨🇦|🇬🇧|🇯🇵|🇰🇷|🇸🇬|🇦🇺|🇳🇿|🇩🇪|🇫🇷|🇳🇱|🇵🇭|🇲🇾|🇹🇭|🇮🇳|🇮🇩|🇻🇳|🇮🇹",
    re.IGNORECASE,
)

REGION_PATTERNS = (
    ("TW", re.compile(r"台湾|臺灣|台灣|taiwan|taipei|kaohsiung|hinet|seednet|(?<![a-z.])tw(?![a-z.])|🇹🇼", re.IGNORECASE)),
    ("US", re.compile(
        r"美国|美國|洛杉矶|洛杉磯|圣何塞|西雅图|纽约|达拉斯|芝加哥|硅谷|"
        r"united\s*states|\busa\b|los\s*angeles|san\s*jose|seattle|silicon\s*valley|"
        r"new\s*york|dallas|chicago|ashburn|miami|(?<![a-z.])us(?![a-z.])|🇺🇸",
        re.IGNORECASE,
    )),
    ("JP", re.compile(r"日本|东京|大阪|japan|tokyo|osaka|(?<![a-z.])jp(?![a-z.])|🇯🇵", re.IGNORECASE)),
    ("KR", re.compile(r"韩国|韓國|首尔|korea|seoul|(?<![a-z.])kr(?![a-z.])|🇰🇷", re.IGNORECASE)),
    ("SG", re.compile(r"新加坡|狮城|singapore|(?<![a-z.])sg(?![a-z.])|🇸🇬", re.IGNORECASE)),
    ("CA", re.compile(r"加拿大|温哥华|多伦多|canada|vancouver|toronto|(?<![a-z.])ca(?![a-z.])|🇨🇦", re.IGNORECASE)),
    ("GB", re.compile(r"英国|英國|伦敦|united\s*kingdom|london|(?<![a-z.])(uk|gb)(?![a-z.])|🇬🇧", re.IGNORECASE)),
    ("DE", re.compile(r"德国|德國|法兰克福|germany|frankfurt|(?<![a-z.])de(?![a-z.])|🇩🇪", re.IGNORECASE)),
    ("NL", re.compile(r"荷兰|荷蘭|阿姆斯特丹|netherlands|amsterdam|(?<![a-z.])nl(?![a-z.])|🇳🇱", re.IGNORECASE)),
    ("AU", re.compile(r"澳大利亚|澳大利亞|澳洲|悉尼|australia|sydney|(?<![a-z.])au(?![a-z.])|🇦🇺", re.IGNORECASE)),
)

REGION_NAMES = {
    "TW_US": "台湾优先→美静→美备",
    "US_TW": "美静优先→美备→台兜底",
    "ALL": "全部海外",
    "TW": "台湾",
    "US": "美国",
    "JP": "日本",
    "KR": "韩国",
    "SG": "新加坡",
    "CA": "加拿大",
    "GB": "英国",
    "DE": "德国",
    "NL": "荷兰",
    "AU": "澳大利亚",
    "OTHER": "其他海外",
}

TIER_LABELS_TW_US = {
    0: "★ 台湾优先",
    1: "美静兜底",
    2: "美备兜底",
    3: "其他海外",
}

TIER_LABELS_US_TW = {
    0: "★ 主用静态",
    1: "美静态备",
    2: "美国备用",
    3: "台湾兜底",
    4: "其他海外",
}

TIER_LABELS = TIER_LABELS_TW_US

CF_PATTERN = re.compile(r"cf加速|cloudflare", re.IGNORECASE)


@dataclass(frozen=True)
class Service:
    key: str
    name: str
    subtitle: str
    group: str
    probes: tuple
    description: str
    payload_probe: str = ""


GEMINI = Service(
    "gemini",
    "Gemini",
    "Antigravity · Google AI",
    GROUP,
    ((PRIMARY, "204"), (BACKEND, "404")),
    "16KB 实流 POST + 真实出口地区验证",
    "antigravity_post",
)
CHATGPT = Service(
    "chatgpt",
    "ChatGPT",
    "Codex · OpenAI",
    "ChatGPT 稳定优选",
    (("https://chatgpt.com/", "200"), ("https://auth.openai.com/", "200/301/302/303/307/308")),
    "Codex WebSocket Upgrade + 真实出口地区验证",
    "codex_ws",
)


def is_residential(name):
    return (
        bool(RESIDENTIAL_LABEL.search(name))
        and not NOT_RESIDENTIAL.search(name)
        and not SUBSCRIPTION_NOTICE.match(name.lstrip())
    )


def is_overseas_allowed(name):
    if not isinstance(name, str) or not name.strip():
        return False
    if SUBSCRIPTION_NOTICE.match(name.lstrip()):
        return False
    if BLOCKED_NAME_REGION.search(name):
        return False
    if ALLOWED_REGION.search(name):
        return True
    return node_region(name) != "OTHER"


def select_candidates(names, mode=None):
    """Select eligible proxy candidates in a subscription-agnostic way.

    mode:
      - 'residential': strictly residential-labeled non-blocked overseas nodes
      - 'all': all non-notice, non-blocked overseas nodes
      - 'auto' (default): residential-labeled if >= 2 exist, else fallback to all non-blocked overseas nodes
    """
    eff_mode = (mode or str(_PROFILE_CFG.get("filter_mode") or "auto")).strip().lower()
    overseas = [n for n in names if is_overseas_allowed(n)]
    residential = [n for n in overseas if is_residential(n)]
    if eff_mode == "residential":
        return residential
    if eff_mode == "all":
        return overseas
    return residential if len(residential) >= 2 else overseas


def is_candidate(name):
    return is_overseas_allowed(name) and is_residential(name)


def is_cf_node(name):
    return bool(CF_PATTERN.search(name))


def node_region(name):
    for code, pattern in REGION_PATTERNS:
        if pattern.search(name):
            return code
    return "OTHER"


def matches_region_lock(name, region_lock):
    if not region_lock or region_lock == "ALL":
        return True
    reg = node_region(name)
    if region_lock in ("TW_US", "US_TW"):
        return reg in ("TW", "US")
    return reg == region_lock


def node_priority_tier(name, region_lock="TW_US"):
    """Priority tier for tiered residential / ISP routing.

    TW_US (default, Taiwan-First -> US Static/Primary -> US Backup):
      0: Taiwan nodes
      1: US primary / static residential nodes
      2: Other US nodes
      3: Other overseas nodes

    US_TW (US-Static -> US-Backup -> Taiwan-Fallback):
      0: Exact preferred primary node (if configured via profile_config.json)
      1: Other US static / primary nodes
      2: Other US backup nodes
      3: Taiwan fallback nodes
      4: Other overseas nodes
    """
    reg = node_region(name)
    is_exact_primary = bool(PRIMARY_STATIC_NODE) and name == PRIMARY_STATIC_NODE
    if region_lock == "US_TW":
        if is_exact_primary:
            return 0
        if reg == "US":
            return 1 if PRIMARY_STATIC_PATTERN.search(name) else 2
        if reg == "TW":
            return 3
        return 4

    # Default TW_US
    if reg == "TW":
        return 0
    if reg == "US":
        if is_exact_primary or PRIMARY_STATIC_PATTERN.search(name):
            return 1
        return 2
    return 3


def tier_label(tier, region_lock="TW_US"):
    labels = TIER_LABELS_US_TW if region_lock == "US_TW" else TIER_LABELS_TW_US
    return labels.get(tier, "其他")


def region_name(code):
    return REGION_NAMES.get(code, code or "未知")


def node_line_tag(name, proxy_type=""):
    lower = name.lower()
    if "hy2" in lower or proxy_type == "hysteria2":
        return "HY2"
    if "cf加速" in lower or "cloudflare" in lower or re.search(r"(?<![a-z])cf(?![a-z])", lower):
        return "CF加速"
    mult = re.search(r"(\d+(?:\.\d+)?)\s*x", lower)
    if "透传" in name or "专线" in name or "iplc" in lower or "iepl" in lower:
        return f"{mult.group(1)}x专线" if mult else "专线"
    if "中转" in name or "relay" in lower:
        return f"{mult.group(1)}x中转" if mult else "中转"
    if mult:
        return f"{mult.group(1)}x"
    return (proxy_type or "代理").upper()


class ApiError(Exception):
    def __init__(self, status):
        self.status = status
        super().__init__(f"Mihomo API HTTP {status}")


def operation(handle, callback, deadline):
    state = pywintypes.OVERLAPPED()
    event = win32event.CreateEvent(None, True, False, None)
    state.hEvent = event
    try:
        status, buffer = callback(state)
        if status not in (0, 997):
            raise OSError(f"Windows 管道 I/O 状态 {status}")
        remaining = max(0, math.ceil((deadline - time.monotonic()) * 1000))
        if win32event.WaitForSingleObject(event, remaining) != 0:
            cancelled = False
            try:
                win32file.CancelIo(handle)
                cancelled = True
            except (pywintypes.error, OSError):
                pass
            if cancelled:
                try:
                    win32file.GetOverlappedResult(handle, state, True)
                except pywintypes.error:
                    pass
            raise TimeoutError("Mihomo 管道请求超时")
        return buffer, win32file.GetOverlappedResult(handle, state, False)
    finally:
        event.Close()


class PipeResponse:
    def __init__(self, data):
        self.data = data

    def makefile(self, _mode):
        return io.BytesIO(self.data)


class KernelHandle:
    def __init__(self, handle):
        self.handle = handle

    def __enter__(self):
        return self.handle

    def __exit__(self, *_error):
        self.handle.Close()


class PipeApi:
    def __init__(self, pipe, probe_port=None):
        if not isinstance(pipe, str) or not pipe.lower().startswith("\\\\.\\pipe\\"):
            raise ValueError("未找到本机 Mihomo 命名管道")
        self.pipe = pipe
        self.probe_port = probe_port
        self.probe_lock = threading.Lock()

    def connect(self, deadline):
        while time.monotonic() < deadline:
            remaining = math.ceil((deadline - time.monotonic()) * 1000)
            win32pipe.WaitNamedPipe(self.pipe, max(1, remaining))
            try:
                return win32file.CreateFile(
                    self.pipe,
                    win32con.GENERIC_READ | win32con.GENERIC_WRITE,
                    0,
                    None,
                    win32con.OPEN_EXISTING,
                    win32con.FILE_FLAG_OVERLAPPED,
                    None,
                )
            except pywintypes.error as error:
                if error.winerror != 231:
                    raise
                time.sleep(0.015)
        raise TimeoutError("Mihomo 管道繁忙")

    def request(self, path, method="GET", body=None, timeout=3):
        deadline = time.monotonic() + timeout
        payload = b"" if body is None else json.dumps(body, ensure_ascii=False).encode()
        wire = (
            f"{method} {path} HTTP/1.0\r\nHost: localhost\r\n"
            f"Connection: close\r\nContent-Type: application/json\r\n"
            f"Content-Length: {len(payload)}\r\n\r\n"
        ).encode("ascii") + payload
        try:
            handle = self.connect(deadline)
            with KernelHandle(handle):
                _, written = operation(handle, lambda state: win32file.WriteFile(handle, wire, state), deadline)
                if written != len(wire):
                    raise OSError("Mihomo 管道写入不完整")
                result = bytearray()
                read_buffer = win32file.AllocateReadBuffer(65536)
                while len(result) < HTTP_SIZE_LIMIT:
                    try:
                        buffer, count = operation(
                            handle, lambda state: win32file.ReadFile(handle, read_buffer, state), deadline
                        )
                    except pywintypes.error as error:
                        if error.winerror in (109, 232, 233):
                            break
                        raise
                    if not count:
                        break
                    result.extend(memoryview(buffer)[:count])
                else:
                    raise OSError("Mihomo API 响应超出限制")
        except pywintypes.error as error:
            raise OSError(f"无法访问 Mihomo 本机管道（Windows {error.winerror}）") from error
        with http.client.HTTPResponse(PipeResponse(result)) as response:
            response.begin()
            if response.status not in (200, 204):
                raise ApiError(response.status)
            data = response.read()
        return json.loads(data) if data else None

    def group(self, group=GROUP):
        try:
            return self.request("/proxies/" + quote(group, safe=""))
        except ApiError as error:
            if error.status == 404:
                raise RuntimeError(f"当前 Clash 订阅尚未加载 {group} 策略组") from error
            raise

    def select(self, node, group=GROUP):
        self.request("/proxies/" + quote(group, safe=""), "PUT", {"name": node})
        if self.group(group).get("now") != node:
            raise RuntimeError(f"Mihomo 未确认 {group} 的切换")

    def delay(self, node, url, expected, timeout_ms=6500):
        params = urlencode({"url": url, "expected": expected, "timeout": timeout_ms})
        try:
            result = self.request(f"/proxies/{quote(node, safe='')}/delay?{params}", timeout=max(8, timeout_ms / 1000 + 2.5))
            delay = result.get("delay") if isinstance(result, dict) else None
            return delay if isinstance(delay, int) and 0 < delay < 65535 else None
        except ApiError as error:
            if error.status in (503, 504):
                return None
            raise


_config_lock = threading.Lock()
_config_stamp = None
_config_cached = None


def read_config():
    """Read clash-verge.yaml with mtime+size cache to avoid redundant YAML parses."""
    global _config_stamp, _config_cached
    cfg_path = CONFIG if CONFIG.is_file() else _resolve_config_path()
    with _config_lock:
        stat = cfg_path.stat()
        stamp = (stat.st_mtime_ns, stat.st_size)
        if _config_cached is not None and _config_stamp == stamp:
            return _config_cached
        data = yaml.safe_load(cfg_path.read_bytes())
        _config_stamp = stamp
        _config_cached = data
        return data


def live_api(config):
    return PipeApi(config.get("external-controller-pipe"))


def kernel():
    custom = str(load_profile_config().get("mihomo_path") or "").strip()
    candidates = []
    if custom:
        candidates.append(Path(custom))
    for base in (os.environ.get("ProgramFiles", ""), os.environ.get("LOCALAPPDATA", "")):
        if base:
            candidates.append(Path(base) / "Clash Verge" / "verge-mihomo.exe")
            candidates.append(Path(base) / "Programs" / "Clash Verge" / "verge-mihomo.exe")
            candidates.append(Path(base) / "Clash Verge Rev" / "verge-mihomo.exe")
            candidates.append(Path(base) / "Programs" / "Clash Verge Rev" / "verge-mihomo.exe")
    for bin_name in ("verge-mihomo", "mihomo"):
        found = shutil.which(bin_name)
        if found:
            candidates.append(Path(found))
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise FileNotFoundError("未找到 Clash Verge 安装目录里的 verge-mihomo.exe")


def pick_free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def probe_config(config, names):
    by_name = {node["name"]: node for node in config.get("proxies", [])}
    if set(names) - by_name.keys():
        raise RuntimeError("当前订阅含外部提供器节点，独立测试需要节点以内联 proxies 形式提供")
    nodes = [by_name[name] for name in names]
    if any(node.get("dialer-proxy") for node in nodes):
        raise RuntimeError("当前订阅含 dialer-proxy 链式节点，需要为其补充独立测速配置")
    return {
        "mode": "rule",
        "log-level": "silent",
        "ipv6": False,
        "allow-lan": False,
        "bind-address": "127.0.0.1",
        "tcp-concurrent": True,
        "unified-delay": False,
        "proxies": nodes,
        "proxy-groups": [{"name": PROBE_GROUP, "type": "select", "proxies": list(names)}],
        "rules": [f"MATCH,{PROBE_GROUP}"],
        "tun": {"enable": False},
    }


class ProbeCore:
    """Thread-safe isolated Mihomo kernel shared across services."""

    def __init__(self):
        self._lock = threading.Lock()
        self.process = None
        self.folder = None
        self.job = None
        self.signature = None
        self.api = None

    def start(self, config):
        with self._lock:
            blob = json.dumps(config, ensure_ascii=False).encode()
            signature = sha256(blob).digest()
            if self.process and self.process.poll() is None and signature == self.signature:
                return self.api
            self._close_locked()
            self.folder = Path(tempfile.mkdtemp(prefix="ai-node-probe-"))
            try:
                port = pick_free_port()
                runtime_config = dict(config)
                runtime_config["mixed-port"] = port
                settings = self.folder / "probe.json"
                settings.write_bytes(json.dumps(runtime_config, ensure_ascii=False).encode())
                pipe = "\\\\.\\pipe\\ai-node-probe-" + uuid4().hex
                self.job = win32job.CreateJobObject(None, "AINodeProbe-" + uuid4().hex)
                limits = win32job.QueryInformationJobObject(self.job, win32job.JobObjectExtendedLimitInformation)
                limits["BasicLimitInformation"]["LimitFlags"] |= win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
                win32job.SetInformationJobObject(self.job, win32job.JobObjectExtendedLimitInformation, limits)
                self.process = subprocess.Popen(
                    [str(kernel()), "-d", str(self.folder), "-f", str(settings), "-ext-ctl-pipe", pipe],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
                with KernelHandle(
                    win32api.OpenProcess(
                        win32con.PROCESS_SET_QUOTA | win32con.PROCESS_TERMINATE, False, self.process.pid
                    )
                ) as process_handle:
                    win32job.AssignProcessToJobObject(self.job, process_handle)
                api = PipeApi(pipe, probe_port=port)
                deadline = time.monotonic() + 8
                while time.monotonic() < deadline and self.process.poll() is None:
                    try:
                        api.request("/version", timeout=1)
                    except OSError:
                        time.sleep(0.15)
                    else:
                        settings.unlink(missing_ok=True)
                        self.signature, self.api = signature, api
                        return api
                raise RuntimeError("独立测速内核未能启动")
            except Exception:
                self._close_locked()
                raise

    def close(self):
        with self._lock:
            self._close_locked()

    def _close_locked(self):
        if self.job:
            self.job.Close()
            self.job = None
        if self.process:
            if self.process.poll() is None:
                self.process.terminate()
            try:
                self.process.wait(timeout=4)
            except subprocess.TimeoutExpired:
                self.process.kill()
        self.process, self.signature, self.api = None, None, None
        if self.folder:
            for attempt in range(6):
                try:
                    shutil.rmtree(self.folder)
                    self.folder = None
                    break
                except PermissionError:
                    if attempt == 5:
                        break
                    time.sleep(0.1)


@dataclass(frozen=True)
class Metrics:
    samples: int
    success: float
    latency: float
    jitter: float
    failures: int

    @property
    def score(self):
        return self.latency + self.jitter * 1.5 + (1 - self.success) * 2400


class Ranking:
    def __init__(self):
        self.samples = defaultdict(lambda: deque(maxlen=8))
        self.egress = {}  # node -> {"loc": "TW", "colo": "KHH", "ip": "..."}
        self.blocked = {}  # node -> blocked loc reason
        self.active_failures = 0
        self.last_change = 0
        self.contender = None

    def commit(self, results, egress_map=None, blocked_map=None):
        for node, delay in results.items():
            self.samples[node].append(delay)
        if egress_map:
            self.egress.update(egress_map)
        if blocked_map is not None:
            for node, loc in blocked_map.items():
                if loc:
                    self.blocked[node] = loc
                else:
                    self.blocked.pop(node, None)

    def metric(self, node):
        history = list(self.samples[node])
        good = [sample for sample in history if sample is not None]
        consecutive = sum(1 for _ in takewhile(lambda sample: sample is None, reversed(history)))
        return Metrics(
            len(history),
            len(good) / len(history) if history else 0,
            statistics.median(good) if good else math.inf,
            statistics.pstdev(good) if len(good) > 1 else 0,
            consecutive,
        )

    def _candidate_sort_key(self, item, region_lock="TW_US"):
        node, m = item
        if region_lock == "TW_US":
            tier = node_priority_tier(node, "TW_US")
            eg = self.egress.get(node)
            expected_loc = "TW" if tier == 0 else ("US" if tier in (1, 2) else None)
            eg_mismatch = 1 if (expected_loc and eg and eg.get("loc") and eg.get("loc") != expected_loc) else 0
            static_pref = 0 if (tier != 1 or node == PRIMARY_STATIC_NODE) else 1
            backup_pref = 0 if (tier != 2 or US_BACKUP_PATTERN.search(node)) else 1
            return (tier, eg_mismatch, static_pref, backup_pref, m.score)
        if region_lock == "US_TW":
            tier = node_priority_tier(node, "US_TW")
            eg = self.egress.get(node)
            eg_mismatch = 1 if (tier in (1, 2) and eg and eg.get("loc") and eg.get("loc") != "US") else 0
            backup_pref = 0 if (tier != 2 or US_BACKUP_PATTERN.search(node)) else 1
            return (tier, eg_mismatch, backup_pref, m.score)
        return (m.score,)

    def ranked(self, names, region_lock="ALL"):
        items = [(node, self.metric(node)) for node in names]
        if region_lock in ("TW_US", "US_TW"):
            return sorted(
                items,
                key=lambda item: (
                    node_priority_tier(item[0], region_lock),
                    0 if (item[1].samples and item[1].success >= 0.75 and item[1].failures == 0 and item[0] not in self.blocked) else 1,
                    0 if (region_lock == "TW_US" and item[0] == PRIMARY_STATIC_NODE) else 1,
                    item[1].score,
                ),
            )
        return sorted(items, key=lambda item: item[1].score)

    def _same_region_first(self, candidates, preferred_region):
        if not preferred_region or preferred_region == "OTHER":
            return candidates
        same = [item for item in candidates if node_region(item[0]) == preferred_region]
        other = [item for item in candidates if node_region(item[0]) != preferred_region]
        return same + other

    def choose_with_reason(self, names, current, full_round, now, policy="failover", pinned=None, region_lock="TW_US"):
        """Anti-risk-control & tiered failover node selector returning (chosen_node, reason, kind)."""
        if pinned and pinned in names:
            return pinned, "手动固定节点", "manual"

        raw_items = [(node, self.metric(node)) for node in names]
        candidates = [
            item
            for item in raw_items
            if item[1].success >= 0.75 and item[1].failures == 0 and item[0] not in self.blocked
        ]
        candidates.sort(key=lambda item: self._candidate_sort_key(item, region_lock))
        tiered = region_lock in ("TW_US", "US_TW")

        def pick_tier_reason(target_node, prefix=""):
            t = node_priority_tier(target_node, region_lock)
            if region_lock == "TW_US":
                if t == 0:
                    return (prefix or "优先选入台湾家宽"), "init"
                if t == 1:
                    return (prefix + "台湾节点不可用，已兜底切换至美国静态家宽"), "failover"
                if t == 2:
                    return (prefix + "台湾与美国静态均不可用，已切换至美国备用家宽"), "failover"
            elif region_lock == "US_TW":
                if t in (0, 1):
                    return (prefix or "优先选入美国静态家宽"), "init"
                if t == 2:
                    return (prefix + "美国静态家宽不可用，已切换至美国备用家宽"), "failover"
                if t == 3:
                    return (prefix + "美国节点均不可用，已兜底切换至台湾家宽"), "failover"
            return (prefix or "首次实流优选"), "init"

        # Initial selection or current node removed/filtered out
        if current == PASS or current not in names:
            if not candidates:
                return PASS, "暂无通过实流验证的候选节点，回退原分流", "off"
            best_node = candidates[0][0]
            if current == PASS:
                reason, kind = pick_tier_reason(best_node)
            else:
                reason, kind = pick_tier_reason(best_node, "原节点不在当前筛选范围内，")
            return best_node, reason, kind

        # If current egress is detected in a blocked region (CN/HK/etc.), switch immediately
        if current in self.blocked:
            blocked_loc = self.blocked[current]
            others = [c for c in candidates if c[0] != current]
            if not tiered:
                others = self._same_region_first(others, node_region(current))
            if others:
                return others[0][0], f"出口落入受限地区 ({blocked_loc}) 自动切换", "failover"
            return PASS, f"出口落入受限地区 ({blocked_loc}) 且无备用节点，回退原分流", "off"

        current_metrics = self.metric(current)
        current_tier = node_priority_tier(current, region_lock)

        consecutive_fail = self.active_failures >= FAILOVER_THRESHOLD or current_metrics.failures >= FAILOVER_THRESHOLD
        brownout_fail = (
            current_metrics.samples >= 3
            and current_metrics.success < 0.65
            and (self.active_failures >= 1 or current_metrics.failures >= 1)
        )
        if consecutive_fail or brownout_fail:
            others = [c for c in candidates if c[0] != current]
            if not tiered:
                others = self._same_region_first(others, node_region(current))
            if others:
                target_node = others[0][0]
                target_tier = node_priority_tier(target_node, region_lock)
                fails = max(self.active_failures, current_metrics.failures)
                pct = round(current_metrics.success * 100)
                if region_lock == "TW_US":
                    if current_tier == 0 and target_tier == 0:
                        msg = (
                            f"当前台湾节点连续 {fails} 次失败，切换至另一台湾家宽"
                            if consecutive_fail
                            else f"当前台湾节点丢包不稳定（成功率 {pct}%），切换至另一台湾家宽"
                        )
                        return target_node, msg, "failover"
                    if current_tier == 0 and target_tier == 1:
                        msg = (
                            f"台湾节点均不可用（连续 {fails} 次），兜底切换至美国静态家宽"
                            if consecutive_fail
                            else f"台湾节点丢包不稳定（成功率 {pct}%），兜底切换至美国静态家宽"
                        )
                        return target_node, msg, "failover"
                    if current_tier in (0, 1) and target_tier == 2:
                        msg = (
                            f"台湾与美国静态均不可用（连续 {fails} 次），兜底切换至美国备用家宽"
                            if consecutive_fail
                            else f"台湾与美国静态丢包不稳定（成功率 {pct}%），兜底切换至美国备用家宽"
                        )
                        return target_node, msg, "failover"
                    if target_tier == 0:
                        msg = (
                            f"当前节点连续 {fails} 次失败，切回台湾家宽"
                            if consecutive_fail
                            else f"当前节点丢包不稳定（成功率 {pct}%），切回台湾家宽"
                        )
                        return target_node, msg, "failover"
                    if current_tier in (1, 2) and target_tier in (1, 2):
                        msg = (
                            f"当前美国节点连续 {fails} 次失败，切换至另一美国节点"
                            if consecutive_fail
                            else f"当前美国节点丢包不稳定（成功率 {pct}%），切换至另一美国节点"
                        )
                        return target_node, msg, "failover"
                elif region_lock == "US_TW":
                    if current_tier in (0, 1) and target_tier == 2:
                        msg = (
                            f"美国静态家宽失效（连续 {fails} 次），切换至美国备用家宽"
                            if consecutive_fail
                            else f"美国静态家宽丢包不稳定（成功率 {pct}%），切换至美国备用家宽"
                        )
                        return target_node, msg, "failover"
                    if current_tier in (0, 1, 2) and target_tier == 3:
                        msg = (
                            f"美国节点均不可用（连续 {fails} 次），兜底切换至台湾家宽"
                            if consecutive_fail
                            else f"美国节点丢包不稳定（成功率 {pct}%），兜底切换至台湾家宽"
                        )
                        return target_node, msg, "failover"
                    if target_tier in (0, 1):
                        msg = (
                            f"当前节点连续 {fails} 次失败，切回美国静态家宽"
                            if consecutive_fail
                            else f"当前节点丢包不稳定（成功率 {pct}%），切回美国静态家宽"
                        )
                        return target_node, msg, "failover"
                    if current_tier == 2 and target_tier == 2:
                        msg = (
                            f"当前美国备用连续 {fails} 次失败，切换至另一美国备用"
                            if consecutive_fail
                            else f"当前美国备用丢包不稳定（成功率 {pct}%），切换至另一美国备用"
                        )
                        return target_node, msg, "failover"
                    if current_tier == 3 and target_tier == 3:
                        msg = (
                            f"当前台湾节点连续 {fails} 次失败，同区故障转移"
                            if consecutive_fail
                            else f"当前台湾节点丢包不稳定（成功率 {pct}%），同区故障转移"
                        )
                        return target_node, msg, "failover"
                same_reg = node_region(target_node) == node_region(current)
                scope = "同区故障转移" if same_reg else "跨区故障转移"
                msg = f"连续 {fails} 次实流失败，{scope}" if consecutive_fail else f"当前节点丢包不稳定（成功率 {pct}%），{scope}"
                return target_node, msg, "failover"
            return current, "", ""

        # Tiered safe auto-recovery
        if tiered and full_round and candidates and current_tier > 0:
            higher = [
                (n, m) for n, m in candidates
                if node_priority_tier(n, region_lock) < current_tier and m.samples >= 2
            ]
            if higher and now - self.last_change >= SMART_COOLDOWN:
                best_node, _ = higher[0]
                best_tier = node_priority_tier(best_node, region_lock)
                if region_lock == "TW_US":
                    if best_tier == 0:
                        return best_node, "台湾家宽已稳定恢复，自动切回台湾", "recover"
                    if current_tier >= 2 and best_tier == 1:
                        return best_node, "美国静态家宽已恢复稳定，从备用切回静态", "recover"
                elif region_lock == "US_TW":
                    if best_tier in (0, 1):
                        return best_node, "主用美国静态节点已稳定恢复，自动切回", "recover"
                    if current_tier >= 3 and best_tier == 2:
                        return best_node, "美国备用节点已恢复稳定，从台湾切回美国", "recover"

        # Failover-only anti-risk-control mode: never hop while healthy
        if policy != "smart":
            self.contender = None
            return current, "", ""

        if not full_round or not candidates:
            return current, "", ""

        same_or_higher = [
            c for c in candidates
            if not tiered or node_priority_tier(c[0], region_lock) <= current_tier
        ]
        if not same_or_higher:
            self.contender = None
            return current, "", ""
        best, metric = same_or_higher[0]
        better = best != current and metric.samples >= 2 and metric.score + 80 < current_metrics.score * 0.75
        if better and self.contender == best and now - self.last_change >= SMART_COOLDOWN:
            return best, f"智能择优（延迟 {current_metrics.latency:.0f}→{metric.latency:.0f} ms）", "smart"
        self.contender = best if better else None
        return current, "", ""

    def choose(self, names, current, full_round, now, policy="failover", pinned=None, region_lock="TW_US"):
        return self.choose_with_reason(names, current, full_round, now, policy, pinned, region_lock)[0]

    def changed(self, now):
        self.last_change = now
        self.active_failures = 0
        self.contender = None


def probe_egress_trace(api, node, timeout=7.0):
    """Fetch real egress country & IP via chatgpt.com/cdn-cgi/trace over isolated loopback proxy."""
    if not api.probe_port:
        return None
    with api.probe_lock:
        try:
            api.select(node, PROBE_GROUP)
        except Exception:
            return None
        connection = http.client.HTTPSConnection(
            "127.0.0.1", api.probe_port, timeout=timeout, context=PROBE_SSL_CONTEXT
        )
        try:
            connection.set_tunnel("chatgpt.com", 443)
            connection.request(
                "GET",
                "/cdn-cgi/trace",
                headers={"Host": "chatgpt.com", "Connection": "close"},
            )
            response = connection.getresponse()
            if response.status != 200:
                return None
            body = response.read(1024).decode("utf-8", "replace")
            kv = dict(line.split("=", 1) for line in body.splitlines() if "=" in line)
            loc = kv.get("loc", "").strip().upper()
            if not loc:
                return None
            return {"loc": loc, "colo": kv.get("colo", "").strip().upper(), "ip": kv.get("ip", "").strip()}
        except Exception:
            return None
        finally:
            connection.close()


def payload_delay(api, node, kind, timeout=None, attempts=None):
    if not kind or not api.probe_port:
        return None
    if kind not in ("antigravity_post", "codex_ws"):
        return None
    eff_attempts = (3 if kind == "codex_ws" else 2) if attempts is None else attempts
    if eff_attempts < 1:
        return None
    eff_timeout = (7.0 if kind == "codex_ws" else 8.0) if timeout is None else timeout

    def _one_probe():
        started = time.monotonic()
        connection = http.client.HTTPSConnection(
            "127.0.0.1", api.probe_port, timeout=eff_timeout, context=PROBE_SSL_CONTEXT
        )
        try:
            if kind == "antigravity_post":
                connection.set_tunnel("daily-cloudcode-pa.googleapis.com", 443)
                connection.request(
                    "POST",
                    "/v1internal:streamGenerateContent?alt=sse",
                    body=AG_POST_PAYLOAD,
                    headers={
                        "Host": "daily-cloudcode-pa.googleapis.com",
                        "Content-Type": "application/json",
                        "Connection": "close",
                    },
                )
                expected_statuses = (400, 401, 403)
            else:
                connection.set_tunnel("chatgpt.com", 443)
                connection.request(
                    "GET",
                    "/backend-api/codex/responses",
                    headers={
                        "Host": "chatgpt.com",
                        "Upgrade": "websocket",
                        "Connection": "Upgrade",
                        "Sec-WebSocket-Key": "dGhlIHNhbXBsZSBub25jZQ==",
                        "Sec-WebSocket-Version": "13",
                    },
                )
                expected_statuses = (101, 400, 401, 405, 426)
            response = connection.getresponse()
            response.read(256)
            if response.status in expected_statuses:
                return max(1, round((time.monotonic() - started) * 1000))
        except Exception:
            return None
        finally:
            try:
                connection.close()
            except Exception:
                pass
        return None

    with api.probe_lock:
        try:
            api.select(node, PROBE_GROUP)
        except Exception:
            return None
        if kind == "codex_ws" and eff_attempts > 1:
            with ThreadPoolExecutor(max_workers=eff_attempts) as pool:
                raw = list(pool.map(lambda _: _one_probe(), range(eff_attempts)))
        else:
            raw = [_one_probe() for _ in range(eff_attempts)]
        delays = [d for d in raw if d is not None]
        if len(delays) < eff_attempts:
            return None
        return round(statistics.mean(delays))


def scan(api, names, cancelled, progress, service=GEMINI, check_egress=True):
    """Two-stage probe: fast parallel Mihomo /delay filter + real payload/WS & egress geo verification."""

    def measure(node):
        delays = []
        for url, expected in service.probes:
            if cancelled.is_set():
                return None
            delay = api.delay(node, url, expected)
            if delay is None:
                return None
            delays.append(delay)
        return round(statistics.mean(delays))

    with ThreadPoolExecutor(max_workers=min(8, max(1, len(names)))) as workers:
        jobs = {workers.submit(measure, node): node for node in names}
        results = {}
        for job in as_completed(jobs):
            if cancelled.is_set():
                for pending in jobs:
                    pending.cancel()
                return {}, {}, {}
            results[jobs[job]] = job.result()
            progress("stage1", len(results), len(names))

    egress_map = {}
    blocked_map = {}
    if service.payload_probe and api.probe_port:
        passed = sorted(
            ((node, delay) for node, delay in results.items() if delay is not None),
            key=lambda item: item[1],
        )
        total_p = len(passed)
        for idx, (node, base_delay) in enumerate(passed, 1):
            if cancelled.is_set():
                return {}, {}, {}
            progress("stage2", idx, total_p)
            if check_egress:
                trace = probe_egress_trace(api, node)
                if trace:
                    egress_map[node] = trace
                    if trace["loc"] in BLOCKED_EGRESS_LOCS:
                        blocked_map[node] = trace["loc"]
                        results[node] = None
                        continue
                    blocked_map[node] = ""
            attempts = None if len(names) > 1 else (2 if service.payload_probe == "codex_ws" else 1)
            real_delay = payload_delay(api, node, service.payload_probe, attempts=attempts)
            if real_delay is None:
                results[node] = None
            else:
                results[node] = round((base_delay + real_delay * 2) / 3)

    return results, egress_map, blocked_map


def load_settings():
    try:
        if SETTINGS_PATH.is_file():
            data = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return {}


def save_settings(data):
    try:
        SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = SETTINGS_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(SETTINGS_PATH)
    except Exception:
        pass


_history_lock = threading.Lock()


def load_history(limit=MAX_HISTORY):
    with _history_lock:
        try:
            if HISTORY_PATH.is_file():
                data = json.loads(HISTORY_PATH.read_text(encoding="utf-8"))
                if isinstance(data, list):
                    return data[-limit:] if limit else data
        except Exception:
            pass
        return []


def append_history(entry):
    with _history_lock:
        items = []
        try:
            if HISTORY_PATH.is_file():
                raw = json.loads(HISTORY_PATH.read_text(encoding="utf-8"))
                if isinstance(raw, list):
                    items = raw
        except Exception:
            items = []
        items.append(entry)
        if len(items) > MAX_HISTORY:
            items = items[-MAX_HISTORY:]
        try:
            HISTORY_PATH.parent.mkdir(parents=True, exist_ok=True)
            tmp = HISTORY_PATH.with_suffix(".tmp")
            tmp.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(HISTORY_PATH)
        except Exception:
            pass
        return items


def clear_history():
    with _history_lock:
        try:
            HISTORY_PATH.parent.mkdir(parents=True, exist_ok=True)
            tmp = HISTORY_PATH.with_suffix(".tmp")
            tmp.write_text("[]", encoding="utf-8")
            tmp.replace(HISTORY_PATH)
        except Exception:
            pass


def _find_node():
    found = shutil.which("node")
    if found:
        return found
    for base in (os.environ.get("ProgramFiles", ""), os.environ.get("LOCALAPPDATA", "")):
        if base:
            for cand in (Path(base) / "nodejs" / "node.exe", Path(base) / "Programs" / "nodejs" / "node.exe"):
                if cand.is_file():
                    return str(cand)
    return None


def _log_guard(msg):
    try:
        PROXY_GUARD_LOG.parent.mkdir(parents=True, exist_ok=True)
        with open(PROXY_GUARD_LOG, "a", encoding="utf-8") as fp:
            fp.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}\n")
    except Exception:
        pass


_INET_SETTINGS_SUBKEY = r"Software\Microsoft\Windows\CurrentVersion\Internet Settings"
_ENV_SUBKEY = "Environment"
_MANAGED_NO_PROXY = "localhost,127.0.0.1,::1,[::1],10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,*.local"
_MANAGED_ENV_MARKER = "ANTIGRAVITY_MANAGED_PROXY"
_LOOPBACK_PROXY_RE = re.compile(r"^((?:127\.0\.0\.1|localhost|\[::1\])):([0-9]+)$", re.IGNORECASE)
_LOOPBACK_URL_RE = re.compile(r"^https?://(?:127\.0\.0\.1|localhost|\[::1\]):[0-9]+/?$", re.IGNORECASE)
_ENV_SYNC_UNSET = object()
_LAST_SYNCED_PROXY_DESIRED = _ENV_SYNC_UNSET
_ENV_SYNC_LOGGED_CUSTOM = False


def _resolve_deploy_script():
    return _LOCAL_GUARD_DEPLOY if _LOCAL_GUARD_DEPLOY.is_file() else _BUNDLED_DEPLOY


def _read_reg_str(key, name, default=""):
    try:
        val, _ = winreg.QueryValueEx(key, name)
        return str(val).strip()
    except OSError:
        return default


def _parse_loopback_proxy():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _INET_SETTINGS_SUBKEY, 0, winreg.KEY_READ) as key:
            enable_val, _ = winreg.QueryValueEx(key, "ProxyEnable")
            if int(enable_val) != 1:
                return None
            server = _read_reg_str(key, "ProxyServer")
    except OSError:
        return None
    if not server:
        return None
    entries = [part.strip() for part in server.split(";") if part.strip()]

    def pick(proto):
        prefix = proto + "="
        for entry in entries:
            if entry.lower().startswith(prefix):
                return entry[len(prefix):]
        for entry in entries:
            if "=" not in entry:
                return entry
        return ""

    cand = pick("https") or pick("http")
    if not cand:
        return None
    stripped = re.sub(r"^https?://", "", cand, flags=re.IGNORECASE).rstrip("/")
    m = _LOOPBACK_PROXY_RE.match(stripped)
    if not m:
        return None
    port = int(m.group(2))
    if not (1 <= port <= 65535):
        return None
    parsed = urlsplit("http://" + stripped)
    host = (parsed.hostname or "").strip("[]")
    if not host:
        return None
    return f"{parsed.scheme}://{parsed.netloc}", host, port


def _broadcast_env_change():
    try:
        res = ctypes.c_ulong(0)
        ctypes.windll.user32.SendMessageTimeoutW(
            0xFFFF,
            0x001A,
            0,
            "Environment",
            0x0002,
            1000,
            ctypes.byref(res),
        )
    except Exception:
        pass


def sync_windows_proxy_env():
    """Sync HKCU\\Environment proxy vars with live Windows System Proxy when its loopback port is listening."""
    global _LAST_SYNCED_PROXY_DESIRED, _ENV_SYNC_LOGGED_CUSTOM
    try:
        parsed = _parse_loopback_proxy()
        desired_origin = None
        if parsed:
            origin, host, port = parsed
            try:
                with socket.create_connection((host, port), timeout=0.3):
                    desired_origin = origin
            except OSError:
                desired_origin = None

        if desired_origin == _LAST_SYNCED_PROXY_DESIRED:
            return

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _ENV_SUBKEY, 0, winreg.KEY_READ | winreg.KEY_SET_VALUE) as env_key:
            cur_http = _read_reg_str(env_key, "HTTP_PROXY")
            cur_https = _read_reg_str(env_key, "HTTPS_PROXY")
            cur_no = _read_reg_str(env_key, "NO_PROXY")
            cur_managed = _read_reg_str(env_key, _MANAGED_ENV_MARKER)

            if desired_origin:
                has_custom_non_loopback = (
                    (cur_http and not _LOOPBACK_URL_RE.match(cur_http))
                    or (cur_https and not _LOOPBACK_URL_RE.match(cur_https))
                )
                if has_custom_non_loopback and not cur_managed:
                    if not _ENV_SYNC_LOGGED_CUSTOM:
                        _log_guard("Skipped User env proxy sync (custom user proxy already configured).")
                        _ENV_SYNC_LOGGED_CUSTOM = True
                    _LAST_SYNCED_PROXY_DESIRED = desired_origin
                    return
                if (
                    cur_http != desired_origin
                    or cur_https != desired_origin
                    or cur_no != _MANAGED_NO_PROXY
                    or cur_managed != desired_origin
                ):
                    winreg.SetValueEx(env_key, "HTTP_PROXY", 0, winreg.REG_SZ, desired_origin)
                    winreg.SetValueEx(env_key, "HTTPS_PROXY", 0, winreg.REG_SZ, desired_origin)
                    winreg.SetValueEx(env_key, "NO_PROXY", 0, winreg.REG_SZ, _MANAGED_NO_PROXY)
                    winreg.SetValueEx(env_key, _MANAGED_ENV_MARKER, 0, winreg.REG_SZ, desired_origin)
                    _broadcast_env_change()
                    _log_guard(f"Synced User env proxy -> {desired_origin}")
                _ENV_SYNC_LOGGED_CUSTOM = False
                _LAST_SYNCED_PROXY_DESIRED = desired_origin
            else:
                if cur_managed:
                    changed = False
                    if cur_http == cur_managed:
                        try:
                            winreg.DeleteValue(env_key, "HTTP_PROXY")
                            changed = True
                        except OSError:
                            pass
                    if cur_https == cur_managed:
                        try:
                            winreg.DeleteValue(env_key, "HTTPS_PROXY")
                            changed = True
                        except OSError:
                            pass
                    if cur_no == _MANAGED_NO_PROXY:
                        try:
                            winreg.DeleteValue(env_key, "NO_PROXY")
                            changed = True
                        except OSError:
                            pass
                    try:
                        winreg.DeleteValue(env_key, _MANAGED_ENV_MARKER)
                        changed = True
                    except OSError:
                        pass
                    if changed:
                        _broadcast_env_change()
                        _log_guard(f"Cleared managed User env proxy (was {cur_managed})")
                _LAST_SYNCED_PROXY_DESIRED = None
    except Exception as exc:
        _log_guard(f"User env proxy sync error: {exc}")


class AntigravityProxyGuard:
    """Background self-healing watcher that re-applies Antigravity's Windows system-proxy patch after updates."""

    def __init__(self):
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._last_stamp = None
        self.status = {"state": "init", "version": "", "text": "正在检测 Antigravity 系统代理补丁…"}
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def snapshot(self):
        with self._lock:
            return dict(self.status)

    def stop(self):
        self._stop.set()

    def _set(self, state, version, text):
        with self._lock:
            self.status = {"state": state, "version": version, "text": text}

    def _run_deploy(self, node_exe, action, extra=()):
        deploy_script = _resolve_deploy_script()
        return subprocess.run(
            [node_exe, str(deploy_script), action, str(ANTIGRAVITY_ROOT), *extra],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=subprocess.CREATE_NO_WINDOW,
            timeout=30,
        )

    def _check_once(self):
        sync_windows_proxy_env()
        deploy_script = _resolve_deploy_script()
        asar = ANTIGRAVITY_ROOT / "resources" / "app.asar"
        if not asar.is_file() or not deploy_script.is_file():
            self._set("na", "", "未检测到 Antigravity 或补丁脚本")
            return
        node_exe = _find_node()
        if not node_exe:
            self._set("na", "", "未找到 Node.js，无法自动守护代理补丁")
            return

        stat = asar.stat()
        stamp = (stat.st_mtime_ns, stat.st_size)
        cur_state = self.snapshot()["state"]
        if cur_state == "ok" and stamp == self._last_stamp:
            return

        res = self._run_deploy(node_exe, "check", ("--json",))
        if res.returncode != 0 or not res.stdout.strip():
            self._set("error", "", "Antigravity 代理补丁检测失败")
            return
        info = json.loads(res.stdout.strip().splitlines()[-1])
        ver = info.get("version", "")
        if info.get("installed"):
            self._last_stamp = stamp
            self._set("ok", ver, f"Antigravity v{ver} 系统代理补丁已生效")
            return
        if not info.get("compatible"):
            self._last_stamp = stamp
            self._set("warn", ver, f"Antigravity v{ver} 补丁锚点变化，需人工适配")
            return
        if info.get("running"):
            self._set("pending", ver, f"Antigravity v{ver} 待退出后自动注入系统代理补丁")
            return

        # Antigravity is closed & unpatched -> wait briefly for any updater to finish, then auto-heal!
        time.sleep(2.0)
        if self._stop.is_set():
            return
        apply_res = self._run_deploy(node_exe, "apply", ("--quiet",))
        if apply_res.returncode == 0:
            recheck = self._run_deploy(node_exe, "check", ("--json",))
            if recheck.returncode == 0 and recheck.stdout.strip():
                after = json.loads(recheck.stdout.strip().splitlines()[-1])
                if after.get("installed"):
                    st2 = asar.stat()
                    self._last_stamp = (st2.st_mtime_ns, st2.st_size)
                    _log_guard(f"Auto-healed Antigravity v{after.get('version', ver)} system proxy patch.")
                    self._set("ok", after.get("version", ver), f"Antigravity v{after.get('version', ver)} 代理补丁已自动生效")
                    return
        err_msg = (apply_res.stderr or apply_res.stdout or "").strip()[:120]
        _log_guard(f"Auto-heal attempt failed: {err_msg}")
        self._set("pending", ver, f"Antigravity v{ver} 补丁重试等待中")

    def _run(self):
        while not self._stop.is_set():
            try:
                self._check_once()
            except Exception as exc:
                _log_guard(f"Guard loop error: {exc}")
            self._stop.wait(6.0)


