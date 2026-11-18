// Grab — toolbar popup: download list and settings.

// Firefox names the API `browser`; Chromium browsers name it `chrome`
// (checked for .runtime: a page element with id="browser" also shows up as window.browser)
const ext = globalThis.browser && globalThis.browser.runtime ? globalThis.browser : globalThis.chrome;
const $ = (id) => document.getElementById(id);
const native = (msg) => ext.runtime.sendMessage({ cmd: 'native', msg });
const baseName = (p) => p.split(/[\\/]/).pop();  // Linux and Windows paths

function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text != null) e.textContent = text;
  return e;
}

let noticeTimer = null;
function notice(text) {
  const n = $('notice');
  n.textContent = text;
  n.hidden = false;
  clearTimeout(noticeTimer);
  noticeTimer = setTimeout(() => { n.hidden = true; }, 6000);
}

function describe(job) {
  switch (job.status) {
    case 'queued': return job.waiting ? 'Waiting for a free slot' : 'Starting…';
    case 'running': {
      const pct = job.percent != null ? `${job.percent.toFixed(1)}%` : '';
      return [pct, job.speed, job.eta && `ETA ${job.eta}`].filter(Boolean).join(' · ') || 'Working…';
    }
    case 'paused': return job.percent != null ? `Paused · ${job.percent.toFixed(1)}%` : 'Paused';
    case 'done': return 'Done';
    case 'cancelled': return 'Cancelled';
    default: return 'Failed';
  }
}

// ---------- download list ----------

// Rows are built once per job and only rebuilt when its state changes, so a
// button doesn't vanish under the pointer every time progress updates.
const rows = new Map();  // job id -> { row, sig }
const structure = (job) => [job.status, job.file, job.title, job.error, job.note].join('\u0000');

function buildRow(job) {
  const row = el('div', `job ${job.status}`);
  const title = el('div', 'title', job.file ? baseName(job.file) : (job.title || job.url));
  title.title = job.url;
  row.appendChild(title);

  const bar = el('div', 'bar');
  bar.appendChild(el('div'));
  row.appendChild(bar);

  const meta = el('div', 'meta');
  const kind = { file: 'File', torrent: 'Torrent' }[job.kind] || (job.quality === 'audio' ? 'Audio' : 'Video');
  meta.appendChild(el('span', '', kind));
  meta.appendChild(el('span', 'grow desc'));
  const action = (text, cmd, hint, extra) => {
    const b = el('button', '', text);
    if (hint) b.title = hint;
    b.onclick = async () => {
      b.disabled = true;
      const res = await native({ cmd, id: job.id, ...extra });
      if (res && !res.ok && res.error) notice(res.error);
      b.disabled = false;
      refresh();
    };
    meta.appendChild(b);
  };
  if (job.status === 'running') {
    action('Pause', 'pause');
    action('Cancel', 'cancel');
  } else if (job.status === 'queued') {
    action('Cancel', 'cancel');
  } else if (job.status === 'paused') {
    // url/page: the background collects that site's cookies again
    action('Resume', 'resume', null, { url: job.url, page: job.page });
    action('Cancel', 'cancel', 'Stop for good (the partial file is kept)');
  } else if (job.status === 'error' || job.status === 'cancelled') {
    action('Retry', 'resume', 'Try again, continuing from any partial download', { url: job.url, page: job.page });
  } else if (job.status === 'done' && job.file) {
    action('Open', 'open', null, { file: true });
    action('Folder', 'open');
  }
  row.appendChild(meta);
  if (job.status === 'error' && job.error) row.appendChild(el('div', 'err', job.error));
  // e.g. why a torrent went peer-to-peer instead of through the cloud
  if (job.note) row.appendChild(el('div', 'note', job.note));
  return row;
}

function updateRow(row, job) {
  row.querySelector('.bar > div').style.width = `${job.status === 'done' ? 100 : (job.percent || 0)}%`;
  row.querySelector('.desc').textContent = describe(job);
}

