// Lightweight background self-healing watcher for Antigravity Windows system proxy patch.
// Pure Node.js, zero external dependencies, single-instance guarded.
'use strict';
const fs = require('node:fs');
const net = require('node:net');
const path = require('node:path');
const { execFileSync } = require('node:child_process');

const args = process.argv.slice(2);
let appDir = path.join(process.env.LOCALAPPDATA, 'Programs', 'antigravity');
let intervalMs = 5000;
for (let i = 0; i < args.length; i++) {
  if (args[i] === '--app-dir' && args[i + 1]) appDir = args[++i];
  else if (args[i] === '--interval-ms' && args[i + 1]) intervalMs = Math.max(2000, Number(args[++i]) || 5000);
}

const deployScript = path.join(__dirname, 'deploy.cjs');
const guardDir = path.join(process.env.LOCALAPPDATA || __dirname, 'AntigravityProxyGuard');
const pidFile = path.join(guardDir, 'watcher.pid');
const logFile = path.join(guardDir, 'guard.log');
const asarFile = path.join(appDir, 'resources', 'app.asar');

const REG_EXE = path.join(process.env.SystemRoot || 'C:\\Windows', 'System32', 'reg.exe');
const PS_EXE = path.join(process.env.SystemRoot || 'C:\\Windows', 'System32', 'WindowsPowerShell', 'v1.0', 'powershell.exe');
const INET_KEY = 'HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Internet Settings';
const ENV_KEY = 'HKCU\\Environment';
const MANAGED_NO_PROXY = 'localhost,127.0.0.1,::1,[::1],10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,*.local';
const LOOPBACK_URL_RE = /^https?:\/\/(?:127\.0\.0\.1|localhost|\[::1\]):[0-9]+\/?$/i;

function log(msg) {
  try {
    fs.mkdirSync(guardDir, { recursive: true });
    if (fs.existsSync(logFile) && fs.statSync(logFile).size > 200 * 1024) {
      const tail = fs.readFileSync(logFile, 'utf8').slice(-60 * 1024);
      fs.writeFileSync(logFile, tail, 'utf8');
    }
    const ts = new Date().toISOString();
    fs.appendFileSync(logFile, `[${ts}] ${msg}\n`, 'utf8');
  } catch {
    // Non-fatal
  }
}

function isPidAlive(pid) {
  if (!Number.isInteger(pid) || pid <= 0 || pid === process.pid) return false;
  try {
    process.kill(pid, 0);
    return true;
  } catch {
    return false;
  }
}

function acquireSingleInstance() {
  fs.mkdirSync(guardDir, { recursive: true });
  try {
    if (fs.existsSync(pidFile)) {
      const oldPid = Number(fs.readFileSync(pidFile, 'utf8').trim());
      if (isPidAlive(oldPid)) return false;
    }
  } catch {
    // Ignore stale pid file
  }
  fs.writeFileSync(pidFile, String(process.pid), 'utf8');
  const cleanup = () => {
    try {
      if (fs.existsSync(pidFile) && fs.readFileSync(pidFile, 'utf8').trim() === String(process.pid)) {
        fs.unlinkSync(pidFile);
      }
    } catch {}
  };
  process.on('exit', cleanup);
  process.on('SIGINT', () => { cleanup(); process.exit(0); });
  process.on('SIGTERM', () => { cleanup(); process.exit(0); });
  return true;
}

let lastOkStamp = '';
let lastReportedState = '';
let lastSyncedDesired = Symbol('unset');
let lastEnvLogState = '';

function readRegValues(key) {
  const out = new Map();
  try {
    const raw = execFileSync(REG_EXE, ['query', key], {
      encoding: 'utf8',
      windowsHide: true,
      timeout: 5000,
    });
    for (const line of raw.split(/\r?\n/)) {
      const m = /^\s+(\S+)\s+REG_(?:SZ|EXPAND_SZ|DWORD)\s+(.*)$/.exec(line);
      if (m) out.set(m[1], m[2].trim());
    }
  } catch {
    // Missing key or transient reg error
  }
  return out;
}

