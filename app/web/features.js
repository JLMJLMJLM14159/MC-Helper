// MC Helper page: details view, crash box, Pack tab, account and skin.
// Uses helpers from the main page script ($, el, call, state, kind, selectTab, contentAction, …).

const LOADER_LABELS = { fabric: 'Fabric', neoforge: 'NeoForge', forge: 'Forge', quilt: 'Quilt', vanilla: 'Vanilla', minecraft: 'Minecraft', iris: 'Iris', optifine: 'OptiFine', datapack: 'Data pack' };
const kids = (...a) => a.filter((x) => x != null);  // replaceChildren() would print null as text
const fmtDate = (iso) => (iso ? new Date(iso).toLocaleDateString(undefined, { year: 'numeric', month: 'short', day: 'numeric' }) : '');
const fmtPlay = (s) => { const h = Math.floor(s / 3600); const m = Math.floor((s % 3600) / 60); return h ? `${h}h ${m}m` : `${m}m`; };

function markdown(text) {
  const html = DOMPurify.sanitize(marked.parse(text || ''), { USE_PROFILES: { html: true } });
  const div = document.createElement('div');
  div.innerHTML = html;
  div.querySelectorAll('a').forEach((a) => { a.target = '_blank'; a.rel = 'noopener noreferrer'; });
  return div;
}

// Only open http(s) links from Modrinth data (never javascript:, data:, file: …).
// Aikar's G1 flags, trimmed for playing (not servers): smoother garbage collection pauses.
const PERFORMANCE_JVM = '-XX:+UseG1GC -XX:+ParallelRefProcEnabled -XX:MaxGCPauseMillis=200 -XX:+UnlockExperimentalVMOptions '
  + '-XX:+DisableExplicitGC -XX:G1NewSizePercent=30 -XX:G1MaxNewSizePercent=40 -XX:G1HeapRegionSize=8M -XX:G1ReservePercent=20 '
  + '-XX:G1HeapWastePercent=5 -XX:G1MixedGCCountTarget=4 -XX:InitiatingHeapOccupancyPercent=15 -XX:G1MixedGCLiveThresholdPercent=90 '
  + '-XX:G1RSetUpdatingPauseTimePercent=5 -XX:SurvivorRatio=32 -XX:+PerfDisableSharedMem -XX:MaxTenuringThreshold=1';

function safeUrl(url) {
  try { return ['http:', 'https:'].includes(new URL(String(url)).protocol); } catch (_) { return false; }
}

function closeOverlays() {
  const c = $('content');
  c.classList.remove('overlay');
  for (const id of ['details', 'skin-area', 'elsewhere-area', 'chooser-area', 'newpack-area', 'queue-area', 'account-area', 'export-area']) $(id).hidden = true;
  c.querySelectorAll(':scope > [data-hidden-by-overlay]').forEach((n) => { n.hidden = false; n.removeAttribute('data-hidden-by-overlay'); });
}

function showOverlay(id) {
  closeOverlays();
  for (const n of $('content').children) {
    if (n.id !== id && !n.hidden) { n.hidden = true; n.setAttribute('data-hidden-by-overlay', ''); }
  }
  $(id).hidden = false;
  window.scrollTo && $('content').scrollIntoView({ block: 'start' });
}

// ---------- details view ----------
let dv = null;  // { id, kind, project, tab, pins }

async function openDetails(projectId, k) {
  dv = { id: projectId, kind: k, project: null, tab: 'description', pins: {} };
  const box = $('details');
  box.replaceChildren(el('button', { onclick: closeDetails }, '← Back'), el('p', { class: 'muted' }, 'Loading from Modrinth…'));
  showOverlay('details');
  try {
    dv.project = await call('GET', `/api/project?id=${encodeURIComponent(projectId)}`);
    if (state.pack && k !== 'modpack') {
      try { dv.pins = (await call('GET', '/api/pins')).pins || {}; } catch (_) { dv.pins = {}; }
    }
    renderDetails();
  } catch (e) {
    box.replaceChildren(el('button', { onclick: closeDetails }, '← Back'), el('p', { class: 'banner err' }, `Couldn't load: ${e.message}`));
  }
}

function closeDetails() { dv = null; closeOverlays(); }

function compatNote(p) {
  const pack = state.pack;
  if (!pack || dv.kind === 'modpack') return null;
  const mcOk = (p.game_versions || []).includes(pack.mc_version);
  const loaderOk = dv.kind !== 'mod' || (p.loaders || []).includes(pack.loader);
  if (mcOk && loaderOk) return null;
  return el('p', { class: 'banner warn' }, `This doesn't list support for your modpack (${pack.mc_version} · ${LOADER_LABELS[pack.loader] || pack.loader}).`);
}

function versionRange(list) {
  const rel = (list || []).filter((v) => /^\d+(\.\d+)+$/.test(v));
  if (!rel.length) return (list || []).slice(-1).join('');
  return rel.length === 1 ? rel[0] : `${rel[0]} – ${rel[rel.length - 1]}`;
}

function renderDetails() {
  const p = dv.project;
  const box = $('details');
  const installBtn = el('button', { class: 'primary' }, dv.kind === 'modpack' ? 'Install modpack' : 'Install');
  installBtn.addEventListener('click', () => {
    installBtn.disabled = true;
    (dv.kind === 'modpack' ? contentAction('POST', '/api/install-modpack', { project_id: p.id, title: p.title })
      : contentAction('POST', '/api/install', { kind: dv.kind, project_id: p.id, title: p.title }))
      .then((res) => { if (res && res.queued) installBtn.textContent = `Queued (#${res.position})`; });
  });
  const elsewhereBtn = elsewhereFor(dv.kind, p.id);
  const links = [['Source', p.source_url], ['Issues', p.issues_url], ['Wiki', p.wiki_url], ['Discord', p.discord_url]]
    .filter(([, url]) => safeUrl(url)).map(([label, url]) => el('a', { href: url, target: '_blank', rel: 'noopener noreferrer' }, label));
  const header = el('div', { class: 'row', style: 'align-items: flex-start; gap: 14px; margin: 10px 0;' },
    p.icon_url ? el('img', { src: iconSrc(p.icon_url), alt: '', style: 'width: 64px; height: 64px; border-radius: 10px;' }) : el('div', { class: 'ph', style: 'width: 64px; height: 64px; border-radius: 10px; background: var(--line);' }),
    el('div', { class: 'grow' },
      el('h2', { style: 'margin: 0;' }, p.title),
      el('div', { class: 'muted' }, p.description || ''),
      el('div', { class: 'muted', style: 'font-size: 13px; margin-top: 4px;' },
        (p.members || []).length ? `by ${(p.members || []).map((m) => m.username).join(', ')} · ` : '',
        `⬇ ${fmtCount(p.downloads || 0)} · ♥ ${fmtCount(p.followers || 0)} · Updated ${fmtDate(p.updated)}`,
        p.license && p.license.id ? ` · ${p.license.id}` : ''),
      el('div', { class: 'chips', style: 'margin-top: 6px;' },
        ...(p.loaders || []).map((l) => el('span', { class: 'chip' }, LOADER_LABELS[l] || l)),
        el('span', { class: 'chip' }, `Minecraft ${versionRange(p.game_versions)}`),
        ...(p.categories || []).map((c) => el('span', { class: 'chip' }, c))),
      links.length ? el('div', { class: 'row', style: 'margin-top: 6px; gap: 12px;' }, ...links) : null),
    el('div', { style: 'display: grid; gap: 6px;' }, installBtn, elsewhereBtn));
  const subTabs = [['description', 'Description'], ['versions', 'Versions'], ['gallery', `Gallery (${(p.gallery || []).length})`],
    ['dependencies', 'Dependencies'], ...(dv.kind === 'modpack' ? [['included', 'Included mods']] : [])];
  const bar = el('div', { class: 'tabs', role: 'tablist' }, ...subTabs.map(([key, label]) => {
    const b = el('button', { role: 'tab', 'aria-selected': String(dv.tab === key) }, label);
    b.addEventListener('click', () => { dv.tab = key; renderDetails(); });
    return b;
  }));
  const body = el('div', { id: 'dv-body' });
  box.replaceChildren(...kids(el('button', { onclick: closeDetails }, '← Back'), header, compatNote(p), bar, body));
  ({ description: dvDescription, versions: dvVersions, gallery: dvGallery, dependencies: dvDependencies, included: dvIncluded })[dv.tab](body);
}

function dvDescription(body) {
  const d = markdown(dv.project.body);
  d.className = 'body';
  body.append(d);
}

function dvGallery(body) {
  const g = (dv.project.gallery || []).filter((img) => safeUrl(img.url));
  if (!g.length) { body.append(el('p', { class: 'muted' }, 'No pictures.')); return; }
  body.append(el('div', { class: 'gallery' }, ...g.map((img) => el('figure', { style: 'margin: 0;' },
    el('a', { href: img.url, target: '_blank', rel: 'noopener noreferrer' }, el('img', { src: img.url, alt: img.title || '', loading: 'lazy' })),
    img.title ? el('figcaption', { class: 'muted', style: 'font-size: 13px;' }, img.title) : null))));
}

async function dvDependencies(body) {
  body.append(el('p', { class: 'muted' }, 'Loading…'));
  const pack = state.pack;
  const q = new URLSearchParams({ id: dv.project.id, ...(pack && dv.kind === 'mod' ? { loader: pack.loader, mc: pack.mc_version } : {}) });
  try {
    const { items } = await call('GET', '/api/dependencies?' + q);
    body.replaceChildren(items.length ? el('ul', {}, ...items.map((d) => el('li', { class: 'mod' }, icon(d.icon_url),
      el('div', { class: 'grow' }, el('div', { class: 'title clickable', onclick: () => openDetails(d.id, 'mod') }, d.title)),
      el('span', { class: 'badge ' + (d.type === 'required' ? 'up' : 'muted') }, d.type)))) : el('p', { class: 'muted' }, 'Needs nothing else.'));
  } catch (e) { body.replaceChildren(el('p', { class: 'muted' }, `Couldn't load: ${e.message}`)); }
}

async function dvIncluded(body) {
  body.append(el('p', { class: 'muted' }, 'Loading…'));
  try {
    const { items } = await call('GET', `/api/included?id=${encodeURIComponent(dv.project.id)}`);
    body.replaceChildren(el('p', { class: 'muted' }, `${items.length} mods`), el('ul', {}, ...items.map((m) => el('li', { class: 'mod' }, icon(m.icon_url),
      el('div', { class: 'grow' }, el('div', { class: 'title clickable', onclick: () => openDetails(m.id, 'mod') }, m.title), el('div', { class: 'sub' }, m.description))))));
  } catch (e) { body.replaceChildren(el('p', { class: 'muted' }, `Couldn't load: ${e.message}`)); }
}

let dvFilter = null;
function dvVersions(body) {
  const p = dv.project;
  const pack = state.pack;
  if (!dvFilter || dvFilter.id !== p.id) {
    dvFilter = { id: p.id, loader: pack && (p.loaders || []).includes(pack.loader) && dv.kind === 'mod' ? pack.loader : '',
      mc: pack && (p.game_versions || []).includes(pack.mc_version) ? pack.mc_version : '', channel: '', page: 1 };
  }
  const sel = (id, label, options, value) => {
    const s = el('select', { id, 'aria-label': label }, el('option', { value: '' }, `All ${label.toLowerCase()}`),
      ...options.map((o) => el('option', { value: o }, LOADER_LABELS[o] || o)));
    s.value = value;
    s.addEventListener('change', () => { dvFilter[{ 'dv-loader': 'loader', 'dv-mc': 'mc', 'dv-channel': 'channel' }[id]] = s.value; dvFilter.page = 1; loadVersions(); });
    return s;
  };
  body.append(el('div', { class: 'row', style: 'margin-bottom: 8px;' },
    sel('dv-loader', 'Loaders', p.loaders || [], dvFilter.loader),
    sel('dv-mc', 'Versions', [...(p.game_versions || [])].reverse(), dvFilter.mc),
    sel('dv-channel', 'Channels', ['release', 'beta', 'alpha'], dvFilter.channel)),
  el('ul', { id: 'dv-list' }), el('nav', { id: 'dv-pager', class: 'row', style: 'justify-content: center;' }));
  loadVersions();
}

async function loadVersions() {
  const list = $('dv-list');
  if (!list) return;
  list.replaceChildren(el('li', { class: 'muted' }, 'Loading…'));
  const q = new URLSearchParams({ id: dv.project.id, page: String(dvFilter.page) });
  for (const k of ['loader', 'mc', 'channel']) if (dvFilter[k]) q.set(k, dvFilter[k]);
  try {
    const res = await call('GET', '/api/versions-of?' + q);
    list.replaceChildren(...res.items.map(versionRow));
    if (!res.items.length) list.append(el('li', { class: 'muted' }, 'No versions match.'));
    const pager = $('dv-pager');
    pager.replaceChildren();
    if (res.pages > 1) {
      const b = (label, p, dis) => { const x = el('button', { onclick: () => { dvFilter.page = p; loadVersions(); } }, label); x.disabled = dis; return x; };
      pager.append(b('‹', res.page - 1, res.page <= 1), el('span', { class: 'muted' }, `Page ${res.page} of ${res.pages}`), b('›', res.page + 1, res.page >= res.pages));
    }
  } catch (e) { list.replaceChildren(el('li', { class: 'muted' }, `Couldn't load: ${e.message}`)); }
}

