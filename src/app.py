"""Modern PyQt5 control center for independent Gemini/Antigravity & ChatGPT/Codex routing."""

from concurrent.futures import ThreadPoolExecutor
import csv
import math
from pathlib import Path
import queue
import sys
import threading
import time

import win32api
import win32event

from PyQt5.QtCore import Qt, QTimer, pyqtSignal, QObject, QSize
from PyQt5.QtGui import QColor, QFont, QIcon, QPainter, QBrush, QPen
from PyQt5.QtNetwork import QLocalServer, QLocalSocket
from PyQt5.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QSystemTrayIcon,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
    QAbstractItemView,
    QAction,
)

import engine
from engine import GEMINI, CHATGPT, PASS


TITLE = "AI 节点优选"
IPC_NAME = "AIResidentialNodeSelectorIPC_v2"
MUTEX_NAME = "Local\\ClashVergeGoogleStabilitySelector"

SERVICES = (GEMINI, CHATGPT)


def resource_path(filename):
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    for cand in (base / filename, base / "assets" / filename, Path(__file__).resolve().parent / "assets" / filename):
        if cand.is_file():
            return cand
    return Path(__file__).resolve().parent / filename


class ServiceController:
    """Background worker controlling one Clash Verge selector group with anti-risk-control logic."""

    def __init__(self, service, shared_probe, initial_prefs=None, on_prefs_change=None):
        self.service = service
        self.probe = shared_probe
        self.on_prefs_change = on_prefs_change
        prefs = initial_prefs or {}

        self.commands = queue.Queue()
        self.updates = queue.Queue()
        self.enabled = False
        self.closing = False
        self.restore_on_close = True
        self.ready = False
        self.mode = ""
        self.mixed_port = 7897
        self.tun_enabled = False

        self.policy = prefs.get("policy", "failover")          # "failover" | "smart"
        self.region_lock = prefs.get("region_lock", engine.default_region_lock(self.service.key))
        self.exclude_cf = bool(prefs.get("exclude_cf", False))
        self.pinned = prefs.get("pinned") or None

        self.current = None
        self.all_candidates = []
        self.names = []
        self.proxy_types = {}
        self.config = None
        self.api = None
        self.rank = engine.Ranking()
        self.executor = ThreadPoolExecutor(max_workers=1)
        self.work = None
        self.cancel = threading.Event()
        self.next_full = 0
        self.next_active = 0
        self.full_round = True
        self.last_scan_time = ""
        self.scan_message = "待命 · 仅检测台湾及海外家宽节点"
        self.progress_val = 0
        self.progress_max = 0

        threading.Thread(target=self.run, daemon=True).start()

    def export_prefs(self):
        return {
            "enabled": self.enabled,
            "policy": self.policy,
            "region_lock": self.region_lock,
            "exclude_cf": self.exclude_cf,
            "pinned": self.pinned,
            "last_node": self.current if self.current not in (PASS, None) else None,
        }

    def _notify_prefs(self):
        if self.on_prefs_change:
            self.on_prefs_change(self.service.key, self.export_prefs())

    def _filtered_names(self, all_names):
        result = []
        for n in all_names:
            if self.exclude_cf and engine.is_cf_node(n):
                continue
            if not engine.matches_region_lock(n, self.region_lock):
                continue
            result.append(n)
        return result

    def _node_loc(self, node):
        if not node or node == PASS:
            return "原分流"
        eg = self.rank.egress.get(node)
        if eg and eg.get("loc"):
            return eg["loc"]
        reg = engine.node_region(node)
        return reg if reg != "OTHER" else "海外"

    def _record_switch(self, old_node, new_node, reason, kind):
        if not new_node or old_node == new_node:
            return
        m = self.rank.metric(new_node) if new_node != PASS else None
        lat = round(m.latency) if m and math.isfinite(m.latency) else None
        entry = {
            "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
            "service": self.service.key,
            "service_name": self.service.name,
            "from_node": "Clash 原分流 (PASS)" if old_node in (None, PASS) else old_node,
            "to_node": "Clash 原分流 (PASS)" if new_node == PASS else new_node,
            "from_loc": self._node_loc(old_node),
            "to_loc": self._node_loc(new_node),
            "reason": reason or "策略切换",
            "kind": kind or "init",
            "latency_ms": lat,
        }
        engine.append_history(entry)
        self.updates.put(("history_changed", None))

        should_notify = (
            kind in ("failover", "recover")
            or (kind == "off" and ("受限" in entry["reason"] or "暂无" in entry["reason"]))
        )
        if should_notify:
            real_locs = lambda loc: bool(loc) and loc not in ("DIRECT", "?", "-")
            cross_region_fallback = (
                kind == "failover"
                and real_locs(entry["from_loc"])
                and real_locs(entry["to_loc"])
                and entry["from_loc"] != entry["to_loc"]
            )
            if new_node == PASS or cross_region_fallback or "受限" in entry["reason"]:
                severity = "critical"
            elif kind == "recover":
                severity = "info"
            else:
                severity = "warning"
            self.updates.put((
                "notify",
                {
                    "service": self.service.key,
                    "service_name": self.service.name,
                    "from_node": entry["from_node"],
                    "to_node": entry["to_node"],
                    "from_loc": entry["from_loc"],
                    "to_loc": entry["to_loc"],
                    "reason": entry["reason"],
                    "kind": kind,
                    "severity": severity,
                },
            ))

    def sync(self):
        self.config = engine.read_config()
        self.api = engine.live_api(self.config)
        group = self.api.group(self.service.group)
        if group.get("type") != "Selector" or PASS not in group.get("all", []):
            raise RuntimeError(f"{self.service.group} 缺少 PASS 原规则回退选项")
        live_now = group.get("now")
        if self.current is not None and live_now != self.current:
            self._record_switch(self.current, live_now, "Clash 外部手动切换", "manual")
        self.current = live_now
        original = set(group["all"]) - {PASS}
        proxy_list = self.config.get("proxies", [])
        self.proxy_types = {p["name"]: p.get("type", "") for p in proxy_list}
        all_names = engine.select_candidates([p["name"] for p in proxy_list if p["name"] in original])
        self.all_candidates = all_names
        filtered = self._filtered_names(all_names)
        if not filtered and all_names and self.region_lock != "ALL":
            self.region_lock = "ALL"
            filtered = self._filtered_names(all_names)
        if filtered != self.names:
            if self.work:
                self.cancel.set()
            self.names = filtered
            if self.pinned and self.pinned not in self.names:
                self.pinned = None
            if self.enabled:
                self.next_full = 0

        rt = self.api.request("/configs")
        self.mode = str(rt.get("mode", "")).lower()
        self.mixed_port = rt.get("mixed-port", 7897)
        self.tun_enabled = bool((rt.get("tun") or {}).get("enable"))
        self.ready = (
            self.mode == "rule"
            and bool(self.all_candidates)
            and any(rule.endswith("," + self.service.group) for rule in self.config.get("rules", []))
        )
        if self.enabled and self.current not in (PASS, None) and self.names and self.current not in self.names:
            chosen, reason, kind = self.rank.choose_with_reason(
                self.names, PASS, True, time.monotonic(), self.policy, self.pinned, self.region_lock
            )
            if chosen != PASS:
                self.select(chosen, reason or "当前节点不在锁定地区/筛选范围内", kind or "init")

    def select(self, node, reason="策略切换", kind="init"):
        if node != self.current:
            old = self.current
            self.api.select(node, self.service.group)
            self.current = node
            self.rank.changed(time.monotonic())
            self._record_switch(old, node, reason, kind)
            self._notify_prefs()

    def queue_scan(self, full):
        targets = self.names.copy() if full else ([self.current] if self.current in self.all_candidates else [])
        if not targets:
            return
        config = engine.probe_config(self.config, self.all_candidates)
        self.cancel = threading.Event()
        self.full_round = full
        self.progress_val = 0
        self.progress_max = len(targets)
        self.scan_message = f"正在筛选 {len(targets)} 个候选节点…" if full else "正在执行活跃节点实流健康检查…"
        self.work = self.executor.submit(self.measure, config, targets, self.cancel, full)

    def measure(self, config, targets, cancel, full):
        api = self.probe.start(config)

        def progress(stage, done, total):
            if full and not cancel.is_set():
                label = f"阶段 1/2 · 连通初筛 {done}/{total}" if stage == "stage1" else f"阶段 2/2 · 实流与出口验证 {done}/{total}"
                self.updates.put(("progress", (label, done, max(1, total))))

        return engine.scan(api, targets, cancel, progress, self.service, check_egress=True)

    def finish_scan(self, now):
        if not self.work or not self.work.done():
            return
        task, self.work = self.work, None
        results, egress_map, blocked_map = task.result()
        self.progress_val = 0
        self.progress_max = 0
        if self.cancel.is_set():
            return
        if self.full_round:
            self.rank.commit(results, egress_map, blocked_map)
            successful = sum(delay is not None for delay in results.values())
            self.last_scan_time = time.strftime("%H:%M:%S")
            self.scan_message = f"最近实测 {self.last_scan_time}  ·  {successful}/{len(results)} 通过实流验证"
            self.next_full = now + engine.ALL_INTERVAL
        else:
            if egress_map or blocked_map:
                self.rank.commit({}, egress_map, blocked_map)
            delay = results.get(self.current)
            if delay is not None:
                self.rank.active_failures = 0
                self.rank.samples[self.current].append(delay)
                self.scan_message = f"活跃守护正常  ·  实流 {delay} ms（{time.strftime('%H:%M:%S')}）"
            else:
                self.rank.active_failures += 1
                self.rank.samples[self.current].append(None)
                self.scan_message = f"活跃检查异常  ·  连续 {self.rank.active_failures}/{engine.FAILOVER_THRESHOLD} 次未通过"
        self.next_active = now + (8 if self.rank.active_failures else engine.ACTIVE_INTERVAL)
        if self.enabled and self.ready and self.names:
            chosen, reason, kind = self.rank.choose_with_reason(
                self.names, self.current, self.full_round, now, self.policy, self.pinned, self.region_lock
            )
            if chosen != self.current:
                self.select(chosen, reason, kind)

    def set_off(self, restore_pass=True, reason="关闭优选，恢复原分流"):
        self.enabled = False
        self.cancel.set()
        self.scan_message = "已暂停 · 使用 Clash 原分流规则" if restore_pass else "已暂停 · 保留当前节点"
        if restore_pass and self.current != PASS:
            self.select(PASS, reason, "off")
        self._notify_prefs()

    def handle_command(self, cmd):
        action = cmd[0] if isinstance(cmd, tuple) else cmd
        arg = cmd[1] if isinstance(cmd, tuple) and len(cmd) > 1 else None

        if action in ("close_restore", "close_keep"):
            self.restore_on_close = action == "close_restore"
            if self.restore_on_close and (self.enabled or self.current not in (None, PASS)):
                self.sync()
                self.set_off(restore_pass=True, reason="退出应用，恢复 Clash 原分流")
            else:
                self.cancel.set()
                self.enabled = False
            self.closing = True
            return

        self.sync()
        if action == "off":
            self.set_off(restore_pass=True, reason="手动关闭优选，恢复原分流")
        elif action == "on":
            if not self.ready:
                raise RuntimeError(f"请在 Clash 规则模式下加载带 {self.service.name} 优选规则的订阅")
            if self.current not in (PASS, None) and self.current not in self.all_candidates:
                self.select(PASS, "清理无效节点，准备重新优选", "init")
            self.enabled = True
            self.next_full = 0
            self._notify_prefs()
        elif action == "scan":
            self.next_full = 0
            if not self.work and self.ready and self.names:
                self.queue_scan(full=True)
        elif action == "set_policy":
            self.policy = arg if arg in ("failover", "smart") else "failover"
            self.rank.contender = None
            self._notify_prefs()
        elif action == "set_region":
            self.region_lock = arg or "ALL"
            self.names = self._filtered_names(self.all_candidates)
            if self.pinned and self.pinned not in self.names:
                self.pinned = None
            if self.enabled:
                self.next_full = 0
            self._notify_prefs()
        elif action == "set_exclude_cf":
            self.exclude_cf = bool(arg)
            self.names = self._filtered_names(self.all_candidates)
            if self.pinned and self.pinned not in self.names:
                self.pinned = None
            if self.enabled:
                self.next_full = 0
            self._notify_prefs()
        elif action == "pin":
            node = arg
            if node == self.pinned:
                self.pinned = None
            elif node in self.all_candidates:
                self.pinned = node
                self.enabled = True
                self.select(node, "手动固定节点", "manual")
                self.next_active = time.monotonic() + 2
            self._notify_prefs()
        elif action == "unpin":
            self.pinned = None
            self._notify_prefs()

    def build_snapshot(self, error=""):
        display_names = self.names if self.names else self.all_candidates
        rows = []
        for name, m in self.rank.ranked(display_names, self.region_lock):
            tier = engine.node_priority_tier(name, self.region_lock)
            rows.append(
                {
                    "name": name,
                    "tier": tier,
                    "tier_label": engine.tier_label(tier, self.region_lock),
                    "region": engine.node_region(name),
                    "egress": self.rank.egress.get(name),
                    "blocked": self.rank.blocked.get(name, ""),
                    "line": engine.node_line_tag(name, self.proxy_types.get(name, "")),
                    "metrics": m,
                    "active": name == self.current,
                    "pinned": name == self.pinned,
                }
            )
        return {
            "ready": self.ready,
            "enabled": self.enabled,
            "current": self.current,
            "current_egress": self.rank.egress.get(self.current),
            "current_metrics": self.rank.metric(self.current) if self.current else None,
            "policy": self.policy,
            "region_lock": self.region_lock,
            "exclude_cf": self.exclude_cf,
            "pinned": self.pinned,
            "message": self.scan_message,
            "rows": rows,
            "scanning": bool(self.work),
            "clash_mode": self.mode,
            "mixed_port": self.mixed_port,
            "tun": self.tun_enabled,
            "candidate_count": len(self.names),
            "total_count": len(self.all_candidates),
            "error": error,
        }

    def run(self):
        while not self.closing:
            error = ""
            try:
                cmd = self.commands.get(timeout=1.2)
            except queue.Empty:
                cmd = None
            try:
                if cmd:
                    self.handle_command(cmd)
                if self.closing:
                    break
                self.sync()
                now = time.monotonic()
                self.finish_scan(now)
                if self.enabled and self.ready and not self.work and self.names:
                    if now >= self.next_full:
                        self.queue_scan(full=True)
                    elif self.current not in (PASS, None) and now >= self.next_active:
                        self.queue_scan(full=False)
            except Exception as exc:
                self.ready = False
                error = "Clash 配置载入失败，请检查当前订阅" if isinstance(exc, engine.yaml.YAMLError) else str(exc)
                self.next_full = max(self.next_full, time.monotonic() + 12)
                if cmd in ("close_restore", "close_keep"):
                    self.updates.put(("close_error", error))
            self.updates.put(("snapshot", self.build_snapshot(error)))

        self.cancel.set()
        self.executor.shutdown(wait=True, cancel_futures=True)
        self.updates.put(("closed", None))


