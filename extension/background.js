// Grab — background service worker.
// Talks to the local helper (native host "local.grab") for videos and fast
// link downloads; saves images itself through the downloads API.

// Firefox names the API `browser`; Chromium browsers name it `chrome`
// (checked for .runtime: a page element with id="browser" also shows up as window.browser)
const ext = globalThis.browser && globalThis.browser.runtime ? globalThis.browser : globalThis.chrome;
const IS_FIREFOX = ext.runtime.getURL('').startsWith('moz-extension:');

// pick.js: which detected stream is the video (shared with content.js).
// Firefox loads it before this file (background.scripts); Chrome's service
// worker loads it here.
if (typeof globalThis.importScripts === 'function' && !globalThis.grabPickStream) globalThis.importScripts('pick.js');

const HOST = 'local.grab';

const DEFAULT_SETTINGS = {
  menu: true,        // show the quality menu; false = always download best
  updates: true,     // the popup checks for a new release (GitHub, at most every 6 hours)
  // '' = off; 'this' = this browser hands its own cookies to the helper;
  // a browser name = yt-dlp reads that browser's cookie file from disk
  cookies: '',
  // sign-in and mail pages; add your own (bank, work tools) in the popup
  blocklist: [
    'accounts.google.com',
    'mail.google.com',
    'login.microsoftonline.com',
    'outlook.live.com',
  ],
};

// Chromium-family browsers whose cookie file can't be read on Windows (locked
// while running, and encrypted so only the browser itself can read it)
const LOCKED_ON_WINDOWS = ['chrome', 'chromium', 'brave', 'edge', 'opera', 'vivaldi'];

let onWindows;
async function isWindows() {
  if (onWindows === undefined) {
    try { onWindows = (await ext.runtime.getPlatformInfo()).os === 'win'; } catch { onWindows = false; }
  }
  return onWindows;
}

async function getSettings() {
  const { settings } = await ext.storage.local.get('settings');
  const s = { ...DEFAULT_SETTINGS, ...(settings || {}) };
  // a choice that can only fail here (saved before 'this' existed): switch it
  if (LOCKED_ON_WINDOWS.includes(s.cookies) && await isWindows()) {
    s.cookies = 'this';
    await ext.storage.local.set({ settings: s });
  }
  return s;
}

async function native(msg) {
  try {
    return await ext.runtime.sendNativeMessage(HOST, msg);
  } catch (e) {
    const text = String(e && e.message || e);
    // Chromium: "Specified native messaging host not found."
    // Firefox: "No such native application local.grab"
    if (/not found|no such native application/i.test(text)) {
      return { ok: false, error: 'Grab helper is not installed — see docs/install.md (step 2)', missingHost: true };
    }
    return { ok: false, error: text };
  }
}

function notify(title, message) {
  ext.notifications.create({ type: 'basic', iconUrl: 'icons/icon-128.png', title, message: message || '' });
}

function flashBadge(text, color) {
  ext.action.setBadgeBackgroundColor({ color });
  ext.action.setBadgeText({ text });
  setTimeout(restoreBadge, 2500);  // back to the update dot, if there is one
}

// ---------- telling you about an update ----------
//
// The popup shows the Update bar when it's opened. To tell you without
// opening it: a dot on the toolbar icon while an update is waiting, and one
// notification per new version. Checked on install, on browser start and
// every 6 hours, through the helper (which asks GitHub at most every 6 hours
// itself). What's waiting is kept in storage.session, since the service
// worker comes and goes.

const UPDATE_ALARM = 'grab-update-check';
const UPDATE_NOTE = 'grab-update';

async function restoreBadge() {
  const { updateWaiting } = await ext.storage.session.get('updateWaiting');
  if (updateWaiting) {
    ext.action.setBadgeBackgroundColor({ color: '#2563eb' });
    ext.action.setBadgeText({ text: '•' });
    ext.action.setTitle({ title: `Grab ${updateWaiting.version} is available` });
  } else {
    ext.action.setBadgeText({ text: '' });
    ext.action.setTitle({ title: 'Grab' });
  }
}

async function checkForUpdate() {
  const settings = await getSettings();
  const res = settings.updates === false ? null : await native({ cmd: 'update_check' });
  const notes = res && typeof res.notes === 'string' && res.notes.startsWith('https://github.com/') ? res.notes : null;
  const waiting = res && res.ok && res.newer ? { version: res.latest, notes } : null;
  await ext.storage.session.set({ updateWaiting: waiting });
  await restoreBadge();
  if (!waiting) return;
  const { notifiedVersion } = await ext.storage.local.get('notifiedVersion');
  if (notifiedVersion === waiting.version) return;  // once per version
  await ext.storage.local.set({ notifiedVersion: waiting.version });
  ext.notifications.create(UPDATE_NOTE, {
    type: 'basic', iconUrl: 'icons/icon-128.png',
    title: `Grab ${waiting.version} is available`,
    message: res.auto ? 'Click to update.' : 'Click to see what\'s new.',
  });
}