// Does this version fit the selected modpack? Mods (and anything a loader has to load)
// must match exactly; resource packs and shaders only get a warning.
function versionFit(v, pack, k) {
  const mcs = v.game_versions || [];
  const loaders = v.loaders || [];
  const mcOk = mcs.includes(pack.mc_version);
  const loaderName = LOADER_LABELS[pack.loader] || pack.loader;
  let loaderOk = true;
  if (k === 'mod') loaderOk = loaders.includes(pack.loader);
  else if (k === 'datapack') loaderOk = loaders.includes('datapack') || loaders.includes(pack.loader);
  else if (k === 'shader' && pack.loader === 'vanilla') loaderOk = loaders.includes('vanilla');
  const needs = [mcOk ? null : versionRange(mcs), loaderOk ? null : loaders.map((l) => LOADER_LABELS[l] || l).join(' / ')].filter(Boolean).join(' · ');
  const strict = k === 'mod' || k === 'datapack' || (k === 'shader' && pack.loader === 'vanilla');
  if (mcOk && loaderOk) return { ok: true };
  if (strict || !loaderOk) {
    return { ok: false, why: `Doesn't fit ${pack.name} (Minecraft ${pack.mc_version} · ${loaderName}) — this version is for ${needs}` };
  }
  return { ok: true, warn: `Made for ${versionRange(mcs)} — it may still work in ${pack.mc_version}` };
}

function versionRow(v) {
  const typeBadge = el('span', { class: 'chip', style: v.version_type === 'release' ? '' : 'color: var(--up);' }, v.version_type);
  const changelog = el('div', { class: 'changelog', hidden: '' });
  const title = el('div', { class: 'title clickable' }, v.name || v.version_number);
  title.addEventListener('click', () => {
    if (!changelog.children.length) changelog.append(v.changelog ? markdown(v.changelog) : el('span', { class: 'muted' }, 'No changelog.'));
    changelog.hidden = !changelog.hidden;
  });
  const buttons = [];
  let fitNote = null;
  if (dv.kind === 'modpack') {
    const usable = (v.loaders || []).some((l) => ['fabric', 'neoforge', 'forge'].includes(l));
    const inst = el('button', { title: 'Makes a new modpack with this version' }, 'Install this version');
    if (!usable) {
      inst.disabled = true;
      fitNote = el('div', { class: 'fit-note' }, `Uses ${(v.loaders || []).map((l) => LOADER_LABELS[l] || l).join(', ') || 'a loader'} — MC Helper can't install that`);
    }
    inst.addEventListener('click', () => {
      inst.disabled = true;
      contentAction('POST', '/api/install-modpack', { project_id: dv.project.id, version_id: v.id, title: `${dv.project.title} ${v.version_number}` })
        .then((r) => { if (r && r.queued) inst.textContent = `Queued (#${r.position})`; });
    });
    buttons.push(inst);
  } else if (state.pack) {
    const fit = versionFit(v, state.pack, dv.kind);
    const inst = el('button', {}, 'Install this version');
    if (!fit.ok) {
      inst.disabled = true;
      inst.title = fit.why;
      fitNote = el('div', { class: 'fit-note' }, fit.why);
    } else if (fit.warn) {
      fitNote = el('div', { class: 'fit-note warn' }, fit.warn);
    }
    inst.addEventListener('click', () => {
      inst.disabled = true;
      contentAction('POST', '/api/install-version', { kind: dv.kind, version_id: v.id })
        .then((r) => { if (r && r.queued) inst.textContent = `Queued (#${r.position})`; });
    });
    buttons.push(inst);
    if (dv.kind === 'mod') {
      const pinned = dv.pins[dv.project.id] === v.id;
      const pin = el('button', { title: 'Update all will keep this version' }, pinned ? 'Unpin' : 'Pin');
      pin.addEventListener('click', async () => {
        try { dv.pins = (await call('POST', '/api/pin', { project_id: dv.project.id, version_id: pinned ? null : v.id })).pins || {}; } catch (e) { showError(e.message); }
        loadVersions();
      });
      buttons.push(pin);
    }
  }
  return el('li', { class: 'mod', style: 'flex-wrap: wrap;' },
    el('div', { class: 'grow' }, title,
      el('div', { class: 'sub' }, `${v.version_number} · ${versionRange(v.game_versions)} · ${(v.loaders || []).map((l) => LOADER_LABELS[l] || l).join(', ')} · ${fmtDate(v.date_published)} · ⬇ ${fmtCount(v.downloads || 0)}`),
      fitNote, changelog),
    typeBadge, ...buttons);
}

// ---------- modpack (locked content) ----------
let modpackInfo = null;

async function loadModpackInfo() {
  if (!state.pack) { modpackInfo = null; return; }
  try { modpackInfo = await call('GET', '/api/modpack-info'); } catch (_) { modpackInfo = null; }
}

function modpackHeader(count, open, onToggle) {
  const mp = modpackInfo;
  const head = el('li', { class: 'section-head' });
  const toggle = el('button', { class: 'mp-toggle', 'aria-expanded': String(!!open) },
    el('span', { class: 'caret', 'aria-hidden': 'true' }, '▸'),
    `${kind === 'mod' ? 'Mods from' : 'From'} the modpack · ${mp.title}${mp.version_number ? ' ' + mp.version_number : ''} 🔒`,
    el('span', { class: 'muted', style: 'font-weight: 400;' }, ` · ${count} ${count === 1 ? 'file' : 'files'}`));
  toggle.addEventListener('click', () => {
    const now = toggle.getAttribute('aria-expanded') !== 'true';
    toggle.setAttribute('aria-expanded', String(now));
    onToggle(now);
  });
  const controls = el('div', { class: 'row', style: 'margin-top: 6px;' });
  const picker = el('div', { class: 'row', style: 'margin-top: 6px;', hidden: '' });
  if (mp.can_update) {
    controls.append(el('button', { onclick: async () => {
      picker.hidden = false;
      picker.replaceChildren(el('span', { class: 'muted' }, 'Loading versions…'));
      try {
        const { items } = await call('GET', '/api/modpack-versions');
        const sel = el('select', { id: 'mp-version', 'aria-label': 'Modpack version' },
          ...items.map((v) => el('option', { value: v.id }, `${v.name || v.version_number}${v.id === mp.version_id ? ' (installed)' : ''} · ${versionRange(v.game_versions)} · ${fmtDate(v.date_published)}`)));
        const go = el('button', { class: 'primary' }, 'Update to this version');
        go.addEventListener('click', () => {
          if (sel.value === mp.version_id) return;
          go.disabled = true;
          contentAction('POST', '/api/modpack/update', { version_id: sel.value });
        });
        picker.replaceChildren(sel, go, el('span', { class: 'muted', style: 'font-size: 13px;' }, 'Your added mods, worlds and changed configs are kept.'));
      } catch (e) { picker.replaceChildren(el('span', { class: 'muted' }, `Couldn't load versions: ${e.message}`)); }
    } }, 'Update modpack'));
  }
  controls.append(el('button', { onclick: async () => {
    if (!confirm(`Unlink "${mp.title}"? Its mods become normal mods you can remove or update, but you can't update the modpack anymore.`)) return;
    try { await call('POST', '/api/modpack/unlink'); } catch (e) { showError(e.message); }
    loadMods();
  } }, 'Unlink'));
  head.append(toggle, controls, picker);
  return head;
}

// ---------- turning a mod on/off ----------
async function toggleMod(file) {
  try { await call('POST', '/api/toggle', { kind: 'mod', file }); } catch (e) { showError(e.message); }
  if (kind === 'mod') loadMods();
}

// ---------- crash box ----------
function renderCrash() {
  const box = $('crash-box');
  const c = state.crash;
  if (!c) { box.hidden = true; box.dataset.key = ''; return; }
  const key = `${c.file}|${c.summary}`;
  if (box.dataset.key === key && !box.hidden) return;
  box.dataset.key = key;
  box.replaceChildren(...kids(
    el('b', {}, 'Minecraft crashed'), el('div', {}, c.summary || ''),
    c.error ? el('div', { style: 'font-size: 13px; overflow-wrap: anywhere;' }, c.error) : null,
    ...(c.suspects || []).map((s) => el('div', { class: 'row', style: 'margin-top: 6px;' }, `Likely cause: ${s.id}`,
      s.file ? el('button', { onclick: () => toggleMod(s.file) }, `Turn off ${s.file}`) : null)),
    el('div', { class: 'row', style: 'margin-top: 8px;' }, el('button', { onclick: showCrashReport }, 'Show crash report'))));
  box.hidden = false;
}

async function showCrashReport() {
  selectTab('log');
  const pre = $('crash-text');
  try {
    const { text } = await call('GET', '/api/crash');
    pre.textContent = text || 'No crash report file was written — see the Game lines below.';
  } catch (e) { pre.textContent = `Couldn't load the crash report: ${e.message}`; }
  pre.hidden = false;
}

// ---------- Pack tab ----------
function readFileB64(file) {
  return new Promise((resolve, reject) => {
    const r = new FileReader();
    r.onload = () => {
      const bytes = new Uint8Array(r.result);
      let bin = '';
      for (let i = 0; i < bytes.length; i += 0x8000) bin += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
      resolve(btoa(bin));
    };
    r.onerror = () => reject(new Error('Could not read the file'));
    r.readAsArrayBuffer(file);
  });
}

function filePicker(accept, onFile) {
  const input = el('input', { type: 'file', accept, hidden: '' });
  input.addEventListener('change', () => { if (input.files[0]) onFile(input.files[0]); input.value = ''; });
  return input;
}

async function renderPackTab() {
  const area = $('pack-area');
  const pack = state.pack;
  if (!pack) { area.replaceChildren(el('p', { class: 'muted' }, 'Create a modpack first.')); return; }
  area.replaceChildren(el('p', { class: 'muted' }, 'Loading…'));
  let info;
  try { info = await call('GET', '/api/pack-info'); } catch (e) { area.replaceChildren(el('p', { class: 'muted' }, e.message)); return; }
  const iconImg = el('div', { style: 'width: 64px; height: 64px; border-radius: 10px; background: var(--line);' });
  if (info.has_icon) {
    call('GET', `/api/pack-icon?folder=${encodeURIComponent(pack.folder)}`).then((r) => {
      if (r.png_b64) iconImg.replaceWith(el('img', { src: `data:image/png;base64,${r.png_b64}`, alt: '', style: 'width: 64px; height: 64px; border-radius: 10px;' }));
    }).catch(() => {});
  }
  const iconInput = filePicker('image/png', async (f) => {
    try {
      await call('POST', '/api/pack-icon', { png_b64: await readFileB64(f) });
      if (state.pack) delete packIconCache[state.pack.folder];
      renderPackTab();
    } catch (e) { showError(e.message); }
  });
  const exportBtn = el('button', { onclick: openExport }, 'Export .mrpack…');
  const stats = info.stats || {};
  const header = el('div', { class: 'row', style: 'gap: 14px; align-items: center;' }, iconImg,
    el('div', { class: 'grow' }, el('h2', { style: 'margin: 0;' }, pack.name),
      el('div', { class: 'muted' }, `${pack.mc_version} · ${LOADER_LABELS[pack.loader] || pack.loader}`),
      el('div', { class: 'muted', style: 'font-size: 13px;' }, `Played ${fmtPlay(stats.play_seconds || 0)}` + (stats.last_played ? ` · Last played ${fmtDate(stats.last_played)}` : ' · Not played yet'))),
    el('div', { class: 'row' }, el('button', { onclick: () => iconInput.click() }, 'Change icon'), iconInput, exportBtn,
      el('button', { onclick: () => contentAction('POST', '/api/open-folder', { which: 'pack' }) }, 'Open modpack folder')));

  const st = info.settings || {};
  const field = (id, label, value, placeholder) => el('label', {}, label, el('input', { id, type: 'text', value: value == null ? '' : String(value), placeholder }));
  const settings = el('div', { class: 'pk-section' }, el('h3', {}, 'Settings'),
    el('div', { class: 'grid2' }, field('ps-memory', 'Memory', st.memory, '4G (default)'), field('ps-w', 'Window width', st.width, 'Minecraft default'),
      field('ps-h', 'Window height', st.height, 'Minecraft default')),
    el('label', { style: 'display: grid; gap: 4px; font-size: 13px; color: var(--muted); margin-top: 8px;' }, 'Extra Java options',
      el('input', { id: 'ps-jvm', type: 'text', value: st.jvm_args || '', placeholder: 'e.g. -XX:+UseZGC' })),
    el('div', { class: 'row', style: 'margin-top: 6px; font-size: 13px;' },
      el('button', { onclick: () => { $('ps-jvm').value = PERFORMANCE_JVM; } }, 'Use performance options'),
      el('span', { class: 'muted' }, 'Tuned garbage collection (Aikar\'s flags) — can smooth out stutter; won\'t speed up start-up. Click Save settings after.')),
    el('div', { class: 'row', style: 'margin-top: 8px;' }, el('button', { class: 'primary', onclick: saveSettings }, 'Save settings')));

  const notes = el('div', { class: 'pk-section' }, el('h3', {}, 'Notes'), el('textarea', { id: 'ps-notes' }),
    el('div', { class: 'row', style: 'margin-top: 8px;' }, el('button', { onclick: async () => {
      try { await call('POST', '/api/pack-info', { notes: $('ps-notes').value }); } catch (e) { showError(e.message); }
    } }, 'Save notes')));
  const worldsSec = el('div', { class: 'pk-section' }, el('div', { class: 'row', style: 'justify-content: space-between;' }, el('h3', {}, 'Worlds'),
    el('button', { onclick: () => contentAction('POST', '/api/open-folder', { which: 'saves' }) }, 'Open folder')),
    el('ul', { id: 'pk-worlds' }), el('h3', { style: 'margin-top: 10px;' }, 'Backups'), el('ul', { id: 'pk-backups' }));
  const shotsSec = el('div', { class: 'pk-section' }, el('div', { class: 'row', style: 'justify-content: space-between;' }, el('h3', {}, 'Screenshots'),
    el('button', { onclick: () => contentAction('POST', '/api/open-folder', { which: 'screenshots' }) }, 'Open folder')),
    el('div', { id: 'pk-shots', class: 'shots' }), el('div', { id: 'pk-shot-big' }));
  const serversSec = el('div', { class: 'pk-section' }, el('h3', {}, 'Multiplayer servers'), el('ul', { id: 'pk-servers' }),
    el('div', { class: 'row', style: 'margin-top: 8px;' }, el('input', { id: 'sv-name', type: 'text', placeholder: 'Name' }),
      el('input', { id: 'sv-ip', type: 'text', placeholder: 'Address (e.g. play.example.net)' }),
      el('button', { onclick: () => serverAction('/api/servers/add', { name: $('sv-name').value, ip: $('sv-ip').value }) }, 'Add server')));
  area.replaceChildren(header, settings, notes, worldsSec, shotsSec, serversSec);
  $('ps-notes').value = info.notes || '';
  loadWorlds();
  loadShots();
  loadServers();
}