STYLESHEET = """
* {
    font-family: "Microsoft YaHei UI", "Segoe UI", sans-serif;
}

QMainWindow, QWidget#RootCanvas {
    background-color: #0B0F17;
    color: #F1F5F9;
}

QFrame#HeaderBar {
    background-color: #101622;
    border-bottom: 1px solid #1E293B;
}

QFrame#ServiceTab {
    background-color: #131B2B;
    border: 1px solid #1F2B42;
    border-radius: 12px;
}
QFrame#ServiceTab[selected="true"][accent="gemini"] {
    background-color: #162238;
    border: 1.5px solid #4F8BFF;
}
QFrame#ServiceTab[selected="true"][accent="chatgpt"] {
    background-color: #112627;
    border: 1.5px solid #14B8A6;
}
QFrame#ServiceTab:hover {
    background-color: #192338;
}

QFrame#HeroCard {
    background-color: #141C2B;
    border: 1px solid #22304A;
    border-radius: 14px;
}

QFrame#PolicyBar {
    background-color: #111827;
    border: 1px solid #1E2A40;
    border-radius: 10px;
}

QFrame#TableCard {
    background-color: #121926;
    border: 1px solid #1E2A40;
    border-radius: 12px;
}

QLabel#AppTitle {
    font-size: 18px;
    font-weight: 700;
    color: #F8FAFC;
}

QLabel#VersionPill {
    background-color: #1B2842;
    color: #7DB0FF;
    border: 1px solid #2B416B;
    border-radius: 9px;
    padding: 2px 9px;
    font-size: 11px;
    font-weight: 600;
}

QLabel#ClashBadge {
    background-color: #14212A;
    color: #94A3B8;
    border: 1px solid #243548;
    border-radius: 10px;
    padding: 4px 12px;
    font-size: 12px;
}

QLabel#HeroNode {
    font-size: 17px;
    font-weight: 700;
    color: #F8FAFC;
}

QLabel#HeroMeta {
    font-size: 12px;
    color: #94A3B8;
}

QLabel#GuardPill {
    background-color: #132A24;
    color: #34D399;
    border: 1px solid #1E4D3E;
    border-radius: 8px;
    padding: 3px 9px;
    font-size: 11px;
    font-weight: 600;
}

QLabel#WarnPill {
    background-color: #2B2012;
    color: #FBBF24;
    border: 1px solid #593E18;
    border-radius: 8px;
    padding: 3px 9px;
    font-size: 11px;
    font-weight: 600;
}

QLabel#NeutralPill {
    background-color: #1B2436;
    color: #CBD5E1;
    border: 1px solid #2D3C57;
    border-radius: 8px;
    padding: 3px 9px;
    font-size: 11px;
    font-weight: 600;
}

QPushButton#PrimaryToggle {
    background-color: #3B82F6;
    color: #FFFFFF;
    border: none;
    border-radius: 9px;
    padding: 9px 18px;
    font-size: 13px;
    font-weight: 700;
}
QPushButton#PrimaryToggle:hover {
    background-color: #2563EB;
}
QPushButton#PrimaryToggle[active="true"] {
    background-color: #10B981;
}
QPushButton#PrimaryToggle[active="true"]:hover {
    background-color: #059669;
}
QPushButton#PrimaryToggle:disabled {
    background-color: #1E293B;
    color: #475569;
}

QPushButton#SecondaryBtn {
    background-color: #1D283D;
    color: #E2E8F0;
    border: 1px solid #2D3E5E;
    border-radius: 9px;
    padding: 8px 14px;
    font-size: 12px;
    font-weight: 600;
}
QPushButton#SecondaryBtn:hover {
    background-color: #263552;
    border-color: #3B527D;
}
QPushButton#SecondaryBtn:disabled {
    background-color: #151C2B;
    color: #475569;
    border-color: #1F2A3E;
}

QPushButton#SegBtn {
    background-color: transparent;
    color: #94A3B8;
    border: 1px solid transparent;
    border-radius: 7px;
    padding: 5px 12px;
    font-size: 12px;
    font-weight: 600;
}
QPushButton#SegBtn:hover {
    color: #E2E8F0;
    background-color: #1B2538;
}
QPushButton#SegBtn[selected="true"] {
    background-color: #1D3458;
    color: #93C5FD;
    border: 1px solid #355E9C;
}

QComboBox#RegionCombo {
    background-color: #192234;
    color: #E2E8F0;
    border: 1px solid #2A3A57;
    border-radius: 7px;
    padding: 5px 10px;
    font-size: 12px;
    min-width: 220px;
}
QComboBox#RegionCombo:hover {
    border-color: #4F8BFF;
}
QComboBox#RegionCombo::drop-down {
    border: none;
    width: 22px;
}
QComboBox#RegionCombo QAbstractItemView {
    background-color: #161F30;
    color: #E2E8F0;
    border: 1px solid #2D3E5E;
    selection-background-color: #254170;
    outline: 0;
}

QCheckBox#FilterCheck {
    color: #CBD5E1;
    font-size: 12px;
    spacing: 6px;
}
QCheckBox#FilterCheck::indicator {
    width: 15px;
    height: 15px;
    border-radius: 4px;
    border: 1px solid #3B4F73;
    background-color: #151E2E;
}
QCheckBox#FilterCheck::indicator:checked {
    background-color: #3B82F6;
    border-color: #3B82F6;
}

QProgressBar#ScanProgress {
    background-color: #151E2E;
    border: none;
    border-radius: 2px;
    max-height: 4px;
    min-height: 4px;
}
QProgressBar#ScanProgress::chunk {
    background-color: #4F8BFF;
    border-radius: 2px;
}

QTableWidget#NodeTable {
    background-color: transparent;
    alternate-background-color: #151E2F;
    border: none;
    gridline-color: transparent;
    color: #E2E8F0;
    font-size: 12.5px;
    selection-background-color: #1D3152;
    selection-color: #FFFFFF;
    outline: 0;
}
QTableWidget#NodeTable::item {
    padding: 4px 8px;
    border-bottom: 1px solid #1A2438;
}
QHeaderView::section {
    background-color: #151D2D;
    color: #7D90AE;
    border: none;
    border-bottom: 1px solid #22304A;
    padding: 8px 8px;
    font-size: 11.5px;
    font-weight: 700;
}

QPushButton#RowPinBtn {
    background-color: #1B263B;
    color: #94A3B8;
    border: 1px solid #293957;
    border-radius: 6px;
    padding: 3px 10px;
    font-size: 11px;
    font-weight: 600;
}
QPushButton#RowPinBtn:hover {
    background-color: #243757;
    color: #E2E8F0;
    border-color: #4F8BFF;
}
QPushButton#RowPinBtn[pinned="true"] {
    background-color: #2B2212;
    color: #FBBF24;
    border: 1px solid #6B4E1A;
}

QScrollBar:vertical {
    background: #101622;
    width: 8px;
    border-radius: 4px;
}
QScrollBar::handle:vertical {
    background: #283652;
    border-radius: 4px;
    min-height: 28px;
}
QScrollBar::handle:vertical:hover {
    background: #3B5078;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0;
}
"""


