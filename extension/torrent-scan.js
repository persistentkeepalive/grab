// Grab — finds the torrents on a page: magnet links and links to .torrent
// files. Shared by the content script (the page in a tab, as rendered) and the
// popup (a pasted page link, fetched and parsed). It only reads the document.

(() => {
  const MAX = 200;
  const MAGNET = /^magnet:\?/i;
  const HASH = /[?&]xt=urn:bt(?:ih|mh):([0-9a-z]+)/i;
  const SIZE = /\b\d+(?:[.,]\d+)?\s?(?:[KMGT]i?B)\b/i;
  // link texts that say what the link does, not what it is
  const GENERIC = /^(download|magnet|magnet link|torrent|\.torrent|torrent file|get|link|dl|mirror|\d+)$/i;

  function isTorrentFile(url) {
    try {
      return /^https?:$/.test(url.protocol) && /\.torrent$/i.test(decodeURIComponent(url.pathname));
    } catch { return false; }
  }

  const clean = (s) => String(s || '').replace(/\s+/g, ' ').trim();

  // the row/card a link sits in: where its name and size usually are
  function holder(a) {
    return a.closest('tr, li, article, [class*="torrent" i], [class*="result" i], [class*="item" i]') || a.parentElement;
  }

  // text with a space between elements: a table row's cells would otherwise
  // run together ("amd64" + "5.7 GB" -> "amd645.7 GB")
  function textOf(node) {
    if (!node) return '';
    const parts = [];
    const walk = (node.ownerDocument || node).createTreeWalker(node, 4 /* NodeFilter.SHOW_TEXT */);
    while (walk.nextNode()) parts.push(walk.currentNode.nodeValue);
    return clean(parts.join(' '));
  }

  const meaningful = (s) => s.length > 2 && !GENERIC.test(s) && !MAGNET.test(s);

  function nameFor(a, url, box) {
    for (const t of [a.getAttribute('title'), a.textContent]) {
      const s = clean(t);
      if (meaningful(s)) return s.slice(0, 300);
    }
    // a "Download" or "M" button: the site names the item elsewhere in its
    // row, usually as its longest link
    const other = box && [...box.querySelectorAll('a')].map((x) => clean(x.textContent))
      .filter(meaningful).sort((x, y) => y.length - x.length)[0];
    if (other) return other.slice(0, 300);
    if (MAGNET.test(url)) {
      const dn = new URLSearchParams(url.split('?')[1] || '').get('dn');
      if (dn) return clean(dn).slice(0, 300);
    } else {
      try {
        const file = decodeURIComponent(new URL(url).pathname.split('/').pop()).replace(/\.torrent$/i, '');
        if (file.length > 2) return file.slice(0, 300);
      } catch { /* fall through */ }
    }
    return (textOf(box) || url).slice(0, 300);
  }

  /** Torrents in `doc`, in page order: [{ url, name, kind: 'magnet'|'file', size }] */
  function findTorrents(doc, base) {
    const found = [];
    const seen = new Set();
    const boxes = new Map(); // row -> its entries, to drop a .torrent next to a magnet for the same thing
    const add = (url, a) => {
      const hash = MAGNET.test(url) && (HASH.exec(url) || [])[1];
      if (MAGNET.test(url) && !hash) return;
      const key = hash ? `h:${hash.toLowerCase()}` : `u:${url}`;
      if (seen.has(key) || found.length >= MAX) return;
      seen.add(key);
      const box = a ? holder(a) : null;
      const size = box ? (SIZE.exec(textOf(box)) || [])[0] : undefined;
      const entry = { url, name: a ? nameFor(a, url, box) : nameFor(doc.createElement('a'), url, null),
                      kind: hash ? 'magnet' : 'file', size: size || '' };
      found.push(entry);
      if (box) boxes.set(box, [...(boxes.get(box) || []), entry]);
    };

    for (const a of doc.querySelectorAll('a[href]')) {
      const href = a.getAttribute('href').trim();
      if (MAGNET.test(href)) { add(href, a); continue; }
      let url;
      try { url = new URL(href, base); } catch { continue; }
      if (isTorrentFile(url)) add(url.href, a);
    }
    // magnets outside links (buttons, data attributes, copy boxes)
    const html = doc.documentElement ? doc.documentElement.innerHTML : '';
    for (const m of html.matchAll(/magnet:\?xt=urn:bt(?:ih|mh):[^\s"'<>`]+/gi)) {
      add(m[0].replace(/&amp;/g, '&'), null);
    }

    // a row with both a magnet and a .torrent is one torrent: keep the magnet
    const drop = new Set();
    for (const list of boxes.values()) {
      if (list.some((e) => e.kind === 'magnet') && list.length === 2) {
        list.filter((e) => e.kind === 'file').forEach((e) => drop.add(e));
      }
    }
    return found.filter((e) => !drop.has(e));
  }

  globalThis.grabFindTorrents = findTorrents;
})();
