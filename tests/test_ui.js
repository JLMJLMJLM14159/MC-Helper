// UI test: serves the real page from the real server, stubs /api/* with Playwright routes.
// Run: node tests/test_ui.js
const { chromium } = require('playwright');
const { spawn } = require('child_process');
const path = require('path');
const assert = require('assert');

const ROOT = path.resolve(__dirname, '..');
const URL = 'http://127.0.0.1:7878/';

function state(over = {}) {
  return {
    extension_connected: true, busy: false, status: '', progress: null,
    error: null, account: { username: 'Steve' }, signing_in: false,
    pack: { folder: 'survival', name: 'Survival+', mc_version: '1.21.1', loader: 'fabric', loader_version: '0.16.9' }, ...over,
  };
}

const MODS = {
  mods: [
    { file: 'sodium-1.jar', title: 'Sodium', version_number: '0.6.0', project_id: 'AANobbMI', icon_url: null,
      update: { version_number: '0.6.1', filename: 'sodium-2.jar' } },
    { file: 'handmade.jar', title: 'handmade.jar', version_number: null, project_id: null, icon_url: null, update: null },
  ],
};

async function waitForServer() {
  for (let i = 0; i < 50; i++) {
    try { const r = await fetch(URL); if (r.ok) return; } catch (_) {}
    await new Promise((r) => setTimeout(r, 200));
  }
  throw new Error('server did not start');
}

let PACKS = null;
let BROWSES = [];
const EXTRA_INSTALLED = [];
let OTHER_INSTALLED = {};  // kind -> items (resource packs, shaders, data packs)
let ELSEWHERE_MAKING = { active: false, error: null };
let SHADER = { installed: true, mod: 'iris' };
let WORLDGEN = false;
let SLOW_INSTALLED = 0;
let WARNINGS = [];
let MODPACK_INFO = { linked: false };
let QUERIES = [];
const PROJECT = { id: 'P1', title: 'Iris Shaders', description: 'shaders', body: '# Big heading\n\nSome **bold** text. <script>window.__xss = 1</script>',
  project_type: 'mod', downloads: 41234567, followers: 9000, updated: '2026-11-20T00:00:00Z', icon_url: null, gallery: [],
  categories: ['decoration'], loaders: ['fabric', 'neoforge'], game_versions: ['1.20.1', '1.21.1'], source_url: 'https://github.com/x',
  issues_url: null, wiki_url: null, discord_url: null, license: { id: 'LGPL-3.0' }, members: [{ username: 'coderbot', role: 'Owner' }] };
const VERSIONS = { items: [
  { id: 'v2', name: 'Iris 1.8.1', version_number: '1.8.1', version_type: 'release', game_versions: ['1.21.1'], loaders: ['fabric'], date_published: '2026-11-20T00:00:00Z', downloads: 1000, changelog: 'Fixed **stuff**', filename: 'iris-1.8.1.jar', dependencies: [] },
  { id: 'v1', name: 'Iris 1.8.0 beta', version_number: '1.8.0-beta', version_type: 'beta', game_versions: ['1.21.1'], loaders: ['fabric'], date_published: '2026-11-01T00:00:00Z', downloads: 500, changelog: 'Beta', filename: 'iris-1.8.0.jar', dependencies: [] },
  { id: 'v0', name: 'Oculus 1.6', version_number: '1.6', version_type: 'release', game_versions: ['1.20.1'], loaders: ['forge'], date_published: '2026-10-01T00:00:00Z', downloads: 50, changelog: '', filename: 'oculus.jar', dependencies: [] }],
  total: 3, page: 1, pages: 1 };
const LOG_LINES = [
  { seq: 1, time: 1764500000, source: 'helper', level: 'info', text: 'Started: Installing Sodium' },
  { seq: 2, time: 1764500001, source: 'game', level: 'info', text: '[Render thread/INFO]: Setting user: Steve' },
  { seq: 3, time: 1764500002, source: 'helper', level: 'error', text: 'Failed: Modrinth answered HTTP 500' },
];
const VANILLA = { folder: 'plain', name: 'Plain', mc_version: '1.21.1', loader: 'vanilla', loader_version: '1.21.1' };
function packsBody() {
  return PACKS || { selected: 'survival', packs: [
    { folder: 'survival', name: 'Survival+', mc_version: '1.21.1', loader: 'fabric' },
    { folder: 'old', name: 'Old Forge', mc_version: '1.12.2', loader: 'forge', last_played: '2026-11-30T20:00:00', has_icon: true }] };
}

async function withPage(apiState, fn, viewport) {
  BROWSES = [];
  QUERIES = [];
  const browser = await chromium.launch();
  const page = await browser.newPage(viewport ? { viewport } : {});
  const posts = [];
  let current = apiState;
  await page.route('**/api/**', async (route) => {
    const req = route.request();
    const u = new globalThis.URL(req.url());
    const hdr = req.headers()['x-mc-helper'];
    if (hdr !== '1') return route.fulfill({ status: 403, body: 'forbidden' });
    if (req.method() === 'POST') posts.push({ path: u.pathname, body: req.postDataJSON() });
    const json = (o) => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(o) });
    if (u.pathname === '/api/state') return json(current);
    if (u.pathname === '/api/packs' && req.method() === 'GET') return json(packsBody());
    if (u.pathname === '/api/versions') return json({ versions: ['26.3', '1.21.1', '1.12.2'] });
    if (u.pathname === '/api/loaders') return json({ loaders: u.searchParams.get('mc') === '1.12.2'
      ? { fabric: null, neoforge: null, forge: '14.23.5.2859', vanilla: '1.12.2' } : { fabric: '0.16.9', neoforge: '21.1.268', forge: '52.0.1', vanilla: '1.21.1' } });
    if (u.pathname === '/api/packs' && req.method() === 'POST') return json({ pack: { folder: 'new', name: 'New' } });
    if (u.pathname === '/api/packs/delete') return route.fulfill({ status: 400, contentType: 'application/json', body: JSON.stringify({ error: 'Close Minecraft before deleting a modpack' }) });
    QUERIES.push({ path: u.pathname, ...Object.fromEntries(u.searchParams) });
    if (u.pathname === '/api/project') return json(PROJECT);
    if (u.pathname === '/api/settings') return json({ parallel: 6 });
    if (u.pathname === '/api/categories') return json({ categories: [{ name: 'optimization', header: 'categories' }, { name: 'adventure', header: 'categories' }] });
    if (u.pathname === '/api/accounts') return json({ accounts: [{ email: 'steve@example.com', username: 'Steve', current: true }, { email: 'alex@example.com', username: 'Alex', current: false }] });
    if (u.pathname === '/api/accounts/use') return json(req.postDataJSON().email === 'alex@example.com' ? { needs_sign_in: true } : { ok: true, username: 'Steve' });
    if (u.pathname === '/api/mod-sets') return json({ sets: ['Performance', 'Shaders'], active: null });
    if (u.pathname === '/api/mod-sets/apply') return json({ sets: ['Performance', 'Shaders'], active: 'Shaders', changed: 1 });
    if (u.pathname === '/api/bulk') return json({ done: 2, skipped: [] });
    if (u.pathname === '/api/downloads') return json({ today: 52428800, week: 1073741824, month: 2147483648, days: [] });
    if (u.pathname === '/api/elsewhere') return json({ making: ELSEWHERE_MAKING, exists: true, title: 'Game files for Survival+', about: 'Minecraft 1.21.1 with Fabric 0.16.9: the game, its libraries…', count: 4123, size: 734003200,
      command: 'curl.exe --parallel --parallel-max 8 --create-dirs --fail --retry 3 -K mc-download.txt', command_other: 'curl --parallel …',
      ready: 0, missing: ['abc'], missing_count: 4123, inbox: 'C:/mc-helper/inbox', list_dir: 'C:/mc-helper/download-elsewhere' });
    if (u.pathname === '/api/elsewhere/list') return json({ text: 'url = "https://x"\noutput = "files/abc"\n' });
    if (u.pathname === '/api/elsewhere/import') return json({ added: 4123, already: 0, status: { exists: true, count: 4123, ready: 4123, missing: [], missing_count: 0 } });
    if (u.pathname === '/api/modpack-info') return json(MODPACK_INFO);
    if (u.pathname === '/api/modpack-versions') return json({ items: [
      { id: 'fo-2', name: 'FO 2.0', version_number: '2.0', version_type: 'release', game_versions: ['1.21.1'], loaders: ['fabric'], date_published: '2026-11-29T00:00:00Z' },
      { id: 'fo-1', name: 'FO 1.0', version_number: '1.0', version_type: 'release', game_versions: ['1.21.1'], loaders: ['fabric'], date_published: '2026-11-01T00:00:00Z' }] });
    if (u.pathname === '/api/versions-of') return json(VERSIONS);
    if (u.pathname === '/api/dependencies') return json({ items: [{ id: 'sodium', title: 'Sodium', type: 'required', icon_url: null }] });
    if (u.pathname === '/api/included') return json({ items: [] });
    if (u.pathname === '/api/pins') return json({ pins: {} });
    if (u.pathname === '/api/warnings') return json({ warnings: WARNINGS });
    if (u.pathname === '/api/crash') return json({ crash: null, text: '---- Minecraft Crash Report ----\nDescription: boom' });
    if (u.pathname === '/api/pack-info' && req.method() === 'GET') return json({ settings: { memory: null, jvm_args: '', width: null, height: null }, notes: '', stats: { play_seconds: 11520, last_played: '2026-11-29T20:00:00' }, has_icon: false });
    if (u.pathname === '/api/pack-icon' && req.method() === 'GET') return json({ png_b64: u.searchParams.get('folder') === 'old' ? 'iVBORw0KGgo=' : null });
    if (u.pathname === '/api/worlds') return json({ worlds: [{ folder: 'New World', name: 'My Survival', size: 52428800, last_played: '2026-11-29T20:00:00' }], backups: [{ file: 'New World-20261128-100000.zip', world: 'New World', size: 1048576, created: '2026-11-28T10:00:00' }] });
    if (u.pathname === '/api/screenshots') return json({ shots: [{ file: '2026-11-29_20.00.00.png', size: 100, taken: '2026-11-29T20:00:00' }] });
    if (u.pathname === '/api/screenshot') return json({ png_b64: 'iVBORw0KGgo=' });
    if (u.pathname === '/api/servers' && req.method() === 'GET') return json({ servers: [{ index: 0, name: 'Hypixel', ip: 'mc.hypixel.net' }] });
    if (u.pathname === '/api/skin' && req.method() === 'GET') return json({ name: 'Steve', skin_url: null, variant: 'classic', capes: [
      { id: 'c1', alias: 'Migrator', active: true, url: 'https://textures.minecraft.net/texture/mig' },
      { id: 'c2', alias: 'Vanilla', active: false, url: 'https://textures.minecraft.net/texture/van' }] });
    if (u.pathname === '/api/cape') return json({ name: 'Steve', skin_url: null, variant: 'classic', capes: [
      { id: 'c1', alias: 'Migrator', active: false, url: 'https://textures.minecraft.net/texture/mig' },
      { id: 'c2', alias: 'Vanilla', active: true, url: 'https://textures.minecraft.net/texture/van' }] });
    if (u.pathname === '/api/export-modpack') return json({ path: '/x/exports/survival.mrpack', file: 'survival.mrpack' });
    if (u.pathname === '/api/log') {
      return json({ lines: u.searchParams.get('after') === '0' ? LOG_LINES : [] });
    }
    if (u.pathname === '/api/installed' && u.searchParams.get('local') === '1') {
      return json({ items: u.searchParams.get('kind') === 'mod'
        ? [{ file: 'sodium-fabric-0.6.0.jar', title: 'sodium-fabric-0.6.0.jar', project_id: null, update: null, pending: true }]
        : (OTHER_INSTALLED[u.searchParams.get('kind')] || []).map((m) => ({ ...m, update: null })) });
    }
    if (u.pathname === '/api/installed') {
      if (SLOW_INSTALLED) await new Promise((r) => setTimeout(r, SLOW_INSTALLED));
      BROWSES.push({ installed: u.searchParams.get('kind') });
      return json({ items: u.searchParams.get('kind') === 'mod' ? MODS.mods.concat(EXTRA_INSTALLED) : (OTHER_INSTALLED[u.searchParams.get('kind')] || []) });
    }
    if (u.pathname === '/api/browse') {
      BROWSES.push(Object.fromEntries(u.searchParams));
      return json({ hits: [{ project_id: 'P1', title: 'Iris Shaders', description: 'shaders', icon_url: null,
        downloads: 41234567, follows: 1, installed: EXTRA_INSTALLED.length > 0, worldgen: WORLDGEN }], total: 600, page: Number(u.searchParams.get('page') || 1), pages: 30 });
    }
    if (u.pathname === '/api/remove') { EXTRA_INSTALLED.length = 0; return json({ ok: true }); }
    if (u.pathname === '/api/shader-support') return json(SHADER);
    if (u.pathname === '/api/login') return json({ auth_url: 'https://login.live.com/oauth20_authorize.srf?x=1' });
    if (['/api/install', '/api/install-shader-mod', '/api/install-modpack'].includes(u.pathname)) return json({ started: true });
    return json({ ok: true });
  });
  await page.addInitScript(() => {
    window.__opened = []; window.open = (u) => { window.__opened.push(u); return null; };
    window.__confirms = []; window.confirm = (m) => { window.__confirms.push(m); return true; };
    window.__copied = []; Object.defineProperty(navigator, 'clipboard', { value: { writeText: async (t) => { window.__copied.push(t); } } });
  });
  await page.goto(URL);
  try {
    await fn(page, posts, (s) => { current = s; });
  } finally {
    await browser.close();
  }
}