class ServiceTabCard(QFrame):
    clicked = pyqtSignal(str)

    def __init__(self, service):
        super().__init__()
        self.service = service
        self.setObjectName("ServiceTab")
        self.setProperty("accent", service.key)
        self.setProperty("selected", False)
        self.setCursor(Qt.PointingHandCursor)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 11, 14, 11)
        layout.setSpacing(4)

        top = QHBoxLayout()
        top.setSpacing(8)
        self.dot = QLabel("●")
        self.dot.setStyleSheet("color: #475569; font-size: 11px;")
        title = QLabel(f"{service.name}")
        title.setStyleSheet("font-size: 14px; font-weight: 700; color: #F8FAFC;")
        sub = QLabel(service.subtitle)
        sub.setStyleSheet("font-size: 11.5px; color: #64748B;")
        self.badge = QLabel("未开启")
        self.badge.setStyleSheet(
            "background: #1C2538; color: #94A3B8; border-radius: 7px; padding: 2px 8px; font-size: 11px; font-weight: 600;"
        )
        top.addWidget(self.dot)
        top.addWidget(title)
        top.addWidget(sub)
        top.addStretch()
        top.addWidget(self.badge)
        layout.addLayout(top)

        self.node_lbl = QLabel("正在连接 Clash Verge…")
        self.node_lbl.setStyleSheet("font-size: 12px; color: #94A3B8;")
        layout.addWidget(self.node_lbl)

    def set_selected(self, selected):
        self.setProperty("selected", selected)
        self.style().unpolish(self)
        self.style().polish(self)

    def update_summary(self, snap):
        enabled = snap["enabled"]
        active = snap["current"]
        pinned = snap["pinned"]
        err = snap["error"]
        m = snap["current_metrics"]
        if err:
            self.dot.setStyleSheet("color: #F43F5E; font-size: 11px;")
            self.badge.setText("异常")
            self.badge.setStyleSheet("background:#2E1621; color:#FB7185; border-radius:7px; padding:2px 8px; font-size:11px; font-weight:600;")
            self.node_lbl.setText(err[:42])
            return
        if enabled:
            self.dot.setStyleSheet("color: #10B981; font-size: 11px;")
            if pinned:
                self.badge.setText("📌 已固定")
                self.badge.setStyleSheet("background:#2B2012; color:#FBBF24; border-radius:7px; padding:2px 8px; font-size:11px; font-weight:600;")
            elif snap["policy"] == "failover":
                self.badge.setText("🛡️ 防风控守护")
                self.badge.setStyleSheet("background:#112E25; color:#34D399; border-radius:7px; padding:2px 8px; font-size:11px; font-weight:600;")
            else:
                self.badge.setText("⚡ 智能择优")
                self.badge.setStyleSheet("background:#16294A; color:#60A5FA; border-radius:7px; padding:2px 8px; font-size:11px; font-weight:600;")
            lat = f"  ·  {m.latency:.0f} ms" if m and math.isfinite(m.latency) else ""
            node_text = "等待可用节点" if active in (PASS, None) else f"{active}{lat}"
            self.node_lbl.setText(node_text)
        else:
            self.dot.setStyleSheet("color: #475569; font-size: 11px;")
            self.badge.setText("已暂停")
            self.badge.setStyleSheet("background:#1C2538; color:#94A3B8; border-radius:7px; padding:2px 8px; font-size:11px; font-weight:600;")
            self.node_lbl.setText("使用 Clash 原分流规则" if active in (PASS, None) else f"手动节点：{active}")

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.clicked.emit(self.service.key)
        super().mousePressEvent(event)