async function saveSettings() {
  const v = (id) => $(id).value.trim();
  try {
    await call('POST', '/api/pack-info', { settings: { memory: v('ps-memory') || null, jvm_args: v('ps-jvm'), width: v('ps-w') || null, height: v('ps-h') || null } });
  } catch (e) { showError(e.message); }
}

async function loadWorlds() {
  try {
    const { worlds, backups } = await call('GET', '/api/worlds');
    $('pk-worlds').replaceChildren(...worlds.map((w) => el('li', { class: 'mod' },
      el('div', { class: 'grow' }, el('div', { class: 'title' }, w.name), el('div', { class: 'sub' }, `${w.folder} · ${fmtBytes(w.size)} · Last played ${fmtDate(w.last_played)}`)),
      el('button', { onclick: () => contentAction('POST', '/api/worlds/backup', { world: w.folder }) }, 'Back up'),
      el('button', { onclick: async () => {
        if (!confirm(`Move "${w.name}" to deleted-worlds? It isn't erased.`)) return;
        try { await call('POST', '/api/worlds/delete', { world: w.folder }); } catch (e) { showError(e.message); }
        loadWorlds();
      } }, 'Delete'))));
    if (!worlds.length) $('pk-worlds').append(el('li', { class: 'muted' }, 'No worlds yet.'));
    $('pk-backups').replaceChildren(...backups.map((b) => el('li', { class: 'mod' },
      el('div', { class: 'grow' }, el('div', { class: 'title' }, b.world), el('div', { class: 'sub' }, `${b.file} · ${fmtBytes(b.size)}`)),
      el('button', { onclick: async () => {
        try { const r = await call('POST', '/api/worlds/restore', { file: b.file }); showError(null); $('pk-backups').prepend(el('li', { class: 'muted' }, `Restored as "${r.folder}"`)); } catch (e) { showError(e.message); }
        loadWorlds();
      } }, 'Restore'))));
    if (!backups.length) $('pk-backups').append(el('li', { class: 'muted' }, 'No backups yet.'));
  } catch (e) { $('pk-worlds').replaceChildren(el('li', { class: 'muted' }, e.message)); }
}

async function loadShots() {
  const grid = $('pk-shots');
  try {
    const { shots } = await call('GET', '/api/screenshots');
    grid.replaceChildren();
    if (!shots.length) { grid.append(el('p', { class: 'muted', style: 'grid-column: 1 / -1;' }, 'No screenshots yet (press F2 in game).')); return; }
    for (const s of shots.slice(0, 24)) {
      const img = el('img', { alt: s.file, title: s.file, class: 'clickable' });
      grid.append(img);
      call('GET', `/api/screenshot?file=${encodeURIComponent(s.file)}`).then((r) => {
        img.src = `data:image/png;base64,${r.png_b64}`;
        img.addEventListener('click', () => $('pk-shot-big').replaceChildren(el('img', { src: img.src, alt: s.file, style: 'width: 100%; margin-top: 8px;' }),
          el('div', { class: 'row' }, el('span', { class: 'muted' }, s.file), el('button', { onclick: async () => {
            if (!confirm(`Delete ${s.file}?`)) return;
            try { await call('POST', '/api/screenshots/delete', { file: s.file }); } catch (e) { showError(e.message); }
            $('pk-shot-big').replaceChildren();
            loadShots();
          } }, 'Delete'))));
      }).catch(() => {});
    }
    if (shots.length > 24) grid.append(el('p', { class: 'muted' }, `+${shots.length - 24} more — use Open folder`));
  } catch (e) { grid.replaceChildren(el('p', { class: 'muted' }, e.message)); }
}

async function serverAction(path, body) {
  try { await call('POST', path, body); if (path.endsWith('/add')) { $('sv-name').value = ''; $('sv-ip').value = ''; } } catch (e) { showError(e.message); }
  loadServers();
}

async function loadServers() {
  try {
    const { servers } = await call('GET', '/api/servers');
    $('pk-servers').replaceChildren(...servers.map((s) => el('li', { class: 'mod' },
      el('div', { class: 'grow' }, el('div', { class: 'title' }, s.name), el('div', { class: 'sub' }, s.ip)),
      el('button', { 'aria-label': `Move ${s.name} up`, onclick: () => serverAction('/api/servers/move', { index: s.index, delta: -1 }) }, '↑'),
      el('button', { 'aria-label': `Move ${s.name} down`, onclick: () => serverAction('/api/servers/move', { index: s.index, delta: 1 }) }, '↓'),
      el('button', { onclick: () => {
        const name = prompt('Server name:', s.name); if (name === null) return;
        const ip = prompt('Server address:', s.ip); if (ip === null) return;
        serverAction('/api/servers/update', { index: s.index, name, ip });
      } }, 'Edit'),
      el('button', { onclick: () => { if (confirm(`Remove ${s.name}?`)) serverAction('/api/servers/remove', { index: s.index }); } }, 'Remove'))));
    if (!servers.length) $('pk-servers').append(el('li', { class: 'muted' }, 'No servers yet.'));
  } catch (e) { $('pk-servers').replaceChildren(el('li', { class: 'muted' }, e.message)); }
}

// ---------- account tab: who's signed in, switch account, skin and cape ----------
let accountSub = 'skin';
let skinInfo = null;

function openAccount(sub) {
  if (sub) accountSub = sub;
  showOverlay('account-area');
  renderAccountTab();
}
$('open-account').addEventListener('click', () => openAccount());

// The little face on the Account card (from the skin, fetched once per account).
let faceFor = null;
let faceSkin = null;
async function drawAccountFace() {
  const a = state.account;
  if (!a || faceFor === a.email) return;
  faceFor = a.email;
  try { faceSkin = await call('GET', '/api/skin'); } catch (_) { faceSkin = null; }
  paintFace();
}
function paintFace() {
  const box = $('account-face');
  box.replaceChildren(faceSkin && faceSkin.skin_url ? skinFront(iconSrc(faceSkin.skin_url), faceSkin.variant === 'slim', 2) : el('div', { class: 'ph', style: 'width: 32px; height: 64px;' }));
}
const openSkin = () => openAccount('skin');  // (older callers)

// The front of a player, drawn from a skin texture (64×64, or old 64×32).
function skinFront(src, slim, scale = 6) {
  const c = el('canvas', { class: 'skin-front', width: 16 * scale, height: 32 * scale, role: 'img', 'aria-label': 'Your skin' });
  const img = new Image();
  img.onload = () => {
    const g = c.getContext('2d');
    g.imageSmoothingEnabled = false;
    const old = img.height === img.width / 2;
    const k = img.width / 64;  // HD skins
    const part = (sx, sy, w, h, dx, dy, flip) => {
      if (!w) return;
      g.save();
      if (flip) { g.translate((dx + w) * scale, dy * scale); g.scale(-1, 1); g.drawImage(img, sx * k, sy * k, w * k, h * k, 0, 0, w * scale, h * scale); }
      else g.drawImage(img, sx * k, sy * k, w * k, h * k, dx * scale, dy * scale, w * scale, h * scale);
      g.restore();
    };
    const aw = slim ? 3 : 4;
    part(8, 8, 8, 8, 4, 0); part(40, 8, 8, 8, 4, 0);                  // head + hat
    part(20, 20, 8, 12, 4, 8);                                         // body
    part(44, 20, aw, 12, 4 - aw, 8);                                   // right arm
    part(4, 20, 4, 12, 4, 20);                                         // right leg
    if (old) { part(44, 20, aw, 12, 12, 8, true); part(4, 20, 4, 12, 8, 20, true); }
    else {
      part(36, 52, aw, 12, 12, 8); part(20, 52, 4, 12, 8, 20);           // left arm, left leg
      part(20, 36, 8, 12, 4, 8); part(44, 36, aw, 12, 4 - aw, 8);       // jacket, right sleeve
      part(52, 52, aw, 12, 12, 8); part(4, 36, 4, 12, 4, 20); part(4, 52, 4, 12, 8, 20);  // left sleeve, trousers
    }
  };
  img.src = src;
  return c;
}

function capeFront(url) {
  return el('div', { class: 'cape-front', style: `background-image: url("${iconSrc(url)}")` });
}

async function renderAccountTab() {
  const area = $('account-area');
  const a = state.account;
  const back = () => el('button', { onclick: () => { closeOverlays(); selectTab(kind === 'modpack' ? 'mod' : kind); } }, '← Back');
  if (!a) {
    area.replaceChildren(back(), el('h2', {}, 'Account'), el('p', { class: 'muted' }, 'Not signed in — sign in on the left.'));
    return;
  }
  area.replaceChildren(back(), el('h2', {}, 'Account'), el('p', { class: 'muted' }, 'Loading…'));
  try { skinInfo = await call('GET', '/api/skin'); } catch (e) { skinInfo = { error: e.message }; }
  if ($('account-area').hidden) return;
  if (!knownAccounts.length) { try { knownAccounts = (await call('GET', '/api/accounts')).accounts; } catch (_) {} }
  drawAccountTab();
}

function drawAccountTab() {
  const area = $('account-area');
  const a = state.account || {};
  const sk = skinInfo || {};
  const face = sk.skin_url ? skinFront(iconSrc(sk.skin_url), sk.variant === 'slim', 2) : el('div', { class: 'ph', style: 'width: 32px; height: 64px;' });
  const others = knownAccounts.filter((x) => !x.current);
  const head = el('div', { class: 'acct-head' }, face,
    el('div', {}, el('div', {}, el('b', { style: 'font-size: 18px;' }, a.username || '')),
      el('div', { class: 'muted', style: 'font-size: 13px;' }, `${a.email || ''} · Minecraft: Java Edition`)));
  const accounts = accountsSection(a, others);
  const subtabs = el('div', { class: 'subtabs', role: 'tablist' }, ...[['skin', 'Skin'], ['cape', `Cape${(sk.capes || []).length ? ` (${sk.capes.length})` : ''}`]].map(([key, label]) =>
    el('button', { role: 'tab', 'aria-selected': String(accountSub === key), onclick: () => { accountSub = key; drawAccountTab(); } }, label)));
  const body = sk.error ? el('p', { class: 'banner err' }, sk.error) : accountSub === 'cape' ? capeSection(sk) : skinSection(sk);
  faceSkin = sk.error ? faceSkin : sk;  // keep the card's face in step with changes made here
  paintFace();
  area.replaceChildren(el('button', { onclick: () => { closeOverlays(); selectTab(kind === 'modpack' ? 'mod' : kind); } }, '← Back'),
    el('h2', {}, 'Account'), head, accounts, el('h3', { style: 'margin-top: 18px;' }, 'Skin & cape'),
    el('p', { class: 'muted', style: 'font-size: 13px; margin: 0;' }, 'These change your account everywhere: every modpack, other launchers and servers.'),
    el('div', { class: 'skin-layout' }, sk.error ? '' : viewerBox(sk), el('div', { class: 'grow', style: 'min-width: 240px;' }, subtabs, body)));
}

// ---------- accounts, all on the account screen ----------
let acctNote = '';
let addingAccount = false;

async function reSignIn(email) {
  addingAccount = false;
  acctNote = `Finish signing in in the Microsoft tab that opened (${email}).`;
  const err = await signInWith(email);  // (still inside the click, so the tab may open)
  if (err) acctNote = err;
  drawAccountTab();
}

