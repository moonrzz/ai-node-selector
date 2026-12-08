// Embedded at the start of the desktop app's local language-server launch.
async function applyWindowsSystemProxy(env, options, session) {
    if (process.platform !== 'win32' || options?.wsl) return;
    try {
        const route = await session.defaultSession.resolveProxy('https://daily-cloudcode-pa.googleapis.com/');
        const first = String(route || '').split(';', 1)[0].trim();
        const match = /^PROXY\s+((?:127\.0\.0\.1|localhost|\[::1\]):[0-9]+)$/i.exec(first);
        if (!match) return;
        const proxy = new URL('http://' + match[1]).origin;
        const loopbackRe = /^https?:\/\/(?:127\.0\.0\.1|localhost|\[::1\]):[0-9]+\/?$/i;
        const curHttps = env.HTTPS_PROXY || env.https_proxy || '';
        if (!curHttps || loopbackRe.test(curHttps)) {
            env.HTTPS_PROXY = proxy;
            if (env.https_proxy && loopbackRe.test(env.https_proxy)) delete env.https_proxy;
        }
        const curHttp = env.HTTP_PROXY || env.http_proxy || '';
        if (!curHttp || loopbackRe.test(curHttp)) {
            env.HTTP_PROXY = proxy;
            if (env.http_proxy && loopbackRe.test(env.http_proxy)) delete env.http_proxy;
        }
        const rawNoProxy = env.NO_PROXY || env.no_proxy || '';
        const items = rawNoProxy.split(',').map(s => s.trim()).filter(Boolean);
        for (const req of ['localhost', '127.0.0.1', '::1', '[::1]']) {
            if (!items.includes(req)) items.push(req);
        }
        env.NO_PROXY = items.join(',');
    } catch {
        // Keep the client's existing network behavior if Windows has no usable proxy.
    }
}

function patchLanguageServer(content) {
    const mergeEnvMatches = [...content.matchAll(/const\s+env\s*=\s*\{\s*\.\.\.process\.env\s*,\s*\.\.\.loginShellEnv\s*\}\s*;/g)];
    if (mergeEnvMatches.length !== 1) {
        throw new Error('Antigravity language-server startup has changed (env merge); review the local proxy integration.');
    }
    const mergeEnvMatch = mergeEnvMatches[0];
    const beforeMerge = content.slice(0, mergeEnvMatch.index);
    const startMatches = [...beforeMerge.matchAll(/async\s+function\s+startLanguageServer\b/g)];
    if (!startMatches.length) {
        throw new Error('Antigravity language-server startup has changed (startLanguageServer); review the local proxy integration.');
    }
    const fnIdx = startMatches[startMatches.length - 1].index;
    const between = content.slice(fnIdx, mergeEnvMatch.index);
    if (!/\bloginShellEnv\b/.test(between)) {
        throw new Error('Antigravity language-server startup has changed (loginShellEnv); review the local proxy integration.');
    }
    const promiseMatches = [...between.matchAll(/return\s+new\s+Promise\s*\(\s*\(\s*resolve\s*,\s*reject\s*\)\s*=>\s*\{/g)];
    if (!promiseMatches.length) {
        throw new Error('Antigravity language-server startup has changed (Promise boundary); review the local proxy integration.');
    }
    const insertAt = fnIdx + promiseMatches[promiseMatches.length - 1].index;
    const injection = [
        'const serverEnvironment = { ...process.env, ...loginShellEnv };',
        '    await (' + applyWindowsSystemProxy.toString() + ')(serverEnvironment, options, electron_1.session);',
        '    ',
    ].join('\n');
    return (
        content.slice(0, insertAt) +
        injection +
        content.slice(insertAt, mergeEnvMatch.index) +
        'const env = serverEnvironment;' +
        content.slice(mergeEnvMatch.index + mergeEnvMatch[0].length)
    );
}

module.exports = { patchLanguageServer };