function render(jobs) {
  const box = $('jobs');
  if (!jobs.length) {
    rows.clear();
    box.replaceChildren(el('div', 'empty', 'No downloads yet. Hover a video and press Download, or right-click an image.'));
    return;
  }
  const empty = box.querySelector('.empty');
  if (empty) empty.remove();
  const seen = new Set();
  jobs.forEach((job, i) => {
    seen.add(job.id);
    let entry = rows.get(job.id);
    const sig = structure(job);
    if (!entry || entry.sig !== sig) {
      const row = buildRow(job);
      if (entry) entry.row.replaceWith(row);
      entry = { row, sig };
      rows.set(job.id, entry);
    }
    updateRow(entry.row, job);
    if (box.children[i] !== entry.row) box.insertBefore(entry.row, box.children[i] || null);
  });
  for (const [id, entry] of rows) {
    if (!seen.has(id)) {
      entry.row.remove();
      rows.delete(id);
    }
  }
}

async function refresh() {
  const res = await native({ cmd: 'list' });
  if (res && res.ok) render(res.jobs);
}

// one refresh at a time: the helper is a fresh process per call, which can
// take longer than a second on a slow machine
async function poll() {
  try {
    // what the tab plays while the popup is open shows up too
    await Promise.all([refresh(), loadTabMedia().catch(() => {})]);
  } finally {
    setTimeout(poll, 1000);
  }
}

async function checkHelper() {
  const s = $('status');
  const res = await native({ cmd: 'ping' });
  if (!res || !res.ok) {
    s.className = 'status bad';
    s.textContent = (res && res.error) || 'Helper not reachable';
    return null;
  }
  const missing = [];
  if (!res.ytdlp) missing.push('yt-dlp');
  if (!res.aria2) missing.push('aria2');
  if (!res.ffmpeg) missing.push('ffmpeg');
  if (missing.length) {
    s.className = 'status bad';
    s.textContent = res.platform === 'windows'
      ? `Missing: ${missing.join(', ')} — run Grab-Setup (or windows\\install.cmd) again, then restart the browser`
      : `Missing: ${missing.join(', ')} — see docs/install.md, then run ./install.sh again`;
  } else if (res.version !== ext.runtime.getManifest().version) {
    // one was updated without the other (a helper before 0.4.2 sends no version)
    s.className = 'status bad';
    s.textContent = `Grab's helper is ${res.version ? `version ${res.version}` : 'an older version'}, the extension ${ext.runtime.getManifest().version} — `
      + (res.platform === 'windows' ? 'run the newest Grab-Setup' : 'run ./install.sh from the newest version');
  } else {
    s.className = 'status';
    s.textContent = `Saving to ${res.outDir}`;
  }
  return res;  // its ping answer (version...)
}

// ---------- settings ----------

async function loadSettings() {
  const s = await ext.runtime.sendMessage({ cmd: 'settings' });
  if (s.windows) {
    // these browsers lock and encrypt their cookie file on Windows
    for (const o of $('cookies').querySelectorAll('optgroup option:not([value="firefox"])')) {
      o.disabled = true;
      o.textContent += ' (not on Windows)';
    }
  }
  $('menu').checked = !!s.menu;
  $('updates').checked = s.updates !== false;
  $('cookies').value = s.cookies || '';
  $('blocklist').value = (s.blocklist || []).join('\n');
}

function saveSettings() {
  const settings = {
    menu: $('menu').checked,
    updates: $('updates').checked,
    cookies: $('cookies').value,
    blocklist: $('blocklist').value.split('\n').map((l) => l.trim()).filter(Boolean),
  };
  return ext.storage.local.set({ settings });
}

// save on every keystroke: the popup can close at any moment, taking an
// unsaved edit with it
$('menu').onchange = saveSettings;
$('updates').onchange = () => { saveSettings(); if ($('updates').checked) checkForUpdate(); else $('update').hidden = true; };
$('cookies').onchange = saveSettings;
$('blocklist').addEventListener('input', saveSettings);
$('open').onclick = async () => {
  const res = await native({ cmd: 'open' });
  if (res && !res.ok && res.error) notice(res.error);
};
$('clear').onclick = async () => { await native({ cmd: 'clear' }); refresh(); };