function accountsSection(a, others) {
  const row = (x, current) => el('li', {},
    el('div', { class: 'grow' }, el('b', {}, x.username), el('div', { class: 'sub' }, `${x.email || ''}${current ? ' · signed in now' : ''}`)),
    current ? null : el('button', { onclick: () => switchAccount(x) }, 'Switch to this'),
    el('button', { title: `Open Microsoft's sign-in page for ${x.email}`, onclick: () => reSignIn(x.email) }, 'Sign in again'),
    current ? null : el('button', { onclick: async () => {
      if (!confirm(`Forget ${x.username} (${x.email}) on this computer?`)) return;
      try { knownAccounts = (await call('POST', '/api/accounts/forget', { email: x.email })).accounts; } catch (e) { acctNote = e.message; }
      drawAccountTab();
    } }, 'Remove'));
  let add;
  if (addingAccount) {
    const input = el('input', { id: 'acct-email', type: 'email', placeholder: 'Microsoft account email', autocomplete: 'email' });
    const go = el('button', { class: 'primary' }, 'Sign in');
    go.addEventListener('click', () => {
      const email = input.value.trim();
      if (!email) { input.focus(); return; }
      reSignIn(email);
    });
    input.addEventListener('keydown', (e) => { if (e.key === 'Enter') go.click(); });
    add = el('div', { class: 'row', style: 'max-width: 560px;' }, input, go,
      el('button', { onclick: () => { addingAccount = false; drawAccountTab(); } }, 'Cancel'));
    setTimeout(() => input.focus());
  } else {
    add = el('button', { class: 'pill', onclick: () => { addingAccount = true; acctNote = ''; drawAccountTab(); } }, '+ Add another account');
  }
  let paste = null;
  if (state.signing_in) {  // Microsoft's page can't always report back by itself
    const box = el('input', { type: 'text', placeholder: 'Paste the address here' });
    paste = el('div', { class: 'banner', style: 'max-width: 560px;' },
      el('p', { style: 'margin: 0 0 6px; font-size: 13px;' }, "If this doesn't update by itself after you sign in, copy the full address of the page you end up on and paste it here:"),
      el('div', { class: 'row' }, box, el('button', { onclick: async () => {
        try { await call('POST', '/api/login/complete', { pasted: box.value }); } catch (e) { acctNote = e.message; }
        poll();
      } }, 'Done')));
  }
  return el('div', {}, el('h3', {}, 'Accounts on this computer'),
    el('ul', { class: 'acct-list' }, row(a, true), ...others.map((x) => row(x, false))),
    acctNote ? el('p', { class: 'muted', id: 'acct-note', style: 'font-size: 13px;' }, acctNote) : null,
    paste, add);
}

async function switchAccount(x) {
  acctNote = `Checking ${x.username}'s sign-in through Firefox…`;
  drawAccountTab();
  try {
    const r = await call('POST', '/api/accounts/use', { email: x.email });
    acctNote = r.ok ? '' : `${x.username}'s sign-in has expired — click "Sign in again" next to it.`;
  } catch (e) { acctNote = e.message; }
  knownAccounts = [];
  faceFor = null;
  await poll();
  renderAccountTab();
}

// ---------- 3D skin viewer (skinview3d, bundled; flat picture if 3D isn't available) ----------
const view3d = { cape: true, walk: false, preview: undefined };
try {
  const saved = JSON.parse(localStorage.getItem('mch-3d') || '{}');
  if (typeof saved.cape === 'boolean') view3d.cape = saved.cape;
  if (typeof saved.walk === 'boolean') view3d.walk = saved.walk;
} catch (_) { /* private window etc. */ }
let viewer3d = null;
let viewerBroken = false;
let svLoading = null;

function loadSkinview() {
  if (window.skinview3d) return Promise.resolve();
  if (!svLoading) {
    svLoading = new Promise((resolve, reject) => {
      const tag = document.createElement('script');
      tag.src = '/vendor/skinview3d.bundle.js';
      tag.onload = resolve;
      tag.onerror = () => reject(new Error('3D viewer missing'));
      document.head.append(tag);
    });
  }
  return svLoading;
}

function wornCape(sk) {
  const c = (sk.capes || []).find((x) => x.active);
  return c ? c.url : null;
}

let box2d = null;  // the plain-canvas 3D view (skinbox.js), when Firefox has no WebGL

function loadScript(src, ready) {
  if (ready()) return Promise.resolve();
  return new Promise((resolve, reject) => {
    const tag = document.createElement('script');
    tag.src = src;
    tag.onload = resolve;
    tag.onerror = () => reject(new Error(`${src} missing`));
    document.head.append(tag);
  });
}

function apply3d() {
  const sk = skinInfo || {};
  if (box2d && sk.skin_url) {
    const cape = view3d.preview !== undefined ? view3d.preview : wornCape(sk);
    box2d.loadSkin(iconSrc(sk.skin_url), sk.variant === 'slim');
    box2d.loadCape(view3d.cape && cape ? iconSrc(cape) : null);
    box2d.setWalk(view3d.walk);
    return;
  }
  if (!viewer3d || !sk.skin_url) return;
  viewer3d.loadSkin(iconSrc(sk.skin_url), { model: sk.variant === 'slim' ? 'slim' : 'default' });
  const cape = view3d.preview !== undefined ? view3d.preview : wornCape(sk);
  viewer3d.loadCape(view3d.cape && cape ? iconSrc(cape) : null);
  if (view3d.walk) {
    if (!(viewer3d.animation instanceof skinview3d.WalkingAnimation)) viewer3d.animation = new skinview3d.WalkingAnimation();
  } else {
    viewer3d.animation = null;
    if (viewer3d.playerObject && viewer3d.playerObject.resetJoints) viewer3d.playerObject.resetJoints();
  }
}

function viewerBox(sk) {
  const flat = sk.skin_url ? skinFront(iconSrc(sk.skin_url), sk.variant === 'slim', 6) : el('p', { class: 'muted' }, 'Default skin');
  const holder = el('div', { class: 'viewer-holder' }, flat);
  const toggle = (label, key) => {
    const box = el('input', { type: 'checkbox' });
    box.checked = view3d[key];
    box.addEventListener('change', () => {
      view3d[key] = box.checked;
      try { localStorage.setItem('mch-3d', JSON.stringify({ cape: view3d.cape, walk: view3d.walk })); } catch (_) {}
      apply3d();
    });
    return el('label', {}, box, ` ${label}`);
  };
  const toggles = el('div', { class: 'viewer-toggles' }, toggle('Show cape', 'cape'), toggle('Walk', 'walk'));
  const hint = el('div', { class: 'muted', style: 'font-size: 12px;' }, 'Drag to turn · scroll to zoom');
  toggles.hidden = hint.hidden = true;
  const box = el('div', { class: 'viewer-box' }, holder, toggles, hint,
    el('span', { class: 'muted', style: 'font-size: 13px;' }, sk.variant === 'slim' ? 'Slim (Alex) arms' : 'Classic (Steve) arms'));
  const showToggles = () => { toggles.hidden = hint.hidden = false; };
  // No WebGL in this Firefox: the same player drawn with the plain 2D canvas (skinbox.js).
  const simple3d = (why) => {
    loadScript('/vendor/skinbox.js', () => !!window.SkinBox).then(() => {
      if (!box2d) box2d = new window.SkinBox(220, 300);
      window.mchBox = box2d;
      holder.replaceChildren(box2d.canvas);
      showToggles();
      holder.after(el('p', { class: 'muted', style: 'font-size: 12px; max-width: 240px; text-align: center; margin: 0;' },
        'Simple 3D view: WebGL is switched off in this Firefox.'));
      apply3d();
    }).catch(() => {
      holder.after(el('p', { class: 'fit-note warn', style: 'max-width: 240px; text-align: center;' },
        `3D isn't available in this Firefox, so this is a flat picture (${why}).`));
    });
  };
  if (sk.skin_url && viewerBroken) simple3d(viewerBroken);
  if (sk.skin_url && !viewerBroken) {
    loadSkinview().then(() => {
      if (!viewer3d) {
        const test = document.createElement('canvas');
        if (!(test.getContext('webgl2') || test.getContext('webgl'))) throw new Error('WebGL is switched off or blocked');
        viewer3d = new skinview3d.SkinViewer({ width: 220, height: 300 });
        viewer3d.autoRotate = false;  // still until you drag it
        viewer3d.zoom = 0.85;
        viewer3d.playerWrapper.rotation.y = 0.55;  // a slight turn, so it looks 3D (and the cape shows)
        window.mchViewer = viewer3d;
      }
      holder.replaceChildren(viewer3d.canvas);
      showToggles();
      apply3d();
    }).catch((e) => {
      viewerBroken = (e && e.message) || 'unknown problem';
      call('POST', '/api/log/page', { text: `WebGL skin preview unavailable (${viewerBroken}) — using the simple 3D view` }).catch(() => {});
      simple3d(viewerBroken);
    });
  }
  return box;
}

function skinSection(sk) {
  const file = el('input', { id: 'skin-file', type: 'file', accept: 'image/png' });
  const radio = (id, value, label) => el('label', {}, el('input', { id, type: 'radio', name: 'skin-variant', value }), ` ${label}`);
  const status = el('p', { class: 'muted' });
  const upload = el('button', { class: 'primary' }, 'Upload skin');
  upload.addEventListener('click', async () => {
    if (!file.files[0]) { status.textContent = 'Pick a PNG skin file first.'; return; }
    const variant = $('skin-slim').checked ? 'slim' : 'classic';
    try {
      skinInfo = await call('POST', '/api/skin', { png_b64: await readFileB64(file.files[0]), variant });
      drawAccountTab();
      $('account-area').append(el('p', { class: 'muted' }, 'Skin changed. Rejoin worlds and servers to see it.'));
    } catch (e) { status.textContent = e.message; }
  });
  const box = el('div', {},
    el('div', {}, el('h3', { style: 'margin-top: 0;' }, 'Upload a new skin'),
      el('p', { class: 'muted', style: 'font-size: 13px;' }, 'A 64×64 PNG skin file.'), file,
      el('div', { class: 'row', style: 'margin: 8px 0;' }, radio('skin-classic', 'classic', 'Classic arms'), radio('skin-slim', 'slim', 'Slim arms')),
      el('div', { class: 'row' }, upload, el('button', { onclick: async () => {
        if (!confirm('Reset to the default skin?')) return;
        try { skinInfo = await call('POST', '/api/skin/reset'); drawAccountTab(); } catch (e) { status.textContent = e.message; }
      } }, 'Reset to default')), status));
  setTimeout(() => { const r = $(sk.variant === 'slim' ? 'skin-slim' : 'skin-classic'); if (r) r.checked = true; });
  return box;
}

function capeSection(sk) {
  const capes = sk.capes || [];
  const status = el('p', { class: 'muted' });
  if (!capes.length) return el('p', { class: 'muted' }, 'This account has no capes. (Capes come from events, Minecon, Migrator and similar.)');
  const wearing = capes.find((c) => c.active);
  const choose = async (id) => {
    view3d.preview = undefined;
    status.textContent = 'Changing your cape…';
    try { skinInfo = await call('POST', '/api/cape', { id }); drawAccountTab(); } catch (e) { status.textContent = e.message; }
  };
  return el('div', {},
    el('p', { class: 'muted', style: 'font-size: 13px;' }, wearing ? `Wearing: ${wearing.alias}. Click a cape to wear it.` : 'No cape on. Click a cape to wear it.'),
    el('div', { class: 'cape-grid' },
      el('button', { class: 'cape-card', 'aria-pressed': String(!wearing), onclick: () => choose(null) },
        el('div', { class: 'cape-front cape-none' }, '∅'), el('span', {}, 'No cape')),
      ...capes.map((c) => el('button', { class: 'cape-card', 'aria-pressed': String(!!c.active), title: c.alias, onclick: () => choose(c.id),
        onmouseenter: () => { view3d.preview = c.url; apply3d(); }, onmouseleave: () => { view3d.preview = undefined; apply3d(); } },
        c.url ? capeFront(c.url) : el('div', { class: 'cape-front' }), el('span', {}, c.alias)))),
    status);
}

// ---------- download elsewhere ----------
// Making a list runs on its own, so it works even while something else is downloading.
async function openElsewhere(path, body) {
  const area = $('elsewhere-area');
  const head = () => [el('button', { onclick: closeOverlays }, '← Back'), el('h2', {}, 'Download elsewhere')];
  area.replaceChildren(...head(), el('p', { class: 'muted' }, 'Making the download list…'));
  showOverlay('elsewhere-area');
  if (path) {
    try { await call('POST', path, body || {}); } catch (e) {
      area.replaceChildren(...head(), el('p', { class: 'banner err' }, e.message));
      return;
    }
  }
  loadElsewhere();
}

// What the current list is for, in plain words (shown at the top of the screen).
function aboutBox(st, counts) {
  return el('div', { class: 'elsewhere-about' },
    el('div', {}, 'This list downloads: ', el('b', {}, st.title), counts),
    st.about ? el('div', { class: 'what' }, st.about) : null,
    el('div', { class: 'what' }, 'Things waiting in the Queue aren\'t in it — each has its own "Elsewhere…" button next to Install.'));
}

