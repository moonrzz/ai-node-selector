"""Sanitization gate & pre-push leak check for ai-node-selector repository."""

from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parent.parent

SKIP_DIRS = {".git", "__pycache__", "build", "dist", "node_modules"}
BINARY_EXTS = {".png", ".jpg", ".jpeg", ".ico", ".gif", ".webp", ".exe", ".dll", ".zip"}
SKIP_FILES = {"scripts/check-sanitized.py"}

FORBIDDEN_PATTERNS = [
    (
        "subscription_url",
        re.compile(
            r"https?://[^\s\"']+(?:/api/v1/client/subscribe|/sub\b|/q/[A-Za-z0-9_-]{6,}|[?&](?:token|sub|flag)=)",
            re.IGNORECASE,
        ),
    ),
    (
        "proxy_credential_field",
        re.compile(r"^\s*(?:uuid|password|public-key|short-id|private-key)\s*:\s*['\"]?[A-Za-z0-9+/=_-]{8,}", re.IGNORECASE),
    ),
    (
        "personal_windows_path",
        re.compile(r"[A-Za-z]:\\Users\\(?!(?:Public|Default|<[^>]+>))[^\\/\s\"']+", re.IGNORECASE),
    ),
    (
        "hardcoded_dev_drive_path",
        re.compile(r"[A-Za-z]:\\(?:[^\\/\s\"']+\\)?(?:anaconda\d*|miniconda\d*|App\\nodejs|配置)\b", re.IGNORECASE),
    ),
]

IPV4_RE = re.compile(r"\b(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})\b")


def is_allowed_ipv4(octets):
    a, b, c, d = octets
    if any(x > 255 for x in octets):
        return True
    if (a, b, c, d) in ((0, 0, 0, 0), (127, 0, 0, 1), (255, 255, 255, 255)):
        return True
    if a == 10 or a == 127:
        return True
    if a == 172 and 16 <= b <= 31:
        return True
    if a == 192 and b == 168:
        return True
    if (a, b, c) in ((192, 0, 2), (198, 51, 100), (203, 0, 113)):  # RFC 5737 TEST-NETs
        return True
    return False


def scan():
    violations = []
    for path in ROOT.rglob("*"):
        if not path.is_file():
            continue
        rel = path.relative_to(ROOT).as_posix()
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        if path.suffix.lower() in BINARY_EXTS or rel in SKIP_FILES:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue

        for lineno, line in enumerate(text.splitlines(), 1):
            for label, pat in FORBIDDEN_PATTERNS:
                m = pat.search(line)
                if m:
                    violations.append(f"{rel}:{lineno} [{label}] matched: {m.group(0)}")
            for m in IPV4_RE.finditer(line):
                octets = tuple(int(g) for g in m.groups())
                if not is_allowed_ipv4(octets):
                    ctx = line[max(0, m.start() - 12):min(len(line), m.end() + 12)]
                    if re.search(r"version|v\d|Windows-|Qt|PyQt|Mihomo", ctx, re.IGNORECASE):
                        continue
                    violations.append(f"{rel}:{lineno} [public_ipv4] found {m.group(0)}")
    return violations


if __name__ == "__main__":
    issues = scan()
    if issues:
        print("SANITIZATION_CHECK_FAILED:")
        for item in issues:
            print("  -", item)
        sys.exit(1)
    print("SANITIZATION_CHECK_PASSED: 0 secrets, subscription links, personal paths, or public IPs found.")
    sys.exit(0)