function scheduleUpdateChecks() {
  ext.alarms.create(UPDATE_ALARM, { delayInMinutes: 1, periodInMinutes: 360 });
}
ext.runtime.onInstalled.addListener(scheduleUpdateChecks);
ext.runtime.onStartup.addListener(scheduleUpdateChecks);
ext.alarms.onAlarm.addListener((alarm) => {
  if (alarm.name === UPDATE_ALARM) checkForUpdate().catch(() => {});
});

// the notification opens the popup with its Update bar; where a browser
// doesn't allow that from here, the release page
ext.notifications.onClicked.addListener(async (id) => {
  if (id !== UPDATE_NOTE) return;
  ext.notifications.clear(id);
  try {
    await ext.action.openPopup();
  } catch {
    const { updateWaiting } = await ext.storage.session.get('updateWaiting');
    if (updateWaiting && updateWaiting.notes) ext.tabs.create({ url: updateWaiting.notes });
  }
});

// "Check for updates" switched off: no dot; switched on: look now
ext.storage.onChanged.addListener((changes, area) => {
  if (area !== 'local' || !changes.settings) return;
  const before = (changes.settings.oldValue || {}).updates;
  const now = (changes.settings.newValue || {}).updates;
  if (before === now) return;
  if (now === false) ext.storage.session.set({ updateWaiting: null }).then(restoreBadge);
  else checkForUpdate().catch(() => {});
});

// ---------- this browser's login ----------
//
// yt-dlp's --cookies-from-browser reads a browser's cookie file from disk,
// which fails on Windows for Chrome, Edge, Brave and the rest: the file is
// locked while the browser runs and its contents are encrypted so only the
// browser can read them. The browser itself hands its cookies to an
// extension in plain form, so for 'this' the extension collects the ones the
// download needs and gives them to the helper (local only).

const MAX_COOKIES = 500;

// "www.bbc.co.uk" -> "bbc.co.uk", "m.youtube.com" -> "youtube.com". A rough
// guess at the site; it only decides which cookies are sent to the helper.
function siteDomain(host) {
  const parts = host.split('.');
  if (parts.length <= 2 || /^[\d.]+$/.test(host)) return host;
  const n = parts.length;
  const short = parts[n - 1].length === 2 && parts[n - 2].length <= 3;
  return parts.slice(short ? -3 : -2).join('.');
}

// the cookie store a tab uses: a private window or a Firefox container has its own
async function storeFor(tabId) {
  if (tabId == null || tabId < 0) return undefined;
  try {
    const stores = await ext.cookies.getAllCookieStores();
    const s = stores.find((st) => (st.tabIds || []).includes(tabId));
    return s ? s.id : undefined;
  } catch {
    return undefined;
  }
}

async function cookiesFor(urls, tabId) {
  const query = {};
  const storeId = await storeFor(tabId);
  if (storeId) query.storeId = storeId;
  // Firefox with first-party isolation on refuses queries without this
  if (IS_FIREFOX) query.firstPartyDomain = null;
  const found = new Map();
  for (const href of urls) {
    // a magnet: link has no host; an empty domain would match every cookie
    if (!/^https?:/i.test(href)) continue;
    let host;
    try { host = new URL(href).hostname; } catch { continue; }
    if (!host) continue;
    for (const q of [{ url: href }, { domain: siteDomain(host) }]) {
      let list = [];
      try { list = await ext.cookies.getAll({ ...query, ...q }); } catch { /* skip */ }
      for (const c of list) found.set(`${c.domain}\t${c.path}\t${c.name}`, c);
    }
  }
  return [...found.values()].slice(0, MAX_COOKIES).map((c) => ({
    domain: c.domain, hostOnly: !!c.hostOnly, path: c.path, secure: !!c.secure,
    expires: c.session ? 0 : Math.floor(c.expirationDate || 0), name: c.name, value: c.value,
  }));
}

// what to add to a 'start' request for the login setting
async function loginFields(settings, urls, tabId) {
  if (settings.cookies !== 'this') return { cookies: settings.cookies };
  return { cookies: 'this', cookieJar: await cookiesFor(urls.filter(Boolean), tabId) };
}

async function startVideo({ url, page, title, quality, stream }, tabId) {
  const settings = await getSettings();
  // a detected stream goes with the headers its player sent (looked up here,
  // not taken from the message, so a page can't choose them)
  let headers;
  if (stream && tabId != null) {
    const found = (await getStreams(tabId)).find((s) => s.url === url);
    if (found && found.headers) headers = found.headers;
  }
  const res = await native({
    cmd: 'start', kind: 'video', url, page, title,
    quality: quality || 'best',
    ...(await loginFields(settings, [url, page], tabId)),
    // a sniffed playlist/file has no useful title of its own; name it after the page
    stream: !!stream,
    ...(headers ? { headers } : {}),
  });
  if (res && res.ok) flashBadge('↓', '#2563eb');
  return res;
}

async function startFile({ url, page }, tabId) {
  const settings = await getSettings();
  // aria2 can only use cookies handed over in a file, not a browser's own
  const login = settings.cookies === 'this' ? await loginFields(settings, [url, page], tabId) : {};
  const res = await native({ cmd: 'start', kind: 'file', url, page, ...login });
  if (res && res.ok) flashBadge('↓', '#2563eb');
  return res;
}