// "Download elsewhere…" for one search result / details page.
function elsewhereFor(k, projectId, label = 'Download elsewhere…') {
  const b = el('button', { class: 'elsewhere-btn', title: 'Get a list of the files to download on another network' }, label);
  b.addEventListener('click', () => (k === 'modpack'
    ? openElsewhere('/api/elsewhere/modpack', { project_id: projectId })
    : openElsewhere('/api/elsewhere/content', { kind: k, project_id: projectId })));
  return b;
}

function saveText(name, text) {
  const a = el('a', { href: URL.createObjectURL(new Blob([text], { type: 'text/plain' })), download: name });
  document.body.append(a);
  a.click();
  setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 1000);
}

async function loadElsewhere() {
  const area = $('elsewhere-area');
  let st;
  try { st = await call('GET', '/api/elsewhere'); } catch (e) { area.append(el('p', { class: 'banner err' }, e.message)); return; }
  const head = [el('button', { onclick: closeOverlays }, '← Back'), el('h2', {}, 'Download elsewhere')];
  const making = st.making || {};
  if (making.active) {  // still making the list: check again shortly
    area.replaceChildren(...head, el('p', { class: 'muted' }, 'Making the download list…'));
    setTimeout(() => { if (!area.hidden) loadElsewhere(); }, 700);
    return;
  }
  if (making.error) { area.replaceChildren(...head, el('p', { class: 'banner err' }, making.error)); return; }
  if (!st.exists) { area.replaceChildren(...head, el('p', { class: 'muted' }, 'No download list yet.')); return; }
  if (!st.count) {
    area.replaceChildren(...head, aboutBox(st, ''), el('p', {}, 'Everything in this list is already downloaded — nothing to fetch.'));
    return;
  }
  const copyBtn = el('button', {}, 'Copy');
  copyBtn.addEventListener('click', async () => {
    try { await navigator.clipboard.writeText(st.command); copyBtn.textContent = 'Copied'; } catch (_) { copyBtn.textContent = 'Copy failed'; }
    setTimeout(() => { copyBtn.textContent = 'Copy'; }, 1500);
  });
  const result = el('p', { class: 'muted' }, `${st.ready || 0} of ${st.count} files are ready.`);
  const importBtn = el('button', { class: 'primary' }, 'Add files from inbox');
  importBtn.addEventListener('click', async () => {
    importBtn.disabled = true;
    try {
      const r = await call('POST', '/api/elsewhere/import');
      const s2 = r.status || {};
      result.textContent = `Added ${r.added} files. ${s2.ready} of ${s2.count} files are ready.`
        + (s2.missing_count ? ` Still missing ${s2.missing_count} (e.g. ${(s2.missing || []).slice(0, 3).join(', ')}) — run the command again for those.` : ' Now click Play / Install as usual.');
    } catch (e) { result.textContent = e.message; }
    importBtn.disabled = false;
  });
  area.replaceChildren(...head,
    aboutBox(st, ` · ${st.count.toLocaleString()} files · ${fmtBytes(st.size || 0)} still to download`),
    el('ol', {},
      el('li', {}, 'Save the list and take it to a computer/network without the slowdown: ',
        el('button', { onclick: async () => saveText('mc-download.txt', (await call('GET', '/api/elsewhere/list')).text) }, 'Save list'),
        ' ', el('button', { onclick: () => call('POST', '/api/elsewhere/open', { which: 'list' }) }, 'Show list file')),
      el('li', {}, 'In that folder, run (Windows 10/11 already has curl):',
        el('div', { class: 'row', style: 'margin-top: 6px;' }, el('code', { class: 'cmd' }, st.command), copyBtn),
        el('div', { class: 'muted', style: 'font-size: 13px; margin-top: 4px;' }, `Mac / Linux: ${st.command_other}`)),
      el('li', {}, 'Bring back the "files" folder it makes (or a .zip of it) and put it in MC Helper\'s inbox folder: ',
        el('button', { onclick: () => call('POST', '/api/elsewhere/open', { which: 'inbox' }) }, 'Open inbox folder')),
      el('li', {}, importBtn, ' ', result),
      el('li', {}, 'Click Play / Install as usual — files you brought back are used instead of downloading through Firefox.'
        + ' (Forge and NeoForge may need a second, small list after that.)')));
}

$('play-elsewhere').addEventListener('click', () => openElsewhere('/api/elsewhere/play'));

let searchSource = null;  // 'modrinth' or 'curseforge' (Settings → Search on)
function showSettings(st) {
  $('parallel').value = st.parallel;
  $('set-mojang-relay').checked = !!st.mojang_relay;
  $('set-minimize').checked = !!st.minimize_on_launch;
  $('set-direct').checked = !!st.direct;
  const was = searchSource;
  searchSource = st.search_source === 'curseforge' ? 'curseforge' : 'modrinth';
  $('set-source').value = searchSource;
  if (was !== searchSource && was !== null && $('browse-area') && !$('browse-area').hidden) search(1);
}
async function loadParallel() {
  try { showSettings(await call('GET', '/api/settings')); } catch (_) {}
}
for (const [id, key] of [['set-mojang-relay', 'mojang_relay'], ['set-minimize', 'minimize_on_launch'], ['set-direct', 'direct']]) {
  $(id).addEventListener('change', async () => {
    try { showSettings(await call('POST', '/api/settings', { [key]: $(id).checked })); } catch (e) { showError(e.message); }
    poll();
  });
}
$('parallel-save').addEventListener('click', async () => {
  try { showSettings(await call('POST', '/api/settings', { parallel: Number($('parallel').value) })); }
  catch (e) { showError(e.message); }
});

// ---------- export .mrpack: choose what goes in (like the Modrinth app) ----------
let exportTree = null;
const exportPicked = new Set();  // paths ticked: a folder means everything in it
const exportOpen = new Set();    // folders shown open
async function openExport() {
  showOverlay('export-area');
  const area = $('export-area');
  area.replaceChildren(exportBack(), el('h2', {}, 'Export modpack'), el('p', { class: 'muted' }, 'Loading…'));
  try { exportTree = await call('GET', '/api/export-tree'); } catch (e) { area.append(el('p', { class: 'fit-note' }, e.message)); return; }
  exportPicked.clear();
  for (const p of exportTree.chosen) exportPicked.add(p);
  exportOpen.clear();
  drawExport();
}
function exportBack() {
  return el('button', { onclick: () => { closeOverlays(); selectTab('pack'); } }, '← Back');
}
// 'all', 'some' or 'none' of an entry is ticked
function exportState(e) {
  if (exportPicked.has(e.path)) return 'all';
  if (e.children && e.children.some((c) => exportPicked.has(c.path))) return 'some';
  return 'none';
}
function exportToggle(e, parent) {
  if (!parent) {  // a top-level file or folder: all or nothing
    const on = exportState(e) === 'none';
    for (const c of e.children || []) exportPicked.delete(c.path);
    if (on) exportPicked.add(e.path); else exportPicked.delete(e.path);
  } else if (exportPicked.has(parent.path)) {  // untick one thing in a ticked folder: tick the rest
    exportPicked.delete(parent.path);
    for (const c of parent.children) if (c.path !== e.path) exportPicked.add(c.path);
  } else {
    if (exportPicked.has(e.path)) exportPicked.delete(e.path); else exportPicked.add(e.path);
    if (parent.children.every((c) => exportPicked.has(c.path))) {  // everything in it: just the folder
      for (const c of parent.children) exportPicked.delete(c.path);
      exportPicked.add(parent.path);
    }
  }
  drawExport();
}
function exportTotals() {
  let files = 0, size = 0;
  for (const e of exportTree.entries) {
    const st = exportState(e);
    if (st === 'all') { files += e.files; size += e.size; }
    else if (st === 'some') for (const c of e.children) if (exportPicked.has(c.path)) { files += c.files; size += c.size; }
  }
  return { files, size };
}
function exportRow(e, parent) {
  const st = parent ? (exportPicked.has(parent.path) || exportPicked.has(e.path) ? 'all' : 'none') : exportState(e);
  const box = el('input', { type: 'checkbox', 'aria-label': `Include ${e.path}`, onchange: () => exportToggle(e, parent) });
  box.checked = st === 'all';
  box.indeterminate = st === 'some';
  const canOpen = !parent && e.dir && e.children && e.children.length;
  const open = canOpen ? el('button', { class: 'small-btn', 'aria-label': `${exportOpen.has(e.path) ? 'Close' : 'Open'} ${e.name}`,
    'aria-expanded': exportOpen.has(e.path) ? 'true' : 'false',
    onclick: () => { if (exportOpen.has(e.path)) exportOpen.delete(e.path); else exportOpen.add(e.path); drawExport(); } },
  exportOpen.has(e.path) ? '▾' : '▸') : el('span', { style: 'display: inline-block; width: 28px;' });
  return el('li', { class: 'mod', style: `padding: 4px 0; ${parent ? 'margin-left: 32px;' : ''}` },
    parent ? null : open, box,
    el('div', { class: 'grow' }, el('span', { class: 'title' }, (e.dir ? '📁 ' : '') + e.name)),
    el('span', { class: 'count' }, `${e.dir ? `${e.files.toLocaleString()} file${e.files === 1 ? '' : 's'} · ` : ''}${fmtBytes(e.size)}`));
}
function drawExport() {
  const area = $('export-area');
  const t = exportTree;
  const keep = (id) => ($(id) ? $(id).value : null);
  const name = keep('ex-name') ?? t.name, version = keep('ex-version') ?? t.version, summary = keep('ex-summary') ?? t.summary;
  const rows = [];
  for (const e of t.entries) {
    rows.push(exportRow(e));
    if (exportOpen.has(e.path)) for (const c of e.children || []) rows.push(exportRow(c, e));
  }
  const tot = exportTotals();
  const note = el('p', { class: 'muted', id: 'ex-note', style: 'font-size: 13px;' });
  const go = el('button', { class: 'primary', disabled: tot.files ? null : '' }, 'Export');
  go.addEventListener('click', async () => {
    go.disabled = true;
    note.textContent = 'Making the .mrpack…';
    try {
      const r = await call('POST', '/api/export-modpack', { paths: [...exportPicked], name: $('ex-name').value, version: $('ex-version').value, summary: $('ex-summary').value });
      note.textContent = `Saved ${r.file} in the exports folder`;
    } catch (e) { note.textContent = e.message; }
    go.disabled = false;
  });
  const field = (id, label, value, placeholder) => el('label', {}, label, el('input', { id, type: 'text', value, placeholder }));
  area.replaceChildren(exportBack(), el('h2', {}, 'Export modpack'),
    el('div', { class: 'grid2' }, field('ex-name', 'Name', name, 'Modpack name'), field('ex-version', 'Version', version, '1.0.0')),
    el('label', { style: 'display: grid; gap: 4px; font-size: 13px; color: var(--muted); margin-top: 8px;' }, 'Summary (optional)',
      el('input', { id: 'ex-summary', type: 'text', value: summary, placeholder: 'What this modpack is' })),
    el('h3', { style: 'margin-top: 14px;' }, 'What goes in'),
    el('p', { class: 'muted', style: 'margin-top: 0; font-size: 13px;' },
      'Tick the files and folders to include; open a folder (▸) to pick only some of it. Mods, resource packs and shaders that are on Modrinth '
      + 'are listed in the file (downloaded when it is imported); everything else is packed in. Turned-off mods are never included.'),
    el('ul', { id: 'export-tree' }, ...rows),
    el('div', { class: 'row', style: 'margin-top: 10px; align-items: center;' }, go,
      el('span', { class: 'muted', id: 'ex-total' }, `${tot.files.toLocaleString()} file${tot.files === 1 ? '' : 's'} · ${fmtBytes(tot.size)}`)), note);
}

// ---------- live updates ----------
// Every second the page gets MC Helper's list of what happened lately (numbered), and
// reloads only those parts: the installed list, packs, icons, queue, accounts, worlds.
let changesSeen = null;
let lastChanges = [];  // what happened since the previous look (shown nowhere; handy when debugging)
const ALL_TOPICS = ['content', 'packs', 'icons', 'queue', 'accounts', 'worlds'];
function handleChanges(c) {
  if (!c) return;
  if (changesSeen === null) { changesSeen = c.seq; return; }  // first look: the page has just loaded everything
  if (c.seq === changesSeen) return;
  const fresh = c.recent.filter(([n]) => n > changesSeen);
  // MC Helper restarted (numbers went back) or more happened than the list keeps: reload everything.
  const missed = c.seq < changesSeen || (c.recent.length && c.recent[0][0] > changesSeen + 1);
  changesSeen = c.seq;
  lastChanges = fresh;
  const topics = new Set(missed ? ALL_TOPICS : fresh.map(([, t]) => t));
  if (topics.has('content')) liveInstalled();
  if (topics.has('packs')) { for (const f of Object.keys(packIconCache)) delete packIconCache[f]; loadPacks(); }
  if (topics.has('icons')) retryIcons();
  if (topics.has('queue') && !$('queue-area').hidden) loadQueue();
  if (topics.has('accounts')) {
    loadAccounts();
    if (!$('account-area').hidden) { knownAccounts = []; renderAccountTab(); }
  }
  if (topics.has('worlds') && kind === 'pack' && !$('pack-area').contains(document.activeElement)) renderPackTab();
}