// ---------- settings: downloads at once ----------
//
// The helper keeps this one: it decides when waiting downloads start, also
// while the browser is closed.

async function loadQueue() {
  const res = await native({ cmd: 'queue' });
  if (!res || !res.ok) {
    $('parallelHint').textContent = 'Update the helper (install it again) to use this.';
    return;
  }
  $('parallel').value = String(res.parallel);
  $('parallel').disabled = false;
}

$('parallel').onchange = async () => {
  const res = await native({ cmd: 'queue', parallel: Number($('parallel').value) });
  if (!res || !res.ok) notice(`Couldn't save it: ${(res && res.error) || 'no answer'}`);
  loadQueue();
  refresh();
};

// ---------- settings: cloud torrents ----------
//
// The helper keeps these, the API key and password included, and never hands
// those two back: an empty secret field means "keep the saved one".

let cloudLoaded = false;
let cloudEdited = false;  // typed into since the fields were last filled
for (const id of ['cloudProvider', 'torboxKey', 'rqbitUrl', 'rqbitUser', 'rqbitPass']) {
  $(id).addEventListener('input', () => { cloudEdited = true; });
}

function showCloudFields() {
  const p = $('cloudProvider').value;
  $('cloudTorbox').hidden = p !== 'torbox';
  $('cloudRqbit').hidden = p !== 'rqbit';
}

function cloudStatus(text, bad) {
  $('cloudStatus').textContent = text || '';
  $('cloudStatus').classList.toggle('bad', !!bad);
}

function showCloud(c) {
  const saved = 'Saved (type a new one to replace it)';
  $('cloudProvider').value = c.provider || '';
  $('rqbitUrl').value = c.rqbit_url || '';
  $('rqbitUser').value = c.rqbit_user || '';
  $('torboxKey').value = '';
  $('rqbitPass').value = '';
  $('torboxKey').placeholder = c.torbox_key_set ? saved : '';
  $('rqbitPass').placeholder = c.rqbit_pass_set ? saved : '';
  cloudEdited = false;
  showCloudFields();
}

// show: fill the fields in, unless the user has started typing meanwhile
async function loadCloud(show = true) {
  const c = await native({ cmd: 'cloud', action: 'get' });
  if (!c || !c.ok) {
    cloudStatus(`Couldn't read the torrent settings: ${(c && c.error) || 'no answer'}. Update the helper (install it again).`, true);
    return false;
  }
  cloudLoaded = true;
  if (show && !cloudEdited) showCloud(c);
  return true;
}

async function saveCloud() {
  // never save over settings this popup couldn't read
  if (!cloudLoaded && !(await loadCloud(false))) return false;
  const msg = {
    cmd: 'cloud', action: 'set', provider: $('cloudProvider').value,
    rqbit_url: $('rqbitUrl').value.trim(), rqbit_user: $('rqbitUser').value.trim(),
  };
  if ($('torboxKey').value.trim()) msg.torbox_key = $('torboxKey').value.trim();
  if ($('rqbitPass').value) msg.rqbit_pass = $('rqbitPass').value;
  const r = await native(msg);
  if (!r || !r.ok) {
    cloudStatus((r && r.error) || 'Couldn\'t save.', true);
    return false;
  }
  showCloud(r);
  return true;
}

async function cloudButton(work) {
  $('cloudSave').disabled = $('cloudTest').disabled = true;
  try {
    await work();
  } finally {
    $('cloudSave').disabled = $('cloudTest').disabled = false;
  }
}

$('cloudProvider').onchange = () => {
  showCloudFields();
  cloudStatus($('cloudProvider').value ? 'Fill in the details, then press Save.' : '');
  // turning it off takes effect at once; nothing else to fill in
  if (!$('cloudProvider').value) cloudButton(async () => {
    if (await saveCloud()) cloudStatus('Saved. Torrents download peer-to-peer.');
  });
};
$('cloudSave').onclick = () => cloudButton(async () => {
  if (await saveCloud()) cloudStatus($('cloudProvider').value ? 'Saved. Press Test to check it.' : 'Saved. Torrents download peer-to-peer.');
});
$('cloudTest').onclick = () => cloudButton(async () => {
  if (!(await saveCloud())) return;
  cloudStatus('Testing…');
  const r = await native({ cmd: 'cloud', action: 'test' });
  cloudStatus(r && r.ok ? `Saved. ${r.info}` : ((r && r.error) || 'The test failed.'), !(r && r.ok));
});