// a magnet link, or a link to a .torrent file; cookies only for the latter
async function startTorrent({ url, page }, tabId) {
  const settings = await getSettings();
  const login = settings.cookies === 'this' && /^https?:/i.test(url)
    ? await loginFields(settings, [url, page], tabId) : {};
  const res = await native({ cmd: 'start', kind: 'torrent', url, page, ...login });
  if (res && res.ok) flashBadge('↓', '#2563eb');
  return res;
}

// ---------- full-size images ----------

// Each rule maps a thumbnail URL to the likely original. Every guess is
// checked before use, so a wrong guess just falls back to what was clicked.
const IMAGE_RULES = [
  // X / Twitter: name=small|medium|large -> orig
  (u) => u.hostname === 'pbs.twimg.com' && u.pathname.startsWith('/media/')
    ? (u.searchParams.set('name', 'orig'), u) : null,
  // Reddit previews -> i.redd.it original
  (u) => {
    if (u.hostname !== 'preview.redd.it') return null;
    const base = u.pathname.split('/').pop();
    const m = base.match(/-v0-([a-z0-9]+)\.(\w+)$/i);
    return new URL(`https://i.redd.it/${m ? `${m[1]}.${m[2]}` : base}`);
  },
  // Pinterest sized folders -> originals
  (u) => u.hostname === 'i.pinimg.com' && /^\/\d+x(\d+)?\//.test(u.pathname)
    ? (u.pathname = u.pathname.replace(/^\/\d+x(\d+)?\//, '/originals/'), u) : null,
  // Wikimedia thumbs
  (u) => u.hostname === 'upload.wikimedia.org' && u.pathname.includes('/thumb/')
    ? (u.pathname = u.pathname.replace('/thumb/', '/').replace(/\/[^/]+$/, ''), u) : null,
  // Unsplash resize params
  (u) => {
    if (u.hostname !== 'images.unsplash.com') return null;
    for (const p of ['w', 'h', 'q', 'fit', 'crop', 'auto', 'dpr', 'fm']) u.searchParams.delete(p);
    return u;
  },
  // Google user content (Photos, Blogger, Play): =w400-h300... -> =s0
  (u) => /\.googleusercontent\.com$/.test(u.hostname) && /=[swh]\d+[^/]*$/.test(u.pathname)
    ? (u.pathname = u.pathname.replace(/=[swh]\d+[^/]*$/, '=s0'), u) : null,
  // YouTube thumbnails -> maxres
  (u) => /(^|\.)ytimg\.com$/.test(u.hostname) && /\/(hq|mq|sd)default\.jpg$/.test(u.pathname)
    ? (u.pathname = u.pathname.replace(/\/(hq|mq|sd)default\.jpg$/, '/maxresdefault.jpg'), u) : null,
  // WordPress-style size suffix: photo-300x200.jpg -> photo.jpg
  (u) => /-\d{2,4}x\d{2,4}\.(jpe?g|png|webp|gif|avif)$/i.test(u.pathname)
    ? (u.pathname = u.pathname.replace(/-\d{2,4}x\d{2,4}(\.\w+)$/, '$1'), u) : null,
];

function upgradeImageUrl(url) {
  let u;
  try { u = new URL(url); } catch { return null; }
  for (const rule of IMAGE_RULES) {
    const out = rule(new URL(u));
    if (out && out.href !== url) return out.href;
  }
  return null;
}

// Returns the content-type if `url` serves an image, else null.
async function probeImage(url) {
  for (const method of ['HEAD', 'GET']) {
    try {
      const ctrl = new AbortController();
      const timer = setTimeout(() => ctrl.abort(), 6000);
      const res = await fetch(url, {
        method, credentials: 'include', signal: ctrl.signal,
        headers: method === 'GET' ? { Range: 'bytes=0-1023' } : {},
      });
      clearTimeout(timer);
      const type = (res.headers.get('content-type') || '').split(';')[0].trim();
      if (res.ok && type.startsWith('image/')) return type;
      if (method === 'HEAD' && res.status !== 405 && res.status !== 403) return null;
    } catch {
      // network error or timeout: try GET once, then give up
    }
  }
  return null;
}

const EXT_FOR_TYPE = {
  'image/jpeg': 'jpg', 'image/png': 'png', 'image/webp': 'webp', 'image/gif': 'gif',
  'image/avif': 'avif', 'image/svg+xml': 'svg', 'image/bmp': 'bmp', 'image/heic': 'heic',
};

function imageFilename(url, type) {
  let base = 'image';
  try {
    base = decodeURIComponent(new URL(url).pathname.split('/').pop() || 'image');
  } catch { /* keep default */ }
  // control characters aren't allowed in file names
  // eslint-disable-next-line no-control-regex
  base = base.replace(/[\\/:*?"<>|\x00-\x1f]/g, '_').replace(/^[.\s]+/, '').slice(0, 120) || 'image';
  const suffix = EXT_FOR_TYPE[type];
  if (suffix && !new RegExp(`\\.(${suffix}|jpeg)$`, 'i').test(base)) {
    base = base.replace(/\.(jpe?g|png|webp|gif|avif|image)$/i, '') + '.' + suffix;
  }
  return `Grabbed/${base}`;
}

async function saveImage(srcUrl, hintUrl, page, tabId) {
  if (!/^(https?|data):/.test(srcUrl)) {
    notify('Can\'t save this image', 'It isn\'t a normal web address (blob/inline).');
    return;
  }
  const candidates = [];
  for (const u of [hintUrl, srcUrl]) {
    if (!u) continue;
    const up = upgradeImageUrl(u);
    if (up) candidates.push(up);
    candidates.push(u);
  }
  let chosen = srcUrl;
  let type = null;
  for (const c of [...new Set(candidates)]) {
    if (c.startsWith('data:')) { chosen = c; break; }
    type = await probeImage(c);
    if (type) { chosen = c; break; }
  }
  const name = chosen.startsWith('data:') ? 'Grabbed/image' : imageFilename(chosen, type);
  const suffix = (name.match(/\.\w+$/) || [''])[0];
  // a download folder chosen in Grab's settings: the browser can only save
  // inside its own download folder, so the helper saves it there (and it's
  // in Grab's list). Inline data: images stay with the browser.
  if (!chosen.startsWith('data:')) {
    const ping = await native({ cmd: 'ping' });
    if (ping && ping.ok && ['custom', 'env'].includes(ping.outDirSource)) {
      const settings = await getSettings();
      const login = settings.cookies === 'this' ? await loginFields(settings, [chosen, page], tabId) : {};
      const res = await native({ cmd: 'start', kind: 'file', url: chosen, page, out: name.replace(/^Grabbed\//, ''), ...login });
      if (res && res.ok) {
        flashBadge('✓', '#16a34a');
        return;
      }
      // otherwise the browser saves it, as without a chosen folder
    }
  }
  // Chrome refuses some names (e.g. Windows-reserved "CON.jpg"); then use a plain one
  for (const filename of [name, `Grabbed/image-${Date.now()}${suffix}`]) {
    try {
      await ext.downloads.download({ url: chosen, filename, conflictAction: 'uniquify', saveAs: false });
      flashBadge('✓', '#16a34a');
      return;
    } catch (e) {
      if (!/filename/i.test(String(e && e.message))) {
        notify('Image download failed', String(e && e.message || e));
        return;
      }
    }
  }
  notify('Image download failed', 'Chrome refused the file name.');
}

// ---------- context menus ----------

ext.runtime.onInstalled.addListener(() => {
  ext.contextMenus.removeAll(() => {
    ext.contextMenus.create({ id: 'grab-image', title: 'Save full-size image', contexts: ['image'] });
    ext.contextMenus.create({ id: 'grab-video', title: 'Download this video', contexts: ['video'] });
    ext.contextMenus.create({ id: 'grab-audio', title: 'Download this audio', contexts: ['audio'] });
    ext.contextMenus.create({ id: 'grab-link-video', title: 'Download video from this link', contexts: ['link'] });
    ext.contextMenus.create({ id: 'grab-link-file', title: 'Download link (fast, 16 connections)', contexts: ['link'] });
    ext.contextMenus.create({ id: 'grab-page', title: 'Download video on this page', contexts: ['page'] });
    ext.contextMenus.create({
      id: 'grab-link-torrent', title: 'Download torrent', contexts: ['link'],
      targetUrlPatterns: ['*://*/*.torrent', '*://*/*.torrent?*', '*://*/*.TORRENT'],
    });
    // its own item: a browser that rejects the magnet: pattern loses only this
    // one (the popup takes pasted magnet links either way)
    try {
      ext.contextMenus.create({
        id: 'grab-link-magnet', title: 'Download torrent', contexts: ['link'], targetUrlPatterns: ['magnet:*'],
      }, () => void ext.runtime.lastError);
    } catch { /* pattern not supported here */ }
  });
});

// Ask the content script in the clicked frame what was under the pointer.
async function contextInfo(tab, frameId) {
  try {
    return await ext.tabs.sendMessage(tab.id, { cmd: 'context' }, { frameId });
  } catch {
    return null; // no content script there (chrome:// page, blocked site, not reloaded since install)
  }
}

function reportStart(res) {
  if (!res || !res.ok) notify('Grab couldn\'t start', (res && res.error) || 'Unknown error');
}

ext.contextMenus.onClicked.addListener(async (info, tab) => {
  const page = info.frameUrl || info.pageUrl;
  switch (info.menuItemId) {
    case 'grab-image': {
      const ctx = await contextInfo(tab, info.frameId);
      await saveImage(info.srcUrl, ctx && ctx.image, page, tab.id);
      break;
    }
    case 'grab-audio': {
      // the element's own file, else the audio this frame played (only if
      // there's no doubt which: chats play many)
      let url = /^https?:/.test(info.srcUrl || '') ? info.srcUrl : null;
      if (!url) {
        const audio = (await streamsForMenu(tab.id, info.frameId)).filter((x) => x.kind === 'audio');
        if (audio.length !== 1) {
          notify('Pick the audio in Grab', 'Play it, then click Grab\'s icon: it\'s listed under "On this tab".');
          break;
        }
        url = audio[0].url;
      }
      reportStart(await startVideo({ url, page, title: tab.title, quality: 'best', stream: true }, tab.id));
      break;
    }
    case 'grab-video': {
      const ctx = await contextInfo(tab, info.frameId);
      let v = (ctx && ctx.video) || { url: /^https?:/.test(info.srcUrl || '') ? info.srcUrl : page, page };
      if (v.fallback) {
        // the same rule as the button: only a stream that's surely this video's
        const list = await streamsForMenu(tab.id, info.frameId);
        const s = globalThis.grabPickStream(list, ctx && ctx.duration, (ctx && ctx.videoCount) || 1);
        if (!s && list.some((x) => !x.drm)) {
          notify('Pick the stream for this video', 'There are several videos here. Hover this one, press Download and choose its stream under Detected streams.');
          break;
        }
        if (s) v = { url: s.url, page: v.page, stream: true };
      }
      reportStart(await startVideo({ ...v, title: tab.title }, tab.id));
      break;
    }
    case 'grab-link-video':
      reportStart(await startVideo({ url: info.linkUrl, page }, tab.id));
      break;
    case 'grab-link-file':
      reportStart(await startFile({ url: info.linkUrl, page }, tab.id));
      break;
    case 'grab-page':
      reportStart(await startVideo({ url: tab.url, page: tab.url, title: tab.title }, tab.id));
      break;
    case 'grab-link-torrent':
    case 'grab-link-magnet':
      reportStart(await startTorrent({ url: info.linkUrl, page }, tab.id));
      break;
  }
});

// The Download button's font files as base64, read once per service worker
// (about 60 KB). The content script adds them with FontFace, so the fonts
// don't have to be web-accessible.
let fontFiles = null;
function buttonFont() {
  fontFiles = fontFiles || Promise.all([400, 600].map(async (weight) => {
    const res = await fetch(ext.runtime.getURL(`fonts/ibm-plex-sans-latin-${weight}.woff2`));
    const bytes = new Uint8Array(await res.arrayBuffer());
    let bin = '';
    for (let i = 0; i < bytes.length; i += 0x8000) bin += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
    return { weight, data: btoa(bin) };
  })).catch((e) => { fontFiles = null; throw e; });
  return fontFiles;
}

// ---------- messages from content script and popup ----------

ext.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  (async () => {
    switch (msg && msg.cmd) {
      case 'grabVideo':
        return startVideo(msg, sender.tab && sender.tab.id);
      case 'streams':
        return sender.tab ? streamsForMenu(sender.tab.id, sender.frameId) : [];
      case 'tabMedia': // popup: what this tab played, every frame
        return Number.isInteger(msg.tabId) ? streamsForMenu(msg.tabId) : [];
      case 'grabTabMedia': { // popup: download one of those
        if (!Number.isInteger(msg.tabId)) return { ok: false, error: 'no tab' };
        const item = (await getStreams(msg.tabId)).find((s) => s.url === msg.url);
        if (!item) return { ok: false, error: 'That media is gone from this tab; play it again.' };
        let title = '';
        try { title = (await ext.tabs.get(msg.tabId)).title || ''; } catch { /* untitled */ }
        return startVideo({ url: item.url, page: item.page, title, quality: 'best', stream: true }, msg.tabId);
      }
      case 'font': // the Download button's font, for the content script
        return buttonFont();
      case 'settings':
        return { ...(await getSettings()), windows: await isWindows() };
      case 'grabTorrent': // popup: a pasted magnet or .torrent link, or one found on a page
        return startTorrent({ url: String(msg.url || '').trim(), page: typeof msg.page === 'string' ? msg.page : undefined });
      case 'native': // popup passthrough: ping / list / cancel / clear / open / updates / cloud / queue
        // the cloud settings hold an API key and a password, and settings are
        // the user's to change: the popup only, never a content script
        // running inside a web page
        if (msg.msg && ['cloud', 'queue'].includes(msg.msg.cmd)) {
          if (sender.tab || sender.id !== ext.runtime.id) return { ok: false, error: 'not allowed' };
          return native(msg.msg);
        }
        if (!['ping', 'list', 'cancel', 'pause', 'resume', 'clear', 'open',
          'update_check', 'update_status', 'update_install', 'set_out_dir', 'pick_out_dir'].includes(msg.msg && msg.msg.cmd)) {
          return { ok: false, error: 'not allowed' };
        }
        if (msg.msg.cmd === 'resume') {
          // Resume/Retry use the login setting as it is now, with fresh cookies
          const { id, url, page } = msg.msg;
          return native({ cmd: 'resume', id, ...(await loginFields(await getSettings(), [url, page])) });
        }
        return native(msg.msg);
      default:
        return { ok: false, error: 'unknown message' };
    }
  })().then(sendResponse, (e) => sendResponse({ ok: false, error: String(e) }));
  return true;
});

// ---------- stream sniffer ----------
//
// Watches the *addresses* of requests tabs make (never their contents) and
// remembers video playlists (.m3u8 / .mpd) and large direct video files, so
// the download button has something to offer on sites yt-dlp doesn't know.
// Each playlist is fetched once to label it (quality, length) and to spot
// DRM, which Grab won't try to download.

const MAX_PER_TAB = 20;
const PLAYLIST_TYPES = /^(application\/(vnd\.apple\.mpegurl|x-mpegurl|dash\+xml)|audio\/(x-)?mpegurl)$/i;
const PLAYLIST_EXT = /\.(m3u8|mpd)(?:$|[?#])/i;
const SEGMENT_EXT = /\.(ts|m4s|m4v|m4a|aac|vtt|webvtt|key|cmfv|cmfa)(?:$|[?#])/i;
const MIN_DIRECT_BYTES = 2 * 1024 * 1024;
// audio a page plays through a media element (<audio>, new Audio()): voice
// messages in chats, podcasts. Not fetch/XHR, which is how pages load their
// sound effects. Small files count: a voice message can be a few KB.
const AUDIO_TYPES = /^audio\/(mpeg|mp3|mp4|x-m4a|aac|ogg|opus|webm|wav|x-wav|wave|flac|x-flac)$/;
// audio served under a video or generic type, told by its name: Instagram's
// voice messages are ".../audioclip-<time>-<n>.mp4" as video/mp4
const AUDIO_NAME = /(^|[/_-])(audioclip|audio|voice|ptt)[^/]*$|\.(mp3|m4a|aac|ogg|oga|opus|wav|flac|weba)$/i;
const AUDIO_LIKE_TYPES = /^(video\/(mp4|webm|ogg)|application\/octet-stream|binary\/octet-stream)?$/;
const MIN_AUDIO_BYTES = 4 * 1024;
// a media element fetches whole files (players' stream pieces come through
// fetch/XHR), so short clips it plays count from this size
const MIN_MEDIA_ELEMENT_VIDEO_BYTES = 256 * 1024;
const AUDIO_NAMES = { mpeg: 'MP3', mp3: 'MP3', mp4: 'M4A', 'x-m4a': 'M4A', aac: 'AAC', ogg: 'OGG', opus: 'OPUS',
  webm: 'WEBM', wav: 'WAV', 'x-wav': 'WAV', wave: 'WAV', flac: 'FLAC', 'x-flac': 'FLAC' };

const storeKey = (tabId) => `streams:${tabId}`;

async function getStreams(tabId) {
  const key = storeKey(tabId);
  const got = await ext.storage.session.get(key);
  return got[key] || [];
}

async function setStreams(tabId, list) {
  await ext.storage.session.set({ [storeKey(tabId)]: list });
}

// storage.session writes are async; serialise per tab so concurrent
// detections don't overwrite each other
const tabLocks = new Map();
function withTab(tabId, fn) {
  const prev = tabLocks.get(tabId) || Promise.resolve();
  const next = prev.then(fn, fn);
  tabLocks.set(tabId, next.catch(() => {}));
  return next;
}

function header(headers, name) {
  const h = (headers || []).find((x) => x.name.toLowerCase() === name);
  return h ? h.value : '';
}

function totalBytes(headers) {
  const range = header(headers, 'content-range').match(/\/(\d+)\s*$/);
  if (range) return Number(range[1]);
  return Number(header(headers, 'content-length')) || 0;
}

function hostBlocked(url, list) {
  let h;
  try { h = new URL(url).hostname; } catch { return false; }
  return (list || []).some((p) => {
    p = String(p).trim().toLowerCase().replace(/^\*\./, '');
    return p && (h === p || h.endsWith('.' + p));
  });
}

// ---------- playlist inspection ----------

function fmtDuration(sec) {
  if (!sec || !isFinite(sec)) return '';
  sec = Math.round(sec);
  const h = Math.floor(sec / 3600);
  const m = Math.floor((sec % 3600) / 60);
  const s = String(sec % 60).padStart(2, '0');
  return h ? `${h}:${String(m).padStart(2, '0')}:${s}` : `${m}:${s}`;
}

function isoDuration(iso) {
  const m = /^P(?:(\d+(?:\.\d+)?)D)?(?:T(?:(\d+(?:\.\d+)?)H)?(?:(\d+(?:\.\d+)?)M)?(?:(\d+(?:\.\d+)?)S)?)?$/.exec(iso || '');
  if (!m) return 0;
  const [, d = 0, h = 0, min = 0, s = 0] = m.map((x) => Number(x) || 0);
  return d * 86400 + h * 3600 + min * 60 + s;
}

function inspectHls(text, url) {
  const info = { format: 'HLS', children: [] };
  if (/#EXT-X-KEY:[^\n]*(METHOD=SAMPLE-AES|KEYFORMAT="?(com\.widevine|com\.apple\.streamingkeydelivery|com\.microsoft\.playready|urn:uuid))/i.test(text) ||
      /#EXT-X-SESSION-KEY:[^\n]*METHOD=SAMPLE-AES/i.test(text)) {
    info.drm = true;
  }
  if (/#EXT-X-STREAM-INF/i.test(text)) {
    info.master = true;
    let height = 0;
    const lines = text.split(/\r?\n/);
    for (let i = 0; i < lines.length; i++) {
      const m = /RESOLUTION=\d+x(\d+)/i.exec(lines[i]);
      if (/^#EXT-X-STREAM-INF/i.test(lines[i]) && m) height = Math.max(height, Number(m[1]));
      if (lines[i] && !lines[i].startsWith('#')) {
        try { info.children.push(new URL(lines[i].trim(), url).href); } catch { /* skip */ }
      }
    }
    // alternate audio/subtitle renditions are children too
    for (const m of text.matchAll(/#EXT-X-MEDIA:[^\n]*URI="([^"]+)"/gi)) {
      try { info.children.push(new URL(m[1], url).href); } catch { /* skip */ }
    }
    info.height = height || null;
  } else {
    let total = 0;
    for (const m of text.matchAll(/#EXTINF:([\d.]+)/gi)) total += Number(m[1]);
    info.duration = total || null;
    info.live = !/#EXT-X-ENDLIST/i.test(text);
  }
  return info;
}

function inspectDash(text) {
  const info = { format: 'DASH', children: [] };
  if (/<ContentProtection\b/i.test(text)) info.drm = true;
  const dur = /mediaPresentationDuration="([^"]+)"/i.exec(text);
  info.duration = dur ? isoDuration(dur[1]) : null;
  info.live = /type="dynamic"/i.test(text);
  let height = 0;
  for (const m of text.matchAll(/<Representation\b[^>]*\bheight="(\d+)"/gi)) height = Math.max(height, Number(m[1]));
  info.height = height || null;
  return info;
}

async function inspectPlaylist(url, isDash) {
  try {
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), 6000);
    const res = await fetch(url, { credentials: 'include', signal: ctrl.signal });
    clearTimeout(timer);
    if (!res.ok) return null;
    const text = (await res.text()).slice(0, 2_000_000);
    if (isDash || /<MPD\b/i.test(text)) return inspectDash(text);
    if (!text.trimStart().startsWith('#EXTM3U')) return null; // not actually a playlist
    const info = inspectHls(text, url);
    // a master playlist doesn't say how long the video is; its first variant
    // does, and that's what tells the video from an ad
    if (info.master && info.children.length) {
      const variant = await inspectPlaylist(info.children[0], false);
      if (variant && !variant.master) {
        info.duration = variant.duration;
        info.live = variant.live;
      }
    }
    return info;
  } catch {
    return null;
  }
}

function fmtBytes(n) {
  return n >= 1048576 ? `${(n / 1048576).toFixed(n >= 10485760 ? 0 : 1)} MB` : `${Math.max(1, Math.round(n / 1024))} KB`;
}

function labelFor(s) {
  if (s.drm) return 'DRM-protected — can\'t download';
  if (s.kind === 'audio') {
    // by the subtype, whatever the main type says (audio in an MP4 is M4A)
    const sub = (s.mime.split('/')[1] || '').toLowerCase();
    const ext = ((s.url.split(/[?#]/)[0].match(/\.(\w{2,4})$/) || [])[1] || '').toUpperCase();
    return ['Audio', AUDIO_NAMES[sub] || ext || 'file', s.bytes && fmtBytes(s.bytes)].filter(Boolean).join(' · ');
  }
  const parts = [];
  if (s.height) parts.push(`${s.height}p`);
  parts.push(s.kind === 'direct' ? (s.mime || 'video file').replace(/^video\//, '').toUpperCase() : s.format);
  if (s.live) parts.push('live');
  else if (s.duration) parts.push(fmtDuration(s.duration));
  if (s.kind === 'direct' && s.bytes) parts.push(`${(s.bytes / 1048576).toFixed(0)} MB`);
  return parts.join(' · ');
}

// ---------- detection ----------

async function record(tabId, entry) {
  return withTab(tabId, async () => {
    const list = await getStreams(tabId);
    if (list.some((s) => s.url === entry.url)) return;
    // a variant of a master we already have isn't worth listing separately
    if (list.some((s) => s.children && s.children.includes(entry.url))) return;
    list.unshift(entry);
    // and if this is a master, drop variants already listed
    const kids = new Set(entry.children || []);
    const kept = list.filter((s) => s === entry || !kids.has(s.url));
    await setStreams(tabId, kept.slice(0, MAX_PER_TAB));
  });
}

// Signed stream links (token in the URL) are often refused unless the request
// also looks like the player's: same Origin, Referer and User-Agent (some
// hosts tie the token to the User-Agent). Remember what the browser sent for
// each request, so a detected stream can hand those to yt-dlp. Cookies stay
// with the login setting, not here.
const SENT_HEADERS = ['referer', 'origin', 'user-agent'];
const sentHeaders = new Map(); // requestId -> { Referer, Origin, User-Agent }

function onSend(details) {
  if (details.tabId < 0 || details.method !== 'GET') return;
  const h = {};
  for (const { name, value } of details.requestHeaders || []) {
    const lower = name.toLowerCase();
    if (SENT_HEADERS.includes(lower) && value) {
      h[lower === 'user-agent' ? 'User-Agent' : lower[0].toUpperCase() + lower.slice(1)] = value;
    }
  }
  sentHeaders.set(details.requestId, h);
  // requests that fail before any response never reach onHeaders; keep it small
  if (sentHeaders.size > 300) sentHeaders.delete(sentHeaders.keys().next().value);
}

async function onHeaders(details) {
  const sent = sentHeaders.get(details.requestId);
  sentHeaders.delete(details.requestId);
  if (details.tabId < 0 || details.method !== 'GET' || details.statusCode >= 400) return;
  const url = details.url;
  if (!/^https?:/.test(url)) return;
  // YouTube's media servers: split audio/video chunks, handled by yt-dlp anyway
  if (/(^|\.)googlevideo\.com$/.test(new URL(url).hostname)) return;
  const type = header(details.responseHeaders, 'content-type').split(';')[0].trim().toLowerCase();

  const isPlaylist = PLAYLIST_TYPES.test(type) || (PLAYLIST_EXT.test(url) && !type.startsWith('text/html'));
  const bytes = totalBytes(details.responseHeaders);
  const fromMediaElement = details.type === 'media';
  let path = '';
  try { path = decodeURIComponent(new URL(url).pathname); } catch { /* keep '' */ }
  const isAudio = !isPlaylist && fromMediaElement &&
    (AUDIO_TYPES.test(type) || (AUDIO_LIKE_TYPES.test(type) && AUDIO_NAME.test(path))) &&
    (bytes === 0 || bytes >= MIN_AUDIO_BYTES);  // 0: the server didn't say
  const isDirect = !isPlaylist && !isAudio && /^video\/(mp4|webm|quicktime|x-matroska|ogg)$/.test(type) &&
    !SEGMENT_EXT.test(url) && bytes >= (fromMediaElement ? MIN_MEDIA_ELEMENT_VIDEO_BYTES : MIN_DIRECT_BYTES);
  if (!isPlaylist && !isDirect && !isAudio) return;
  // an ad: from an ad network, or fetched by an ad network's frame (an ad
  // that plays in the background is otherwise the newest stream there is)
  if (globalThis.grabIsAdUrl(url) ||
      [details.documentUrl, details.initiator, details.originUrl].some((u) => u && globalThis.grabIsAdHost(u))) return;

  let tab;
  try { tab = await ext.tabs.get(details.tabId); } catch { return; }
  const settings = await getSettings();
  if (hostBlocked(tab.url, settings.blocklist)) return;

  const known = await getStreams(details.tabId);
  if (known.some((s) => s.url === url || (s.children && s.children.includes(url)))) return;

  let entry;
  if (isPlaylist) {
    const info = await inspectPlaylist(url, /dash/.test(type) || /\.mpd(?:$|[?#])/i.test(url));
    if (!info) return;
    entry = { kind: 'playlist', url, ...info };
  } else {
    entry = { kind: isAudio ? 'audio' : 'direct', url, mime: type, bytes, children: [] };
  }
  entry.page = details.documentUrl || tab.url;
  entry.frameId = details.frameId;
  entry.headers = sent || {};
  entry.seen = Date.now();
  entry.label = labelFor(entry);
  await record(details.tabId, entry);
}

const SNIFF_FILTER = { urls: ['http://*/*', 'https://*/*'], types: ['xmlhttprequest', 'media', 'other'] };
// Chrome hides Referer and Origin from listeners without 'extraHeaders';
// Firefox shows them anyway and doesn't know that option
ext.webRequest.onSendHeaders.addListener(onSend, SNIFF_FILTER,
  IS_FIREFOX ? ['requestHeaders'] : ['requestHeaders', 'extraHeaders']);
// onResponseStarted, not onHeadersReceived: it fires for responses from the
// browser's cache too (a voice message played a second time comes from there)
ext.webRequest.onResponseStarted.addListener(
  (d) => { onHeaders(d).catch(() => {}); },
  SNIFF_FILTER,
  ['responseHeaders'],
);

// forget a tab's streams when it closes or loads a new page
ext.tabs.onRemoved.addListener((tabId) => {
  withTab(tabId, () => ext.storage.session.remove(storeKey(tabId)))
    .catch(() => {})
    .finally(() => tabLocks.delete(tabId));
});
// a new URL starting to load: the old page's streams are stale (single-page
// sites may also land here when they switch video, which is what we want)
ext.tabs.onUpdated.addListener((tabId, change) => {
  if (change.status === 'loading' && change.url) {
    withTab(tabId, () => ext.storage.session.remove(storeKey(tabId)));
  }
});

// what the button menu shows, newest first
// what the button menu shows, newest first: the streams of the frame asking
// (a player in an iframe shouldn't offer the page's other videos), or the
// whole tab's when none were seen in that frame (a player that fetches from
// a worker, say)
async function streamsForMenu(tabId, frameId) {
  const list = await getStreams(tabId);
  const own = frameId == null ? [] : list.filter((s) => s.frameId === frameId);
  return (own.length ? own : list)
    .map(({ url, label, drm, live, kind, page, duration, bytes }) =>
      ({ url, label, drm: !!drm, live: !!live, kind, page, duration: duration || 0, bytes: bytes || 0 }));
}