// The installed list straight from disk (instant, no Modrinth), keeping the update badges
// from the last full check; a full check follows once downloads have finished.
const fullCheck = {};  // `${kind}/${file}` -> item from the last full check
function rememberFullCheck(items, k) {
  for (const key of Object.keys(fullCheck)) if (key.startsWith(k + '/')) delete fullCheck[key];
  for (const m of items) fullCheck[`${k}/${m.file}`] = m;
}
let liveBusy = false, liveAgain = false, liveSig = '', fullCheckTimer = null;
async function liveInstalled() {
  const k = kind;
  if (!state.pack || !['mod', 'resourcepack', 'shader', 'datapack'].includes(k)) return;
  if (liveBusy) { liveAgain = true; return; }
  liveBusy = true;
  try {
    const { items } = await call('GET', `/api/installed?kind=${k}&local=1`);
    if (k !== kind) return;
    const merged = items.map((m) => {
      const f = fullCheck[`${k}/${m.file}`];
      return f && f.sha1 === m.sha1 ? { ...m, ...f, disabled: m.disabled, locked: m.locked } : m;
    });
    const sig = JSON.stringify(merged);
    if (sig !== liveSig) {
      liveSig = sig;
      renderInstalled(merged, k);
      $('mods-note').textContent = merged.length ? '' : 'Nothing installed yet — browse below.';
    }
    markInstalledResults(merged);
    loadOtherKinds(false);
  } catch (_) { /* the next change tries again */ }
  finally {
    liveBusy = false;
    if (liveAgain) { liveAgain = false; liveInstalled(); }
  }
  // Something new and nothing downloading: check it with Modrinth too (names, updates), once things settle.
  clearTimeout(fullCheckTimer);
  if (!(state.task && state.task.active)) fullCheckTimer = setTimeout(() => { if (k === kind) loadMods(); }, 2000);
}

// Search results say "Installed" as soon as something is (and "Install" again once it's removed).
function markInstalledResults(items) {
  const have = new Set(items.map((m) => m.project_id).filter(Boolean));
  for (const li of $('results').querySelectorAll('li[data-pid]')) {
    const btn = li.querySelector('.install-btn');
    if (!btn || kind === 'modpack') continue;
    const on = have.has(li.dataset.pid);
    if (on && btn.textContent !== 'Installed') { btn.textContent = 'Installed'; btn.disabled = true; }
    else if (!on && btn.textContent === 'Installed') { btn.textContent = 'Install'; btn.disabled = false; }
  }
}

// Icons that hadn't loaded yet: ask again (MC Helper may have saved a copy since).
function retryIcons() {
  for (const img of document.querySelectorAll('img')) {
    if (img.complete && img.naturalWidth === 0 && img.getAttribute('src')) {
      const src = img.getAttribute('src');
      img.removeAttribute('src');
      img.setAttribute('src', src);
    }
  }
}

// ---------- startup ----------
selectTab('mod');
loadParallel();
loadPacks();
poll();
setInterval(poll, 1000);

// Sends the .mrpack file as-is (no size limit); the helper saves it to disk, then installs it.
async function importMrpack(file) {
  pageError = null;
  const note = $('task-done');
  note.hidden = false;
  note.textContent = `Sending ${file.name} to MC Helper…`;
  try {
    const res = await fetch('/api/import-modpack-file', {
      method: 'POST', headers: { 'X-MC-Helper': '1', 'Content-Type': 'application/octet-stream' }, body: file });
    let data = {};
    try { data = await res.json(); } catch (_) {}
    if (!res.ok) throw new Error(data.error || `Error ${res.status}`);
    note.textContent = data.queued
      ? `${file.name} is waiting in the download queue (#${data.position}) — it starts when the one before it is done.`
      : `Importing ${file.name}… (progress below; it becomes the selected modpack when it's done)`;
  } catch (e) {
    note.textContent = `Couldn't import ${file.name}: ${e.message}`;
    showError(`Couldn't import ${file.name}: ${e.message}`);
  }
  poll();
}

// ---------- "Add a file…": a file from your PC into the folder it belongs in ----------
const ADD_FOLDER_WORDS = { mod: 'mods', resourcepack: 'resource packs', shader: 'shaders', datapack: 'data packs (for new worlds)' };
async function addFile(file) {
  const note = $('add-file-note');
  note.hidden = false;
  note.className = 'muted';
  note.textContent = `Adding ${file.name}…`;
  try {
    const res = await fetch(`/api/add-file?name=${encodeURIComponent(file.name)}`, {
      method: 'POST', headers: { 'X-MC-Helper': '1', 'Content-Type': 'application/octet-stream' }, body: file });
    let data = {};
    try { data = await res.json(); } catch (_) {}
    if (!res.ok) throw new Error(data.error || `Error ${res.status}`);
    note.className = 'fit-note ok';
    note.textContent = `✓ ${data.replaced ? 'Replaced' : 'Added'} ${data.file} — it's a ${data.label}, so it went into ${ADD_FOLDER_WORDS[data.kind] || data.folder}.`
      + (data.kind === 'datapack' ? ' In Minecraft: Create World → More → Data Packs, and drag it in (“Show files” on the Data packs tab opens the folder).' : '');
    loadMods();
  } catch (e) {
    note.className = 'fit-note';
    note.textContent = `✗ ${e.message}`;
  }
}
const addFileInput = filePicker('.jar,.zip,.mrpack', addFile);
document.body.append(addFileInput);
$('add-file').addEventListener('click', () => addFileInput.click());

// ---------- choose modpack ----------
function openChooser() {
  showOverlay('chooser-area');
  renderChooser();
  loadPacks();
}

function renderChooser() {
  const area = $('chooser-area');
  const busy = !!state.busy || !!(state.task && state.task.active);
  const importInput = filePicker('.mrpack,.zip', (f) => { importMrpack(f); closeOverlays(); selectTab(kind === 'modpack' ? 'mod' : kind); });
  const pick = async (p) => {
    if (p.folder !== selectedFolder) await packAction('/api/packs/select', { folder: p.folder });
    if (!pageError) { closeOverlays(); selectTab(kind === 'modpack' ? 'mod' : kind); }
  };
  const order = chooserSort();
  const sorted = [...packList].sort(order === 'name' ? (a, b) => a.name.localeCompare(b.name)
    : order === 'created' ? (a, b) => String(b.created || '').localeCompare(String(a.created || ''))
      : (a, b) => String(b.last_played || '').localeCompare(String(a.last_played || '')) || a.name.localeCompare(b.name));
  const rows = sorted.map((p) => {
    const current = p.folder === selectedFolder;
    const played = p.last_played ? `Last played ${fmtDate(p.last_played)}` : 'Not played yet';
    const name = el('div', { class: 'grow' }, el('div', { class: 'title clickable', onclick: () => pick(p) }, p.name),
      el('div', { class: 'sub' }, `Minecraft ${p.mc_version} · ${LOADER_LABELS[p.loader] || p.loader} · ${played}`));
    const pic = el('div', { class: 'ph' });
    if (p.has_icon) packIcon(p.folder).then((src) => { if (src) pic.replaceWith(el('img', { src, alt: '' })); });
    const selectBtn = el('button', { class: current ? '' : 'primary', onclick: () => pick(p) }, current ? 'Selected' : 'Select');
    selectBtn.disabled = busy && !current;
    const del = el('button', { onclick: () => {
      if (confirm(`Move "${p.name}" to deleted-packs? Its worlds are kept there.`)) packAction('/api/packs/delete', { folder: p.folder });
    } }, 'Delete');
    del.disabled = busy;
    return el('li', { class: `mod${current ? ' current' : ''}` }, pic, name, selectBtn,
      el('button', { onclick: () => {
        const n = prompt('New name for this modpack:', p.name);
        if (n && n.trim()) packAction('/api/packs/rename', { folder: p.folder, name: n.trim() });
      } }, 'Rename'),
      el('button', { onclick: () => {
        const n = prompt('Name for the copy (mods and config are copied, worlds are not):', `${p.name} copy`);
        if (n && n.trim()) packAction('/api/packs/duplicate', { folder: p.folder, name: n.trim() });
      } }, 'Duplicate'),
      del);
  });
  area.replaceChildren(
    el('button', { onclick: () => { closeOverlays(); selectTab(kind === 'modpack' ? 'mod' : kind); } }, '← Back'),
    el('h2', {}, 'Choose a modpack'),
    el('div', { class: 'chooser-actions' },
      el('button', { class: 'primary', onclick: () => openNewPack(false) }, '+ Create new modpack'),
      el('button', { onclick: () => selectTab('modpack') }, 'Browse modpacks'),
      el('button', { onclick: () => importInput.click(), title: 'Makes a new modpack from a Modrinth .mrpack or a CurseForge modpack .zip' }, 'Import .mrpack / CurseForge zip'), importInput),
    el('div', { class: 'row', style: 'justify-content: space-between;' }, el('h3', {}, 'Your modpacks'),
      (() => {
        const sel = el('select', { id: 'chooser-sort', 'aria-label': 'Sort modpacks' },
          el('option', { value: 'played' }, 'Last played'), el('option', { value: 'name' }, 'Name'), el('option', { value: 'created' }, 'Newest'));
        sel.value = order;
        sel.addEventListener('change', () => { try { localStorage.setItem('mch-chooser-sort', sel.value); } catch (_) {} renderChooser(); });
        return sel;
      })()),
    rows.length ? el('ul', { id: 'chooser-list' }, ...rows) : el('p', { class: 'muted' }, 'No modpacks yet.'));
}

// ---------- download queue ----------
let queueData = null;
let queueLoading = false;
async function openQueue() {
  showOverlay('queue-area');
  await loadQueue();
}
async function loadQueue() {
  if (queueLoading) return;
  queueLoading = true;
  try { queueData = await call('GET', '/api/queue'); } catch (e) { showError(e.message); }
  queueLoading = false;
  drawQueue();
}
// Called from render() every poll while the queue is open: refresh when the counts change.
let queueSig = '';
function renderQueue() {
  const q = state.queue || {};
  const sig = `${q.count}|${q.paused}|${q.stopping}|${q.failed}|${state.task && state.task.seq}`;
  if (sig !== queueSig) { queueSig = sig; loadQueue(); } else drawQueue();  // live bar for the running one
}
async function queueAction(path, body) {
  try { queueData = await call('POST', path, body || {}); } catch (e) { showError(e.message); }
  drawQueue();
  poll();
}
function drawQueue() {
  const area = $('queue-area');
  const q = queueData || { items: [], failed: [], paused: null };
  const t = state.task || {};
  const head = [el('button', { onclick: () => { closeOverlays(); selectTab(kind === 'modpack' ? 'mod' : kind); } }, '← Back'),
    el('h2', {}, 'Download queue'),
    el('p', { class: 'muted', style: 'margin-top: 0; font-size: 13px;' },
      'The first one downloads; it stays here until it has finished. Moving another one to the front pauses it '
      + 'and keeps what it already downloaded.')];
  const why = { stopped: 'Paused because you pressed Stop. ',
    starting: 'Put back after MC Helper restarted — waiting for Firefox to connect, then it carries on by itself. ' }[q.paused]
    || 'Paused until you pick a world for the data pack (or cancel). ';
  const paused = q.paused ? el('div', { class: 'banner warn' }, why) : null;
  const n = q.items.length;
  // Pause / Resume for the whole queue (the same as Stop / Resume on the Downloads card).
  const runningNow = q.items.some((it) => it.running);
  const controls = [];
  if (q.stopping) controls.push(el('button', { id: 'queue-pause', disabled: '' }, 'Pausing…'));
  else if (runningNow || (n && !q.paused)) {
    controls.push(el('button', { id: 'queue-pause', title: 'Pause downloads: what is downloading keeps its progress and stays first',
      onclick: () => queueAction('/api/queue/stop') }, '⏸ Pause'));
  }
  if (q.paused && n) controls.push(el('button', { id: 'queue-resume', class: 'primary', onclick: () => queueAction('/api/queue/resume') }, '▶ Resume'));
  const controlRow = controls.length ? el('div', { class: 'row', style: 'margin: 6px 0 10px;' }, ...controls) : null;
  const bar = (frac) => el('div', { class: 'bar mini' }, el('div', { style: `width: ${(Math.min(Math.max(frac, 0), 1) * 100).toFixed(1)}%` }));
  const rows = q.items.map((it, i) => {
    let status = null;
    if (it.running) {
      const tb = t.bytes || {};
      const frac = tb.total > 0 ? tb.done / tb.total : (t.done || 0) / Math.max(t.total || 1, 1);
      status = el('div', { class: 'sub' }, el('b', {}, 'Downloading now'), ` · ${t.label || ''}` + (t.total > 1 ? ` (${t.done} of ${t.total})` : ''), bar(frac));
    } else if (it.progress && (it.progress.done || it.progress.bytes)) {
      const pr = it.progress;
      status = el('div', { class: 'sub' }, `Paused part-way: ${pr.total > 1 ? `${pr.done} of ${pr.total} files` : ''}`
        + (pr.bytes ? `${pr.total > 1 ? ' · ' : ''}${fmtBytes(pr.bytes)} downloaded` : '') + ' (kept)',
        bar((pr.done || 0) / Math.max(pr.total || 1, 1)));
    }
    return el('li', { class: 'mod' + (it.running ? ' current' : '') },
      el('span', { class: 'count' }, it.running ? '▶' : `${i + 1}.`),
      el('div', { class: 'grow' }, el('div', { class: 'title' }, it.label), status),
      it.running || i === 0 ? null : el('button', { title: 'Download this now (what is downloading pauses and keeps its progress)',
        onclick: () => queueAction('/api/queue/move', { id: it.id, to: 0 }) }, q.items[0] && q.items[0].running ? 'Do now' : 'First'),
      el('button', { title: 'Move up', 'aria-label': `Move ${it.label} up`, disabled: i === 0 ? '' : null, onclick: () => queueAction('/api/queue/move', { id: it.id, to: i - 1 }) }, '↑'),
      el('button', { title: 'Move down', 'aria-label': `Move ${it.label} down`, disabled: i === n - 1 ? '' : null, onclick: () => queueAction('/api/queue/move', { id: it.id, to: i + 1 }) }, '↓'),
      el('button', { 'aria-label': `Remove ${it.label}`, onclick: () => queueAction('/api/queue/remove', { id: it.id }) }, 'Remove'));
  });
  const failed = (q.failed || []).length ? el('div', {}, el('h3', {}, 'Failed'),
    el('ul', {}, ...q.failed.map((f) => el('li', { class: 'mod' }, el('div', { class: 'grow' },
      el('div', { class: 'title' }, f.label), el('div', { class: 'sub' }, f.error)),
      f.can_retry ? el('button', { 'aria-label': `Retry ${f.label}`, onclick: () => retryFailed(f.id) }, '↻ Retry') : null)))) : null;
  area.replaceChildren(...head, controlRow || '', paused || '',
    n ? el('ul', { id: 'queue-list' }, ...rows) : el('p', { class: 'muted' }, 'Nothing downloading or waiting. Click Install on things and they\'ll line up here.'),
    failed || '',
    (n || (q.failed || []).length) ? el('div', { class: 'row', style: 'margin-top: 10px;' },
      el('button', { onclick: () => { if (confirm('Remove everything from the queue (including what is downloading now)?')) queueAction('/api/queue/clear'); } }, 'Clear queue')) : '');
}
$('queue-btn').addEventListener('click', openQueue);

