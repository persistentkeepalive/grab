// Grab — content script.
// Shows a download button over the video under the pointer, and remembers
// what was right-clicked so the background can find full-size images.
// It only reads the page; it doesn't hook the page's network requests.

(() => {
  if (window.__grabLoaded) return;
  window.__grabLoaded = true;
  // an ad network's frame (an ad player): nothing here to download
  if (globalThis.grabIsAdHost(location.href)) return;

  // Firefox names the API `browser`; Chromium browsers name it `chrome`
  // (checked for .runtime: a page element with id="browser" also shows up as window.browser)
  const ext = globalThis.browser && globalThis.browser.runtime ? globalThis.browser : globalThis.chrome;

  const MIN_W = 200;
  const MIN_H = 110;
  const QUALITIES = [
    ['best', 'Best quality'],
    ['1080', '1080p'],
    ['720', '720p'],
    ['480', '480p'],
    ['audio', 'Audio only (MP3)'],
  ];

  // ---------- right-click memory (works even on blocked sites) ----------

  let lastContextTarget = null;
  let lastContextPoint = null;
  document.addEventListener('contextmenu', (e) => {
    lastContextTarget = e.target;
    lastContextPoint = [e.clientX, e.clientY];
  }, true);

  // Candidates are "URL [descriptor]" separated by commas. A URL runs to the
  // next whitespace and may itself contain commas (CDN resize params), so this
  // follows the HTML spec's tokenizer instead of splitting on ",".
  function parseSrcset(set) {
    const out = [];
    let i = 0;
    while (i < set.length) {
      while (i < set.length && /[\s,]/.test(set[i])) i++;
      if (i >= set.length) break;
      let j = i;
      while (j < set.length && !/\s/.test(set[j])) j++;
      let url = set.slice(i, j);
      i = j;
      let desc = '';
      if (/,$/.test(url)) {
        url = url.replace(/,+$/, '');
      } else {
        let k = i;
        while (k < set.length && set[k] !== ',') k++;
        desc = set.slice(i, k).trim();
        i = k + 1;
      }
      if (url) out.push([url, desc || '1x']);
    }
    return out;
  }

  function largestSrcset(img) {
    const sets = [img.srcset];
    const picture = img.closest('picture');
    if (picture) picture.querySelectorAll('source[srcset]').forEach((s) => sets.push(s.srcset));
    let best = null;
    let bestScore = 0;
    for (const set of sets) {
      if (!set) continue;
      for (const [url, size] of parseSrcset(set)) {
        const n = parseFloat(size);
        const score = size.endsWith('w') ? n : n * (img.naturalWidth || 1000);
        if (url && score > bestScore) { bestScore = score; best = url; }
      }
    }
    try { return best ? new URL(best, document.baseURI).href : null; } catch { return null; }
  }

  function videoAt(target, point) {
    const direct = target && target.closest && target.closest('video');
    if (direct) return direct;
    if (!point) return null;
    return document.elementsFromPoint(point[0], point[1]).find((el) => el.tagName === 'VIDEO') || null;
  }

  ext.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
    // the popup's "Find torrents on this tab": the page as it is now
    if (msg && msg.cmd === 'findTorrents') {
      sendResponse({ ok: true, torrents: globalThis.grabFindTorrents(document, location.href), title: document.title });
      return;
    }
    if (msg && msg.cmd === 'context') {
      const t = lastContextTarget;
      const img = t && t.closest && t.closest('img');
      const video = videoAt(t, lastContextPoint);
      sendResponse({
        image: img ? largestSrcset(img) : null,
        video: video ? resolveVideo(video) : null,
        // matches the video to its detected stream (an ad's is shorter)
        duration: video ? video.duration : 0,
        // how many videos big enough for the button: with several, a detected
        // stream can't be matched to the one clicked
        videoCount: [...document.getElementsByTagName('video')].filter((v) => {
          const r = v.getBoundingClientRect();
          return r.width >= MIN_W && r.height >= MIN_H;
        }).length,
      });
    }
  });

  // ---------- which URL to hand to yt-dlp for a given <video> ----------

  const abs = (href) => { try { return new URL(href, location.href).href; } catch { return null; } };
  const linkIn = (root, sel) => {
    const a = root && root.querySelector(sel);
    return a ? abs(a.getAttribute('href')) : null;
  };
  const host = location.hostname.replace(/^(www|m|mobile)\./, '');
  const onSite = (domain) => host === domain || host.endsWith('.' + domain);

  function sitePermalink(video) {
    if (onSite('youtube.com') || onSite('youtube-nocookie.com')) {
      // a YouTube player embedded in another site: the frame's own URL is the video
      if (location.pathname.startsWith('/embed/')) return location.href;
      if (/^\/(watch|shorts\/)/.test(location.pathname) && video.closest('#movie_player, #shorts-player, ytd-reel-video-renderer')) {
        return location.href;
      }
      const sel = 'a[href*="/watch?v="], a[href*="/shorts/"]';
      const item = video.closest('ytd-rich-item-renderer, ytd-video-renderer, ytd-compact-video-renderer, ytd-reel-item-renderer, ytd-grid-video-renderer');
      if (item) return linkIn(item, sel);
      // home-page hover previews are one shared player floating over the
      // thumbnail: look for the thumbnail link underneath it
      const r = video.getBoundingClientRect();
      for (const el of document.elementsFromPoint(r.left + r.width / 2, r.top + r.height / 2)) {
        const a = el.closest && el.closest(sel);
        if (a) return abs(a.getAttribute('href'));
      }
      return null;
    }
    if (host === 'x.com' || host === 'twitter.com') {
      const article = video.closest('article');
      const a = article && [...article.querySelectorAll('a[href*="/status/"]')].find((x) => x.querySelector('time'));
      return a ? abs(a.getAttribute('href')) : null;
    }
    if (onSite('reddit.com')) {
      const post = video.closest('shreddit-post');
      const p = post && post.getAttribute('permalink');
      return p ? abs(p) : null;
    }
    if (host === 'instagram.com') {
      if (/^\/(p|reel|reels|tv)\//.test(location.pathname)) return location.href;
      return linkIn(video.closest('article'), 'a[href*="/p/"], a[href*="/reel/"]');
    }
    return null;
  }

  // The file a <video> plays, if it's a plain http(s) one. currentSrc is
  // empty until a video loads, and pages with many videos often don't load
  // them before they're played (preload="none", lazy players): then the
  // address is in a <source> child or a data-* attribute.
  function fileOf(video) {
    const candidates = [video.currentSrc, video.getAttribute('src')];
    // <source>s the browser can play first, as it would pick them
    const sources = [...video.querySelectorAll('source')];
    const playable = (s) => !s.type || video.canPlayType(s.type) !== '';
    for (const s of [...sources.filter(playable), ...sources.filter((s) => !playable(s))]) {
      candidates.push(s.getAttribute('src'), s.dataset.src);
    }
    candidates.push(video.dataset.src, video.dataset.videoSrc);
    for (const c of candidates) {
      const url = c && abs(c);
      if (url && /^https?:/.test(url)) return url;
    }
    return null;
  }

  function resolveVideo(video) {
    const page = location.href;
    const permalink = sitePermalink(video);
    if (permalink) return { url: permalink, page };
    // a plain file URL is the exact video; blob:/MediaSource players need the page
    const src = fileOf(video);
    if (src) return { url: src, page };
    // unknown site + blob player: yt-dlp will likely say "Unsupported URL",
    // so the menu leads with sniffed streams when there are any
    return { url: page, page, fallback: true };
  }

  // ---------- the hover button ----------

  let settings = { menu: true, blocklist: [] };

  function blocked(list) {
    const h = location.hostname;
    return (list || []).some((p) => {
      p = String(p).trim().toLowerCase().replace(/^\*\./, '');
      return p && (h === p || h.endsWith('.' + p));
    });
  }

  ext.runtime.sendMessage({ cmd: 'settings' }).then((s) => {
    if (!s || blocked(s.blocklist)) return;
    settings = s;
    installOverlay();
  }).catch(() => { /* extension reloaded; this page needs a refresh */ });

  // a change in the popup (quality menu on/off, login) applies without a page
  // refresh; a changed blocklist still needs one, as the popup says
  ext.storage.onChanged.addListener((changes, area) => {
    if (area === 'local' && changes.settings && changes.settings.newValue) {
      settings = { ...settings, ...changes.settings.newValue };
    }
  });

  // The button's font, under a name no site uses. A page can't load the
  // extension's own files unless they're web-accessible, which would let
  // sites detect Grab (and Chrome refuses the randomized addresses meant to
  // prevent that), so the background hands over the font's bytes and they
  // go in through the FontFace API: no extension address ever reaches the
  // page. Only once the button is first shown: most pages never need it.
  let fontAdded = false;
  async function addFont() {
    if (fontAdded) return;
    fontAdded = true;
    try {
      const files = (await ext.runtime.sendMessage({ cmd: 'font' })) || [];
      for (const { weight, data } of files) {
        const bytes = Uint8Array.from(atob(data), (c) => c.charCodeAt(0));
        const face = new FontFace('Grab Plex Sans', bytes, { weight: String(weight) });
        document.fonts.add(await face.load());
      }
    } catch { /* the system font then */ }
  }

  function installOverlay() {
    const holder = document.createElement('grab-overlay');
    holder.style.cssText = 'all:initial;position:fixed;top:0;left:0;width:0;height:0;z-index:2147483647;';
    const shadow = holder.attachShadow({ mode: 'closed' });
    shadow.innerHTML = `
      <style>
        :host { all: initial; }
        .wrap { position: fixed; display: none; font: 12.5px/1.25 "Grab Plex Sans", "Segoe UI", system-ui, sans-serif; -webkit-font-smoothing: antialiased; }
        .wrap.show { display: block; }
        button.main {
          display: flex; align-items: center; gap: 5px; cursor: pointer;
          padding: 5px 10px 5px 8px; border: 0; border-radius: 6px;
          background: rgba(17, 19, 24, .88); color: #fff; font: inherit; font-size: 12px; font-weight: 600; line-height: 1;
          box-shadow: 0 1px 3px rgba(0,0,0,.4); transition: background .15s;
        }
        button.main:hover { background: #2563eb; }
        button.main:active { transform: scale(.97); }
        button.main svg { width: 13px; height: 13px; }
        .menu {
          display: none; position: absolute; right: 0; top: calc(100% + 6px); min-width: 184px;
          padding: 4px; border-radius: 8px; background: #17191e; color: #eceef2;
          box-shadow: 0 0 0 1px rgba(255,255,255,.06), 0 8px 24px rgba(0,0,0,.45);
        }
        .menu.open { display: block; }
        /* in a small player or near the window's edge: open where there's
           room, and scroll rather than cut options off */
        .menu.up { top: auto; bottom: calc(100% + 6px); }
        .menu.left { right: auto; left: 0; }
        .menu { overflow-y: auto; overscroll-behavior: contain; box-sizing: border-box; max-width: calc(100vw - 8px); }
        .menu .note { padding: 3px 8px 5px; font-size: 11px; color: #f0b429; }
        .menu button {
          display: block; width: 100%; text-align: left; padding: 6px 8px; border: 0; border-radius: 5px;
          background: none; color: inherit; font: inherit; cursor: pointer;
        }
        .menu button:hover { background: #2563eb; color: #fff; }
        .menu button:disabled { opacity: .55; cursor: default; background: none; color: inherit; }
        .menu .head { padding: 5px 8px 3px; font-size: 11px; color: #9aa0ab; }
        .menu .sep { height: 1px; margin: 3px 6px; background: #2a2d34; }
        .menu .streams:empty, .menu .streams:empty + .sep { display: none; }
      </style>
      <div class="wrap">
        <button class="main" title="Download this video">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="M12 4v11M7 10l5 5 5-5M5 20h14"/></svg>
          <span class="label">Download</span>
        </button>
        <div class="menu"></div>
      </div>`;
    const wrap = shadow.querySelector('.wrap');
    const mainBtn = shadow.querySelector('button.main');
    const label = shadow.querySelector('.label');
    const menu = shadow.querySelector('.menu');
    const streamBox = document.createElement('div');
    streamBox.className = 'streams';
    const sep = document.createElement('div');
    sep.className = 'sep';
    menu.append(streamBox, sep);
    for (const [q, text] of QUALITIES) {
      const b = document.createElement('button');
      b.textContent = text;
      b.dataset.q = q;
      menu.appendChild(b);
    }
    let streams = [];
    let streamsReady = Promise.resolve();

    // the streams this frame's players fetched (the background keeps them
    // per frame), newest first
    async function loadStreams(note) {
      try {
        streams = (await ext.runtime.sendMessage({ cmd: 'streams' })) || [];
      } catch {
        streams = [];
      }
      streamBox.replaceChildren();
      const head = document.createElement('div');
      head.className = 'head';
      head.textContent = 'Detected streams';
      streamBox.appendChild(head);
      if (note) {
        const n = document.createElement('div');
        n.className = 'note';
        n.textContent = note;
        streamBox.appendChild(n);
      }
      if (!streams.length) {
        const none = document.createElement('button');
        none.disabled = true;
        none.textContent = 'None yet — play the video, then reopen';
        streamBox.appendChild(none);
      }
      streams.slice(0, 6).forEach((s, i) => {
        const b = document.createElement('button');
        b.textContent = s.label;
        b.title = s.url;
        b.dataset.stream = String(i);
        b.disabled = s.drm;
        streamBox.appendChild(b);
      });
      fitMenu();
    }

    function openMenu(note) {
      streams = [];
      streamBox.replaceChildren();
      menu.classList.add('open');
      fitMenu();
      streamsReady = loadStreams(note);
      return streamsReady;
    }

    // Keep the whole menu reachable in a small player or a small frame: open
    // downward or upward, whichever has room, and scroll past that.
    function fitMenu() {
      if (!menu.classList.contains('open')) return;
      menu.classList.remove('up', 'left');
      menu.style.maxHeight = '';
      const b = mainBtn.getBoundingClientRect();
      const below = innerHeight - b.bottom - 10;
      const above = b.top - 10;
      const need = menu.scrollHeight;
      if (need > below && above > below) menu.classList.add('up');
      menu.style.maxHeight = `${Math.max(Math.min(need, menu.classList.contains('up') ? above : below), 64)}px`;
      if (b.right - menu.offsetWidth < 4) menu.classList.add('left');
    }

    // Which detected stream a quality button means, for a player whose file
    // Grab can't see (blob:/MediaSource). Only a sure answer: the one as
    // long as this video, else (the frame's only video) the longest one, so
    // not an ad that played after it (pick.js).
    function streamFor(video) {
      const videos = [...document.getElementsByTagName('video')].filter((v) => {
        const r = v.getBoundingClientRect();
        return r.width >= MIN_W && r.height >= MIN_H;
      });
      return globalThis.grabPickStream(streams, video.duration, videos.length);
    }

    let current = null;   // the <video> the button belongs to
    let hideTimer = null;
    let resultTimer = null;
    let busy = false;     // while a download request is on its way

    const attach = () => {
      const fs = document.fullscreenElement;
      // a fullscreen <video> can't hold children; then the button just isn't shown
      const parent = fs && fs.tagName !== 'VIDEO' ? fs : document.documentElement;
      if (holder.parentNode !== parent) parent.appendChild(holder);
    };
    attach();
    document.addEventListener('fullscreenchange', attach);

    function place() {
      if (!current || !current.isConnected) return hide(true);
      const r = current.getBoundingClientRect();
      wrap.style.top = `${Math.max(r.top + 10, 4)}px`;
      wrap.style.left = `${Math.min(r.right, innerWidth) - wrap.offsetWidth - 10}px`;
    }

    function show(video) {
      addFont();
      clearTimeout(hideTimer);
      if (current !== video) {
        current = video;
        menu.classList.remove('open');
        if (!busy) {
          // a new video: the last one's result doesn't belong to it
          clearTimeout(resultTimer);
          label.textContent = 'Download';
          mainBtn.title = 'Download this video';
        }
      }
      wrap.classList.add('show');
      place();
    }

    function hide(now) {
      if (menu.classList.contains('open') || busy) return;
      clearTimeout(hideTimer);
      const go = () => { wrap.classList.remove('show'); current = null; };
      if (now) go(); else hideTimer = setTimeout(go, 400);
    }

    function videoUnder(x, y) {
      let best = null;
      let bestArea = Infinity;
      for (const v of document.getElementsByTagName('video')) {
        const r = v.getBoundingClientRect();
        if (r.width < MIN_W || r.height < MIN_H) continue;
        if (x < r.left || x > r.right || y < r.top || y > r.bottom) continue;
        // an ad laid over the video: the button is for the video under it
        const file = fileOf(v);
        if (file && globalThis.grabIsAdUrl(file)) continue;
        const area = r.width * r.height;
        if (area < bestArea) { best = v; bestArea = area; }
      }
      return best;
    }

    let pending = null;
    document.addEventListener('mousemove', (e) => {
      if (e.composedPath().includes(holder)) { clearTimeout(hideTimer); return; }
      pending = [e.clientX, e.clientY];
      requestAnimationFrame(() => {
        if (!pending) return;
        const [x, y] = pending;
        pending = null;
        const v = videoUnder(x, y);
        if (v) show(v); else hide(false);
      });
    }, { capture: true, passive: true });

    addEventListener('scroll', (e) => {
      if (e.target === holder) return;  // the menu's own scrolling
      if (current) { place(); fitMenu(); }
    }, { capture: true, passive: true });
    addEventListener('resize', () => { if (current) { place(); fitMenu(); } }, { passive: true });

    async function grab(quality, stream) {
      if (!current || busy) return;
      const video = current;
      let v = resolveVideo(video);
      // a player whose file Grab can't see: the page link would likely get
      // "Unsupported URL", so a quality button uses this video's detected
      // stream, once the list has loaded (a click can beat it)
      if (!stream && v.fallback) {
        if (menu.classList.contains('open')) await streamsReady;
        else await (streamsReady = loadStreams());
        stream = streamFor(video);
        if (!stream && streams.some((s) => !s.drm)) {
          // several videos and several streams, or none as long as this
          // video: don't guess which is whose
          const several = [...document.getElementsByTagName('video')].filter((x) => {
            const r = x.getBoundingClientRect();
            return r.width >= MIN_W && r.height >= MIN_H;
          }).length > 1;
          await openMenu(several ? 'Several videos here — pick the stream for this one'
            : 'Not sure which stream is this video — pick it');
          return;
        }
      }
      if (current !== video || busy) return;
      menu.classList.remove('open');
      busy = true;
      label.textContent = 'Sending…';
      if (stream) v = { url: stream.url, page: location.href, stream: true };
      let res;
      try {
        res = await ext.runtime.sendMessage({ cmd: 'grabVideo', ...v, title: document.title, quality });
      } catch {
        res = { ok: false, error: 'Extension was reloaded — refresh this page' };
      }
      // only the sending blocks: the result shows for a while, but the next
      // video (or this one again) can be downloaded straight away
      busy = false;
      label.textContent = res && res.ok ? 'Downloading ✓' : 'Failed';
      mainBtn.title = res && res.ok ? 'Sent to Grab — see the toolbar icon for progress' : ((res && res.error) || 'Failed');
      clearTimeout(resultTimer);
      resultTimer = setTimeout(() => {
        label.textContent = 'Download';
        mainBtn.title = 'Download this video';
      }, res && res.ok ? 2500 : 5000);
    }

    mainBtn.addEventListener('click', (e) => {
      e.preventDefault();
      e.stopPropagation();
      if (busy || !current) return;
      // sniffed streams only matter where yt-dlp is likely to fail; on known
      // sites they'd just be the player's internal chunks
      const fallback = !!resolveVideo(current).fallback;
      if (settings.menu) {
        if (menu.classList.contains('open')) { menu.classList.remove('open'); return; }
        if (fallback) {
          openMenu();
        } else {
          streams = [];
          streamBox.replaceChildren();
          menu.classList.add('open');
          fitMenu();
        }
      } else {
        grab('best');  // loads the streams first if it needs them
      }
    });
    menu.addEventListener('click', (e) => {
      e.preventDefault();
      e.stopPropagation();
      const b = e.target.closest('button');
      if (!b || b.disabled) return;
      if (b.dataset.stream) grab('best', streams[Number(b.dataset.stream)]);
      else if (b.dataset.q) grab(b.dataset.q);
    });
    // don't let the page's player treat clicks on our button as play/pause
    for (const type of ['mousedown', 'mouseup', 'pointerdown', 'pointerup', 'dblclick']) {
      wrap.addEventListener(type, (e) => e.stopPropagation());
    }
    document.addEventListener('mousedown', (e) => {
      if (!e.composedPath().includes(holder) && menu.classList.contains('open')) {
        menu.classList.remove('open');
        hide(false);
      }
    }, true);
    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape' && menu.classList.contains('open')) {
        menu.classList.remove('open');
        hide(false);
      }
    }, true);
  }
})();
