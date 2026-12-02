// MC Helper — Firefox extension background script.
//
// Asks the local MC Helper program (127.0.0.1:7878) for internet requests to make,
// makes them with fetch() — so they go through the browser's VPN — and sends the
// answers back. Uses no extension-only APIs, so the same file also runs under Node
// for testing.

const SERVER = 'http://127.0.0.1:7878';
// How many downloads run at once. MC Helper sends its "parallel downloads" setting with
// every reply; tests can pin it with globalThis.MC_HELPER_WORKERS.
const FIXED_PARALLEL = typeof globalThis.MC_HELPER_WORKERS === 'number' ? globalThis.MC_HELPER_WORKERS : null;
let parallel = FIXED_PARALLEL || 16;
let active = 0;

// Only these sites can be fetched on the local program's behalf.
const ALLOWED_HOSTS = [
  'login.live.com',
  'user.auth.xboxlive.com',
  'xsts.auth.xboxlive.com',
  'api.minecraftservices.com',
  'piston-meta.mojang.com',
  'piston-data.mojang.com',
  'launchermeta.mojang.com',
  'launcher.mojang.com',
  'libraries.minecraft.net',
  'resources.download.minecraft.net',
  'meta.fabricmc.net',
  'maven.fabricmc.net',
  'api.modrinth.com',
  'cdn.modrinth.com',
  'maven.neoforged.net',
  'maven.minecraftforge.net',
  'files.minecraftforge.net',
  'repo1.maven.org',
  // Modrinth modpacks may download from these (Modrinth's own allow-list).
  'github.com',
  'objects.githubusercontent.com',
  'release-assets.githubusercontent.com',
  'raw.githubusercontent.com',
  'gitlab.com',
  // The game's own Mojang requests: joining servers, skins and capes.
  'sessionserver.mojang.com',
  'textures.minecraft.net',
  // CurseForge modpack imports (www.curseforge.com redirects to its file servers).
  'www.curseforge.com',
  'mediafilez.forgecdn.net',
  'edge.forgecdn.net',
  // CurseForge file names when the website's bot check turns the VPN away.
  'api.cfwidget.com',
  // Updating MC Helper from its GitHub repository.
  'api.github.com',
  'codeload.github.com',
];

// Headers fetch() won't let us set (or that we shouldn't forward).
const SKIP_HEADERS = new Set([
  'user-agent', 'host', 'content-length', 'connection', 'accept-encoding',
  'origin', 'referer', 'cookie',
]);

const LOCAL = { 'X-MC-Helper': '1' };
// How often to tell MC Helper how many bytes of a download have arrived.
const PROGRESS_MS = typeof globalThis.MC_HELPER_PROGRESS_MS === 'number' ? globalThis.MC_HELPER_PROGRESS_MS : 500;

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function decodeBase64(b64) {
  const bin = atob(b64);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}

async function report(path, body, headers = {}) {
  await fetch(SERVER + path, { method: 'POST', headers: { ...LOCAL, ...headers }, body, cache: 'no-store' });
}

// Read a response as it streams in, reporting bytes received so the progress bar moves
// even in the middle of one large file.
async function readWithProgress(res, jobId) {
  if (!res.body || !res.body.getReader) return res.arrayBuffer();
  const reader = res.body.getReader();
  const chunks = [];
  let received = 0;
  let last = Date.now();
  let unwanted = false;  // MC Helper said Stop: cancel the download instead of finishing it
  for (;;) {
    if (unwanted) {
      try { await reader.cancel(); } catch (_) { /* already closed */ }
      throw new Error('Stopped');
    }
    const { done, value } = await reader.read();
    if (done) break;
    chunks.push(value);
    received += value.length;
    if (Date.now() - last >= PROGRESS_MS) {
      last = Date.now();
      fetch(SERVER + '/relay/progress/' + jobId, {
        method: 'POST', headers: { ...LOCAL, 'X-Relay-Received': String(received) }, cache: 'no-store',
      }).then((r) => { if (r.status === 410) unwanted = true; }).catch(() => {});
    }
  }
  const out = new Uint8Array(received);
  let offset = 0;
  for (const c of chunks) { out.set(c, offset); offset += c.length; }
  return out;
}

async function handle(job) {
  try {
    const url = new URL(job.url);
    if (url.protocol !== 'https:' || !ALLOWED_HOSTS.includes(url.hostname)) {
      throw new Error('host not allowed: ' + url.hostname);
    }
    const headers = {};
    for (const [k, v] of Object.entries(job.headers || {})) {
      if (!SKIP_HEADERS.has(k.toLowerCase())) headers[k] = v;
    }
    const res = await fetch(job.url, {
      method: job.method,
      headers,
      body: job.body_b64 != null ? decodeBase64(job.body_b64) : undefined,
      credentials: 'omit',
      redirect: 'follow',
      cache: 'no-store',
    });
    const body = await readWithProgress(res, job.id);
    const resHeaders = {};
    res.headers.forEach((v, k) => { resHeaders[k] = v; });
    resHeaders['x-final-url'] = res.url;  // where redirects ended up (e.g. a CurseForge file name)
    await report('/relay/result/' + job.id, body, {
      'X-Relay-Status': String(res.status),
      'X-Relay-Headers': JSON.stringify(resHeaders),
    });
  } catch (e) {
    try { await report('/relay/error/' + job.id, String((e && e.message) || e)); } catch (_) { /* server gone */ }
  }
}

// One connection waits for work and collects several jobs at once. (Firefox allows only 6
// connections to one address, so one waiting connection per download would leave none
// free for sending finished files back.) The downloads themselves run side by side.
async function poller() {
  for (;;) {
    const free = parallel - active;
    if (free <= 0) { await sleep(50); continue; }
    let res;
    try {
      res = await fetch(SERVER + '/relay/next?max=' + free, { headers: LOCAL, cache: 'no-store' });
    } catch (_) {
      await sleep(2000); // MC Helper not running yet
      continue;
    }
    const p = Number(res.headers.get('X-Relay-Parallel'));
    if (!FIXED_PARALLEL && p >= 1 && p <= 32) parallel = p;
    if (res.status === 204) continue;
    if (!res.ok) { await sleep(2000); continue; }
    let data;
    try { data = await res.json(); } catch (_) { continue; }
    for (const job of data.jobs || []) {
      active++;
      handle(job).finally(() => { active--; });
    }
  }
}

// Heartbeat: tells MC Helper Firefox is still here even while every worker is busy
// with a long download.
async function heartbeat() {
  for (;;) {
    try { await fetch(SERVER + '/relay/ping', { method: 'POST', headers: LOCAL, cache: 'no-store' }); } catch (_) {}
    await sleep(10000);
  }
}

// Firefox adds "Origin: moz-extension://…" to POSTs this extension makes. Microsoft's
// token endpoint then treats the sign-in as a browser app and refuses it ("Cross-origin
// token redemption is permitted only for the 'Single-Page Application' client-type").
// Remove Origin from our own requests only, so they look like a desktop app's.
function stripOrigin(details) {
  const ours = browser.runtime.getURL('');
  if (!String(details.originUrl || details.documentUrl || '').startsWith(ours)) return {};
  return { requestHeaders: details.requestHeaders.filter((h) => h.name.toLowerCase() !== 'origin') };
}

if (typeof browser !== 'undefined' && browser.webRequest) {
  browser.webRequest.onBeforeSendHeaders.addListener(
    stripOrigin,
    { urls: ALLOWED_HOSTS.map((h) => `https://${h}/*`) },
    ['blocking', 'requestHeaders'],
  );
}

heartbeat();
poller();