function parseLoopbackProxy(inetValues) {
  const rawEnable = inetValues.get('ProxyEnable') || '0';
  const enabled = Number(rawEnable) === 1;
  if (!enabled) return null;
  const server = inetValues.get('ProxyServer') || '';
  if (!server) return null;
  const entries = server.split(';').map(s => s.trim()).filter(Boolean);
  const pick = proto =>
    entries.find(e => e.toLowerCase().startsWith(proto + '='))?.slice(proto.length + 1) ||
    entries.find(e => !e.includes('='));
  const candidate = pick('https') || pick('http');
  if (!candidate) return null;
  const stripped = candidate.replace(/^https?:\/\//i, '').replace(/\/+$/, '');
  const m = /^((?:127\.0\.0\.1|localhost|\[::1\])):([0-9]+)$/i.exec(stripped);
  if (!m) return null;
  const port = Number(m[2]);
  if (!Number.isInteger(port) || port < 1 || port > 65535) return null;
  try {
    const u = new URL('http://' + stripped);
    return { origin: u.origin, host: u.hostname.replace(/^\[|\]$/g, ''), port };
  } catch {
    return null;
  }
}

function probeTcpPort(host, port, timeoutMs = 300) {
  return new Promise(resolve => {
    const sock = net.createConnection({ host, port });
    let done = false;
    const finish = ok => {
      if (done) return;
      done = true;
      sock.destroy();
      resolve(ok);
    };
    sock.setTimeout(timeoutMs);
    sock.once('connect', () => finish(true));
    sock.once('timeout', () => finish(false));
    sock.once('error', () => finish(false));
  });
}

function broadcastEnvChange() {
  const ps = [
    "$sig = '[DllImport(\"user32.dll\", SetLastError=true, CharSet=CharSet.Unicode)] public static extern IntPtr SendMessageTimeoutW(IntPtr hWnd, uint Msg, UIntPtr wParam, string lParam, uint fuFlags, uint uTimeout, out UIntPtr lpdwResult);'",
    '$u32 = Add-Type -MemberDefinition $sig -Name "Win32EnvBroadcast" -Namespace "AgProxy" -PassThru -ErrorAction SilentlyContinue',
    '$r = [UIntPtr]::Zero',
    'if (-not $u32) { $u32 = [AgProxy.Win32EnvBroadcast] }',
    '$null = $u32::SendMessageTimeoutW([IntPtr]0xFFFF, 0x001A, [UIntPtr]::Zero, "Environment", 0x0002, 1000, [ref]$r)',
  ].join('; ');
  try {
    execFileSync(PS_EXE, ['-NoProfile', '-NonInteractive', '-Command', ps], {
      windowsHide: true,
      timeout: 8000,
      stdio: 'ignore',
    });
  } catch {
    // Non-fatal: newly spawned processes still read HKCU\Environment directly on start
  }
}

function setRegSz(name, value) {
  execFileSync(REG_EXE, ['add', ENV_KEY, '/v', name, '/t', 'REG_SZ', '/d', value, '/f'], {
    windowsHide: true,
    timeout: 5000,
    stdio: 'ignore',
  });
}

function delRegVal(name) {
  try {
    execFileSync(REG_EXE, ['delete', ENV_KEY, '/v', name, '/f'], {
      windowsHide: true,
      timeout: 5000,
      stdio: 'ignore',
    });
  } catch {
    // Already absent
  }
}

async function syncWindowsProxyEnv() {
  try {
    const inet = readRegValues(INET_KEY);
    const parsed = parseLoopbackProxy(inet);
    let desiredOrigin = null;
    if (parsed && await probeTcpPort(parsed.host, parsed.port, 300)) {
      desiredOrigin = parsed.origin;
    }

    if (desiredOrigin === lastSyncedDesired) return;

    const envMap = readRegValues(ENV_KEY);
    const curHttp = envMap.get('HTTP_PROXY') || '';
    const curHttps = envMap.get('HTTPS_PROXY') || '';
    const curNoProxy = envMap.get('NO_PROXY') || '';
    const curManaged = envMap.get('ANTIGRAVITY_MANAGED_PROXY') || '';

    if (desiredOrigin) {
      const hasCustomNonLoopback =
        (curHttp && !LOOPBACK_URL_RE.test(curHttp)) ||
        (curHttps && !LOOPBACK_URL_RE.test(curHttps));
      if (hasCustomNonLoopback && !curManaged) {
        if (lastEnvLogState !== 'custom') {
          log('skipped User env proxy sync (custom user proxy already configured)');
          lastEnvLogState = 'custom';
        }
        lastSyncedDesired = desiredOrigin;
        return;
      }
      if (
        curHttp !== desiredOrigin ||
        curHttps !== desiredOrigin ||
        curNoProxy !== MANAGED_NO_PROXY ||
        curManaged !== desiredOrigin
      ) {
        setRegSz('HTTP_PROXY', desiredOrigin);
        setRegSz('HTTPS_PROXY', desiredOrigin);
        setRegSz('NO_PROXY', MANAGED_NO_PROXY);
        setRegSz('ANTIGRAVITY_MANAGED_PROXY', desiredOrigin);
        broadcastEnvChange();
        log(`synced User env proxy -> ${desiredOrigin}`);
      }
      lastEnvLogState = `on:${desiredOrigin}`;
      lastSyncedDesired = desiredOrigin;
    } else {
      if (curManaged) {
        if (curHttp === curManaged) delRegVal('HTTP_PROXY');
        if (curHttps === curManaged) delRegVal('HTTPS_PROXY');
        if (curNoProxy === MANAGED_NO_PROXY) delRegVal('NO_PROXY');
        delRegVal('ANTIGRAVITY_MANAGED_PROXY');
        broadcastEnvChange();
        log(`cleared managed User env proxy (was ${curManaged})`);
      }
      lastEnvLogState = 'off';
      lastSyncedDesired = null;
    }
  } catch (err) {
    const msg = `env proxy sync error: ${err.message}`;
    if (lastEnvLogState !== msg) {
      log(msg);
      lastEnvLogState = msg;
    }
  }
}

function runDeploy(action, extra = []) {
  return execFileSync(process.execPath, [deployScript, action, appDir, ...extra], {
    encoding: 'utf8',
    windowsHide: true,
    timeout: 30000,
    stdio: ['ignore', 'pipe', 'pipe'],
  });
}

function sleep(ms) {
  return new Promise(resolve => setTimeout(resolve, ms));
}

async function checkOnce() {
  if (!fs.existsSync(asarFile) || !fs.existsSync(deployScript)) return;
  const st = fs.statSync(asarFile);
  const stamp = `${Math.trunc(st.mtimeMs)}:${st.size}`;
  if (stamp === lastOkStamp) return;

  let info;
  try {
    const out = runDeploy('check', ['--json']).trim().split(/\r?\n/).pop();
    info = JSON.parse(out);
  } catch (err) {
    const msg = `check failed: ${err.message}`;
    if (lastReportedState !== msg) {
      log(msg);
      lastReportedState = msg;
    }
    return;
  }

  if (info.installed) {
    lastOkStamp = stamp;
    const msg = `verified ok (v${info.version}, hash=${info.asarHash})`;
    if (lastReportedState !== msg) {
      log(msg);
      lastReportedState = msg;
    }
    return;
  }

  if (!info.compatible) {
    lastOkStamp = stamp;
    const msg = `incompatible version v${info.version} (anchors changed; manual update needed)`;
    if (lastReportedState !== msg) {
      log(msg);
      lastReportedState = msg;
    }
    return;
  }

  if (info.running) {
    const msg = `patch pending for v${info.version} (waiting for Antigravity to close)`;
    if (lastReportedState !== msg) {
      log(msg);
      lastReportedState = msg;
    }
    return;
  }

  // Antigravity is closed and unpatched -> wait briefly for any updater to settle, then heal.
  await sleep(2500);
  try {
    runDeploy('apply', ['--quiet']);
    const afterOut = runDeploy('check', ['--json']).trim().split(/\r?\n/).pop();
    const after = JSON.parse(afterOut);
    if (after.installed) {
      const st2 = fs.statSync(asarFile);
      lastOkStamp = `${Math.trunc(st2.mtimeMs)}:${st2.size}`;
      const msg = `auto-healed Antigravity v${after.version} (hash=${after.asarHash})`;
      log(msg);
      lastReportedState = msg;
    }
  } catch (err) {
    const msg = `auto-heal retry pending: ${err.message}`;
    if (lastReportedState !== msg) {
      log(msg);
      lastReportedState = msg;
    }
  }
}

async function main() {
  if (!acquireSingleInstance()) process.exit(0);
  log(`watcher started (pid=${process.pid}, appDir=${appDir}, interval=${intervalMs}ms)`);
  if (args.includes('--once')) {
    await syncWindowsProxyEnv();
    await checkOnce();
    return;
  }
  while (true) {
    try {
      await syncWindowsProxyEnv();
      await checkOnce();
    } catch (err) {
      log(`loop error: ${err.message}`);
    }
    await sleep(intervalMs);
  }
}

main();