// ---------- update badges on the tabs ----------
// After a modpack is picked, check each content tab once for updates and show a count on it.
// ---------- the Mods tab also lists resource packs, shaders and data packs ----------
const OTHER_KINDS = [['resourcepack', 'Resource packs'], ['shader', 'Shaders'], ['datapack', 'Data packs']];
let otherSeq = 0;
// full: ask Modrinth too (updates); otherwise straight from disk, keeping the last check's update buttons.
async function loadOtherKinds(full) {
  const box = $('other-kinds');
  if (kind !== 'mod' || !state.pack) { box.hidden = true; return; }
  box.hidden = false;
  const seq = ++otherSeq;
  const lists = {};
  for (const [k] of OTHER_KINDS) {
    try {
      const { items } = await call('GET', `/api/installed?kind=${k}&local=1`);
      lists[k] = items.map((m) => { const f = fullCheck[`${k}/${m.file}`]; return f && f.sha1 === m.sha1 ? { ...m, ...f, locked: m.locked } : m; });
    } catch (_) { lists[k] = null; }
  }
  if (seq !== otherSeq || kind !== 'mod') return;
  drawOtherKinds(lists);
  if (!full) return;
  for (const [k] of OTHER_KINDS) {
    if (!lists[k] || !lists[k].length) continue;  // nothing to check
    try {
      const { items } = await call('GET', `/api/installed?kind=${k}`);
      rememberFullCheck(items, k);
      setUpdateBadge(k, items);
      lists[k] = items;
    } catch (_) { /* keep what's on disk */ }
  }
  if (seq !== otherSeq || kind !== 'mod') return;
  drawOtherKinds(lists);
}

function drawOtherKinds(lists) {
  const box = $('other-kinds');
  box.replaceChildren(...OTHER_KINDS.map(([k, label]) => {
    const items = lists[k];
    const tab = el('button', { class: 'link', onclick: () => selectTab(k) }, `Add ${label.toLowerCase()}…`);
    const ul = el('ul', { class: 'other-list', 'data-kind': k },
      el('li', { class: 'section-head' }, `${label} · ${items ? items.length : '?'} `, tab));
    if (!items) ul.append(el('li', { class: 'muted', style: 'padding: 6px 0;' }, "Couldn't list them."));
    else if (!items.length) ul.append(el('li', { class: 'muted', style: 'padding: 6px 0;' }, 'None yet.'));
    else for (const m of items) ul.append(installedRow(m, k));
    return ul;
  }));
}

function setUpdateBadge(k, items) {
  const tab = document.querySelector(`[role=tab][data-kind="${k}"]`);
  if (!tab) return;
  const n = (items || []).filter((m) => m.update && !m.disabled && !m.locked && !m.pinned).length;
  let badge = tab.querySelector('.tab-badge');
  if (!n) { if (badge) badge.remove(); return; }
  if (!badge) { badge = el('span', { class: 'tab-badge' }); tab.append(badge); }
  badge.textContent = `⬆${n}`;
  badge.title = `${n} update${n === 1 ? '' : 's'} available`;
}
let updatesCheckedFor = null;
async function checkAllUpdates(folder) {
  if (updatesCheckedFor === folder) return;
  updatesCheckedFor = folder;
  document.querySelectorAll('.tab-badge').forEach((b) => b.remove());
  for (const k of ['mod', 'resourcepack', 'shader', 'datapack']) {
    if (k === 'mod' && isVanilla()) continue;
    if (!state.pack || state.pack.folder !== folder) return;  // switched packs meanwhile
    try { setUpdateBadge(k, (await call('GET', `/api/installed?kind=${k}`)).items); } catch (_) { /* tab shows the error */ }
  }
}

// ---------- tick several items: bulk actions ----------
const bulkSel = new Map();  // key -> item (file, world, disabled, locked, update)
let bulkKind = null;
let bulkItems = [];
const bulkKey = (m) => `${m.file}|${m.world || ''}`;

function bulkTick(m) {
  if (m.pending) return null;
  const box = el('input', { type: 'checkbox', class: 'tick', 'aria-label': `Select ${m.title}` });
  box.checked = bulkSel.has(bulkKey(m));
  box.addEventListener('change', () => {
    if (box.checked) bulkSel.set(bulkKey(m), m); else bulkSel.delete(bulkKey(m));
    drawBulkBar();
  });
  return box;
}

function afterInstalled(items, k) {
  if (bulkKind !== k) { bulkSel.clear(); bulkKind = k; }
  bulkItems = items;
  for (const key of [...bulkSel.keys()]) {  // drop ticks for things that are gone
    const now = items.find((m) => bulkKey(m) === key);
    if (now) bulkSel.set(key, now); else bulkSel.delete(key);
  }
  drawBulkBar();
  loadModSets(k);
}

function drawBulkBar() {
  const bar = $('bulk-bar');
  const picked = [...bulkSel.values()];
  bar.hidden = !picked.length;
  if (!picked.length) { bar.replaceChildren(); return; }
  const k = bulkKind;
  const act = async (action) => {
    const items = picked.map((m) => (m.world ? { file: m.file, world: m.world } : { file: m.file }));
    if (action === 'remove' && !confirm(`Remove ${items.length} item${items.length === 1 ? '' : 's'}?`)) return;
    pageError = null;
    try {
      const r = await call('POST', '/api/bulk', { kind: k, action, items });
      if (r.skipped && r.skipped.length) showError(`Skipped: ${r.skipped.join(', ')}`);
    } catch (e) { showError(e.message); }
    bulkSel.clear();
    await loadMods();
    if (action === 'remove') search(page);
  };
  const updatable = picked.filter((m) => m.update && !m.disabled && !m.locked);
  bar.replaceChildren(el('b', {}, `${picked.length} selected`),
    k === 'mod' ? el('button', { onclick: () => act('off') }, 'Turn off') : '',
    k === 'mod' ? el('button', { onclick: () => act('on') }, 'Turn on') : '',
    updatable.length ? el('button', { onclick: async () => {
      bulkSel.clear(); drawBulkBar();
      await contentAction('POST', '/api/update-all', { kind: k, files: updatable.map((m) => m.file) });
    } }, `Update (${updatable.length})`) : '',
    el('button', { onclick: () => act('remove') }, 'Remove'),
    el('button', { onclick: () => { const all = bulkItems.filter((m) => !m.pending); all.forEach((m) => bulkSel.set(bulkKey(m), m)); renderInstalled(bulkItems, k); } }, 'Select all'),
    el('button', { class: 'link', onclick: () => { bulkSel.clear(); renderInstalled(bulkItems, k); } }, 'Clear'));
}

// ---------- mod sets ----------
let modSets = { sets: [], active: null };
async function loadModSets(k) {
  $('modsets').hidden = k !== 'mod';
  if (k !== 'mod') return;
  try { modSets = await call('GET', '/api/mod-sets'); } catch (_) { return; }
  drawModSets();
}
function drawModSets() {
  const sel = $('modset-select');
  sel.replaceChildren(el('option', { value: '' }, modSets.sets.length ? (modSets.active ? '' : 'Mod set: (custom)') : 'Mod sets…'),
    ...modSets.sets.map((n) => el('option', { value: n }, `Mod set: ${n}`)));
  if (modSets.active) sel.firstChild.remove();
  sel.value = modSets.active || '';
  sel.disabled = !modSets.sets.length;
  $('modset-delete').hidden = !modSets.active;
}
$('modset-select').addEventListener('change', async () => {
  const name = $('modset-select').value;
  if (!name) return;
  pageError = null;
  try { modSets = await call('POST', '/api/mod-sets/apply', { name }); } catch (e) { showError(e.message); }
  await loadMods();
});
$('modset-save').addEventListener('click', async () => {
  const name = prompt('Name for this mod set (remembers which mods are on and off now):', modSets.active || '');
  if (!name || !name.trim()) return;
  try { modSets = await call('POST', '/api/mod-sets/save', { name: name.trim() }); drawModSets(); } catch (e) { showError(e.message); }
});
$('modset-delete').addEventListener('click', async () => {
  if (!modSets.active || !confirm(`Delete the mod set "${modSets.active}"? (Your mods stay as they are.)`)) return;
  try { modSets = await call('POST', '/api/mod-sets/delete', { name: modSets.active }); drawModSets(); } catch (e) { showError(e.message); }
});

// ---------- search categories (Optimization, Adventure, 16x …) ----------
const categoryCache = {};
const nice = (t) => t.replace(/-/g, ' ').replace(/\b\w/, (c) => c.toUpperCase());
async function loadCategories(k) {
  const sel = $('category');
  if (sel.dataset.kind === k) return;
  sel.dataset.kind = k;
  sel.replaceChildren(el('option', { value: '' }, 'All categories'));
  try {
    const cats = categoryCache[k] || (categoryCache[k] = (await call('GET', `/api/categories?kind=${k}`)).categories);
    if (sel.dataset.kind !== k) return;
    const groups = {};
    for (const c of cats) (groups[c.header] = groups[c.header] || []).push(c);
    for (const [header, list] of Object.entries(groups)) {
      sel.append(el('optgroup', { label: nice(header || 'Other') }, ...list.map((c) => el('option', { value: c.name }, nice(c.name)))));
    }
  } catch (_) { /* search still works without categories */ }
}

function chooserSort() {
  try { return localStorage.getItem('mch-chooser-sort') || 'played'; } catch (_) { return 'played'; }
}
const packIconCache = {};
function packIcon(folder) {
  if (!packIconCache[folder]) {
    packIconCache[folder] = call('GET', `/api/pack-icon?folder=${encodeURIComponent(folder)}`)
      .then((r) => (r.png_b64 ? `data:image/png;base64,${r.png_b64}` : null)).catch(() => null);
  }
  return packIconCache[folder];
}

// ---------- keyboard shortcuts ----------
// Esc = Back (closes the open screen, like its ← Back button), / = jump to the search box.
const OVERLAYS = ['details', 'skin-area', 'elsewhere-area', 'chooser-area', 'newpack-area', 'queue-area', 'account-area', 'export-area'];
document.addEventListener('keydown', (e) => {
  const typing = /^(INPUT|TEXTAREA|SELECT)$/.test((e.target && e.target.tagName) || '');
  if (e.key === 'Escape') {
    if (typing) e.target.blur();
    if (!$('newpack-area').hidden) {
      if (!$('cancel-new').hidden) { openChooser(); e.preventDefault(); }  // (first modpack: nowhere to go back to)
      return;
    }
    if (OVERLAYS.some((id) => !$(id).hidden)) {
      closeOverlays();
      selectTab(kind === 'modpack' ? 'mod' : kind);
      e.preventDefault();
    } else if (kind === 'modpack') {
      openChooser();
      e.preventDefault();
    }
    return;
  }
  if (e.key === '/' && !typing && !e.ctrlKey && !e.metaKey && !e.altKey && !$('browse-area').hidden) {
    $('q').focus();
    e.preventDefault();
  }
});