class SwitchToast(QFrame):
    """Non-focus-stealing bottom-right desktop toast alert for node failover / recovery."""

    open_history_requested = pyqtSignal()

    def __init__(self):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setFixedWidth(380)
        self.setObjectName("SwitchToast")
        self.setStyleSheet(
            "QFrame#SwitchToast { background-color: #121A2A; border: 1px solid #2B3D5E; border-radius: 12px; }"
        )

        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self.accent_bar = QFrame()
        self.accent_bar.setFixedWidth(5)
        self.accent_bar.setStyleSheet("background-color: #FBBF24; border-top-left-radius: 12px; border-bottom-left-radius: 12px;")
        outer.addWidget(self.accent_bar)

        content = QWidget()
        cl = QVBoxLayout(content)
        cl.setContentsMargins(14, 12, 12, 12)
        cl.setSpacing(6)

        top = QHBoxLayout()
        top.setSpacing(8)
        self.title_lbl = QLabel("节点切换提醒")
        self.title_lbl.setStyleSheet("font-size: 13px; font-weight: 700; color: #F8FAFC;")
        close_btn = QPushButton("×")
        close_btn.setFixedSize(22, 22)
        close_btn.setCursor(Qt.PointingHandCursor)
        close_btn.setStyleSheet(
            "QPushButton { background: transparent; color: #94A3B8; border: none; font-size: 15px; font-weight: 700; border-radius: 6px; }"
            "QPushButton:hover { background: #1E293B; color: #F8FAFC; }"
        )
        close_btn.clicked.connect(self.hide)
        top.addWidget(self.title_lbl, 1)
        top.addWidget(close_btn)
        cl.addLayout(top)

        self.body_lbl = QLabel("")
        self.body_lbl.setWordWrap(True)
        self.body_lbl.setStyleSheet("font-size: 12px; color: #CBD5E1; line-height: 1.4;")
        cl.addWidget(self.body_lbl)

        bot = QHBoxLayout()
        bot.addStretch()
        hist_btn = QPushButton("查看切换记录")
        hist_btn.setCursor(Qt.PointingHandCursor)
        hist_btn.setStyleSheet(
            "QPushButton { background: #1B2942; color: #93C5FD; border: 1px solid #2F4975; border-radius: 6px; padding: 4px 10px; font-size: 11px; font-weight: 600; }"
            "QPushButton:hover { background: #243758; }"
        )
        hist_btn.clicked.connect(self._on_open_history)
        bot.addWidget(hist_btn)
        cl.addLayout(bot)

        outer.addWidget(content, 1)

        self.auto_hide = QTimer(self)
        self.auto_hide.setSingleShot(True)
        self.auto_hide.timeout.connect(self.hide)

    def _on_open_history(self):
        self.hide()
        self.open_history_requested.emit()

    def show_alert(self, title, body, severity="warning", duration_ms=12000):
        colors = {
            "critical": "#F43F5E",
            "warning": "#FBBF24",
            "info": "#10B981",
        }
        accent = colors.get(severity, "#FBBF24")
        self.accent_bar.setStyleSheet(
            f"background-color: {accent}; border-top-left-radius: 12px; border-bottom-left-radius: 12px;"
        )
        self.title_lbl.setText(title)
        self.body_lbl.setText(body)
        self.adjustSize()
        screen = QApplication.primaryScreen()
        if screen:
            geo = screen.availableGeometry()
            x = geo.right() - self.width() - 18
            y = geo.bottom() - self.height() - 18
            self.move(max(geo.left() + 8, x), max(geo.top() + 8, y))
        self.show()
        self.raise_()
        self.auto_hide.start(duration_ms)


