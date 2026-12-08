// Offline Windows x64 deployment utility (version-agnostic v2). No external npm dependencies.
'use strict';
const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');
const vm = require('node:vm');
const { execFileSync } = require('node:child_process');
const { readAsarLayout, patchAsarArchive } = require('./lib/asar');
const { patchLanguageServer } = require('./lib/windows_system_proxy');

const modulePath = 'dist/languageServer.js';
const patchMarker = 'applyWindowsSystemProxy';
const digest = buffer => crypto.createHash('sha256').update(buffer).digest('hex');
const hashFile = file => digest(fs.readFileSync(file));

function isAntigravityRunning(root) {
    const command = [
        "$ErrorActionPreference='Stop'",
        "$wanted=@((Join-Path $env:AG_DEPLOY_ROOT 'Antigravity.exe'),(Join-Path $env:AG_DEPLOY_ROOT 'resources\\bin\\language_server.exe'))",
        "$running=Get-CimInstance Win32_Process -Filter \"Name='Antigravity.exe' OR Name='language_server.exe' OR Name='Antigravity-x64.exe'\"",
        "if ($running | Where-Object { $_.Name -eq 'Antigravity-x64.exe' -or -not $_.ExecutablePath -or $wanted -contains $_.ExecutablePath }) {exit 20}"
    ].join('\n');
    const powershell = path.join(process.env.SystemRoot, 'System32', 'WindowsPowerShell', 'v1.0', 'powershell.exe');
    try {
        execFileSync(powershell, ['-NoProfile', '-NonInteractive', '-Command', command], {
            env: { ...process.env, AG_DEPLOY_ROOT: root }, windowsHide: true, timeout: 20000
        });
        return false;
    } catch (error) {
        if (error.status === 20) return true;
        throw error;
    }
}

function requireClosed(root) {
    if (isAntigravityRunning(root)) {
        throw Error('请在托盘中完全退出目标 Antigravity（或等待更新器完成），再运行此命令。');
    }
}

function verifyCandidate(before, after, expectedModuleHash) {
    if (before.size !== after.size) throw Error('资源文件数量不一致。');
    for (const [name, old] of before) {
        const current = after.get(name);
        if (!current || old.unpacked !== current.unpacked || old.link !== current.link) {
            throw Error('资源清单不一致：' + name);
        }
        if (name === modulePath) {
            if (digest(current.body) !== expectedModuleHash) throw Error('补丁结果哈希校验失败。');
            const code = current.body.toString('utf8');
            if (!code.includes(patchMarker)) throw Error('补丁标记缺失。');
            new vm.Script(code, { filename: name });
        } else if (old.size !== current.size || (old.body && !old.body.equals(current.body))) {
            throw Error('其他资源发生变化：' + name);
        }
    }
}

function pruneOldBackups(resources, keep = 3) {
    try {
        const baks = fs.readdirSync(resources)
            .filter(n => n.startsWith('ag-system-proxy-') && n.endsWith('.bak'))
            .map(n => {
                const full = path.join(resources, n);
                return { full, mtime: fs.statSync(full).mtimeMs };
            })
            .sort((a, b) => b.mtime - a.mtime);
        for (const item of baks.slice(keep)) {
            fs.unlinkSync(item.full);
        }
    } catch {
        // Non-fatal cleanup
    }
}