// ---------- update MC Helper itself ----------
const updateInput = filePicker('.zip', async (f) => {
  const note = $('self-update-note');
  note.textContent = 'Updating…';
  try {
    const res = await fetch('/api/self-update', { method: 'POST', headers: { 'X-MC-Helper': '1', 'Content-Type': 'application/zip' }, body: f });
    let data = {};
    try { data = await res.json(); } catch (_) {}
    if (!res.ok) throw new Error(data.error || `Error ${res.status}`);
    note.textContent = `Updated ${data.updated} files — restarting…`;
    await reloadWhenBack(note);
  } catch (e) { note.textContent = e.message; }
});
document.body.append(updateInput);
$('self-update').addEventListener('click', () => {
  if (confirm('Update MC Helper from a new mc-helper.zip? Your modpacks, worlds, settings and sign-in stay. '
    + 'MC Helper restarts afterwards. (The Firefox extension is updated separately.)')) updateInput.click();
});

// Wait for MC Helper to restart after an update, then load the new page.
async function reloadWhenBack(note) {
  const started = Date.now();
  await new Promise((r) => setTimeout(r, 1500));
  for (;;) {
    try { await call('GET', '/api/state'); location.reload(); return; } catch (_) { /* still restarting */ }
    if (Date.now() - started > 60000) { note.textContent = 'MC Helper didn\'t come back — start it again with start.bat.'; return; }
    await new Promise((r) => setTimeout(r, 1000));
  }
}

// ---------- update from GitHub ----------
async function checkGithub() {
  const box = $('gh-update-box');
  box.hidden = false;
  box.replaceChildren(el('span', { class: 'muted' }, 'Checking GitHub…'));
  let r;
  try { r = await call('POST', '/api/update/check'); } catch (e) { box.replaceChildren(el('span', { class: 'fit-note' }, e.message)); return; }
  if (r.error) {
    box.replaceChildren(el('div', { class: 'fit-note warn' }, r.error));
    return;
  }
  const l = r.latest;
  const when = l.date ? fmtDate(l.date) : '';
  if (r.up_to_date) {
    box.replaceChildren(el('span', { class: 'muted' }, `Up to date (${l.short}${when ? ', ' + when : ''}).`));
    return;
  }
  const go = el('button', { class: 'primary' }, 'Update now');
  go.addEventListener('click', async () => {
    go.disabled = true;
    const note = $('self-update-note');
    note.textContent = 'Downloading the update from GitHub…';
    try {
      const u = await call('POST', '/api/update/github');
      note.textContent = `Updated to ${u.version} (${u.updated} files) — restarting…`;
      await reloadWhenBack(note);
    } catch (e) { note.textContent = e.message; go.disabled = false; }
  });
  box.replaceChildren(el('div', {}, el('b', {}, 'New version: '), `${l.message} (${l.short}${when ? ', ' + when : ''})`),
    el('div', { class: 'muted', style: 'font-size: 12px; margin: 2px 0 6px;' },
      r.current ? `You have ${r.current.slice(0, 7)}.` : "This copy doesn't know its version yet."),
    el('div', { class: 'row' }, go));
}
$('gh-update').addEventListener('click', checkGithub);

$('set-source').addEventListener('change', async () => {
  try { showSettings(await call('POST', '/api/settings', { search_source: $('set-source').value })); } catch (e) { showError(e.message); }
});

// ---------- CurseForge (no API key): search on their site, paste the link here ----------
const CF_CLASS = { mod: 'mc-mods', resourcepack: 'texture-packs', shader: 'shaders', datapack: 'data-packs', modpack: 'modpacks' };
const CF_FLAVOR = { forge: 1, fabric: 4, quilt: 5, neoforge: 6 };
const KIND_WORDS = { mod: 'mod', resourcepack: 'resource pack', shader: 'shader', datapack: 'data pack', modpack: 'modpack' };

function curseSearchUrl(k, q) {
  const p = new URLSearchParams({ page: '1', pageSize: '20', sortBy: q ? 'relevancy' : 'popularity', class: CF_CLASS[k] || 'mc-mods' });
  if (state.pack && k !== 'modpack') p.set('version', state.pack.mc_version);
  if (state.pack && k === 'mod' && CF_FLAVOR[state.pack.loader]) p.set('gameFlavorsIds', String(CF_FLAVOR[state.pack.loader]));
  if (q) p.set('search', q);
  return `https://www.curseforge.com/minecraft/search?${p}`;
}

function openCurseSearch() {
  window.open(curseSearchUrl(kind, $('q').value.trim()), '_blank', 'noopener');
}

function showModrinthBrowse() {
  $('cf-box').hidden = true;
  $('mr-box').hidden = false;
  $('browse-title').textContent = 'Browse Modrinth';
  for (const id of ['sort', 'category', 'results', 'results-note', 'pager']) $(id).hidden = false;
  $('q').placeholder = $('q').placeholder.replace('Search CurseForge', 'Search Modrinth');
}

function renderCurse(k) {
  $('browse-title').textContent = 'Browse CurseForge';
  $('mr-box').hidden = true;
  for (const id of ['sort', 'category', 'results', 'results-note', 'pager']) $(id).hidden = true;
  const pack = state.pack;
  $('q').placeholder = `Search CurseForge for a ${KIND_WORDS[k]}` + (pack && k !== 'modpack' ? ` (${pack.mc_version}${k === 'mod' ? ' · ' + (LOADER_LABELS[pack.loader] || pack.loader) : ''})` : '') + ' — opens CurseForge';
  const box = $('cf-box');
  if (box.dataset.kind === k && !box.hidden) return;
  box.dataset.kind = k;
  box.hidden = false;
  const link = el('input', { id: 'cf-link', type: 'text', placeholder: 'https://www.curseforge.com/minecraft/' + CF_CLASS[k] + '/…' });
  const look = el('button', { class: 'primary' }, 'Look up');
  const out = el('div', { id: 'cf-result', style: 'margin-top: 10px;' });
  look.addEventListener('click', () => (isModrinthLink(link.value) ? mrLookup(link.value, out) : curseLookup(link.value, k, out)));
  link.addEventListener('keydown', (e) => { if (e.key === 'Enter') look.click(); });
  link.addEventListener('paste', () => setTimeout(() => look.click(), 0));
  box.replaceChildren(el('div', { class: 'banner', style: 'margin-top: 10px;' },
    el('p', { style: 'margin: 0 0 6px;' }, el('b', {}, '1. '), 'Search above (or ',
      el('button', { class: 'link', onclick: () => window.open(curseSearchUrl(k, ''), '_blank', 'noopener') }, 'browse popular ' + KIND_WORDS[k] + 's'),
      ') — CurseForge opens in a new tab, already filtered for this modpack.'),
    el('p', { style: 'margin: 0 0 6px;' }, el('b', {}, '2. '), 'Copy the address of the page you want and paste it here:'),
    el('div', { class: 'row' }, link, look)), out);
}

// ---------- a pasted Modrinth link (like the CurseForge box) ----------
const isModrinthLink = (t) => /(^|[/.])modrinth\.com\/(mod|modpack|resourcepack|shader|datapack|plugin|project)\/[^/?#\s]+/i.test(String(t || '').trim());
const isCurseLink = (t) => /curseforge\.com\/minecraft\//i.test(String(t || '').trim());

// Called with what was typed in the search box: true when it was a link (and is being looked up).
function modrinthLink(text) {
  if (!isModrinthLink(text)) return false;
  $('mr-box').hidden = false;
  $('mr-link').value = text;
  mrLookup(text, $('mr-result'));
  return true;
}

async function mrLookup(text, out) {
  text = String(text || '').trim();
  if (!text) return;
  if (isCurseLink(text)) { curseLookup(text, kind, out); return; }  // works here too
  out.replaceChildren(el('p', { class: 'muted' }, 'Looking it up…'));
  let r;
  try { r = await call('GET', `/api/mr/lookup?link=${encodeURIComponent(text)}`); }
  catch (e) { out.replaceChildren(el('p', { class: 'fit-note' }, e.message)); return; }
  const k = r.kind;
  const row = modrinthRow(r, k);
  row.classList.add('mr-card');
  row.querySelector('.title').append(' ', el('span', { class: 'chip' }, KIND_WORDS[k] || k));
  if (r.fit_note && k !== 'modpack') row.querySelectorAll('button').forEach((b) => { if (!/Elsewhere/.test(b.textContent)) b.disabled = true; });
  const extra = [];
  if (r.version) {  // the link named one version
    const v = r.version;
    const vb = el('button', { class: 'primary' }, `Install ${v.version_number || 'this version'}`);
    vb.disabled = Boolean(r.version_fit_note);
    vb.addEventListener('click', async () => {
      vb.disabled = true;
      const res = k === 'modpack'
        ? await contentAction('POST', '/api/install-modpack', { project_id: r.project_id, version_id: v.id, title: r.title })
        : await contentAction('POST', '/api/install-version', { kind: k, version_id: v.id });
      vb.textContent = res && res.queued ? `Queued (#${res.position})` : res ? 'Installing…' : `Install ${v.version_number || 'this version'}`;
      if (!res) vb.disabled = false;
    });
    extra.push(el('div', { class: 'row', style: 'margin-top: 6px;' },
      el('span', { class: 'muted', style: 'font-size: 13px;' }, `The link is for version ${v.version_number || v.name}${v.size ? ' · ' + fmtBytes(v.size) : ''}:`), vb,
      r.version_fit_note ? el('span', { class: 'fit-note' }, r.version_fit_note + (r.fit_note ? '' : ' Use Install for the version that fits.')) : null));
  }
  if (r.fit_note) extra.push(el('p', { class: 'fit-note', style: 'margin: 6px 0 0;' }, r.fit_note + (r.pack && r.pack.name ? ` (${r.pack.name})` : '')));
  out.replaceChildren(el('ul', {}, row), ...extra,
    safeUrl(r.url) ? el('a', { href: r.url, target: '_blank', rel: 'noopener noreferrer', style: 'font-size: 13px;' }, 'Open on Modrinth') : null);
}

$('mr-look').addEventListener('click', () => mrLookup($('mr-link').value, $('mr-result')));
$('mr-link').addEventListener('keydown', (e) => { if (e.key === 'Enter') $('mr-look').click(); });
$('mr-link').addEventListener('paste', () => setTimeout(() => $('mr-look').click(), 0));

async function curseLookup(text, k, out) {
  if (!text.trim()) return;
  out.replaceChildren(el('p', { class: 'muted' }, 'Looking it up…'));
  let r;
  try { r = await call('GET', `/api/cf/lookup?link=${encodeURIComponent(text.trim())}&kind=${k}`); }
  catch (e) { out.replaceChildren(el('p', { class: 'fit-note' }, e.message)); return; }
  const pack = r.pack || {};
  const forWhat = r.kind === 'modpack' ? 'a new modpack'
    : `${pack.name} (Minecraft ${pack.mc_version}${r.kind === 'mod' ? ' · ' + (LOADER_LABELS[pack.loader] || pack.loader) : ''})`;
  const sel = el('select', { 'aria-label': 'File' }, ...r.files.map((f) => el('option', { value: String(f.id) },
    `${f.name}${f.type && f.type !== 'release' ? ' (' + f.type + ')' : ''} · ${fmtDate(f.date)}`)));
  if (r.best) sel.value = String(r.best.id);
  const cfButton = (label, extra = {}, primary = true) => {
    const b = el('button', primary ? { class: 'primary' } : {}, label);
    b.disabled = !r.files.length;
    b.addEventListener('click', async () => {
      const f = r.files.find((x) => String(x.id) === sel.value);
      if (!f) return;
      b.disabled = true;
      const res = await contentAction('POST', '/api/cf/install', { kind: r.kind, project_id: r.id, file_id: f.id, name: f.name, size: f.size || 0, title: r.title, ...extra });
      b.textContent = res && res.queued ? `Queued (#${res.position})` : res ? 'Installing…' : label;
    });
    return b;
  };
  // Data packs go into one world each (or wait for a new world), like on Modrinth.
  const install = r.kind === 'datapack'
    ? el('span', { class: 'row' }, cfButton('Add to a world…', { target: 'world' }), cfButton('Use in a new world', {}, false))
    : cfButton('Install');
  out.replaceChildren(el('div', { class: 'mod cf-card', style: 'display: flex; gap: 12px; align-items: flex-start;' },
    r.icon ? el('img', { src: r.icon, alt: '', style: 'width: 48px; height: 48px; border-radius: 8px;' }) : el('div', { class: 'ph' }),
    el('div', { class: 'grow' },
      el('div', { class: 'title' }, r.title, ' ', el('span', { class: 'chip' }, KIND_WORDS[r.kind] || r.kind)),
      el('div', { class: 'sub' }, r.summary),
      r.url && safeUrl(r.url) ? el('a', { href: r.url, target: '_blank', rel: 'noopener noreferrer', style: 'font-size: 13px;' }, 'Open on CurseForge') : null,
      r.files.length
        ? el('div', { style: 'margin-top: 8px;' }, el('div', { class: 'muted', style: 'font-size: 13px;' }, `File for ${forWhat}:`),
          el('div', { class: 'row', style: 'margin-top: 4px;' }, sel, install))
        : el('p', { class: 'fit-note' }, `No file of this ${KIND_WORDS[r.kind] || 'project'} is for ${forWhat}.`),
      r.kind === 'mod' ? el('p', { class: 'muted', style: 'font-size: 12px; margin: 6px 0 0;' },
        "CurseForge doesn't tell MC Helper which other mods this one needs — check its page for required mods.") : null)));
}