const tests = {
  async 'shows banner when extension is not connected'() {
    await withPage(state({ extension_connected: false }), async (page, posts, setState) => {
      await page.getByText('extension not connected', { exact: false }).waitFor({ timeout: 3000 });
      await page.locator('#no-ext').getByText('Direct connection').waitFor({ timeout: 2000 });
      await page.waitForTimeout(1200);
      assert.ok(!posts.some((p) => p.path === '/api/settings' && 'direct' in p.body), 'never switched on for you');
      await page.getByLabel(/Direct connection/).check();
      await page.waitForTimeout(300);
      assert.ok(posts.some((p) => p.path === '/api/settings' && p.body.direct === true));
      setState(state({ extension_connected: true, direct: true }));
      await page.getByText('Direct connection is on:').waitFor({ timeout: 3000 });
      assert.ok(await page.locator('#no-ext').isHidden());
    });
  },
  async 'shows signed-in name and version'() {
    await withPage(state(), async (page) => {
      await page.getByText('Steve').waitFor({ timeout: 3000 });
      await page.getByText('Survival+').first().waitFor({ timeout: 3000 });
    });
  },
  async 'lists mods with an Update button each, and unknown mod'() {
    await withPage(state(), async (page, posts) => {
      await page.getByText('Sodium').waitFor({ timeout: 5000 });
      const up = page.locator('#mods li', { hasText: 'Sodium' }).getByRole('button', { name: '⬆ Update' });
      await up.waitFor({ timeout: 3000 });
      await page.getByText('handmade.jar').waitFor({ timeout: 3000 });
      await up.click();
      await page.waitForTimeout(300);
      const body = posts.find((p) => p.path === '/api/update-all').body;
      assert.deepStrictEqual(body.files, ['sodium-1.jar'], 'only this mod');
      assert.strictEqual(body.title, 'Sodium');
    });
  },
  async 'play posts with header'() {
    await withPage(state(), async (page, posts) => {
      await page.getByRole('button', { name: /Play/ }).click();
      await page.waitForTimeout(300);
      assert.ok(posts.some((p) => p.path === '/api/play'), 'no /api/play post');
    });
  },
  async 'play disabled while busy and shows progress'() {
    await withPage(state({ busy: true, status: 'Downloading 4000 files through Firefox…', progress: 0.42 }), async (page) => {
      await page.getByText('Downloading 4000 files').waitFor({ timeout: 3000 });
      assert.ok(await page.getByRole('button', { name: '■ Stop' }).isEnabled(), 'Play turns into an enabled Stop');
      await page.getByText('42.0%').waitFor({ timeout: 3000 });
    });
  },
  async 'sign in opens microsoft page in a new tab'() {
    await withPage(state({ account: null }), async (page, posts) => {
      await page.getByRole('button', { name: 'Use a different email…' }).click();  // (saved accounts are listed first)
      await page.getByPlaceholder('Microsoft account email').fill('me@example.com');
      await page.getByRole('button', { name: 'Sign in' }).click();
      await page.waitForFunction(() => window.__opened.some((u) => String(u).startsWith('https://login.live.com/')), null, { timeout: 3000 });
      await page.getByPlaceholder(/Paste/).waitFor({ timeout: 3000 }).catch(() => {});
      assert.deepStrictEqual(posts.find((p) => p.path === '/api/login').body, { email: 'me@example.com' });
    });
  },
  async 'search then install'() {
    await withPage(state(), async (page, posts) => {
      await page.locator('#q').fill('iris');
      await page.locator('#q').press('Enter');
      await page.getByText('Iris Shaders').waitFor({ timeout: 3000 });
      await page.getByRole('button', { name: 'Install' }).click();
      await page.waitForTimeout(300);
      assert.deepStrictEqual(posts.find((p) => p.path === '/api/install').body, { kind: 'mod', project_id: 'P1', title: 'Iris Shaders' });
    });
  },
  async 'pack selector lists packs and selects'() {
    await withPage(state(), async (page, posts) => {
      await page.locator('#choose-pack').getByText('Survival+').waitFor({ timeout: 3000 });
      assert.ok((await page.locator('#choose-pack').innerText()).includes('Minecraft 1.21.1 · Fabric'));
      await page.getByRole('button', { name: /Choose modpack/ }).click();
      const row = page.locator('#chooser-list li', { hasText: 'Old Forge' });
      await row.getByText('Minecraft 1.12.2 · Forge').waitFor({ timeout: 3000 });
      assert.ok(await page.locator('#chooser-list li', { hasText: 'Survival+' }).getByRole('button', { name: 'Selected' }).isVisible());
      assert.ok(await page.locator('#browse-area').isHidden(), 'chooser replaces the content');
      await row.getByRole('button', { name: 'Select' }).click();
      await page.waitForTimeout(300);
      assert.deepStrictEqual(posts.find((p) => p.path === '/api/packs/select').body, { folder: 'old' });
      assert.ok(await page.locator('#chooser-area').isHidden(), 'chooser closes after picking');
      await page.getByRole('button', { name: /Play Survival\+/ }).waitFor({ timeout: 3000 });
    });
  },
  async 'new pack form disables unavailable loaders and creates'() {
    await withPage(state(), async (page, posts) => {
      await page.getByRole('button', { name: /Choose modpack/ }).click();
      await page.getByRole('button', { name: '+ Create new modpack' }).click();
      await page.getByRole('heading', { name: 'Create a modpack' }).waitFor({ timeout: 3000 });
      await page.locator('#new-version').selectOption('1.12.2');
      await page.waitForFunction(() => document.querySelector('[data-loader=fabric]').disabled
        && !document.querySelector('[data-loader=forge]').disabled, null, { timeout: 3000 });
      await page.locator('[data-loader=forge]').click();
      await page.locator('#new-name').fill('Old school');
      await page.getByRole('button', { name: 'Create' }).click();
      await page.waitForTimeout(300);
      assert.deepStrictEqual(posts.find((p) => p.path === '/api/packs').body, { name: 'Old school', mc_version: '1.12.2', loader: 'forge' });
    });
  },
  async 'pack action error stays visible after polling'() {
    await withPage(state(), async (page) => {
      await page.getByRole('button', { name: /Choose modpack/ }).click();
      await page.locator('#chooser-list li', { hasText: 'Survival+' }).getByRole('button', { name: 'Delete' }).click();
      await page.waitForTimeout(2500);  // several polls
      await page.getByText('Close Minecraft before deleting').waitFor({ timeout: 500 });
    });
  },
  async 'delete and pack switch disabled while playing'() {
    await withPage(state({ busy: true, status: 'Minecraft is running (Survival+)' }), async (page) => {
      await page.getByRole('button', { name: /Choose modpack/ }).click();
      const row = page.locator('#chooser-list li', { hasText: 'Old Forge' });
      await row.waitFor({ timeout: 3000 });
      assert.ok(await row.getByRole('button', { name: 'Delete' }).isDisabled());
      assert.ok(await row.getByRole('button', { name: 'Select' }).isDisabled());
    });
  },
  async 'delete asks to confirm then posts'() {
    await withPage(state(), async (page, posts) => {
      await page.getByRole('button', { name: /Choose modpack/ }).click();
      await page.locator('#chooser-list li', { hasText: 'Survival+' }).getByRole('button', { name: 'Delete' }).click();
      await page.waitForTimeout(300);
      const confirms = await page.evaluate(() => window.__confirms);
      assert.ok(confirms[0].includes('deleted-packs'), confirms[0]);
      assert.deepStrictEqual(posts.find((p) => p.path === '/api/packs/delete').body, { folder: 'survival' });
    });
  },
  async 'no packs: no jump to the create form; choose create, browse or more'() {
    PACKS = { selected: null, packs: [] };
    try {
      await withPage(state({ pack: null }), async (page) => {
        await page.getByText("You don't have a modpack yet.").waitFor({ timeout: 3000 });
        await page.waitForTimeout(800);
        assert.ok(await page.locator('#newpack-area').isHidden(), 'the create form is not opened by itself');
        assert.ok(await page.getByRole('button', { name: /Play/ }).isDisabled());
        await page.getByRole('button', { name: 'Browse modpacks' }).click();
        await page.getByRole('heading', { name: 'Browse modpacks' }).waitFor({ timeout: 3000 });
        assert.ok(await page.locator('#newpack-area').isHidden(), 'still browsing after the pack list reloads');
        await page.getByRole('button', { name: '← Back to my modpacks' }).click();
        await page.getByRole('button', { name: '+ Create new modpack' }).first().click();
        await page.getByRole('heading', { name: 'Create a modpack' }).waitFor({ timeout: 3000 });
        assert.ok(await page.locator('#cancel-new').isVisible(), 'can go back');
      });
    } finally { PACKS = null; }
  },
  async 'search placeholder follows the pack'() {
    await withPage(state({ pack: { folder: 'old', name: 'Old Forge', mc_version: '1.12.2', loader: 'forge' } }), async (page) => {
      await page.getByPlaceholder('Search Modrinth (Forge, 1.12.2) — empty = most popular').waitFor({ timeout: 3000 });
    });
  },
  async 'switching pack clears old search results'() {
    await withPage(state(), async (page, posts, setState) => {
      await page.locator('#q').fill('iris');
      await page.locator('#q').press('Enter');
      await page.getByText('Iris Shaders').waitFor({ timeout: 3000 });
      const before = BROWSES.filter((b) => 'page' in b).length;
      setState(state({ pack: { folder: 'old', name: 'Old Forge', mc_version: '1.12.2', loader: 'forge' } }));
      await page.waitForTimeout(1500);
      assert.ok(BROWSES.filter((b) => 'page' in b).length > before, 'results reloaded for the new pack');
    });
  },
  async 'popular list loads on open with download counts and pager'() {
    await withPage(state(), async (page) => {
      await page.getByText('Iris Shaders').waitFor({ timeout: 3000 });
      await page.getByText('41.2M').waitFor({ timeout: 2000 });
      const first = BROWSES.find((b) => b.kind === 'mod' && 'page' in b);
      assert.deepStrictEqual([first.q, first.sort, first.page], ['', 'downloads', '1']);
      await page.locator('#pager').getByRole('button', { name: '30' }).waitFor({ timeout: 2000 });
    });
  },
  async 'pager requests page 3 and sort resets to page 1'() {
    await withPage(state(), async (page) => {
      await page.locator('#pager').getByRole('button', { name: '3', exact: true }).click();
      await page.waitForTimeout(400);
      assert.strictEqual(BROWSES.filter((b) => 'page' in b).at(-1).page, '3');
      await page.locator('#sort').selectOption('follows');
      await page.waitForTimeout(400);
      const last = BROWSES.filter((b) => 'page' in b).at(-1);
      assert.deepStrictEqual([last.page, last.sort], ['1', 'follows']);
    });
  },
  async 'remove flips the search result back to Install'() {
    EXTRA_INSTALLED.push({ file: 'iris.jar', title: 'Iris Shaders', version_number: '1.8', project_id: 'P1', icon_url: null, update: null });
    await withPage(state(), async (page) => {
      const result = page.locator('#results li', { hasText: 'Iris Shaders' });
      await result.getByRole('button', { name: 'Installed' }).waitFor({ timeout: 3000 });
      await page.locator('#mods li', { hasText: 'Iris Shaders' }).getByRole('button', { name: 'Remove' }).click();
      await result.getByRole('button', { name: 'Install' }).waitFor({ timeout: 3000 });
    });
  },
  async 'tabs browse other kinds'() {
    await withPage(state(), async (page) => {
      await page.getByRole('tab', { name: 'Resource packs' }).click();
      await page.waitForTimeout(400);
      assert.strictEqual(BROWSES.filter((b) => 'page' in b).at(-1).kind, 'resourcepack');
      assert.ok(BROWSES.some((b) => b.installed === 'resourcepack'));
    });
  },
  async 'content progress bar shows files'() {
    await withPage(state({ task: { active: true, label: 'Installed sodium.jar', done: 2, total: 3, error: null } }), async (page) => {
      await page.getByText('Installed sodium.jar (2 of 3)').waitFor({ timeout: 3000 });
    });
  },
  async 'data pack world picker'() {
    await withPage(state({ task: { active: false, label: '', done: 0, total: 1, error: null,
      needs_world: { project_id: 'veins', worlds: ['W1'] } } }), async (page, posts) => {
      await page.locator('#world-select').waitFor({ timeout: 3000 });
      await page.getByRole('button', { name: 'Install into this world' }).click();
      await page.waitForTimeout(300);
      assert.deepStrictEqual(posts.find((p) => p.path === '/api/install').body, { kind: 'datapack', project_id: 'veins', world: 'W1' });
    });
  },
  async 'shader tab offers to install the shader mod'() {
    SHADER = { installed: false, mod: 'iris' };
    try {
      await withPage(state(), async (page, posts) => {
        await page.getByRole('tab', { name: 'Shaders' }).click();
        await page.getByRole('button', { name: 'Install Iris' }).click();
        await page.waitForTimeout(300);
        assert.ok(posts.some((p) => p.path === '/api/install-shader-mod'));
      });
      SHADER = { installed: false, mod: null };
      await withPage(state(), async (page) => {
        await page.getByRole('tab', { name: 'Shaders' }).click();
        await page.getByText("No shader mod is available").waitFor({ timeout: 3000 });
      });
    } finally { SHADER = { installed: true, mod: 'iris' }; }
  },
  async 'browse modpacks (from the chooser) installs one'() {
    await withPage(state(), async (page, posts) => {
      assert.strictEqual(await page.getByRole('tab', { name: 'Find a modpack' }).count(), 0, 'no separate tab any more');
      await page.getByRole('button', { name: /Choose modpack/ }).click();
      await page.getByRole('button', { name: 'Browse modpacks' }).click();
      await page.getByRole('heading', { name: 'Browse modpacks' }).waitFor({ timeout: 3000 });
      await page.getByRole('button', { name: 'Install modpack' }).first().click();
      await page.waitForTimeout(300);
      assert.strictEqual(BROWSES.filter((b) => 'page' in b).at(-1).kind, 'modpack');
      assert.deepStrictEqual(posts.find((p) => p.path === '/api/install-modpack').body, { project_id: 'P1', title: 'Iris Shaders' });
      assert.ok(await page.locator('#mods').isHidden(), 'no installed list on the modpack tab');
      await page.getByRole('button', { name: '← Back to my modpacks' }).click();
      await page.getByRole('heading', { name: 'Choose a modpack' }).waitFor({ timeout: 3000 });
    });
  },
  async 'fast-failing task error is still shown'() {
    await withPage(state({ task: { seq: 4, active: false, label: '', done: 0, total: 1, error: 'old error' } }), async (page, posts, setState) => {
      await page.waitForTimeout(1200);
      assert.ok(await page.locator('#error').isHidden(), 'old task errors are not replayed on load');
      setState(state({ task: { seq: 5, active: false, label: '', done: 0, total: 1, error: 'Modrinth answered HTTP 500' } }));
      await page.getByText('Modrinth answered HTTP 500').waitFor({ timeout: 3000 });
    });
  },
  async 'world picker cancel stays cancelled'() {
    await withPage(state({ task: { seq: 1, active: false, label: '', done: 0, total: 1, error: null,
      needs_world: { project_id: 'veins', worlds: ['W1'] } } }), async (page, posts) => {
      await page.getByRole('button', { name: 'Cancel', exact: true }).last().click();
      await page.waitForTimeout(300);
      assert.ok(posts.some((p) => p.path === '/api/task/dismiss'));
    });
  },
  async 'play bar shows live megabytes, percent and speed'() {
    await withPage(state({ busy: true, status: 'Downloading 4123 files through Firefox…', progress: 0.3,
      bytes: { done: 327576371, total: 1095216660, speed: 4404019 } }), async (page) => {
      await page.getByText('312.4 MB / 1.02 GB · 29.9% · 4.2 MB/s').waitFor({ timeout: 3000 });
      const w = await page.locator('#bar > div').evaluate((e) => e.style.width);
      assert.strictEqual(w, '29.91%');
    });
  },
  async 'content bar shows megabytes too'() {
    await withPage(state({ task: { seq: 1, active: true, label: 'Installed Sodium 0.6.0', done: 1, total: 2, error: null,
      bytes: { done: 13002342, total: 42048000, speed: 3250585 } } }), async (page) => {
      await page.getByText('Installed Sodium 0.6.0 (1 of 2) · 12.4 MB / 40.1 MB · 30.9% · 3.1 MB/s').waitFor({ timeout: 3000 });
    });
    await withPage(state({ task: { seq: 1, active: true, label: 'Downloading the modpack file…', done: 0, total: 1, error: null,
      bytes: { done: 13002342, total: 42048000, speed: 102400 } } }), async (page) => {
      await page.getByText('Downloading the modpack file… (0 of 1) · 12.4 MB / 40.1 MB · 30.9% · 100 KB/s').waitFor({ timeout: 3000 });
    });
  },
  async 'new pack can be vanilla'() {
    await withPage(state(), async (page, posts) => {
      await page.getByRole('button', { name: /Choose modpack/ }).click();
      await page.getByRole('button', { name: '+ Create new modpack' }).click();
      await page.locator('#new-version').selectOption('1.12.2');
      await page.waitForFunction(() => !document.querySelector('[data-loader=vanilla]').disabled, null, { timeout: 3000 });
      await page.locator('[data-loader=vanilla]').click();
      await page.locator('#new-name').fill('Plain old');
      await page.getByRole('button', { name: 'Create' }).click();
      await page.waitForTimeout(300);
      assert.deepStrictEqual(posts.find((p) => p.path === '/api/packs').body, { name: 'Plain old', mc_version: '1.12.2', loader: 'vanilla' });
    });
  },
  async 'vanilla pack hides mods tab and opens resource packs'() {
    await withPage(state({ pack: VANILLA }), async (page) => {
      await page.waitForTimeout(800);
      assert.ok(await page.getByRole('tab', { name: 'Mods' }).isHidden());
      assert.strictEqual(BROWSES.filter((b) => 'page' in b).at(-1).kind, 'resourcepack');
    });
  },
  async 'vanilla data packs: new world or existing world, show files'() {
    WORLDGEN = true;
    try {
      await withPage(state({ pack: VANILLA }), async (page, posts) => {
        await page.getByRole('tab', { name: 'Data packs' }).click();
        await page.getByText('Create World → More → Data Packs').waitFor({ timeout: 3000 });
        await page.getByText('Terrain pack — best used in a new world').waitFor({ timeout: 3000 });
        await page.getByRole('button', { name: 'Use in a new world' }).click();
        await page.waitForTimeout(200);
        assert.deepStrictEqual(posts.filter((p) => p.path === '/api/install').at(-1).body, { kind: 'datapack', project_id: 'P1', target: 'new', title: 'Iris Shaders' });
        await page.getByRole('button', { name: 'Add to a world…' }).click();
        await page.waitForTimeout(200);
        assert.deepStrictEqual(posts.filter((p) => p.path === '/api/install').at(-1).body, { kind: 'datapack', project_id: 'P1', target: 'world', title: 'Iris Shaders' });
        await page.getByRole('button', { name: 'Show files' }).click();
        await page.waitForTimeout(200);
        assert.deepStrictEqual(posts.find((p) => p.path === '/api/open-folder').body, { which: 'new-world-datapacks' });
      });
      await withPage(state({ pack: VANILLA }), async (page, posts, setState) => {
        await page.getByRole('tab', { name: 'Data packs' }).click();
        await page.getByText('Iris Shaders').waitFor({ timeout: 3000 });
        setState(state({ pack: VANILLA, task: { seq: 9, active: false, label: '', done: 0, total: 1, error: null,
          needs_world: { project_id: 'P1', worlds: ['W1'] } } }));
        await page.getByText("Terrain packs only change chunks you haven't explored yet").waitFor({ timeout: 3000 });
      });
    } finally { WORLDGEN = false; }
  },
  async 'modded data packs go into one world too (no Paxi), and the world picker finishes a CurseForge install'() {
    await withPage(state(), async (page, posts, setState) => {
      await page.getByRole('tab', { name: 'Data packs' }).click();
      await page.getByText('Create World → More → Data Packs').waitFor({ timeout: 3000 });
      const row = page.locator('#results li', { hasText: 'Iris Shaders' });
      await row.getByRole('button', { name: 'Add to a world…' }).click();
      await page.waitForTimeout(200);
      assert.deepStrictEqual(posts.filter((p) => p.path === '/api/install').at(-1).body, { kind: 'datapack', project_id: 'P1', target: 'world', title: 'Iris Shaders' });
      assert.strictEqual(await row.getByRole('button', { name: 'Install' }).count(), 0, 'no plain Install (that used Paxi)');
      setState(state({ task: { seq: 9, active: false, label: '', done: 0, total: 1, error: null,
        needs_world: { project_id: null, worlds: ['W1', 'W2'], again: { path: '/api/cf/install', body: { kind: 'datapack', project_id: 5, file_id: 6, name: 'x.zip', target: 'world' } } } } }));
      await page.locator('#world-select').selectOption('W2');
      await page.getByRole('button', { name: 'Install into this world' }).click();
      await page.waitForTimeout(200);
      assert.deepStrictEqual(posts.filter((p) => p.path === '/api/cf/install').at(-1).body,
        { kind: 'datapack', project_id: 5, file_id: 6, name: 'x.zip', target: 'world', world: 'W2' });
    });
  },
  async 'vanilla shaders note'() {
    SHADER = { installed: true, mod: null, vanilla: true };
    try {
      await withPage(state({ pack: VANILLA }), async (page) => {
        await page.getByRole('tab', { name: 'Shaders' }).click();
        await page.getByText('Options → Resource Packs').waitFor({ timeout: 3000 });
      });
    } finally { SHADER = { installed: true, mod: 'iris' }; }
  },
  async 'installed list shows file names before Modrinth answers'() {
    SLOW_INSTALLED = 2500;
    try {
      await withPage(state(), async (page) => {
        await page.getByText('sodium-fabric-0.6.0.jar').first().waitFor({ timeout: 1500 });
        await page.getByText('Checking with Modrinth').waitFor({ timeout: 1000 });
        await page.locator('#mods li', { hasText: 'Sodium' }).first().waitFor({ timeout: 4000 });
      });
    } finally { SLOW_INSTALLED = 0; }
  },
  async 'log tab shows, filters and copies'() {
    await withPage(state(), async (page) => {
      await page.getByRole('tab', { name: 'Log' }).click();
      await page.getByText('Started: Installing Sodium').waitFor({ timeout: 3000 });
      await page.getByText('Setting user: Steve').waitFor({ timeout: 3000 });
      await page.getByText('Downloaded through Firefox: today 50.0 MB · last 7 days 1.00 GB · last 30 days 2.00 GB').waitFor({ timeout: 3000 });
      assert.ok(await page.locator('#log .log-error', { hasText: 'HTTP 500' }).isVisible());
      await page.getByRole('button', { name: 'Game', exact: true }).click();
      assert.ok(await page.getByText('Started: Installing Sodium').isHidden());
      assert.ok(await page.getByText('Setting user: Steve').isVisible());
      await page.getByRole('button', { name: 'Copy' }).click();
      const copied = await page.evaluate(() => window.__copied);
      assert.ok(copied[0].includes('Setting user: Steve') && !copied[0].includes('Installing Sodium'), copied[0]);
      assert.ok(await page.locator('#browse-area').isHidden(), 'browse hidden on the Log tab');
    });
  },
  async 'two columns when wide, one when narrow'() {
    await withPage(state(), async (page) => {
      await page.waitForTimeout(500);
      const side = await page.locator('#side').boundingBox();
      const main = await page.locator('#content').boundingBox();
      assert.ok(main.x >= side.x + side.width - 1, `side ${JSON.stringify(side)} main ${JSON.stringify(main)}`);
      assert.ok((await page.locator('#play').boundingBox()).x < main.x, 'Play is in the left column');
    }, { width: 1280, height: 900 });
    await withPage(state(), async (page) => {
      await page.waitForTimeout(500);
      const side = await page.locator('#side').boundingBox();
      const main = await page.locator('#content').boundingBox();
      assert.ok(main.y >= side.y + side.height - 1, 'stacked on narrow screens');
      const sw = await page.evaluate(() => document.documentElement.scrollWidth);
      const wide = await page.evaluate(() => [...document.querySelectorAll('body *')].filter((e) => e.getBoundingClientRect().right > 392 && e.offsetParent !== null).slice(0, 6).map((e) => `${e.tagName}#${e.id}.${e.className}:${Math.round(e.getBoundingClientRect().right)}`).join(' '));
      assert.ok(sw <= 400, `no sideways scrolling (${sw}) ${wide}`);
    }, { width: 390, height: 800 });
  },
  async 'details view: description, versions, install this version, pin, back'() {
    await withPage(state(), async (page, posts) => {
      await page.locator('#results').getByText('Iris Shaders').click();
      await page.locator('#details h1', { hasText: 'Big heading' }).waitFor({ timeout: 3000 });
      assert.ok(await page.locator('#details strong', { hasText: 'bold' }).isVisible());
      assert.strictEqual(await page.evaluate(() => window.__xss), undefined, 'scripts in descriptions must not run');
      await page.getByText('coderbot').waitFor({ timeout: 2000 });
      assert.ok(!/(^|\n)\s*null\s*(\n|$)/.test(await page.locator('#details').innerText()), 'no stray "null" text');
      await page.getByText('LGPL-3.0').waitFor({ timeout: 2000 });
      await page.getByRole('tab', { name: 'Versions' }).click();
      await page.getByText('Iris 1.8.0 beta').waitFor({ timeout: 3000 });
      await page.locator('#dv-channel').selectOption('beta');
      await page.waitForTimeout(300);
      assert.strictEqual(QUERIES.filter((q) => q.path === '/api/versions-of').at(-1).channel, 'beta');
      await page.locator('#dv-list li', { hasText: 'Iris 1.8.1' }).getByRole('button', { name: 'Install this version' }).click();
      await page.waitForTimeout(200);
      assert.deepStrictEqual(posts.find((p) => p.path === '/api/install-version').body, { kind: 'mod', version_id: 'v2' });
      const misfit = page.locator('#dv-list li', { hasText: 'Oculus 1.6' });
      assert.ok(await misfit.getByRole('button', { name: 'Install this version' }).isDisabled(), "a mod that doesn't fit can't be installed");
      await misfit.getByText("Doesn't fit Survival+ (Minecraft 1.21.1 · Fabric) — this version is for 1.20.1 · Forge").waitFor({ timeout: 2000 });
      await page.locator('#dv-list li', { hasText: 'Iris 1.8.1' }).getByRole('button', { name: 'Pin' }).click();
      await page.waitForTimeout(200);
      assert.deepStrictEqual(posts.find((p) => p.path === '/api/pin').body, { project_id: 'P1', version_id: 'v2' });
      await page.locator('#dv-list li', { hasText: 'Iris 1.8.1' }).getByText('Iris 1.8.1').click();
      await page.getByText('Fixed').waitFor({ timeout: 2000 });
      await page.getByRole('tab', { name: 'Dependencies' }).click();
      await page.getByText('Sodium').first().waitFor({ timeout: 2000 });
      await page.getByRole('button', { name: '← Back' }).click();
      assert.ok(await page.locator('#details').isHidden());
      assert.ok(await page.locator('#results').isVisible());
    });
  },
  async 'installed mods: turn off, pinned badge'() {
    MODS.mods[0].pinned = true;
    try {
      await withPage(state(), async (page, posts) => {
        const row = page.locator('#mods li', { hasText: 'Sodium' });
        await row.getByText('📌 Pinned').waitFor({ timeout: 3000 });
        await row.getByRole('button', { name: 'Turn off' }).click();
        await page.waitForTimeout(200);
        assert.deepStrictEqual(posts.find((p) => p.path === '/api/toggle').body, { kind: 'mod', file: 'sodium-1.jar' });
      });
    } finally { delete MODS.mods[0].pinned; }
  },
  async 'no "this mod needs that mod" warnings'() {
    WARNINGS = [{ type: 'missing', mod: 'Iris', mod_id: 'iris', other: 'Sodium', other_id: 'sodium' }];
    try {
      await withPage(state(), async (page) => {
        await page.locator('#mods li', { hasText: 'Sodium' }).first().waitFor({ timeout: 3000 });
        await page.waitForTimeout(500);
        assert.strictEqual(await page.getByText('Iris needs Sodium').count(), 0, await page.getByText('Iris needs Sodium').first().evaluate((e) => e.outerHTML.slice(0, 300)).catch(() => ''));
        assert.ok(!QUERIES.some((q) => q.path === '/api/warnings'), 'not even asked for');
      });
    } finally { WARNINGS = []; }
  },
  async 'crash box names suspects and opens the report'() {
    await withPage(state({ status: 'Minecraft crashed — see the crash details', crash: { file: 'crash.txt', summary: 'Mod loading error has occurred',
      error: 'java.lang.Exception: boom', suspects: [{ id: 'create', file: 'create-0.5.jar' }], exit_code: 1 } }), async (page, posts) => {
      await page.getByText('Mod loading error has occurred').waitFor({ timeout: 3000 });
      assert.ok(!/(^|\n)\s*null\s*(\n|$)/.test(await page.locator('#crash-box').innerText()), 'no stray "null" text');
      await page.locator('#crash-box').getByRole('button', { name: 'Turn off create-0.5.jar' }).click();
      await page.waitForTimeout(200);
      assert.deepStrictEqual(posts.find((p) => p.path === '/api/toggle').body, { kind: 'mod', file: 'create-0.5.jar' });
      await page.getByRole('button', { name: 'Show crash report' }).click();
      await page.getByText('---- Minecraft Crash Report ----').waitFor({ timeout: 3000 });
    });
  },
  async 'pack tab: play time, settings, worlds, screenshots, servers, export'() {
    await withPage(state(), async (page, posts) => {
      await page.getByRole('tab', { name: 'Pack', exact: true }).click();
      await page.getByText('Played 3h 12m').waitFor({ timeout: 3000 });
      await page.locator('#ps-memory').fill('6G');
      await page.getByRole('button', { name: 'Save settings' }).click();
      await page.waitForTimeout(200);
      assert.strictEqual(posts.find((p) => p.path === '/api/pack-info').body.settings.memory, '6G');
      await page.getByText('My Survival').waitFor({ timeout: 2000 });
      await page.locator('#pk-worlds li', { hasText: 'My Survival' }).getByRole('button', { name: 'Back up' }).click();
      await page.waitForTimeout(200);
      assert.deepStrictEqual(posts.find((p) => p.path === '/api/worlds/backup').body, { world: 'New World' });
      await page.locator('#pk-backups').getByRole('button', { name: 'Restore' }).click();
      await page.waitForTimeout(200);
      assert.deepStrictEqual(posts.find((p) => p.path === '/api/worlds/restore').body, { file: 'New World-20261128-100000.zip' });
      await page.locator('#pk-shots img').first().waitFor({ timeout: 2000 });
      await page.getByText('mc.hypixel.net').waitFor({ timeout: 2000 });
      await page.locator('#sv-name').fill('Friends');
      await page.locator('#sv-ip').fill('1.2.3.4');
      await page.getByRole('button', { name: 'Add server' }).click();
      await page.waitForTimeout(200);
      assert.deepStrictEqual(posts.find((p) => p.path === '/api/servers/add').body, { name: 'Friends', ip: '1.2.3.4' });
    });
  },
  async 'export .mrpack: see and choose what goes in'() {
    const TREE = { name: 'Survival+', version: '1.0.0', summary: '', chosen: ['mods', 'config', 'resourcepacks', 'shaderpacks'], entries: [
      { path: 'config', name: 'config', dir: true, files: 3, size: 3000, children: [{ path: 'config/sodium.json', name: 'sodium.json', dir: false, files: 1, size: 1000 }] },
      { path: 'mods', name: 'mods', dir: true, files: 2, size: 2097152, children: [
        { path: 'mods/sodium.jar', name: 'sodium.jar', dir: false, files: 1, size: 1048576 },
        { path: 'mods/huge.jar', name: 'huge.jar', dir: false, files: 1, size: 1048576 }] },
      { path: 'saves', name: 'saves', dir: true, files: 40, size: 52428800, children: [
        { path: 'saves/My World', name: 'My World', dir: true, files: 30, size: 41943040 },
        { path: 'saves/Test', name: 'Test', dir: true, files: 10, size: 10485760 }] },
      { path: 'options.txt', name: 'options.txt', dir: false, files: 1, size: 500 }] };
    await withPage(state(), async (page, posts) => {
      await page.route('**/api/export-tree', (r) => r.fulfill({ contentType: 'application/json', body: JSON.stringify(TREE) }));
      await page.getByRole('tab', { name: 'Pack', exact: true }).click();
      await page.getByRole('button', { name: 'Export .mrpack…' }).click();
      await page.getByRole('heading', { name: 'Export modpack' }).waitFor({ timeout: 3000 });
      assert.ok(await page.getByRole('checkbox', { name: 'Include mods', exact: true }).isChecked(), 'mods ticked by default');
      assert.ok(!(await page.getByRole('checkbox', { name: 'Include saves', exact: true }).isChecked()), 'worlds not ticked by default');
      assert.strictEqual(await page.locator('#ex-total').textContent(), '5 files · 2.0 MB');
      // one world only
      await page.getByRole('button', { name: 'Open saves' }).click();
      await page.getByRole('checkbox', { name: 'Include saves/My World', exact: true }).check();
      assert.ok(await page.getByRole('checkbox', { name: 'Include saves', exact: true }).evaluate((b) => b.indeterminate), 'saves partly ticked');
      // all mods but one
      await page.getByRole('button', { name: 'Open mods' }).click();
      await page.getByRole('checkbox', { name: 'Include mods/huge.jar', exact: true }).uncheck();
      await page.getByRole('checkbox', { name: 'Include options.txt', exact: true }).check();
      await page.locator('#ex-version').fill('2.0');
      await page.getByRole('button', { name: 'Export', exact: true }).click();
      await page.getByText('Saved survival.mrpack in the exports folder').waitFor({ timeout: 3000 });
      const body = posts.find((p) => p.path === '/api/export-modpack').body;
      assert.deepStrictEqual([...body.paths].sort(), ['config', 'mods/sodium.jar', 'options.txt', 'resourcepacks', 'saves/My World', 'shaderpacks']);
      assert.deepStrictEqual([body.name, body.version], ['Survival+', '2.0']);
      // ticking the last mod again collapses back to the whole folder
      await page.getByRole('checkbox', { name: 'Include mods/huge.jar', exact: true }).check();
      assert.ok(await page.getByRole('checkbox', { name: 'Include mods', exact: true }).isChecked());
      await page.getByRole('button', { name: '← Back' }).click();
      await page.getByRole('button', { name: 'Export .mrpack…' }).waitFor({ timeout: 3000 });
    });
  },
  async 'import .mrpack sends the raw file'() {
    await withPage(state(), async (page) => {
      const got = [];
      await page.route('**/api/import-modpack-file', (r) => {
        got.push({ type: r.request().headers()['content-type'], body: r.request().postDataBuffer() });
        return r.fulfill({ contentType: 'application/json', body: JSON.stringify({ started: true }) });
      });
      await page.getByRole('button', { name: /Choose modpack/ }).click();
      await page.getByRole('button', { name: 'Import .mrpack / CurseForge zip' }).waitFor({ timeout: 3000 });
      await page.locator('input[type=file][accept=".mrpack,.zip"]').setInputFiles({ name: 'big.mrpack', mimeType: 'application/zip', buffer: Buffer.from('PK raw bytes') });
      await page.getByText('Importing big.mrpack… (progress below').waitFor({ timeout: 3000 });
      assert.strictEqual(got.length, 1);
      assert.strictEqual(got[0].type, 'application/octet-stream');
      assert.strictEqual(got[0].body.toString(), 'PK raw bytes');
    });
  },
  async 'account tab: skin upload with arm style'() {
    await withPage(state(), async (page, posts) => {
      await page.locator('#account-card').getByText('Steve').waitFor({ timeout: 3000 });
      assert.strictEqual(await page.getByRole('tab', { name: 'Account' }).count(), 0, 'not a tab: a card on the left');
      await page.locator('#open-account').click();
      await page.getByRole('heading', { name: 'Upload a new skin' }).waitFor({ timeout: 3000 });
      assert.ok(await page.locator('#browse-area').isHidden(), 'the account screen replaces the mods area');
      await page.getByText('Accounts on this computer').waitFor({ timeout: 2000 });
      await page.locator('#skin-file').setInputFiles({ name: 'skin.png', mimeType: 'image/png', buffer: Buffer.from('89504e470d0a1a0a', 'hex') });
      await page.locator('#skin-slim').check();
      await page.getByRole('button', { name: 'Upload skin' }).click();
      await page.waitForTimeout(300);
      const body = posts.find((p) => p.path === '/api/skin').body;
      assert.strictEqual(body.variant, 'slim');
      assert.strictEqual(body.png_b64, Buffer.from('89504e470d0a1a0a', 'hex').toString('base64'));
    });
  },
  async 'account tab: capes with previews, wear one or none'() {
    await withPage(state(), async (page, posts) => {
      await page.locator('#open-account').click();
      await page.getByRole('tab', { name: 'Cape (2)' }).click();
      await page.getByText('Wearing: Migrator').waitFor({ timeout: 3000 });
      const van = page.locator('.cape-card', { hasText: 'Vanilla' });
      assert.ok((await van.locator('.cape-front').getAttribute('style')).includes('/icon?u=https%3A%2F%2Ftextures.minecraft.net%2Ftexture%2Fvan'), 'preview of the cape texture');
      assert.strictEqual(await page.locator('.cape-card', { hasText: 'Migrator' }).getAttribute('aria-pressed'), 'true');
      await van.click();
      await page.getByText('Wearing: Vanilla').waitFor({ timeout: 3000 });
      assert.deepStrictEqual(posts.find((p) => p.path === '/api/cape').body, { id: 'c2' });
      await page.locator('.cape-card', { hasText: 'No cape' }).click();
      await page.waitForTimeout(300);
      assert.deepStrictEqual(posts.filter((p) => p.path === '/api/cape').at(-1).body, { id: null });
    });
  },
  async 'modpack content is a separate locked section'() {
    MODPACK_INFO = { linked: true, title: 'Fab Opt', version_id: 'fo-1', version_number: '1.0', project_id: 'fo', can_update: true, files: 1 };
    MODS.mods[0].locked = true;
    try {
      await withPage(state(), async (page, posts) => {
        await page.getByText('Mods from the modpack · Fab Opt 1.0').waitFor({ timeout: 3000 });
        await page.getByText('Mods added by you · 1').waitFor({ timeout: 2000 });
        await page.getByRole('button', { name: /from the modpack/i }).click();  // open the dropdown
        const locked = page.locator('#mods li', { hasText: 'Sodium' });
        assert.strictEqual(await locked.getByRole('button', { name: 'Remove' }).count(), 0, 'no Remove on modpack mods');
        assert.ok(await locked.getByText('🔒').isVisible());
        await locked.getByRole('button', { name: 'Turn off' }).click();
        await page.waitForTimeout(200);
        assert.deepStrictEqual(posts.find((p) => p.path === '/api/toggle').body, { kind: 'mod', file: 'sodium-1.jar' });
        const added = page.locator('#mods li', { hasText: 'handmade.jar' });
        assert.strictEqual(await added.getByRole('button', { name: 'Remove' }).count(), 1);
        await page.getByRole('button', { name: 'Update modpack' }).click();
        await page.locator('#mp-version').selectOption('fo-2');
        await page.getByRole('button', { name: 'Update to this version' }).click();
        await page.waitForTimeout(200);
        assert.deepStrictEqual(posts.find((p) => p.path === '/api/modpack/update').body, { version_id: 'fo-2' });
        await page.getByRole('button', { name: 'Unlink' }).click();
        await page.waitForTimeout(200);
        const confirms = await page.evaluate(() => window.__confirms);
        assert.ok(confirms.some((c) => c.includes('Unlink')), confirms.join('|'));
        assert.ok(posts.some((p) => p.path === '/api/modpack/unlink'));
      });
    } finally { MODPACK_INFO = { linked: false }; delete MODS.mods[0].locked; }
  },
  async 'download elsewhere: make list, copy command, save list, give files back'() {
    await withPage(state(), async (page, posts, setState) => {
      await page.waitForTimeout(500);
      ELSEWHERE_MAKING = { active: true, error: null };
      assert.ok((await page.locator('#play-elsewhere').innerText()).includes('Minecraft 1.21.1 + Fabric for Survival+'));
      await page.locator('#play-elsewhere').click();
      await page.waitForTimeout(300);
      assert.ok(posts.some((p) => p.path === '/api/elsewhere/play'));
      await page.getByText('Making the download list…').waitFor({ timeout: 2000 });
      ELSEWHERE_MAKING = { active: false, error: null };
      await page.getByText('4,123 files').waitFor({ timeout: 3000 });
      await page.getByText('700.0 MB').waitFor({ timeout: 2000 });
      await page.getByText('This list downloads: Game files for Survival+').waitFor({ timeout: 2000 });
      await page.getByText('Minecraft 1.21.1 with Fabric 0.16.9: the game').waitFor({ timeout: 2000 });
      await page.getByText("Things waiting in the Queue aren't in it").waitFor({ timeout: 2000 });
      await page.getByText('curl.exe --parallel').waitFor({ timeout: 2000 });
      await page.locator('#elsewhere-area').getByRole('button', { name: 'Copy' }).click();
      const copied = await page.evaluate(() => window.__copied);
      assert.ok(copied.some((c) => c.startsWith('curl.exe --parallel')));
      const dl = page.waitForEvent('download');
      await page.getByRole('button', { name: 'Save list' }).click();
      assert.strictEqual((await dl).suggestedFilename(), 'mc-download.txt');
      await page.getByRole('button', { name: 'Add files from inbox' }).click();
      await page.getByText('4123 of 4123 files are ready').waitFor({ timeout: 3000 });
    });
  },
  async 'download elsewhere button on search results, even while downloading'() {
    await withPage(state({ task: { seq: 3, active: true, label: 'Downloading sodium.jar', done: 1, total: 9, error: null } }), async (page, posts) => {
      const row = page.locator('#results li', { hasText: 'Iris Shaders' });
      await row.getByRole('button', { name: 'Elsewhere…' }).click();
      await page.getByText('4,123 files').waitFor({ timeout: 3000 });
      assert.deepStrictEqual(posts.find((p) => p.path === '/api/elsewhere/content').body, { kind: 'mod', project_id: 'P1' });
      await page.getByRole('button', { name: '← Back' }).first().click();
      ELSEWHERE_MAKING = { active: false, error: 'No version of this mod for Minecraft 1.21.1 with Fabric' };
      await row.getByRole('button', { name: 'Elsewhere…' }).click();
      await page.getByText('No version of this mod').waitFor({ timeout: 3000 });
      ELSEWHERE_MAKING = { active: false, error: null };
    });
  },
  async 'queue: the running one stays first; move in front, progress kept, reorder, remove'() {
    let queue = { items: [
      { id: 'r', label: 'Install Lithium into Survival+', running: true, progress: null },
      { id: 'a', label: 'Install Sodium into Survival+', running: false, progress: { done: 12, total: 40, bytes: 31457280 } },
      { id: 'b', label: 'Install Iris into Survival+', running: false, progress: null }],
    paused: null, failed: [{ label: 'Install Nope into Survival+', error: 'No version of this mod' }] };
    const moves = [];
    await withPage(state({ task: { seq: 2, active: true, label: 'Downloading lithium.jar', done: 1, total: 4, error: null }, queue: { count: 2, paused: null, failed: 1, running: true } }), async (page, posts) => {
      await page.route('**/api/queue**', (r) => {
        const u = new globalThis.URL(r.request().url());
        const body = r.request().postDataJSON() || {};
        if (u.pathname === '/api/queue/move') {
          moves.push(body);
          const it = queue.items.find((x) => x.id === body.id);
          const rest = queue.items.filter((x) => x.id !== body.id);
          rest.splice(body.to, 0, it);
          queue = { ...queue, items: rest };
        }
        if (u.pathname === '/api/queue/remove') queue = { ...queue, items: queue.items.filter((x) => x.id !== body.id) };
        return r.fulfill({ contentType: 'application/json', body: JSON.stringify(queue) });
      });
      await page.route('**/api/install', (r) => r.fulfill({ contentType: 'application/json', body: JSON.stringify({ queued: true, position: 3 }) }));
      await page.locator('#results li', { hasText: 'Iris Shaders' }).getByRole('button', { name: 'Install', exact: true }).click();
      await page.getByRole('button', { name: 'Queued (#3)' }).waitFor({ timeout: 3000 });
      await page.getByRole('button', { name: 'Queue: 2 waiting · 1 failed' }).click();
      const first = page.locator('#queue-list li').first();
      await first.getByText('Downloading now').waitFor({ timeout: 3000 });
      await first.getByText('Install Lithium into Survival+').waitFor({ timeout: 1000 });
      const sodium = page.locator('#queue-list li', { hasText: 'Sodium' });
      await sodium.getByText(/Paused part-way: 12 of 40 files · 30.0 MB downloaded/).waitFor({ timeout: 2000 });
      assert.strictEqual(await sodium.locator('.bar.mini > div').evaluate((e) => e.style.width), '30%');
      await page.getByText('No version of this mod').waitFor({ timeout: 2000 });
      await sodium.getByRole('button', { name: 'Do now' }).click();
      await page.waitForTimeout(200);
      assert.deepStrictEqual(moves.at(-1), { id: 'a', to: 0 });
      await page.locator('#queue-list li').first().getByText('Install Sodium into Survival+').waitFor({ timeout: 3000 });
      await page.getByRole('button', { name: 'Move Install Iris into Survival+ up' }).click();
      await page.getByRole('button', { name: 'Remove Install Sodium into Survival+' }).click();
      await page.waitForFunction(() => document.querySelectorAll('#queue-list li').length === 2, null, { timeout: 3000 });
    });
  },
  async 'parallel downloads setting saves'() {
    await withPage(state(), async (page, posts) => {
      await page.locator('#parallel').fill('16');
      await page.getByRole('button', { name: 'Save', exact: true }).click();
      await page.waitForTimeout(200);
      assert.deepStrictEqual(posts.find((p) => p.path === '/api/settings').body, { parallel: 16 });
      await page.getByLabel('Minimise Firefox when the game starts').check();
      await page.waitForTimeout(200);
      assert.ok(posts.some((p) => p.path === '/api/settings' && p.body.minimize_on_launch === true));
    });
  },
  async 'play bar shows the file count'() {
    await withPage(state({ busy: true, status: 'Downloading 4084 files through Firefox…', progress: 0.3,
      files: { done: 1203, total: 4084 }, bytes: { done: 327576371, total: 1095216660, speed: 4404019 } }), async (page) => {
      await page.getByText('1,203 / 4,084 files').waitFor({ timeout: 3000 });
      await page.getByText('312.4 MB / 1.02 GB').waitFor({ timeout: 2000 });
    });
  },
  async 'laptop window: page never scrolls, the tab scrolls inside'() {
    const many = Array.from({ length: 20 }, (_, i) => ({ project_id: 'M' + i, title: 'Mod ' + i, description: 'd', downloads: 5, installed: false }));
    await withPage(state(), async (page) => {
      await page.route('**/api/browse**', (r) => r.fulfill({ contentType: 'application/json', body: JSON.stringify({ hits: many, total: 20, page: 1, pages: 1 }) }));
      await page.getByPlaceholder(/Search Modrinth/).press('Enter');
      await page.getByText('Mod 19').waitFor({ timeout: 3000 });
      const doc = await page.evaluate(() => ({ sh: document.documentElement.scrollHeight, ih: window.innerHeight }));
      assert.ok(doc.sh <= doc.ih, `page should not scroll (${doc.sh} > ${doc.ih})`);
      const area = await page.locator('#browse-area').evaluate((e) => ({ sh: e.scrollHeight, ch: e.clientHeight, ov: getComputedStyle(e).overflowY }));
      assert.ok(area.sh > area.ch && area.ov === 'auto', `tab content should scroll inside (${JSON.stringify(area)})`);
      await page.getByRole('tab', { name: 'Log' }).click();
      const doc2 = await page.evaluate(() => document.documentElement.scrollHeight <= window.innerHeight);
      assert.ok(doc2, 'still no page scroll on the Log tab');
      assert.ok(await page.locator('#play').isVisible(), 'Play stays on screen');
    }, { width: 1366, height: 680 });
  },
  async 'stop while downloading cancels without asking'() {
    await withPage(state({ busy: true, status: 'Downloading 4084 files through Firefox…', progress: 0.1 }), async (page, posts) => {
      await page.getByRole('button', { name: '■ Stop' }).click();
      await page.waitForTimeout(200);
      assert.ok(posts.some((p) => p.path === '/api/stop'));
      assert.deepStrictEqual(await page.evaluate(() => window.__confirms), []);
    });
  },
  async 'stop while minecraft runs asks first'() {
    await withPage(state({ busy: true, running: true, status: 'Minecraft is running (Survival+)' }), async (page, posts) => {
      await page.getByRole('button', { name: '■ Stop' }).click();
      await page.waitForTimeout(200);
      const confirms = await page.evaluate(() => window.__confirms);
      assert.ok(confirms[0] && confirms[0].includes('Force-close Minecraft'), confirms.join('|'));
      assert.ok(posts.some((p) => p.path === '/api/stop'));
    });
  },
  async 'downloads have their own card and Stop; Play works at the same time'() {
    await withPage(state({ task: { seq: 2, active: true, label: 'Installed Sodium', done: 1, total: 2, error: null }, queue: { count: 0, paused: null, failed: 0, running: true } }), async (page, posts) => {
      await page.locator('#downloads #task').getByText('Installed Sodium (1 of 2)').waitFor({ timeout: 3000 });
      assert.ok(await page.getByRole('button', { name: /Play Survival\+/ }).isEnabled(), 'Play is still Play while mods download');
      await page.locator('#dl-stop').click();
      await page.waitForTimeout(200);
      assert.ok(posts.some((p) => p.path === '/api/queue/stop'));
      assert.ok(!posts.some((p) => p.path === '/api/stop'), "the game's Stop isn't used");
      await page.getByRole('button', { name: /Play Survival\+/ }).click();
      await page.waitForTimeout(200);
      assert.ok(posts.some((p) => p.path === '/api/play'));
    });
  },
  async 'Stop says Stopping… until the current step has stopped'() {
    await withPage(state({ task: { seq: 2, active: true, label: 'Installing Sodium', done: 1, total: 2, error: null },
      queue: { count: 0, paused: 'stopped', failed: 0, running: true, stopping: true } }), async (page, posts, setState) => {
      const btn = page.locator('#dl-stop');
      await page.getByRole('button', { name: 'Stopping…' }).waitFor({ timeout: 3000 });
      assert.ok(await btn.isDisabled());
      setState(state({ task: { seq: 3, active: true, label: 'Importing', done: 1, total: 2, error: null },
        queue: { count: 1, paused: 'stopped', failed: 0, running: true, stopping: false } }));
      await page.getByRole('button', { name: '■ Stop' }).waitFor({ timeout: 3000 });  // a new job while paused can be stopped
      assert.ok(await btn.isEnabled());
    });
  },
  async 'live: the installed list, search buttons and packs update while downloading'() {
    await withPage(state({ changes: { seq: 10, recent: [] } }), async (page, posts, setState) => {
      await page.locator('#mods li', { hasText: 'Sodium' }).waitFor({ timeout: 3000 });
      await page.locator('#results li', { hasText: 'Iris Shaders' }).waitFor({ timeout: 3000 });
      let packsAsked = 0;
      page.on('request', (r) => { if (r.url().endsWith('/api/packs')) packsAsked++; });
      // A mod lands on disk while the queue is still busy: it shows straight away, from disk.
      await page.route('**/api/installed?kind=mod&local=1', (r) => r.fulfill({ contentType: 'application/json', body: JSON.stringify({ items: [
        { file: 'sodium-1.jar', title: 'Sodium', project_id: 'AANobbMI', update: null },
        { file: 'iris.jar', title: 'Iris Shaders', project_id: 'P1', update: null }] }) }));
      setState(state({ task: { seq: 2, active: true, label: 'Installing Iris', done: 1, total: 3 },
        changes: { seq: 12, recent: [[11, 'queue'], [12, 'content']] } }));
      await page.locator('#mods li', { hasText: 'Iris Shaders' }).waitFor({ timeout: 3000 });
      assert.ok(await page.locator('#mods li', { hasText: 'Sodium' }).getByRole('button', { name: '⬆ Update' }).isVisible(),
        "Sodium keeps the update badge from the last full check");
      const btn = page.locator('#results li', { hasText: 'Iris Shaders' }).locator('.install-btn');
      await page.waitForFunction(() => document.querySelector('#results .install-btn').textContent === 'Installed', null, { timeout: 3000 });
      assert.ok(await btn.isDisabled());
      // A new pack appears (e.g. a modpack finished): the pack list reloads by itself.
      setState(state({ task: { seq: 2, active: true, label: 'Installing Iris', done: 2, total: 3 },
        changes: { seq: 13, recent: [[12, 'content'], [13, 'packs']] } }));
      await page.waitForFunction(() => true);
      for (let i = 0; i < 30 && !packsAsked; i++) await page.waitForTimeout(100);
      assert.ok(packsAsked > 0, 'packs reloaded');
      // Removed by hand in Explorer: the search button says Install again.
      await page.route('**/api/installed?kind=mod&local=1', (r) => r.fulfill({ contentType: 'application/json', body: JSON.stringify({ items: [
        { file: 'sodium-1.jar', title: 'Sodium', project_id: 'AANobbMI', update: null }] }) }));
      setState(state({ changes: { seq: 14, recent: [[14, 'content']] } }));
      await page.waitForFunction(() => document.querySelector('#results .install-btn').textContent === 'Install', null, { timeout: 3000 });
      assert.strictEqual(await page.locator('#mods li', { hasText: 'Iris Shaders' }).count(), 0);
    });
  },
  async 'live: nothing changed means nothing is reloaded'() {
    await withPage(state({ changes: { seq: 3, recent: [[3, 'content']] } }), async (page) => {
      await page.locator('#mods li', { hasText: 'Sodium' }).waitFor({ timeout: 3000 });
      let asked = 0;
      page.on('request', (r) => { if (r.url().includes('/api/installed')) asked++; });
      await page.waitForTimeout(2500);  // a couple of polls with the same number
      assert.strictEqual(asked, 0, 'already-seen changes are not acted on again');
    });
  },
  async 'paused downloads say so and can be resumed'() {
    await withPage(state({ task: { seq: 1, active: false } }), async (page, posts, setState) => {
      await page.waitForTimeout(600);
      setState(state({ task: { seq: 2, active: false, label: 'Installed Sodium', done: 1, total: 2, error: null, stopped: true },
        queue: { count: 1, paused: 'stopped', failed: 0, running: false } }));
      await page.getByText('Paused — it stays first in the queue').waitFor({ timeout: 3000 });
      await page.getByRole('button', { name: '▶ Resume' }).click();
      await page.waitForTimeout(200);
      assert.ok(posts.some((p) => p.path === '/api/queue/resume'));
    });
  },
  async 'Mods tab: five lists (modpack mods, your mods, resource packs, shaders, data packs)'() {
    MODPACK_INFO = { linked: true, title: 'Fab Opt', version_id: 'fo-1', version_number: '1.0', project_id: 'fo', can_update: true, files: 1 };
    MODS.mods[0].locked = true;
    OTHER_INSTALLED = {
      resourcepack: [{ file: 'faithful.zip', title: 'Faithful 32x', project_id: 'FA', version_number: '1.1', sha1: 'f1',
        update: { version_number: '1.2', filename: 'faithful-2.zip' } }],
      datapack: [{ file: 'terralith.zip', title: 'Terralith', project_id: 'TE', version_number: '2.5', sha1: 't1', update: null, world: 'My World' }],
    };
    try {
      await withPage(state(), async (page, posts) => {
        await page.getByRole('button', { name: /Mods from the modpack · Fab Opt/ }).waitFor({ timeout: 3000 });
        await page.getByText('Mods added by you · 1').waitFor({ timeout: 3000 });
        const rp = page.locator('#other-kinds ul[data-kind="resourcepack"]');
        await rp.getByText('Resource packs · 1').waitFor({ timeout: 3000 });
        await page.locator('#other-kinds ul[data-kind="shader"]').getByText('Shaders · 0').waitFor({ timeout: 3000 });
        assert.ok(await page.locator('#other-kinds ul[data-kind="shader"]').getByText('None yet.').isVisible());
        const dp = page.locator('#other-kinds ul[data-kind="datapack"]');
        await dp.getByText('Data packs · 1').waitFor({ timeout: 3000 });
        assert.ok(await dp.getByText('in world "My World"', { exact: false }).isVisible());
        // the full check gives the resource pack its own Update button
        await rp.getByRole('button', { name: '⬆ Update' }).click();
        await page.waitForTimeout(300);
        assert.deepStrictEqual(posts.find((p) => p.path === '/api/update-all').body, { kind: 'resourcepack', files: ['faithful.zip'], title: 'Faithful 32x' });
        await dp.getByRole('button', { name: 'Remove' }).click();
        await page.waitForTimeout(300);
        assert.deepStrictEqual(posts.find((p) => p.path === '/api/remove').body, { kind: 'datapack', file: 'terralith.zip', world: 'My World' });
        assert.strictEqual(await rp.locator('input.tick').count(), 0, 'no tick boxes in the other lists');
        // "Add shaders…" goes to the Shaders tab, which lists only shaders
        await page.getByRole('button', { name: 'Add shaders…' }).click();
        await page.waitForFunction(() => document.querySelector('[role=tab][data-kind=shader]').getAttribute('aria-selected') === 'true', null, { timeout: 2000 });
        assert.ok(await page.locator('#other-kinds').isHidden());
      });
    } finally { MODPACK_INFO = { linked: false }; delete MODS.mods[0].locked; OTHER_INSTALLED = {}; }
  },
  async 'modpack mods are a collapsed dropdown, remembered per pack'() {
    MODPACK_INFO = { linked: true, title: 'Fab Opt', version_id: 'fo-1', version_number: '1.0', project_id: 'fo', can_update: true, files: 1 };
    MODS.mods[0].locked = true;
    try {
      await withPage(state(), async (page) => {
        const toggle = page.getByRole('button', { name: /from the modpack/i });
        await toggle.waitFor({ timeout: 3000 });
        assert.strictEqual(await toggle.getAttribute('aria-expanded'), 'false');
        assert.ok(await page.getByText('1 file', { exact: false }).first().isVisible(), 'shows how many');
        assert.ok(await page.locator('#mods li', { hasText: 'Sodium' }).isHidden(), 'collapsed by default');
        assert.ok(await page.locator('#mods li', { hasText: 'handmade.jar' }).isVisible(), 'your mods are right there');
        await toggle.click();
        assert.ok(await page.locator('#mods li', { hasText: 'Sodium' }).isVisible());
        assert.strictEqual(await toggle.getAttribute('aria-expanded'), 'true');
        await page.reload();
        await page.getByRole('button', { name: /from the modpack/i }).waitFor({ timeout: 3000 });
        await page.locator('#mods li', { hasText: 'Sodium' }).waitFor({ timeout: 3000 });  // stayed open
      });
    } finally { MODPACK_INFO = { linked: false }; delete MODS.mods[0].locked; }
  },
  async 'locked copy asks for an access key and unlocks'() {
    const locked = { enabled: true, unlocked: false, reason: 'This copy of MC Helper needs an access key.', request: 'Steve 069a79f444e94726a5befca90e38aaf5' };
    await withPage(state({ access: locked }), async (page, posts, setState) => {
      await page.getByText('Access key needed').waitFor({ timeout: 3000 });
      assert.ok(!(await page.locator('#content').isVisible()), 'content hidden while locked');
      assert.ok(!(await page.locator('#play').isVisible()), 'play hidden while locked');
      await page.getByRole('button', { name: 'Copy' }).click();
      assert.deepStrictEqual(await page.evaluate(() => window.__copied), ['Steve 069a79f444e94726a5befca90e38aaf5']);
      await page.fill('#access-key', 'MCH1.abc.def');
      await page.getByRole('button', { name: 'Unlock' }).click();
      await page.waitForFunction(() => true);
      assert.ok(posts.some((p) => p.path === '/api/access/key' && p.body.key === 'MCH1.abc.def'));
      setState(state({ access: { enabled: true, unlocked: true } }));
      await page.locator('#content').waitFor({ state: 'visible', timeout: 4000 });
      assert.ok(!(await page.locator('#access').isVisible()));
    });
  },
  async 'tabs show how many updates are waiting'() {
    await withPage(state(), async (page) => {
      await page.locator('[role=tab][data-kind=mod] .tab-badge').waitFor({ timeout: 4000 });
      assert.strictEqual(await page.locator('[role=tab][data-kind=mod] .tab-badge').innerText(), '⬆1');
      assert.strictEqual(await page.locator('[role=tab][data-kind=shader] .tab-badge').count(), 0);
      await page.waitForTimeout(500);
      assert.ok(BROWSES.some((b) => b.installed === 'datapack'), 'every content tab was checked ' + JSON.stringify(BROWSES));
    });
  },
  async 'tick several mods for bulk actions; mod sets apply'() {
    await withPage(state(), async (page, posts) => {
      await page.getByLabel('Select Sodium').check({ timeout: 4000 });
      await page.getByLabel('Select handmade.jar').check();
      await page.getByText('2 selected').waitFor({ timeout: 2000 });
      assert.ok(await page.locator('#bulk-bar').getByRole('button', { name: 'Update (1)' }).isVisible());
      await page.locator('#bulk-bar').getByRole('button', { name: 'Turn off' }).click();
      await page.waitForTimeout(300);
      assert.deepStrictEqual(posts.find((p) => p.path === '/api/bulk').body,
        { kind: 'mod', action: 'off', items: [{ file: 'sodium-1.jar' }, { file: 'handmade.jar' }] });
      await page.locator('#bulk-bar').waitFor({ state: 'hidden', timeout: 2000 });
      await page.locator('#modset-select').selectOption('Shaders');
      await page.waitForTimeout(300);
      assert.deepStrictEqual(posts.find((p) => p.path === '/api/mod-sets/apply').body, { name: 'Shaders' });
    });
  },
  async 'search can be narrowed to a category'() {
    await withPage(state(), async (page) => {
      await page.waitForFunction(() => document.querySelectorAll('#category option').length === 3, null, { timeout: 4000 });
      await page.locator('#category').selectOption('optimization');
      await page.waitForTimeout(300);
      assert.strictEqual(BROWSES.filter((b) => 'page' in b).at(-1).category, 'optimization');
    });
  },
  async 'chooser: last played first, icons, sort by name'() {
    await withPage(state(), async (page) => {
      await page.getByRole('button', { name: /Choose modpack/ }).click();
      await page.locator('#chooser-list li').first().getByText('Old Forge').waitFor({ timeout: 3000 });
      await page.locator('#chooser-list li', { hasText: 'Old Forge' }).getByText(/Last played/).waitFor({ timeout: 2000 });
      await page.locator('#chooser-list li', { hasText: 'Old Forge' }).locator('img').waitFor({ timeout: 2000 });
      await page.locator('#chooser-sort').selectOption('name');
      await page.locator('#chooser-list li').first().getByText('Old Forge').waitFor({ timeout: 2000 });
      assert.ok((await page.locator('#chooser-list li').nth(1).innerText()).includes('Survival+'));
    });
  },
  async 'keyboard: Esc goes back, / jumps to search'() {
    await withPage(state(), async (page) => {
      await page.getByRole('button', { name: /Choose modpack/ }).click();
      await page.getByRole('button', { name: '+ Create new modpack' }).click();
      await page.keyboard.press('Escape');
      await page.getByRole('heading', { name: 'Choose a modpack' }).waitFor({ timeout: 2000 });
      await page.keyboard.press('Escape');
      await page.locator('#browse-area').waitFor({ state: 'visible', timeout: 2000 });
      assert.ok(await page.locator('#chooser-area').isHidden());
      await page.keyboard.press('/');
      assert.strictEqual(await page.evaluate(() => document.activeElement.id), 'q');
    });
  },
  async 'update MC Helper from a zip, then reload'() {
    await withPage(state(), async (page) => {
      const got = [];
      await page.route('**/api/self-update', (r) => { got.push(r.request().postDataBuffer().toString()); return r.fulfill({ contentType: 'application/json', body: JSON.stringify({ updated: 65, restarting: true }) }); });
      const input = page.locator('input[type=file][accept=".zip"]');
      await page.getByRole('button', { name: 'or from a zip…' }).click();
      assert.ok((await page.evaluate(() => window.__confirms)).some((c) => c.includes('modpacks, worlds, settings')));
      await input.setInputFiles({ name: 'mc-helper.zip', mimeType: 'application/zip', buffer: Buffer.from('PK zip') });
      await page.getByText('Updated 65 files — restarting…').waitFor({ timeout: 3000 });
      assert.deepStrictEqual(got, ['PK zip']);
      await page.waitForEvent('load', { timeout: 6000 });  // reloads once MC Helper answers again
    });
  },
  async 'installed list shows saved names and icons at once, then update checks'() {
    SLOW_INSTALLED = 1500;
    try {
      await withPage(state(), async (page) => {
        await page.route('**/api/installed?kind=mod&local=1', (r) => r.fulfill({ contentType: 'application/json', body: JSON.stringify({ items: [
          { file: 'sodium-1.jar', title: 'Sodium', project_id: 'AANobbMI', version_number: '0.6.0', icon_url: 'https://cdn.modrinth.com/data/AANobbMI/icon.png', update: null, pending: false, checking: true, locked: false },
        ] }) }));
        const row = page.locator('#mods li', { hasText: 'Sodium' });
        await row.getByText('Checking for updates…').waitFor({ timeout: 1200 });  // before Modrinth answers
        assert.strictEqual(await row.locator('img').getAttribute('src'), '/icon?u=https%3A%2F%2Fcdn.modrinth.com%2Fdata%2FAANobbMI%2Ficon.png');
        await row.getByRole('button', { name: '⬆ Update' }).waitFor({ timeout: 4000 });  // then the real check
      });
    } finally { SLOW_INSTALLED = 0; }
  },
  async 'accounts all on the account screen: switch, sign in again, add another'() {
    await withPage(state({ account: { username: 'Steve', email: 'steve@example.com' } }), async (page, posts, setState) => {
      await page.locator('#open-account').click();
      const alex = page.locator('.acct-list li', { hasText: 'Alex' });
      const steve = page.locator('.acct-list li', { hasText: 'Steve' });
      await steve.getByRole('button', { name: 'Sign in again' }).waitFor({ timeout: 3000 });
      await alex.getByRole('button', { name: 'Switch to this' }).click();
      await page.getByText(`Alex's sign-in has expired — click "Sign in again" next to it.`).waitFor({ timeout: 3000 });
      await page.locator('.acct-list li', { hasText: 'Alex' }).getByRole('button', { name: 'Sign in again' }).click();
      await page.waitForTimeout(300);
      assert.deepStrictEqual(posts.filter((p) => p.path === '/api/login').at(-1).body, { email: 'alex@example.com' });
      assert.ok((await page.evaluate(() => window.__opened)).some((u) => String(u).startsWith('https://login.live.com/')), "Microsoft's page opens");
      await page.getByText('Finish signing in in the Microsoft tab that opened (alex@example.com).').waitFor({ timeout: 2000 });
      setState(state({ account: { username: 'Steve', email: 'steve@example.com' }, signing_in: true }));
      await page.locator('#account-area').getByPlaceholder('Paste the address here').waitFor({ timeout: 3000 });
      setState(state({ account: { username: 'Steve', email: 'steve@example.com' } }));
      await page.getByRole('button', { name: '+ Add another account' }).click();
      await page.locator('#acct-email').fill('new@example.com');
      await page.locator('#account-area').getByRole('button', { name: 'Sign in', exact: true }).click();
      await page.waitForTimeout(300);
      assert.deepStrictEqual(posts.filter((p) => p.path === '/api/login').at(-1).body, { email: 'new@example.com' });
      assert.ok(await page.locator('#signin').isHidden(), 'the left sign-in card never opens');
    });
  },
  async 'modpack versions can be installed one by one'() {
    await withPage(state(), async (page, posts) => {
      await page.getByRole('button', { name: /Choose modpack/ }).click();
      await page.getByRole('button', { name: 'Browse modpacks' }).click();
      await page.locator('#results').getByText('Iris Shaders').click();
      await page.getByRole('tab', { name: 'Versions' }).click();
      const forge = page.locator('#dv-list li', { hasText: 'Oculus 1.6' });
      assert.ok(await forge.getByRole('button', { name: 'Install this version' }).isEnabled(), 'Forge modpacks are fine (a new pack is made)');
      await page.locator('#dv-list li', { hasText: 'Iris 1.8.0 beta' }).getByRole('button', { name: 'Install this version' }).click();
      await page.waitForTimeout(300);
      assert.deepStrictEqual(posts.find((p) => p.path === '/api/install-modpack').body,
        { project_id: 'P1', version_id: 'v1', title: 'Iris Shaders 1.8.0-beta' });
    });
  },
  async '3D skin: still until dragged, cape and walk toggles'() {
    const fs = require('fs');
    const data = (f) => 'data:image/png;base64,' + fs.readFileSync(path.join(__dirname, 'fixtures', f)).toString('base64');
    await withPage(state(), async (page) => {
      await page.route('**/api/skin', (r) => r.fulfill({ contentType: 'application/json', body: JSON.stringify({ name: 'Steve', skin_url: data('skin.png'), variant: 'slim',
        capes: [{ id: 'c1', alias: 'Test', active: true, url: data('cape.png') }, { id: 'c2', alias: 'Other', active: false, url: data('cape.png') }] }) }));
      await page.evaluate(() => { try { localStorage.removeItem('mch-3d'); } catch (_) {} });
      await page.locator('#open-account').click();
      await page.locator('.viewer-holder canvas').first().waitFor({ timeout: 8000 });
      await page.waitForFunction(() => window.mchViewer && window.mchViewer.playerObject.skin.visible !== undefined, null, { timeout: 8000 });
      const s0 = await page.evaluate(() => ({ auto: window.mchViewer.autoRotate, anim: !!window.mchViewer.animation,
        slim: window.mchViewer.playerObject.skin.modelType, cape: window.mchViewer.playerObject.cape.visible }));
      assert.deepStrictEqual(s0, { auto: false, anim: false, slim: 'slim', cape: true }, 'still, slim arms, worn cape shown');
      await page.getByLabel('Show cape').uncheck();
      await page.getByLabel('Walk').check();
      const s1 = await page.evaluate(() => ({ anim: window.mchViewer.animation instanceof window.skinview3d.WalkingAnimation, cape: window.mchViewer.playerObject.cape.visible }));
      assert.strictEqual(s1.cape, false);
      assert.ok(s1.anim, 'walking');
      assert.strictEqual(await page.evaluate(() => localStorage.getItem('mch-3d')), '{"cape":false,"walk":true}', 'remembered');
    });
  },
  async '3D skin without WebGL: plain-canvas 3D you can turn, and the reason is logged'() {
    const fs = require('fs');
    const data = (f) => 'data:image/png;base64,' + fs.readFileSync(path.join(__dirname, 'fixtures', f)).toString('base64');
    await withPage(state(), async (page, posts) => {
      await page.addInitScript(() => {
        const real = HTMLCanvasElement.prototype.getContext;
        HTMLCanvasElement.prototype.getContext = function (t, ...a) { return /webgl/.test(t) ? null : real.call(this, t, ...a); };
      });
      await page.reload();
      await page.route('**/api/skin', (r) => r.fulfill({ contentType: 'application/json', body: JSON.stringify({ name: 'Steve', skin_url: data('skin.png'), variant: 'classic', capes: [] }) }));
      await page.locator('#open-account').click();
      await page.getByText('Simple 3D view: WebGL is switched off in this Firefox.').waitFor({ timeout: 8000 });
      const canvas = page.locator('.viewer-holder canvas.skinbox');
      assert.ok(await canvas.isVisible(), 'the plain-canvas 3D view instead');
      const yaw0 = await page.evaluate(() => window.mchBox.yaw);
      const b = await canvas.boundingBox();
      await page.mouse.move(b.x + 100, b.y + 150); await page.mouse.down(); await page.mouse.move(b.x + 180, b.y + 150, { steps: 5 }); await page.mouse.up();
      assert.ok(await page.evaluate((y) => window.mchBox.yaw > y + 0.5, yaw0), 'dragging turns it');
      await page.getByLabel('Walk').check();
      assert.ok(await page.evaluate(() => window.mchBox.walk));
      assert.ok(posts.some((p) => p.path === '/api/log/page' && p.body.text.includes('WebGL')), 'the reason goes to the Log tab');
    });
  },
  async 'update from GitHub: no token box; updates and reloads'() {
    await withPage(state(), async (page, posts) => {
      let refused = true;
      await page.route('**/api/update/check', (r) => r.fulfill({ contentType: 'application/json', body: JSON.stringify(!refused
        ? { latest: { sha: 'abc1234ffff', short: 'abc1234', message: 'feat: something new', date: '2026-12-02T10:00:00Z' }, current: '0000000aaaa', up_to_date: false }
        : { error: 'GitHub won\'t give out the repository — is it still public?', private: true }) }));
      await page.route('**/api/update/github', (r) => r.fulfill({ contentType: 'application/json', body: JSON.stringify({ updated: 70, version: 'abc1234', restarting: true }) }));
      await page.getByRole('button', { name: 'Check for updates' }).click();
      await page.getByText('is it still public?').waitFor({ timeout: 3000 });
      assert.strictEqual(await page.getByPlaceholder(/token/i).count(), 0, 'no token box any more');
      assert.strictEqual(await page.getByRole('button', { name: 'Save token' }).count(), 0);
      refused = false;
      await page.getByRole('button', { name: 'Check for updates' }).click();
      await page.getByText('New version:').waitFor({ timeout: 3000 });
      await page.getByText('feat: something new (abc1234').waitFor({ timeout: 2000 });
      await page.getByText('You have 0000000.').waitFor({ timeout: 2000 });
      await page.getByRole('button', { name: 'Update now' }).click();
      await page.getByText('Updated to abc1234 (70 files) — restarting…').waitFor({ timeout: 3000 });
      await page.waitForEvent('load', { timeout: 6000 });
    });
  },
  async 'very slow speeds show whole bytes'() {
    await withPage(state({ task: { seq: 1, active: true, label: 'Downloaded a.jar', done: 1, total: 3, error: null,
      bytes: { done: 2560.75, total: 5242880, speed: 300.234394 } } }), async (page) => {
      await page.getByText('Downloaded a.jar (1 of 3) · 3 KB / 5.0 MB · 0.0% · 300 B/s').waitFor({ timeout: 3000 });
    });
  },
  async 'failed downloads have Retry (in the error and in the queue)'() {
    await withPage(state({ task: { seq: 1, active: false } }), async (page, posts, setState) => {
      await page.waitForTimeout(600);
      setState(state({ task: { seq: 2, active: false, label: 'Install Iris', done: 0, total: 1, error: 'Download failed (HTTP 503)', retry_id: 'f1' },
        queue: { count: 0, paused: null, failed: 1, running: false } }));
      await page.locator('#error').getByText('Download failed (HTTP 503)').waitFor({ timeout: 3000 });
      await page.locator('#error').getByRole('button', { name: '↻ Retry' }).click();
      await page.waitForTimeout(300);
      assert.deepStrictEqual(posts.filter((p) => p.path === '/api/queue/retry').at(-1).body, { id: 'f1' });
      await page.route('**/api/queue', (r) => r.fulfill({ contentType: 'application/json', body: JSON.stringify({ items: [], paused: null,
        failed: [{ id: 'f2', label: 'Install Sodium into Survival+', error: 'Modrinth answered HTTP 500', can_retry: true },
          { id: 'f3', label: 'Old import', error: 'gone', can_retry: false }] }) }));
      await page.getByRole('button', { name: /Queue:/ }).click();
      await page.getByRole('button', { name: 'Retry Install Sodium into Survival+' }).click();
      await page.waitForTimeout(300);
      assert.deepStrictEqual(posts.filter((p) => p.path === '/api/queue/retry').at(-1).body, { id: 'f2' });
      assert.strictEqual(await page.getByRole('button', { name: 'Retry Old import' }).count(), 0, "can't be retried: no button");
    });
  },
  async 'the queue screen has Pause and Resume'() {
    const item = (running) => ({ id: 'a', label: 'Install Iris into Survival+', running, progress: running ? null : { done: 3, total: 10 } });
    const running = { items: [item(true), { id: 'b', label: 'Install Sodium', running: false }], paused: null, stopping: false, failed: [] };
    const stopping = { ...running, paused: 'stopped', stopping: true };
    const paused = { items: [item(false), { id: 'b', label: 'Install Sodium', running: false }], paused: 'stopped', stopping: false, failed: [] };
    let now = running;
    await withPage(state({ task: { seq: 2, active: true, label: 'Install Iris', done: 3, total: 10 }, queue: { count: 1, paused: null, failed: 0, running: true } }),
      async (page, posts, setState) => {
        await page.route('**/api/queue**', (r) => {
          const p = new globalThis.URL(r.request().url()).pathname;
          if (p === '/api/queue/stop') { posts.push({ path: p }); now = stopping; }
          if (p === '/api/queue/resume') { posts.push({ path: p }); now = running; }
          return r.fulfill({ contentType: 'application/json', body: JSON.stringify(now) });
        });
        await page.getByRole('button', { name: /Queue:/ }).click();
        await page.getByRole('button', { name: '⏸ Pause' }).click();
        await page.getByRole('button', { name: 'Pausing…' }).waitFor({ timeout: 3000 });
        assert.ok(await page.getByRole('button', { name: 'Pausing…' }).isDisabled());
        assert.ok(posts.some((p) => p.path === '/api/queue/stop'));
        now = paused;  // the step has wound down
        setState(state({ task: { seq: 2, active: false, stopped: true }, queue: { count: 2, paused: 'stopped', failed: 0, running: false } }));
        await page.locator('#queue-area').getByRole('button', { name: '▶ Resume' }).click();
        await page.getByRole('button', { name: '⏸ Pause' }).waitFor({ timeout: 3000 });
        assert.ok(posts.some((p) => p.path === '/api/queue/resume'));
      });
  },
  async 'CurseForge mode: search opens CurseForge, paste a link, install the right file'() {
    await withPage(state(), async (page, posts) => {
      await page.route('**/api/settings', (r) => r.fulfill({ contentType: 'application/json', body: JSON.stringify({ parallel: 16, search_source: 'curseforge' }) }));
      await page.route('**/api/cf/lookup**', (r) => r.fulfill({ contentType: 'application/json', body: JSON.stringify({
        id: 238222, title: 'Just Enough Items (JEI)', summary: 'View Items and Recipes', icon: null, url: 'https://www.curseforge.com/minecraft/mc-mods/jei',
        kind: 'mod', pack: { name: 'Survival+', mc_version: '1.21.1', loader: 'fabric' },
        best: { id: 2, name: 'jei-1.21.1-fabric-19.64.jar', type: 'release', size: 1415600 },
        files: [{ id: 1, name: 'jei-1.21.1-fabric-19.65.jar', type: 'beta', date: '2026-11-01T00:00:00Z' },
          { id: 2, name: 'jei-1.21.1-fabric-19.64.jar', type: 'release', size: 1415600, date: '2026-10-01T00:00:00Z' }] }) }));
      await page.reload();
      await page.getByRole('heading', { name: 'Browse CurseForge' }).waitFor({ timeout: 4000 });
      assert.ok(await page.locator('#results').isHidden(), 'no Modrinth results');
      await page.locator('#q').fill('jei');
      await page.locator('#q').press('Enter');
      const opened = await page.evaluate(() => window.__opened);
      assert.ok(opened.some((u) => /curseforge\.com\/minecraft\/search\?.*class=mc-mods.*version=1\.21\.1.*gameFlavorsIds=4.*search=jei/.test(String(u))), opened.join(' '));
      await page.locator('#cf-link').fill('https://www.curseforge.com/minecraft/mc-mods/jei');
      await page.getByRole('button', { name: 'Look up' }).click();
      await page.getByText('Just Enough Items (JEI)').waitFor({ timeout: 3000 });
      await page.getByText('File for Survival+ (Minecraft 1.21.1 · Fabric):').waitFor({ timeout: 2000 });
      assert.strictEqual(await page.locator('#cf-result select').inputValue(), '2', 'the newest release is picked');
      await page.locator('#cf-result').getByRole('button', { name: 'Install' }).click();
      await page.waitForTimeout(300);
      assert.deepStrictEqual(posts.find((p) => p.path === '/api/cf/install').body,
        { kind: 'mod', project_id: 238222, file_id: 2, name: 'jei-1.21.1-fabric-19.64.jar', size: 1415600, title: 'Just Enough Items (JEI)' });
    });
  },
  async 'Modrinth: paste a link (in the link box or the search box), install it or the version it names'() {
    await withPage(state(), async (page, posts) => {
      const answer = (link) => link.includes('/mod/sodium/version/')
        ? { project_id: 'AANobbMI', slug: 'sodium', title: 'Sodium', description: 'Fast', icon_url: null, downloads: 100, kind: 'mod', installed: false,
          url: 'https://modrinth.com/mod/sodium', fit_note: null, version_fit_note: "This version isn't made for Minecraft 1.21.1.",
          version: { id: 'v26', version_number: '0.8.0', game_versions: ['26.3'], loaders: ['fabric'], size: 1048576 * 2 }, pack: { name: 'Survival+' } }
        : link.includes('modpack')
          ? { project_id: 'fo1', slug: 'fo', title: 'Fabulously Optimized', description: 'Pack', icon_url: null, downloads: 9, kind: 'modpack', url: 'https://modrinth.com/modpack/fo',
            version: { id: 'fov6', version_number: '6.2.0', game_versions: ['1.21.1'], loaders: ['fabric'] }, pack: {} }
          : { project_id: 'AANobbMI', slug: 'sodium', title: 'Sodium', description: 'Fast', icon_url: null, downloads: 100, kind: 'mod', installed: false,
            url: 'https://modrinth.com/mod/sodium', fit_note: null, version_fit_note: null, version: null, pack: { name: 'Survival+' } };
      const asked = [];
      await page.route('**/api/mr/lookup**', (r) => { const link = new (require('url').URL)(r.request().url()).searchParams.get('link'); asked.push(link); r.fulfill({ contentType: 'application/json', body: JSON.stringify(answer(link)) }); });
      await page.locator('#mr-link').waitFor({ timeout: 4000 });
      await page.locator('#mr-link').fill('https://modrinth.com/mod/sodium');
      await page.locator('#mr-box').getByRole('button', { name: 'Look up' }).click();
      await page.locator('#mr-result .mr-card').waitFor({ timeout: 3000 }).catch(async (e) => { throw new Error(e.message + ' HTML: ' + await page.locator('#mr-box').innerHTML()); });
      await page.locator('#mr-result').getByRole('button', { name: 'Install', exact: true }).click();
      await page.waitForTimeout(300);
      assert.deepStrictEqual(posts.find((p) => p.path === '/api/install').body, { kind: 'mod', project_id: 'AANobbMI', title: 'Sodium' });

      // A version link that doesn't fit: that button is off, the normal Install still works.
      await page.locator('#q').fill('https://modrinth.com/mod/sodium/version/0.8.0');
      await page.locator('#q').press('Enter');
      await page.getByText("This version isn't made for Minecraft 1.21.1.", { exact: false }).waitFor({ timeout: 3000 });
      assert.ok(await page.getByRole('button', { name: 'Install 0.8.0' }).isDisabled());
      assert.ok(await page.locator('#mr-result').getByText('2.0 MB', { exact: false }).count());
      assert.ok(!(await page.locator('#mr-result').getByRole('button', { name: 'Install', exact: true }).isDisabled()));
      assert.strictEqual(asked.at(-1), 'https://modrinth.com/mod/sodium/version/0.8.0', 'the search box looked the link up instead of searching');

      // A modpack version link installs that version.
      await page.locator('#mr-link').fill('https://modrinth.com/modpack/fo/version/6.2.0');
      await page.locator('#mr-link').press('Enter');
      await page.getByRole('button', { name: 'Install 6.2.0' }).click();
      await page.waitForTimeout(300);
      assert.deepStrictEqual(posts.find((p) => p.path === '/api/install-modpack').body, { project_id: 'fo1', version_id: 'fov6', title: 'Fabulously Optimized' });
    });
  },
  async 'Add a file…: picks a file, says where it went, or why not'() {
    await withPage(state(), async (page) => {
      const sent = [];
      let answer = { status: 200, body: { kind: 'resourcepack', label: 'resource pack', file: 'faithful.zip', folder: 'resourcepacks', replaced: false } };
      await page.route('**/api/add-file**', async (r) => {
        sent.push({ name: new (require('url').URL)(r.request().url()).searchParams.get('name'), size: (r.request().postDataBuffer() || Buffer.alloc(0)).length });
        await r.fulfill({ status: answer.status, contentType: 'application/json', body: JSON.stringify(answer.body) });
      });
      const pick = async (name) => {
        const [chooser] = await Promise.all([page.waitForEvent('filechooser'), page.getByRole('button', { name: 'Add a file…' }).click()]);
        await chooser.setFiles({ name, mimeType: 'application/zip', buffer: Buffer.from('PK-fake-file') });
      };
      await pick('faithful.zip');
      await page.getByText("✓ Added faithful.zip — it's a resource pack, so it went into resource packs.").waitFor({ timeout: 3000 });
      assert.deepStrictEqual(sent[0], { name: 'faithful.zip', size: 12 });
      const colour = () => page.locator('#add-file-note').evaluate((n) => getComputedStyle(n).color);
      const ok = await page.evaluate(() => { const b = document.createElement('span'); b.className = 'badge ok'; document.body.append(b); const c = getComputedStyle(b).color; b.remove(); return c; });
      assert.strictEqual(await colour(), ok, 'success is green (like "✓ Up to date")');
      answer = { status: 400, body: { error: "stuff.zip isn't a mod, resource pack, shader or data pack — nothing inside says what it is" } };
      await pick('stuff.zip');
      await page.getByText("✗ stuff.zip isn't a mod, resource pack, shader or data pack").waitFor({ timeout: 3000 });
      assert.notStrictEqual(await colour(), ok, 'a refusal is not green');
    });
  },
  async 'errors are shown'() {
    await withPage(state({ error: 'Sign-in expired — click Sign in again' }), async (page) => {
      await page.getByText('Sign-in expired').waitFor({ timeout: 3000 });
    });
  },
};

(async () => {
  const srv = spawn('python3', [path.join(ROOT, 'app', 'server.py'), '--no-browser'], { stdio: 'ignore' });
  let failed = 0;
  try {
    await waitForServer();
    for (const [name, fn] of Object.entries(tests)) {
      try { await fn(); console.log('ok   ', name); } catch (e) { failed++; console.log('FAIL ', name, '\n     ', e.message.split('\n').slice(0, 12).join(' / ')); }
    }
  } finally {
    srv.kill();
  }
  console.log(failed ? `${failed} failed` : 'all passed');
  process.exit(failed ? 1 : 0);
})();
