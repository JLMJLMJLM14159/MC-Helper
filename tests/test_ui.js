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
function packsBody() {
  return PACKS || { selected: 'survival', packs: [
    { folder: 'survival', name: 'Survival+', mc_version: '1.21.1', loader: 'fabric' },
    { folder: 'old', name: 'Old Forge', mc_version: '1.12.2', loader: 'forge' }] };
}

async function withPage(apiState, fn) {
  const browser = await chromium.launch();
  const page = await browser.newPage();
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
      ? { fabric: null, neoforge: null, forge: '14.23.5.2859' } : { fabric: '0.16.9', neoforge: '21.1.268', forge: '52.0.1' } });
    if (u.pathname === '/api/packs' && req.method() === 'POST') return json({ pack: { folder: 'new', name: 'New' } });
    if (u.pathname === '/api/packs/delete') return route.fulfill({ status: 400, contentType: 'application/json', body: JSON.stringify({ error: 'Close Minecraft before deleting a modpack' }) });
    if (u.pathname === '/api/mods') return json(MODS);
    if (u.pathname === '/api/search') return json({ results: [{ project_id: 'P1', title: 'Iris Shaders', description: 'shaders', icon_url: null, installed: false }] });
    if (u.pathname === '/api/login') return json({ auth_url: 'https://login.live.com/oauth20_authorize.srf?x=1' });
    if (u.pathname === '/api/install') return json({ added: ['iris.jar'] });
    return json({ ok: true });
  });
  await page.addInitScript(() => {
    window.__opened = []; window.open = (u) => { window.__opened.push(u); return null; };
    window.__confirms = []; window.confirm = (m) => { window.__confirms.push(m); return true; };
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
    await withPage(state({ extension_connected: false }), async (page) => {
      await page.getByText('extension not connected', { exact: false }).waitFor({ timeout: 3000 });
    });
  },
  async 'shows signed-in name and version'() {
    await withPage(state(), async (page) => {
      await page.getByText('Steve').waitFor({ timeout: 3000 });
      await page.getByText('Survival+').first().waitFor({ timeout: 3000 });
    });
  },
  async 'lists mods with update badge and unknown mod'() {
    await withPage(state(), async (page) => {
      await page.getByText('Sodium').waitFor({ timeout: 5000 });
      await page.getByText('Update available').waitFor({ timeout: 3000 });
      await page.getByText('handmade.jar').waitFor({ timeout: 3000 });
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
      assert.ok(await page.getByRole('button', { name: /Play/ }).isDisabled());
      await page.getByText('42%').waitFor({ timeout: 3000 });
    });
  },
  async 'sign in opens microsoft page in a new tab'() {
    await withPage(state({ account: null }), async (page, posts) => {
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
      assert.deepStrictEqual(posts.find((p) => p.path === '/api/install').body, { project_id: 'P1' });
    });
  },
  async 'pack selector lists packs and selects'() {
    await withPage(state(), async (page, posts) => {
      const sel = page.locator('#pack');
      await page.waitForFunction(() => document.querySelectorAll('#pack option').length === 2, null, { timeout: 3000 });
      assert.ok((await sel.textContent()).includes('Old Forge (1.12.2 · Forge)'));
      await sel.selectOption('old');
      await page.waitForTimeout(300);
      assert.deepStrictEqual(posts.find((p) => p.path === '/api/packs/select').body, { folder: 'old' });
      await page.getByRole('button', { name: /Play Survival\+/ }).waitFor({ timeout: 3000 });
    });
  },
  async 'new pack form disables unavailable loaders and creates'() {
    await withPage(state(), async (page, posts) => {
      await page.getByRole('button', { name: '+ New' }).click();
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
      await page.waitForFunction(() => document.querySelectorAll('#pack option').length === 2, null, { timeout: 3000 });
      await page.getByRole('button', { name: 'Delete' }).click();
      await page.waitForTimeout(2500);  // several polls
      await page.getByText('Close Minecraft before deleting').waitFor({ timeout: 500 });
    });
  },
  async 'delete and pack switch disabled while playing'() {
    await withPage(state({ busy: true, status: 'Minecraft is running (Survival+)' }), async (page) => {
      await page.waitForTimeout(800);
      assert.ok(await page.getByRole('button', { name: 'Delete' }).isDisabled());
      assert.ok(await page.locator('#pack').isDisabled());
    });
  },
  async 'delete asks to confirm then posts'() {
    await withPage(state(), async (page, posts) => {
      await page.waitForFunction(() => document.querySelectorAll('#pack option').length === 2, null, { timeout: 3000 });
      await page.getByRole('button', { name: 'Delete' }).click();
      await page.waitForTimeout(300);
      const confirms = await page.evaluate(() => window.__confirms);
      assert.ok(confirms[0].includes('deleted-packs'), confirms[0]);
      assert.deepStrictEqual(posts.find((p) => p.path === '/api/packs/delete').body, { folder: 'survival' });
    });
  },
  async 'no packs shows the create form and disables play'() {
    PACKS = { selected: null, packs: [] };
    try {
      await withPage(state({ pack: null }), async (page) => {
        await page.getByText('Create your first modpack').waitFor({ timeout: 3000 });
        assert.ok(await page.locator('#new-name').isVisible());
        assert.ok(await page.getByRole('button', { name: /Play/ }).isDisabled());
      });
    } finally { PACKS = null; }
  },
  async 'search placeholder follows the pack'() {
    await withPage(state({ pack: { folder: 'old', name: 'Old Forge', mc_version: '1.12.2', loader: 'forge' } }), async (page) => {
      await page.getByPlaceholder('Search Modrinth (Forge, 1.12.2)…').waitFor({ timeout: 3000 });
    });
  },
  async 'switching pack clears old search results'() {
    await withPage(state(), async (page, posts, setState) => {
      await page.locator('#q').fill('iris');
      await page.locator('#q').press('Enter');
      await page.getByText('Iris Shaders').waitFor({ timeout: 3000 });
      setState(state({ pack: { folder: 'old', name: 'Old Forge', mc_version: '1.12.2', loader: 'forge' } }));
      await page.waitForTimeout(1500);
      assert.strictEqual(await page.locator('#results li').count(), 0);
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
      try { await fn(); console.log('ok   ', name); } catch (e) { failed++; console.log('FAIL ', name, '\n     ', e.message.split('\n')[0]); }
    }
  } finally {
    srv.kill();
  }
  console.log(failed ? `${failed} failed` : 'all passed');
  process.exit(failed ? 1 : 0);
})();