// ---------- tabs: Downloads / Torrents / Settings ----------

const TABS = ['downloads', 'torrents', 'settings'];
function showTab(name) {
  for (const t of TABS) {
    $(`tab-${t}`).setAttribute('aria-selected', String(t === name));
    $(`panel-${t}`).hidden = t !== name;
  }
  try { localStorage.setItem('tab', name); } catch { /* not kept; fine */ }
}
for (const t of TABS) $(`tab-${t}`).onclick = () => showTab(t);
{
  let last = 'downloads';
  try { last = localStorage.getItem('tab') || last; } catch { /* default */ }
  showTab(TABS.includes(last) ? last : 'downloads');
}

// ---------- torrents: a link, or the torrents found on a page ----------

const isTorrentLink = (url) => /^magnet:\?/i.test(url) || /^https?:\/\/[^?#]+\.torrent(?:[?#]|$)/i.test(url);

async function startTorrents(list, page) {
  let started = 0;
  for (const t of list) {
    const res = await ext.runtime.sendMessage({ cmd: 'grabTorrent', url: t.url, page });
    if (res && res.ok) started++;
    else notice(`${t.name || t.url}: ${(res && res.error) || 'couldn\'t start'}`);
  }
  if (started) {
    refresh();
    showTab('downloads'); // see them start
  }
  return started;
}

let found = { list: [], page: undefined, where: '' };

// The list survives the popup closing (it closes as soon as you click the
// page): kept in memory for this browser session only, for an hour.
const FOUND_KEY = 'foundTorrents';
const FOUND_KEEP = 60 * 60 * 1000;
const sessionStore = ext.storage && ext.storage.session;

function saveFound() {
  if (!sessionStore) return;
  const checked = [...$('foundList').querySelectorAll('input:checked')].map((b) => Number(b.dataset.i));
  const value = $('found').hidden ? null : { ...found, checked, at: Date.now() };
  (value ? sessionStore.set({ [FOUND_KEY]: value }) : sessionStore.remove(FOUND_KEY)).catch(() => {});
}

async function restoreFound() {
  if (!sessionStore) return;
  let saved;
  try { saved = (await sessionStore.get(FOUND_KEY))[FOUND_KEY]; } catch { return; }
  if (!saved || !Array.isArray(saved.list) || !saved.list.length || Date.now() - saved.at > FOUND_KEEP) return;
  showFound(saved.list, saved.page, saved.where, saved.checked || []);
}

function showFound(list, page, where, checked = []) {
  found = { list, page, where };
  const box = $('found');
  const items = $('foundList');
  items.replaceChildren();
  if (!list.length) {
    box.hidden = true;
    saveFound();
    notice(`No torrents found on ${where}.`);
    return;
  }
  for (const [i, t] of list.entries()) {
    const label = el('label');
    const box2 = el('input');
    box2.type = 'checkbox';
    box2.dataset.i = String(i);
    box2.checked = checked.includes(i);
    box2.onchange = updateFoundButtons;
    const text = el('div');
    text.appendChild(el('div', 'name', t.name));
    text.appendChild(el('div', 'info', [t.kind === 'magnet' ? 'Magnet' : '.torrent file', t.size].filter(Boolean).join(' · ')));
    text.title = t.url;
    label.append(box2, text);
    items.appendChild(label);
  }
  $('foundCount').textContent = `${list.length} torrent${list.length === 1 ? '' : 's'} on ${where}`;
  box.hidden = false;
  updateFoundButtons();
}

function checkedFound() {
  return [...$('foundList').querySelectorAll('input:checked')].map((b) => found.list[Number(b.dataset.i)]);
}

function updateFoundButtons() {
  const n = checkedFound().length;
  const all = $('foundList').querySelectorAll('input').length;
  $('foundGo').disabled = !n;
  $('foundGo').textContent = n ? `Download ${n} selected` : 'Download selected';
  $('foundAll').textContent = n === all ? 'Select none' : 'Select all';
  saveFound();
}

$('foundAll').onclick = () => {
  const boxes = [...$('foundList').querySelectorAll('input')];
  const on = !boxes.every((b) => b.checked);
  boxes.forEach((b) => { b.checked = on; });
  updateFoundButtons();
};

$('foundGo').onclick = async () => {
  const picked = checkedFound();
  $('foundGo').disabled = true;
  const started = await startTorrents(picked, found.page);
  if (started === picked.length) {
    $('found').hidden = true;
    saveFound();
  } else {
    updateFoundButtons();
  }
};

// a pasted page link: read it here (with this browser's cookies) and list its torrents
async function scanPage(url) {
  let res;
  try {
    res = await fetch(url, { credentials: 'include' });
  } catch {
    notice('Couldn\'t load that page. Open it in a tab and use Find torrents on this tab.');
    return;
  }
  // a download link that doesn't end in .torrent, but is one
  if (/bittorrent/i.test(res.headers.get('content-type') || '')) {
    if (await startTorrents([{ url }])) $('torrentUrl').value = '';
    return;
  }
  if (!res.ok) {
    notice(`That page answered HTTP ${res.status}. Open it in a tab and use Find torrents on this tab.`);
    return;
  }
  const doc = new DOMParser().parseFromString(await res.text(), 'text/html');
  const list = globalThis.grabFindTorrents(doc, res.url || url);
  showFound(list, res.url || url, 'that page');
  // nothing in the HTML: it may build its links with JavaScript
  if (!list.length) notice('No torrents in that page\'s HTML. If it shows some, open it in a tab and use Find torrents on this tab.');
}

async function goTorrent() {
  const input = $('torrentUrl');
  const url = input.value.trim();
  if (!/^(magnet:\?|https?:\/\/)/i.test(url)) {
    notice('Paste a magnet link, a link to a .torrent file, or the link of a page with torrents.');
    return;
  }
  $('torrentGo').disabled = true;
  try {
    if (isTorrentLink(url)) {
      if (await startTorrents([{ url }])) input.value = '';
    } else {
      await scanPage(url);
    }
  } finally {
    $('torrentGo').disabled = false;
  }
}
$('torrentGo').onclick = goTorrent;
$('torrentUrl').addEventListener('keydown', (e) => { if (e.key === 'Enter') goTorrent(); });

$('torrentTab').onclick = async () => {
  const [tab] = await ext.tabs.query({ active: true, currentWindow: true });
  let res = null;
  try {
    res = tab && await ext.tabs.sendMessage(tab.id, { cmd: 'findTorrents' }, { frameId: 0 });
  } catch { /* no content script: a browser page, or opened before Grab was (re)loaded */ }
  if (!res || !res.ok) {
    notice(tab && /^https?:/.test(tab.url || '')
      ? 'Reload that tab, then try again.'
      : 'Open a web page with torrents first.');
    return;
  }
  showFound(res.torrents, tab.url, 'this tab');
};

// Firefox lets people switch off an extension's access to websites; without
// it there's no button on videos and no cookies for "This browser"
const ALL_SITES = { origins: ['<all_urls>'] };
async function checkSiteAccess() {
  let granted = true;
  try { granted = await ext.permissions.contains(ALL_SITES); } catch { /* assume granted */ }
  const box = $('access');
  box.hidden = granted;
  $('grant').onclick = async () => {
    // must be called straight from the click, before anything else is awaited
    if (await ext.permissions.request(ALL_SITES)) {
      box.hidden = true;
      notice('Done. Reload the tabs you had open.');
    }
  };
}

// ---------- media this tab played (voice messages in chats, ...) ----------

let mediaTab = null;
let mediaShown = '';

// a short name for a stream's address: its file name, else its host
function mediaName(url) {
  try {
    const u = new URL(url);
    const file = decodeURIComponent(u.pathname.split('/').filter(Boolean).pop() || '');
    return file.length > 2 ? file : u.hostname;
  } catch { return url; }
}

async function loadTabMedia() {
  if (mediaTab == null) {
    const [tab] = await ext.tabs.query({ active: true, currentWindow: true });
    if (!tab || !/^https?:/.test(tab.url || '')) return;
    mediaTab = tab.id;
  }
  let list = [];
  try { list = (await ext.runtime.sendMessage({ cmd: 'tabMedia', tabId: mediaTab })) || []; } catch { /* none */ }
  const sig = list.map((m) => m.url + m.label).join('\n');
  if (sig === mediaShown) return;  // unchanged: leave the buttons alone
  mediaShown = sig;
  $('media').hidden = !list.length;
  $('mediaList').replaceChildren(...list.slice(0, 12).map((m) => {
    const row = el('div', 'media-item');
    const what = el('div', 'what');
    what.append(el('div', 'label', m.label), el('div', 'name', mediaName(m.url)));
    what.title = m.url;
    const b = el('button', '', 'Download');
    b.disabled = m.drm;
    b.onclick = async () => {
      b.disabled = true;
      const res = await ext.runtime.sendMessage({ cmd: 'grabTabMedia', tabId: mediaTab, url: m.url });
      if (res && res.ok) {
        b.textContent = 'Added ✓';
        refresh();
      } else {
        b.disabled = false;
        notice((res && res.error) || 'Couldn\'t start that download.');
      }
    };
    row.append(what, b);
    return row;
  }));
}

// ---------- the download folder ----------

function showOutDir(ping) {
  $('outDir').value = ping.outDirSource === 'missing' ? (ping.outDirChosen || '') : ping.outDir;
  $('outDirReset').textContent = ping.platform === 'windows' ? 'Use Downloads\\Grabbed' : 'Use Downloads/Grabbed';
  $('outDirHint').textContent = {
    env: 'Set by the GRAB_OUT_DIR environment variable; remove it to choose a folder here.',
    missing: `That folder isn't available right now (an unplugged drive?), so Grab saves to ${ping.outDir}. It goes back to it when the folder's there.`,
  }[ping.outDirSource] || 'Videos, files, torrents and full-size images go here.';
  const locked = ping.outDirSource === 'env';
  for (const id of ['outDir', 'outDirPick', 'outDirSave', 'outDirReset']) $(id).disabled = locked;
}

async function outDirChanged(res) {
  if (!res || !res.ok) {
    notice((res && res.error) || 'Couldn\'t change the folder.');
    return;
  }
  if (res.cancelled) return;
  const ping = await checkHelper();  // "Saving to …" and the field
  if (ping) showOutDir(ping);
}

$('outDirPick').onclick = async () => {
  $('outDirPick').disabled = true;
  // the folder dialog opens outside the browser; the helper saves the
  // choice itself, even if this popup closes meanwhile
  try { await outDirChanged(await native({ cmd: 'pick_out_dir' })); } finally { $('outDirPick').disabled = false; }
};
$('outDirSave').onclick = async () => outDirChanged(await native({ cmd: 'set_out_dir', path: $('outDir').value }));
$('outDir').addEventListener('keydown', async (e) => {
  if (e.key === 'Enter') outDirChanged(await native({ cmd: 'set_out_dir', path: $('outDir').value }));
});
$('outDirReset').onclick = async () => outDirChanged(await native({ cmd: 'set_out_dir', path: null }));

// ---------- updating Grab ----------

const IS_FIREFOX = ext.runtime.getURL('').startsWith('moz-extension:');
const myVersion = ext.runtime.getManifest().version;

// "0.4.10" > "0.4.9"
function newer(a, b) {
  const pa = String(a || '').split('.').map(Number);
  const pb = String(b || '').split('.').map(Number);
  for (let i = 0; i < 3; i++) if ((pa[i] || 0) !== (pb[i] || 0)) return (pa[i] || 0) > (pb[i] || 0);
  return false;
}

// The helper was updated (by the updater or a new Grab-Setup) and the
// extension's files with it: reload once to run them. Once per version, so
// an extension loaded from some other folder doesn't reload forever.
function catchUp(helperVersion) {
  if (IS_FIREFOX || !newer(helperVersion, myVersion)) return false;
  let done = null;
  try { done = localStorage.getItem('reloadedFor'); } catch { /* reload anyway */ }
  if (done === helperVersion) return false;
  try { localStorage.setItem('reloadedFor', helperVersion); } catch { /* fine */ }
  ext.runtime.reload();
  return true;
}

function showUpdate(text, { bad = false, notes = null, button = null } = {}) {
  $('update').hidden = false;
  $('updateText').textContent = text;
  $('updateText').className = bad ? 'grow bad' : 'grow';
  const link = $('updateNotes');
  link.hidden = !notes;
  link.onclick = (e) => { e.preventDefault(); if (notes) ext.tabs.create({ url: notes }); };
  const go = $('updateGo');
  go.hidden = !button;
  if (button) {
    go.textContent = button.text;
    go.disabled = false;
    go.onclick = button.onclick;
  }
}

let updatePoll = null;
function followUpdate(target) {
  clearInterval(updatePoll);
  // just the status: the setup reports "done" through it (Windows: read from
  // its log), and fewer helper starts while it replaces the helper's files
  updatePoll = setInterval(async () => {
    const st = await native({ cmd: 'update_status' });
    const s = st && st.status;
    if (s && s.state === 'done') {
      clearInterval(updatePoll);
      if (IS_FIREFOX) {
        showUpdate(`Grab ${target} is installed. Load the new extension-firefox (see the install guide).`);
      } else {
        showUpdate(`Grab ${target} is installed — restarting the extension…`);
        setTimeout(() => ext.runtime.reload(), 800);
      }
    } else if (s && s.state === 'error') {
      clearInterval(updatePoll);
      showUpdate(s.error || 'The update failed.', { bad: true, button: { text: 'Try again', onclick: installUpdate } });
    } else if (s && s.state === 'downloading') {
      showUpdate(`Downloading Grab ${target}…${s.percent ? ` ${Math.round(s.percent)}%` : ''}`);
    } else if (s && s.state === 'installing') {
      showUpdate(`Installing Grab ${target}…`);
    }
  }, 1500);
}

async function installUpdate() {
  $('updateGo').disabled = true;
  const res = await native({ cmd: 'update_install' });
  if (!res || !res.ok) {
    showUpdate((res && res.error) || 'Couldn\'t start the update.', { bad: true, button: { text: 'Try again', onclick: installUpdate } });
    return;
  }
  showUpdate(`Downloading Grab ${res.version}…`);
  followUpdate(res.version);
}

async function checkForUpdate() {
  if (!$('updates').checked) return;
  const res = await native({ cmd: 'update_check' });
  if (!res || !res.ok) return;
  const s = res.status;
  if (s && (s.state === 'downloading' || s.state === 'installing') && Date.now() / 1000 - (s.at || 0) < 600) {
    showUpdate(`Updating to Grab ${s.version}…`);
    followUpdate(s.version);
    return;
  }
  $('updateInfo').textContent = res.error
    ? `Version ${myVersion}. Couldn't check for updates just now.`
    : res.newer ? `Version ${myVersion}. Grab ${res.latest} is available.` : `Version ${myVersion} — up to date.`;
  if (!res.newer) return;
  const notes = typeof res.notes === 'string' && res.notes.startsWith('https://github.com/') ? res.notes : null;
  showUpdate(`Grab ${res.latest} is available.`, {
    notes,
    button: res.auto
      ? { text: 'Update', onclick: installUpdate }
      // an install that can't update itself (install.cmd, a git checkout...)
      : notes && { text: 'Download', onclick: () => ext.tabs.create({ url: notes }) },
  });
}

(async () => {
  restoreFound();
  await loadSettings();
  checkSiteAccess();
  const helper = await checkHelper();
  if (helper && catchUp(helper.version)) return;
  if (helper) {
    showOutDir(helper);
    loadCloud();
    loadQueue();
    poll();
    checkForUpdate();
  }
})();