class MainWindow(QMainWindow):
    def __init__(self, args):
        super().__init__()
        self.setWindowTitle(TITLE)
        self.resize(1040, 690)
        self.setMinimumSize(920, 580)

        icon_file = resource_path("selector.ico")
        self.app_icon = QIcon(str(icon_file)) if icon_file.is_file() else QIcon()
        self.setWindowIcon(self.app_icon)

        self.settings_lock = threading.Lock()
        self.settings = engine.load_settings()
        self.shared_probe = engine.ProbeCore()
        self.ag_guard = engine.AntigravityProxyGuard()
        self.controllers = {}
        self.snapshots = {}
        self.closed_flags = {}
        self.exiting = False
        self.active_key = GEMINI.key

        for svc in SERVICES:
            ctrl = ServiceController(
                svc,
                self.shared_probe,
                initial_prefs=self.settings.get(svc.key, {}),
                on_prefs_change=self.on_prefs_changed,
            )
            self.controllers[svc.key] = ctrl
            self.closed_flags[svc.key] = False

        self._build_ui()
        self._build_tray()
        self.toast = SwitchToast()
        self.toast.open_history_requested.connect(self.open_history_view)
        self._select_service(GEMINI.key)
        self._set_view(0)
        self._refresh_history()

        # Auto-enable services if requested via CLI or previously enabled
        enable_all = "--enable-all" in args
        for svc in SERVICES:
            if enable_all or self.settings.get(svc.key, {}).get("enabled", False):
                self.controllers[svc.key].commands.put("on")

        self.poll_timer = QTimer(self)
        self.poll_timer.timeout.connect(self._poll_updates)
        self.poll_timer.start(150)

    def on_prefs_changed(self, key, prefs):
        with self.settings_lock:
            self.settings[key] = prefs
            engine.save_settings(self.settings)

    def _build_ui(self):
        root = QWidget()
        root.setObjectName("RootCanvas")
        self.setCentralWidget(root)
        main_layout = QVBoxLayout(root)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        # Header Bar
        header = QFrame()
        header.setObjectName("HeaderBar")
        header.setFixedHeight(58)
        hl = QHBoxLayout(header)
        hl.setContentsMargins(20, 0, 20, 0)
        hl.setSpacing(10)

        logo = QLabel()
        if not self.app_icon.isNull():
            logo.setPixmap(self.app_icon.pixmap(26, 26))
        title = QLabel(TITLE)
        title.setObjectName("AppTitle")
        ver = QLabel("v2.3 · 梯级防风控版")
        ver.setObjectName("VersionPill")

        nav_box = QFrame()
        nav_box.setStyleSheet("background:#151E2E; border:1px solid #22304A; border-radius:9px;")
        nl = QHBoxLayout(nav_box)
        nl.setContentsMargins(3, 3, 3, 3)
        nl.setSpacing(2)
        self.nav_monitor_btn = QPushButton("节点监控")
        self.nav_monitor_btn.setObjectName("SegBtn")
        self.nav_monitor_btn.setCursor(Qt.PointingHandCursor)
        self.nav_monitor_btn.clicked.connect(lambda: self._set_view(0))
        self.nav_history_btn = QPushButton("切换记录")
        self.nav_history_btn.setObjectName("SegBtn")
        self.nav_history_btn.setCursor(Qt.PointingHandCursor)
        self.nav_history_btn.clicked.connect(lambda: self._set_view(1))
        nl.addWidget(self.nav_monitor_btn)
        nl.addWidget(self.nav_history_btn)

        self.clash_badge = QLabel("● 正在连接 Clash Verge…")
        self.clash_badge.setObjectName("ClashBadge")

        hl.addWidget(logo, 0, Qt.AlignVCenter)
        hl.addWidget(title, 0, Qt.AlignVCenter)
        hl.addWidget(ver, 0, Qt.AlignVCenter)
        hl.addSpacing(12)
        hl.addWidget(nav_box, 0, Qt.AlignVCenter)
        hl.addStretch()
        hl.addWidget(self.clash_badge, 0, Qt.AlignVCenter)
        main_layout.addWidget(header)

        # Stacked View: 0 = Monitor, 1 = Switch History
        self.stack = QStackedWidget()
        main_layout.addWidget(self.stack, 1)

        # Page 0: Monitor Dashboard
        body = QWidget()
        bl = QVBoxLayout(body)
        bl.setContentsMargins(20, 16, 20, 14)
        bl.setSpacing(12)
        self.stack.addWidget(body)

        # Service Switcher Cards (both visible at once)
        tabs_row = QHBoxLayout()
        tabs_row.setSpacing(12)
        self.tab_cards = {}
        for svc in SERVICES:
            card = ServiceTabCard(svc)
            card.clicked.connect(self._select_service)
            self.tab_cards[svc.key] = card
            tabs_row.addWidget(card, 1)
        bl.addLayout(tabs_row)

        # Hero Active Status Card
        hero = QFrame()
        hero.setObjectName("HeroCard")
        hero_l = QHBoxLayout(hero)
        hero_l.setContentsMargins(18, 15, 18, 15)
        hero_l.setSpacing(14)

        left_col = QVBoxLayout()
        left_col.setSpacing(6)
        self.hero_node_lbl = QLabel("正在同步节点状态…")
        self.hero_node_lbl.setObjectName("HeroNode")
        left_col.addWidget(self.hero_node_lbl)

        pills_row = QHBoxLayout()
        pills_row.setSpacing(8)
        self.egress_pill = QLabel("出口: 待检测")
        self.egress_pill.setObjectName("NeutralPill")
        self.latency_pill = QLabel("实流延迟: —")
        self.latency_pill.setObjectName("NeutralPill")
        self.guard_pill = QLabel("🛡️ 防风控 · 仅故障切换")
        self.guard_pill.setObjectName("GuardPill")
        pills_row.addWidget(self.egress_pill)
        pills_row.addWidget(self.latency_pill)
        pills_row.addWidget(self.guard_pill)
        pills_row.addStretch()
        left_col.addLayout(pills_row)

        self.hero_msg_lbl = QLabel("就绪")
        self.hero_msg_lbl.setObjectName("HeroMeta")
        left_col.addWidget(self.hero_msg_lbl)
        hero_l.addLayout(left_col, 1)

        btn_col = QHBoxLayout()
        btn_col.setSpacing(8)
        self.unpin_btn = QPushButton("解除固定")
        self.unpin_btn.setObjectName("SecondaryBtn")
        self.unpin_btn.clicked.connect(lambda: self._send("unpin"))
        self.unpin_btn.hide()

        self.scan_btn = QPushButton("立即实测")
        self.scan_btn.setObjectName("SecondaryBtn")
        self.scan_btn.clicked.connect(lambda: self._send("scan"))

        self.toggle_btn = QPushButton("开启优选")
        self.toggle_btn.setObjectName("PrimaryToggle")
        self.toggle_btn.setMinimumWidth(116)
        self.toggle_btn.clicked.connect(self._toggle_active_service)

        btn_col.addWidget(self.unpin_btn)
        btn_col.addWidget(self.scan_btn)
        btn_col.addWidget(self.toggle_btn)
        hero_l.addLayout(btn_col)
        bl.addWidget(hero)

        # Anti-Risk-Control Policy Strip
        policy_bar = QFrame()
        policy_bar.setObjectName("PolicyBar")
        pl = QHBoxLayout(policy_bar)
        pl.setContentsMargins(14, 9, 14, 9)
        pl.setSpacing(12)

        lbl_mode = QLabel("切换策略")
        lbl_mode.setStyleSheet("font-size: 12px; color: #7D90AE; font-weight: 600;")
        self.btn_failover = QPushButton("🛡️ 仅故障切换 (防风控)")
        self.btn_failover.setObjectName("SegBtn")
        self.btn_failover.clicked.connect(lambda: self._send(("set_policy", "failover")))

        self.btn_smart = QPushButton("⚡ 智能择优")
        self.btn_smart.setObjectName("SegBtn")
        self.btn_smart.clicked.connect(lambda: self._send(("set_policy", "smart")))

        sep1 = QFrame()
        sep1.setFrameShape(QFrame.VLine)
        sep1.setStyleSheet("color: #22304A;")

        lbl_region = QLabel("地区锁定")
        lbl_region.setStyleSheet("font-size: 12px; color: #7D90AE; font-weight: 600;")
        self.region_combo = QComboBox()
        self.region_combo.setObjectName("RegionCombo")
        self._region_items = [
            ("TW_US", "台湾优先 → 美静 → 美备 (推荐)"),
            ("US_TW", "美静优先 → 美备 → 台兜底"),
            ("TW", "仅限台湾"),
            ("US", "仅限美国"),
            ("JP", "仅限日本"),
            ("SG", "仅限新加坡"),
            ("CA", "仅限加拿大"),
            ("ALL", "全部海外 (无香港)"),
        ]
        for code, text in self._region_items:
            self.region_combo.addItem(text, code)
        self.region_combo.currentIndexChanged.connect(self._on_region_changed)

        self.exclude_cf_chk = QCheckBox("排除 CF 加速")
        self.exclude_cf_chk.setObjectName("FilterCheck")
        self.exclude_cf_chk.toggled.connect(self._on_exclude_cf_toggled)

        pl.addWidget(lbl_mode)
        pl.addWidget(self.btn_failover)
        pl.addWidget(self.btn_smart)
        pl.addWidget(sep1)
        pl.addWidget(lbl_region)
        pl.addWidget(self.region_combo)
        pl.addWidget(self.exclude_cf_chk)
        pl.addStretch()

        self.risk_hint = QLabel("同区粘性锁 · 不因微小延迟波动切 IP")
        self.risk_hint.setStyleSheet("font-size: 11.5px; color: #64748B;")
        pl.addWidget(self.risk_hint)
        bl.addWidget(policy_bar)

        # Progress bar
        self.progress_bar = QProgressBar()
        self.progress_bar.setObjectName("ScanProgress")
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.hide()
        bl.addWidget(self.progress_bar)

        # Node Table Card
        table_card = QFrame()
        table_card.setObjectName("TableCard")
        tcl = QVBoxLayout(table_card)
        tcl.setContentsMargins(2, 2, 2, 2)

        self.table = QTableWidget(0, 8)
        self.table.setObjectName("NodeTable")
        self.table.setHorizontalHeaderLabels(["家宽节点", "优先级", "标称 / 实测出口", "线路", "实流延迟", "成功率", "波动", "操作"])
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setShowGrid(False)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(38)

        hdr = self.table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.Stretch)
        hdr.setSectionResizeMode(1, QHeaderView.Fixed)
        hdr.setSectionResizeMode(2, QHeaderView.Fixed)
        hdr.setSectionResizeMode(3, QHeaderView.Fixed)
        hdr.setSectionResizeMode(4, QHeaderView.Fixed)
        hdr.setSectionResizeMode(5, QHeaderView.Fixed)
        hdr.setSectionResizeMode(6, QHeaderView.Fixed)
        hdr.setSectionResizeMode(7, QHeaderView.Fixed)
        self.table.setColumnWidth(1, 84)
        self.table.setColumnWidth(2, 126)
        self.table.setColumnWidth(3, 72)
        self.table.setColumnWidth(4, 90)
        self.table.setColumnWidth(5, 68)
        self.table.setColumnWidth(6, 72)
        self.table.setColumnWidth(7, 82)

        tcl.addWidget(self.table)
        bl.addWidget(table_card, 1)

        # Footer
        footer = QHBoxLayout()
        self.footer_left = QLabel("")
        self.footer_left.setStyleSheet("font-size: 11.5px; color: #64748B;")
        self.ag_guard_lbl = QLabel("🛡️ Antigravity 代理守护检测中…")
        self.ag_guard_lbl.setStyleSheet("font-size: 11.5px; color: #64748B;")
        footer_right = QLabel("点右上角 × 最小化至托盘  ·  右键托盘退出")
        footer_right.setStyleSheet("font-size: 11.5px; color: #475569;")
        footer.addWidget(self.footer_left)
        footer.addSpacing(14)
        footer.addWidget(self.ag_guard_lbl)
        footer.addStretch()
        footer.addWidget(footer_right)
        bl.addLayout(footer)

        # Page 1: Switch History & Anti-Risk Audit View
        self.history_filter = "all"
        self.history_items = []
        hist_page = QWidget()
        hpl = QVBoxLayout(hist_page)
        hpl.setContentsMargins(20, 16, 20, 14)
        hpl.setSpacing(12)

        # History Top Summary & Filter Card
        hist_bar = QFrame()
        hist_bar.setObjectName("PolicyBar")
        hbl = QHBoxLayout(hist_bar)
        hbl.setContentsMargins(14, 10, 14, 10)
        hbl.setSpacing(8)

        self.hf_all_btn = QPushButton("全部服务")
        self.hf_gemini_btn = QPushButton("仅 Gemini")
        self.hf_chatgpt_btn = QPushButton("仅 ChatGPT")
        for btn, key in (
            (self.hf_all_btn, "all"),
            (self.hf_gemini_btn, GEMINI.key),
            (self.hf_chatgpt_btn, CHATGPT.key),
        ):
            btn.setObjectName("SegBtn")
            btn.setCursor(Qt.PointingHandCursor)
            btn.clicked.connect(lambda _c=False, k=key: self._set_history_filter(k))
            hbl.addWidget(btn)

        hsep = QFrame()
        hsep.setFrameShape(QFrame.VLine)
        hsep.setStyleSheet("color: #22304A;")
        hbl.addWidget(hsep)

        self.hist_stats_pill = QLabel("今日切换: 0 次  ·  故障转移: 0 次  ·  跨区切换: 0 次")
        self.hist_stats_pill.setObjectName("GuardPill")
        hbl.addWidget(self.hist_stats_pill)
        hbl.addStretch()

        self.hist_export_btn = QPushButton("导出 CSV")
        self.hist_export_btn.setObjectName("SecondaryBtn")
        self.hist_export_btn.setCursor(Qt.PointingHandCursor)
        self.hist_export_btn.clicked.connect(self._export_history_csv)

        self.hist_clear_btn = QPushButton("清空记录")
        self.hist_clear_btn.setObjectName("SecondaryBtn")
        self.hist_clear_btn.setCursor(Qt.PointingHandCursor)
        self.hist_clear_btn.clicked.connect(self._clear_history)

        hbl.addWidget(self.hist_export_btn)
        hbl.addWidget(self.hist_clear_btn)
        hpl.addWidget(hist_bar)

        # History Table Card
        hist_card = QFrame()
        hist_card.setObjectName("TableCard")
        hcl = QVBoxLayout(hist_card)
        hcl.setContentsMargins(2, 2, 2, 2)

        self.hist_table = QTableWidget(0, 7)
        self.hist_table.setObjectName("NodeTable")
        self.hist_table.setHorizontalHeaderLabels(["时间", "服务", "原节点", "新节点", "出口变化", "切换原因", "新节点延迟"])
        self.hist_table.setAlternatingRowColors(True)
        self.hist_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.hist_table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.hist_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.hist_table.setShowGrid(False)
        self.hist_table.verticalHeader().setVisible(False)
        self.hist_table.verticalHeader().setDefaultSectionSize(36)

        hhdr = self.hist_table.horizontalHeader()
        hhdr.setSectionResizeMode(0, QHeaderView.Fixed)
        hhdr.setSectionResizeMode(1, QHeaderView.Fixed)
        hhdr.setSectionResizeMode(2, QHeaderView.Stretch)
        hhdr.setSectionResizeMode(3, QHeaderView.Stretch)
        hhdr.setSectionResizeMode(4, QHeaderView.Fixed)
        hhdr.setSectionResizeMode(5, QHeaderView.Stretch)
        hhdr.setSectionResizeMode(6, QHeaderView.Fixed)
        self.hist_table.setColumnWidth(0, 134)
        self.hist_table.setColumnWidth(1, 76)
        self.hist_table.setColumnWidth(4, 98)
        self.hist_table.setColumnWidth(6, 86)

        self.hist_empty_lbl = QLabel("暂无节点切换记录\n\n当 Gemini 或 ChatGPT 发生首次选路、故障转移、智能择优、手动固定或 Clash 外部切换时，会自动记录在此处。")
        self.hist_empty_lbl.setAlignment(Qt.AlignCenter)
        self.hist_empty_lbl.setStyleSheet("color: #64748B; font-size: 13px; padding: 40px;")

        hcl.addWidget(self.hist_table)
        hcl.addWidget(self.hist_empty_lbl)
        hpl.addWidget(hist_card, 1)

        hfooter = QHBoxLayout()
        hf_left = QLabel(f"持久化路径：{engine.HISTORY_PATH}（最多保留最近 {engine.MAX_HISTORY} 条）")
        hf_left.setStyleSheet("font-size: 11.5px; color: #64748B;")
        hfooter.addWidget(hf_left)
        hfooter.addStretch()
        hpl.addLayout(hfooter)

        self.stack.addWidget(hist_page)

        self._updating_controls = False
        self._last_table_sig = None

    def _build_tray(self):
        self.tray = QSystemTrayIcon(self.app_icon, self)
        self.tray.setToolTip(f"{TITLE} · 防风控守护中")
        menu = QMenu()
        menu.setStyleSheet(
            "QMenu { background:#141C2B; color:#E2E8F0; border:1px solid #263552; padding:6px; }"
            "QMenu::item { padding:6px 18px; border-radius:5px; }"
            "QMenu::item:selected { background:#213558; }"
            "QMenu::item:disabled { color:#7D90AE; }"
            "QMenu::separator { height:1px; background:#22304A; margin:5px 8px; }"
        )
        self.tray_gemini_info = QAction("Gemini: 初始化中…", self)
        self.tray_gemini_info.setEnabled(False)
        self.tray_chatgpt_info = QAction("ChatGPT: 初始化中…", self)
        self.tray_chatgpt_info.setEnabled(False)
        menu.addAction(self.tray_gemini_info)
        menu.addAction(self.tray_chatgpt_info)
        menu.addSeparator()

        act_open = QAction("打开主界面", self)
        act_open.triggered.connect(self.restore_window)
        act_hist = QAction("查看切换记录", self)
        act_hist.triggered.connect(self.open_history_view)
        act_scan = QAction("立即全量实测", self)
        act_scan.triggered.connect(self._scan_all)
        menu.addAction(act_open)
        menu.addAction(act_hist)
        menu.addAction(act_scan)
        menu.addSeparator()

        act_exit_keep = QAction("退出（保留当前优选节点）", self)
        act_exit_keep.triggered.connect(lambda: self.begin_exit(restore_pass=False))
        act_exit_restore = QAction("退出（恢复 Clash 原分流）", self)
        act_exit_restore.triggered.connect(lambda: self.begin_exit(restore_pass=True))
        menu.addAction(act_exit_keep)
        menu.addAction(act_exit_restore)

        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._on_tray_activated)
        self.tray.messageClicked.connect(self.open_history_view)
        self.tray.show()

    def _on_tray_activated(self, reason):
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self.restore_window()

    def restore_window(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def open_history_view(self):
        self._set_view(1)
        self.restore_window()

    def _set_view(self, idx):
        self.stack.setCurrentIndex(idx)
        self.nav_monitor_btn.setProperty("selected", idx == 0)
        self.nav_history_btn.setProperty("selected", idx == 1)
        for b in (self.nav_monitor_btn, self.nav_history_btn):
            b.style().unpolish(b)
            b.style().polish(b)
        if idx == 1:
            self._refresh_history()

    def _set_history_filter(self, key):
        self.history_filter = key
        self._refresh_history()

    def _refresh_history(self):
        self.history_items = engine.load_history()
        total = len(self.history_items)
        self.nav_history_btn.setText(f"切换记录 ({total})" if total else "切换记录")

        for btn, key in (
            (self.hf_all_btn, "all"),
            (self.hf_gemini_btn, GEMINI.key),
            (self.hf_chatgpt_btn, CHATGPT.key),
        ):
            btn.setProperty("selected", self.history_filter == key)
            btn.style().unpolish(btn)
            btn.style().polish(btn)

        filtered = [
            it for it in reversed(self.history_items)
            if self.history_filter == "all" or it.get("service") == self.history_filter
        ]

        today_prefix = time.strftime("%Y-%m-%d")
        today_items = [it for it in filtered if str(it.get("ts", "")).startswith(today_prefix)]
        failover_cnt = sum(1 for it in today_items if it.get("kind") == "failover")
        cross_cnt = sum(
            1 for it in today_items
            if it.get("from_loc") and it.get("to_loc")
            and it["from_loc"] not in ("原分流", "海外", "?")
            and it["to_loc"] not in ("原分流", "海外", "?")
            and it["from_loc"] != it["to_loc"]
        )
        self.hist_stats_pill.setText(
            f"今日切换: {len(today_items)} 次  ·  故障转移: {failover_cnt} 次  ·  跨区切换: {cross_cnt} 次"
        )
        self.hist_stats_pill.setObjectName("WarnPill" if cross_cnt > 0 else "GuardPill")
        self.hist_stats_pill.style().unpolish(self.hist_stats_pill)
        self.hist_stats_pill.style().polish(self.hist_stats_pill)

        has_rows = bool(filtered)
        self.hist_table.setVisible(has_rows)
        self.hist_empty_lbl.setVisible(not has_rows)
        self.hist_export_btn.setEnabled(has_rows)
        self.hist_clear_btn.setEnabled(bool(self.history_items))

        if not has_rows:
            self.hist_table.setRowCount(0)
            return

        kind_colors = {
            "failover": QColor("#FBBF24"),
            "recover": QColor("#34D399"),
            "smart": QColor("#38BDF8"),
            "manual": QColor("#34D399"),
            "init": QColor("#60A5FA"),
            "off": QColor("#94A3B8"),
        }
        self.hist_table.setRowCount(len(filtered))
        for i, it in enumerate(filtered):
            ts_str = str(it.get("ts", ""))
            short_ts = ts_str[5:] if len(ts_str) >= 19 else ts_str
            item_ts = QTableWidgetItem(short_ts)
            item_ts.setTextAlignment(Qt.AlignCenter)
            item_ts.setForeground(QColor("#94A3B8"))
            self.hist_table.setItem(i, 0, item_ts)

            svc_name = it.get("service_name") or it.get("service", "")
            item_svc = QTableWidgetItem(svc_name)
            item_svc.setTextAlignment(Qt.AlignCenter)
            item_svc.setForeground(QColor("#60A5FA") if it.get("service") == GEMINI.key else QColor("#2DD4BF"))
            f = item_svc.font()
            f.setBold(True)
            item_svc.setFont(f)
            self.hist_table.setItem(i, 1, item_svc)

            item_from = QTableWidgetItem(str(it.get("from_node", "—")))
            item_from.setForeground(QColor("#94A3B8"))
            item_from.setToolTip(str(it.get("from_node", "")))
            self.hist_table.setItem(i, 2, item_from)

            item_to = QTableWidgetItem(str(it.get("to_node", "—")))
            item_to.setForeground(QColor("#F1F5F9"))
            item_to.setToolTip(str(it.get("to_node", "")))
            self.hist_table.setItem(i, 3, item_to)

            floc = it.get("from_loc", "—")
            tloc = it.get("to_loc", "—")
            cross = (
                floc not in ("原分流", "海外", "—")
                and tloc not in ("原分流", "海外", "—")
                and floc != tloc
            )
            loc_text = f"{floc} → {tloc}" + (" ⚠" if cross else "")
            item_loc = QTableWidgetItem(loc_text)
            item_loc.setTextAlignment(Qt.AlignCenter)
            item_loc.setForeground(QColor("#FBBF24") if cross else QColor("#34D399" if tloc != "原分流" else "#94A3B8"))
            self.hist_table.setItem(i, 4, item_loc)

            reason = str(it.get("reason", ""))
            item_reason = QTableWidgetItem(reason)
            item_reason.setForeground(kind_colors.get(it.get("kind", ""), QColor("#CBD5E1")))
            item_reason.setToolTip(reason)
            self.hist_table.setItem(i, 5, item_reason)

            lat = it.get("latency_ms")
            lat_text = f"{lat} ms" if isinstance(lat, (int, float)) else "—"
            item_lat = QTableWidgetItem(lat_text)
            item_lat.setTextAlignment(Qt.AlignCenter)
            if isinstance(lat, (int, float)):
                item_lat.setForeground(QColor("#34D399") if lat < 600 else (QColor("#FBBF24") if lat < 1500 else QColor("#FB7185")))
            else:
                item_lat.setForeground(QColor("#64748B"))
            self.hist_table.setItem(i, 6, item_lat)

    def _export_history_csv(self):
        default_name = str(Path.home() / "Desktop" / f"AI节点切换记录_{time.strftime('%Y%m%d_%H%M%S')}.csv")
        path, _ = QFileDialog.getSaveFileName(self, "导出切换记录", default_name, "CSV 文件 (*.csv)")
        if not path:
            return
        try:
            with open(path, "w", newline="", encoding="utf-8-sig") as fp:
                writer = csv.writer(fp)
                writer.writerow(["时间", "服务", "原节点", "新节点", "原出口", "新出口", "切换原因", "类型", "新节点延迟(ms)"])
                for it in reversed(self.history_items):
                    if self.history_filter != "all" and it.get("service") != self.history_filter:
                        continue
                    writer.writerow([
                        it.get("ts", ""),
                        it.get("service_name", ""),
                        it.get("from_node", ""),
                        it.get("to_node", ""),
                        it.get("from_loc", ""),
                        it.get("to_loc", ""),
                        it.get("reason", ""),
                        it.get("kind", ""),
                        it.get("latency_ms", ""),
                    ])
            QMessageBox.information(self, TITLE, f"已导出切换记录到：\n{path}")
        except Exception as exc:
            QMessageBox.warning(self, TITLE, f"导出失败：{exc}")

    def _clear_history(self):
        reply = QMessageBox.question(
            self,
            TITLE,
            "确定要清空全部节点切换记录吗？此操作不可撤销。",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if reply == QMessageBox.Yes:
            engine.clear_history()
            self._refresh_history()

    def closeEvent(self, event):
        if self.exiting:
            event.accept()
            return
        event.ignore()
        self.hide()

    def _scan_all(self):
        for ctrl in self.controllers.values():
            ctrl.commands.put("scan")

    def _send(self, cmd):
        self.controllers[self.active_key].commands.put(cmd)

    def _select_service(self, key):
        self.active_key = key
        for k, card in self.tab_cards.items():
            card.set_selected(k == key)
        svc = GEMINI if key == GEMINI.key else CHATGPT
        self.footer_left.setText(f"当前探测项：{svc.description}")
        self._last_table_sig = None
        if key in self.snapshots:
            self._render_active(self.snapshots[key])

    def _toggle_active_service(self):
        snap = self.snapshots.get(self.active_key)
        if not snap:
            return
        if snap["enabled"] or snap["current"] not in (PASS, None):
            self._send("off")
        else:
            self._send("on")

    def _on_region_changed(self, idx):
        if self._updating_controls or idx < 0:
            return
        code = self.region_combo.itemData(idx)
        self._send(("set_region", code))

    def _on_exclude_cf_toggled(self, checked):
        if self._updating_controls:
            return
        self._send(("set_exclude_cf", checked))

    def begin_exit(self, restore_pass=True):
        if self.exiting:
            return
        self.exiting = True
        cmd = "close_restore" if restore_pass else "close_keep"
        for key, ctrl in self.controllers.items():
            if not self.closed_flags[key]:
                ctrl.commands.put(cmd)

    def _poll_updates(self):
        close_errors = []
        for key, ctrl in self.controllers.items():
            try:
                while True:
                    kind, val = ctrl.updates.get_nowait()
                    if kind == "closed":
                        self.closed_flags[key] = True
                    elif kind == "close_error":
                        close_errors.append(val)
                    elif kind == "history_changed" and not self.exiting:
                        self._refresh_history()
                    elif kind == "notify" and not self.exiting:
                        self._deliver_switch_alert(val)
                    elif kind == "progress" and key == self.active_key and not self.exiting:
                        label, done, total = val
                        self.hero_msg_lbl.setText(label)
                        self.progress_bar.setRange(0, total)
                        self.progress_bar.setValue(done)
                        self.progress_bar.show()
                    elif kind == "snapshot" and not self.exiting:
                        self.snapshots[key] = val
                        self.tab_cards[key].update_summary(val)
                        if key == GEMINI.key:
                            self.tray_gemini_info.setText(f"Gemini: {val['current'] or '原分流'}")
                        else:
                            self.tray_chatgpt_info.setText(f"ChatGPT: {val['current'] or '原分流'}")
                        if key == self.active_key:
                            self._render_active(val)
            except queue.Empty:
                pass

        if close_errors:
            self.exiting = False
            self.restore_window()
            QMessageBox.warning(self, TITLE, "恢复 Clash 原分流时发生错误，应用仍在运行：\n" + "\n".join(close_errors))

        if self.exiting and all(self.closed_flags.values()):
            self.ag_guard.stop()
            self.shared_probe.close()
            if hasattr(self, "toast"):
                self.toast.hide()
            self.tray.hide()
            QApplication.quit()
            return

        g = self.ag_guard.snapshot()
        g_color = "#34D399" if g["state"] == "ok" else ("#FBBF24" if g["state"] in ("pending", "warn") else "#64748B")
        g_icon = "🛡️" if g["state"] == "ok" else ("⏳" if g["state"] == "pending" else "⚠")
        self.ag_guard_lbl.setText(f"{g_icon} {g['text']}")
        self.ag_guard_lbl.setStyleSheet(f"font-size: 11.5px; color: {g_color};")

    def _deliver_switch_alert(self, payload):
        sev = payload.get("severity", "warning")
        svc = payload.get("service_name", "AI")
        prefix = "🚨 兜底切换" if sev == "critical" else ("✅ 节点恢复" if sev == "info" else "⚠️ 节点切换")
        title = f"{prefix} · {svc}"
        body = (
            f"原因：{payload.get('reason', '')}\n"
            f"原节点：{payload.get('from_node', '')} ({payload.get('from_loc', '')})\n"
            f"新节点：{payload.get('to_node', '')} ({payload.get('to_loc', '')})"
        )
        tray_icon = (
            QSystemTrayIcon.Critical
            if sev == "critical"
            else (QSystemTrayIcon.Information if sev == "info" else QSystemTrayIcon.Warning)
        )
        if self.tray.isVisible():
            self.tray.showMessage(title, body, tray_icon, 10000)
        if hasattr(self, "toast"):
            self.toast.show_alert(title, body, severity=sev)

    def _render_active(self, snap):
        # Clash header badge
        mode_zh = "规则模式" if snap["clash_mode"] == "rule" else (snap["clash_mode"] or "未知")
        tun_zh = "TUN 开" if snap["tun"] else "TUN 关"
        if snap["error"]:
            self.clash_badge.setText("● Clash 连接异常")
            self.clash_badge.setStyleSheet("background:#2E1621; color:#FB7185; border:1px solid #592539; border-radius:10px; padding:4px 12px; font-size:12px;")
        else:
            self.clash_badge.setText(f"● Clash Verge · {mode_zh} · 127.0.0.1:{snap['mixed_port']} · {tun_zh}")
            self.clash_badge.setStyleSheet("background:#112423; color:#6EE7B7; border:1px solid #1E4942; border-radius:10px; padding:4px 12px; font-size:12px;")

        active = snap["current"]
        enabled = snap["enabled"]
        pinned = snap["pinned"]

        if snap["error"]:
            self.hero_node_lbl.setText(snap["error"])
            self.hero_node_lbl.setStyleSheet("font-size:14px; font-weight:600; color:#FB7185;")
        elif enabled:
            text = "正在等待首个通过实流验证的节点…" if active in (PASS, None) else active
            self.hero_node_lbl.setText(text)
            self.hero_node_lbl.setStyleSheet("font-size:17px; font-weight:700; color:#F8FAFC;")
        elif active not in (PASS, None):
            self.hero_node_lbl.setText(f"{active}（手动选择）")
            self.hero_node_lbl.setStyleSheet("font-size:17px; font-weight:700; color:#CBD5E1;")
        else:
            self.hero_node_lbl.setText("已暂停 · 当前使用 Clash 原有分流规则")
            self.hero_node_lbl.setStyleSheet("font-size:16px; font-weight:600; color:#94A3B8;")

        # Pills
        eg = snap["current_egress"]
        if eg:
            loc = eg.get("loc", "?")
            colo = eg.get("colo", "")
            self.egress_pill.setText(f"实测出口: {loc}" + (f" · {colo}" if colo else ""))
            if loc in engine.BLOCKED_EGRESS_LOCS:
                self.egress_pill.setObjectName("WarnPill")
            else:
                self.egress_pill.setObjectName("GuardPill")
        else:
            self.egress_pill.setText(f"候选范围: {snap['candidate_count']}/{snap['total_count']} 节点")
            self.egress_pill.setObjectName("NeutralPill")

        cm = snap["current_metrics"]
        if cm and math.isfinite(cm.latency):
            self.latency_pill.setText(f"实流延迟: {cm.latency:.0f} ms")
        else:
            self.latency_pill.setText("实流延迟: 待测")

        if pinned:
            self.guard_pill.setText("📌 已手动固定 · 禁止自动切 IP")
            self.guard_pill.setObjectName("WarnPill")
        elif snap["region_lock"] == "TW_US" and snap["policy"] == "failover":
            self.guard_pill.setText("🛡️ 梯级优选 · 台湾→美静→美备")
            self.guard_pill.setObjectName("GuardPill")
        elif snap["region_lock"] == "US_TW" and snap["policy"] == "failover":
            self.guard_pill.setText("🛡️ 梯级优选 · 美静→美备→台兜底")
            self.guard_pill.setObjectName("GuardPill")
        elif snap["policy"] == "failover":
            self.guard_pill.setText("🛡️ 防风控 · 仅连续故障时同区切换")
            self.guard_pill.setObjectName("GuardPill")
        else:
            self.guard_pill.setText("⚡ 智能择优 · 10分钟冷却防抖")
            self.guard_pill.setObjectName("NeutralPill")

        for pill in (self.egress_pill, self.guard_pill):
            pill.style().unpolish(pill)
            pill.style().polish(pill)

        if not snap["scanning"]:
            self.hero_msg_lbl.setText(snap["message"])
            self.progress_bar.hide()

        # Buttons
        is_running = enabled or active not in (PASS, None)
        self.toggle_btn.setText("运行中 · 关闭" if enabled else ("恢复原分流" if is_running else "开启优选"))
        self.toggle_btn.setProperty("active", enabled)
        self.toggle_btn.style().unpolish(self.toggle_btn)
        self.toggle_btn.style().polish(self.toggle_btn)
        self.toggle_btn.setEnabled(snap["ready"] or is_running)
        self.scan_btn.setEnabled(snap["ready"] and not snap["scanning"])
        self.unpin_btn.setVisible(bool(pinned))

        # Policy controls sync
        self._updating_controls = True
        try:
            self.btn_failover.setProperty("selected", snap["policy"] == "failover")
            self.btn_smart.setProperty("selected", snap["policy"] == "smart")
            for b in (self.btn_failover, self.btn_smart):
                b.style().unpolish(b)
                b.style().polish(b)
            idx = next((i for i, (c, _) in enumerate(self._region_items) if c == snap["region_lock"]), 0)
            if self.region_combo.currentIndex() != idx:
                self.region_combo.setCurrentIndex(idx)
            if self.exclude_cf_chk.isChecked() != snap["exclude_cf"]:
                self.exclude_cf_chk.setChecked(snap["exclude_cf"])
            if snap["region_lock"] == "TW_US":
                self.risk_hint.setText("台湾优先 · 失效切美静 · 兜底切美备")
            elif snap["region_lock"] == "US_TW":
                self.risk_hint.setText("美静优先 · 失效切美备 · 兜底切台湾")
            elif snap["policy"] == "failover":
                self.risk_hint.setText("同区粘性 · 健康时不切 IP")
            else:
                self.risk_hint.setText("智能模式 · 10分钟冷却防抖")
        finally:
            self._updating_controls = False

        # Render table only when content changed
        sig = [
            (
                r["name"],
                r.get("tier", 4),
                r["active"],
                r["pinned"],
                r["egress"]["loc"] if r["egress"] else None,
                r["blocked"],
                r["metrics"].samples,
                round(r["metrics"].success, 2),
                round(r["metrics"].latency, 0) if math.isfinite(r["metrics"].latency) else -1,
                round(r["metrics"].jitter, 0) if r["metrics"].samples > 1 else -1,
            )
            for r in snap["rows"]
        ]
        if sig == self._last_table_sig:
            return
        self._last_table_sig = sig

        rows = snap["rows"]
        self.table.setRowCount(len(rows))
        tier_colors = (
            {
                0: QColor("#FBBF24"),
                1: QColor("#60A5FA"),
                2: QColor("#60A5FA"),
                3: QColor("#2DD4BF"),
                4: QColor("#94A3B8"),
            }
            if snap["region_lock"] == "US_TW"
            else {
                0: QColor("#FBBF24"),
                1: QColor("#60A5FA"),
                2: QColor("#2DD4BF"),
                3: QColor("#94A3B8"),
            }
        )
        for i, row in enumerate(rows):
            name = row["name"]
            m = row["metrics"]
            eg = row["egress"]
            blocked = row["blocked"]

            # Col 0: Node name
            prefix = "📌 " if row["pinned"] else ("● " if row["active"] else "   ")
            item_name = QTableWidgetItem(prefix + name)
            if row["active"]:
                item_name.setForeground(QColor("#60A5FA"))
                font = item_name.font()
                font.setBold(True)
                item_name.setFont(font)
            elif blocked:
                item_name.setForeground(QColor("#FB7185"))
            self.table.setItem(i, 0, item_name)

            # Col 1: Priority tier
            tier = row.get("tier", 3)
            item_tier = QTableWidgetItem(row.get("tier_label", engine.tier_label(tier, snap["region_lock"])))
            item_tier.setTextAlignment(Qt.AlignCenter)
            item_tier.setForeground(tier_colors.get(tier, QColor("#94A3B8")))
            if tier == 0:
                tf = item_tier.font()
                tf.setBold(True)
                item_tier.setFont(tf)
            self.table.setItem(i, 1, item_tier)

            # Col 2: Region / Real Egress
            lbl_reg = engine.region_name(row["region"])
            if blocked:
                reg_text = f"{lbl_reg} → {blocked} ⛔"
                reg_color = QColor("#FB7185")
            elif eg:
                real_loc = eg["loc"]
                mismatch = row["region"] not in ("OTHER", "ALL") and real_loc != row["region"]
                reg_text = f"{lbl_reg} → {real_loc}" + (" ⚠" if mismatch else " ✓")
                reg_color = QColor("#FBBF24") if mismatch else QColor("#34D399")
            else:
                reg_text = lbl_reg
                reg_color = QColor("#94A3B8")
            item_reg = QTableWidgetItem(reg_text)
            item_reg.setTextAlignment(Qt.AlignCenter)
            item_reg.setForeground(reg_color)
            self.table.setItem(i, 2, item_reg)

            # Col 3: Line type
            item_line = QTableWidgetItem(row["line"])
            item_line.setTextAlignment(Qt.AlignCenter)
            item_line.setForeground(QColor("#38BDF8") if row["line"] == "HY2" else QColor("#94A3B8"))
            self.table.setItem(i, 3, item_line)

            # Col 4: Real Latency
            if m.samples and math.isfinite(m.latency) and not blocked:
                lat_text = f"{m.latency:.0f} ms"
                lat_color = QColor("#34D399") if m.latency < 600 else (QColor("#FBBF24") if m.latency < 1500 else QColor("#FB7185"))
            else:
                lat_text = "未通过" if m.samples else "—"
                lat_color = QColor("#FB7185") if m.samples else QColor("#475569")
            item_lat = QTableWidgetItem(lat_text)
            item_lat.setTextAlignment(Qt.AlignCenter)
            item_lat.setForeground(lat_color)
            self.table.setItem(i, 4, item_lat)

            # Col 5: Success rate
            suc_text = f"{m.success:.0%}" if m.samples else "—"
            item_suc = QTableWidgetItem(suc_text)
            item_suc.setTextAlignment(Qt.AlignCenter)
            if m.samples:
                item_suc.setForeground(QColor("#34D399") if m.success >= 0.75 else QColor("#FB7185"))
            else:
                item_suc.setForeground(QColor("#475569"))
            self.table.setItem(i, 5, item_suc)

            # Col 6: Jitter
            jit_text = f"±{m.jitter:.0f} ms" if m.samples > 1 and m.success else "—"
            item_jit = QTableWidgetItem(jit_text)
            item_jit.setTextAlignment(Qt.AlignCenter)
            item_jit.setForeground(QColor("#94A3B8"))
            self.table.setItem(i, 6, item_jit)

            # Col 7: Pin action button
            btn = QPushButton("已固定" if row["pinned"] else "固定")
            btn.setObjectName("RowPinBtn")
            btn.setProperty("pinned", row["pinned"])
            btn.setCursor(Qt.PointingHandCursor)
            btn.clicked.connect(lambda _checked=False, node=name: self._send(("pin", node)))
            cell = QWidget()
            cl = QHBoxLayout(cell)
            cl.setContentsMargins(6, 4, 6, 4)
            cl.addWidget(btn)
            self.table.setCellWidget(i, 7, cell)


def notify_existing_instance():
    sock = QLocalSocket()
    sock.connectToServer(IPC_NAME)
    if sock.waitForConnected(400):
        sock.write(b"SHOW")
        sock.flush()
        sock.waitForBytesWritten(400)
        sock.disconnectFromServer()
        return True
    return False


def main():
    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)

    mutex = win32event.CreateMutex(None, False, MUTEX_NAME)
    already_open = win32api.GetLastError() == 183
    app = QApplication(sys.argv)
    app.setFont(QFont("Microsoft YaHei UI", 10))
    app.setQuitOnLastWindowClosed(False)
    app.setStyleSheet(STYLESHEET)

    try:
        if already_open:
            if not notify_existing_instance():
                QMessageBox.information(None, TITLE, "「AI 节点优选」已在后台运行，请点击右下角托盘图标打开。")
            return

        QLocalServer.removeServer(IPC_NAME)
        server = QLocalServer()
        server.listen(IPC_NAME)

        win = MainWindow(sys.argv[1:])

        def on_ipc_connection():
            conn = server.nextPendingConnection()
            if conn:
                conn.waitForReadyRead(300)
                conn.close()
                win.restore_window()

        server.newConnection.connect(on_ipc_connection)

        if "--minimized" not in sys.argv[1:]:
            win.show()

        sys.exit(app.exec_())
    finally:
        mutex.Close()


if __name__ == "__main__":
    main()