function main() {
    const rawArgs = process.argv.slice(2);
    const quiet = rawArgs.includes('--quiet');
    const jsonOut = rawArgs.includes('--json');
    const positional = rawArgs.filter(a => !a.startsWith('--'));
    const [action = 'check', directory, ...extra] = positional;
    if (!['check', 'apply', 'restore'].includes(action) || extra.length) {
        throw Error('用法：node deploy.cjs check|apply|restore [Antigravity安装目录] [--quiet] [--json]');
    }
    if (process.platform !== 'win32' || process.arch !== 'x64') throw Error('此包已验证的平台为 Windows x64。');
    const defaultRoot = path.join(process.env.LOCALAPPDATA, 'Programs', 'antigravity');
    const root = fs.realpathSync(directory || defaultRoot);
    const resources = path.join(root, 'resources');
    const live = path.join(resources, 'app.asar');
    if (!fs.existsSync(path.join(root, 'Antigravity.exe')) || !fs.existsSync(live)) {
        throw Error('未找到 Antigravity 桌面版。');
    }

    const initialHash = hashFile(live);
    const files = readAsarLayout(live).files;
    if (hashFile(live) !== initialHash) throw Error('读取时客户端资源已改变，请重新检查。');
    const pkg = JSON.parse(files.get('package.json').body.toString('utf8'));
    const moduleEntry = files.get(modulePath);
    if (pkg.name !== 'antigravity' || !moduleEntry?.body) {
        throw Error('目标不是有效的 Antigravity App 安装目录，已停止。');
    }

    const sourceText = moduleEntry.body.toString('utf8');
    const installed = sourceText.includes(patchMarker);
    let compatible = installed;
    let previewPatchedHash = null;
    if (!installed) {
        try {
            const patchedCode = patchLanguageServer(sourceText);
            new vm.Script(patchedCode, { filename: modulePath });
            previewPatchedHash = digest(Buffer.from(patchedCode, 'utf8'));
            compatible = true;
        } catch {
            compatible = false;
        }
    }

    if (jsonOut) {
        console.log(JSON.stringify({
            target: root,
            version: pkg.version,
            installed,
            compatible,
            asarHash: initialHash.slice(0, 12),
            running: isAntigravityRunning(root),
        }));
    } else if (!quiet) {
        console.log(
            'Target:', root,
            '| Version:', pkg.version,
            '| Proxy patch:', installed ? 'installed' : (compatible ? 'absent (compatible)' : 'absent (INCOMPATIBLE)')
        );
    }

    if (action === 'check') return;
    if (action === 'apply' && installed) return;
    if (action === 'restore' && !installed) return;
    if (action === 'apply' && !compatible) {
        throw Error(`Antigravity ${pkg.version} 的 languageServer.js 锚点已变化，需要更新补丁规则。`);
    }

    requireClosed(root);
    const stage = fs.mkdtempSync(path.join(resources, '.ag-system-proxy-'));
    const candidate = path.join(stage, 'candidate.asar');
    try {
        let expected;
        if (action === 'apply') {
            patchAsarArchive(live, candidate, new Map([[modulePath, patchLanguageServer]]));
            verifyCandidate(files, readAsarLayout(candidate).files, previewPatchedHash);
            expected = hashFile(candidate);
            const backup = path.join(resources, `ag-system-proxy-${expected}-${initialHash}.bak`);
            if (!fs.existsSync(backup)) fs.copyFileSync(live, backup, fs.constants.COPYFILE_EXCL);
            if (hashFile(backup) !== initialHash) throw Error('备份校验失败。');
            if (!quiet && !jsonOut) console.log('Backup:', backup);
            pruneOldBackups(resources, 3);
        } else {
            const prefix = 'ag-system-proxy-' + initialHash + '-';
            const matches = fs.readdirSync(resources).filter(
                n => n.startsWith(prefix) && /^[a-f0-9]{64}\.bak$/.test(n.slice(prefix.length))
            );
            if (matches.length !== 1) throw Error('未找到与当前资源精确配对的唯一备份，已停止。');
            const name = matches[0];
            expected = name.slice(prefix.length, -4);
            fs.copyFileSync(path.join(resources, name), candidate);
            if (hashFile(candidate) !== expected) throw Error('回滚备份校验失败。');
        }
        requireClosed(root);
        if (hashFile(live) !== initialHash) throw Error('操作期间客户端资源已改变，请重新检查。');
        fs.renameSync(candidate, live);
        if (hashFile(live) !== expected) throw Error('最终资源校验失败，请保留现场。');
        if (!quiet && !jsonOut) console.log(action === 'apply' ? 'Applied and verified.' : 'Restored and verified.');
    } finally {
        if (fs.existsSync(candidate)) fs.unlinkSync(candidate);
        fs.rmdirSync(stage);
    }
}

try { main(); } catch (error) { console.error(error.message); process.exitCode = 1; }
