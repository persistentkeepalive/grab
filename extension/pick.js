// Grab — which detected stream is the video, shared by the content script
// (the Download button) and the background (right-click and the sniffer).
//
// A player that hides its file (blob:/MediaSource) is matched to a stream
// the tab fetched. Ads are fetched too, often after the video and over and
// over, so "the newest stream" is often an ad: ad networks' streams aren't
// kept at all, and the stream picked is the one as long as the video.

(() => {
  // ad servers and the CDNs they serve ad videos from
  const AD_HOSTS = [
    '2mdn.net', '33across.com', 'a-ads.com', 'adform.net', 'adnxs.com', 'adskeeper.com', 'adsrvr.org',
    'adsterra.com', 'adtelligent.com', 'aniview.com', 'bfmio.com', 'cedato.com', 'criteo.com',
    'doubleclick.net', 'exdynsrv.com', 'exoclick.com', 'exosrv.com', 'flashtalking.com', 'fwmrm.net',
    'googleadservices.com', 'googlesyndication.com', 'imasdk.googleapis.com', 'innovid.com',
    'juicyads.com', 'lkqd.net', 'magsrv.com', 'mgid.com', 'outbrain.com', 'popads.net', 'primis.tech',
    'pubmatic.com', 'realsrv.com', 'rubiconproject.com', 'sekindo.com', 'serving-sys.com',
    'sharethrough.com', 'smartadserver.com', 'spotx.tv', 'spotxchange.com', 'springserve.com',
    'stickyadstv.com', 'taboola.com', 'teads.tv', 'trafficjunky.com', 'trafficjunky.net',
    'tremorhub.com', 'tsyndicate.com', 'unrulymedia.com', 'vidazoo.com', 'vidoomy.com', 'yieldmo.com',
  ];
  // ad formats and slots in a path: /vast/…, vpaid.js, /preroll/…, /ads/…
  const AD_PATH = /(^|[/_.-])(vast|vpaid|pre-?roll|mid-?roll|post-?roll|adserver|ads)([/_.-]|$)/i;

  // an ad network's address (for a page or frame: its path is the site's
  // business, a classifieds site has /ads/ pages)
  function isAdHost(url) {
    let h;
    try { h = new URL(url).hostname.toLowerCase(); } catch { return false; }
    return AD_HOSTS.some((d) => h === d || h.endsWith('.' + d));
  }

  // a media file or playlist that is an ad
  function isAdUrl(url) {
    if (isAdHost(url)) return true;
    try { return AD_PATH.test(new URL(url).pathname); } catch { return false; }
  }

  // How close a stream's length must be to the video's: playlists round each
  // segment, and players report the length of what they've buffered so far
  const near = (a, b) => Math.abs(a - b) <= Math.max(2, b * 0.02);

  // The stream for a <video> Grab can't see into, or null when it can't be
  // sure. streams: newest first, as the background keeps them. duration: the
  // <video>'s, NaN/Infinity/0 when unknown. videoCount: big videos in the frame.
  function pickStream(streams, duration, videoCount) {
    let usable = (streams || []).filter((s) => !s.drm && !s.ad && s.kind !== 'audio');
    if (duration > 0 && isFinite(duration)) {
      // the stream as long as the video: right even with several videos
      const same = usable.filter((s) => s.duration > 0 && near(s.duration, duration));
      if (same.length) return same[0];
      // one of another length is some other video (an ad playing elsewhere)
      usable = usable.filter((s) => !(s.duration > 0) || s.live);
    }
    if (!usable.length) return null;
    if (usable.length === 1) return usable[0];
    if (videoCount > 1) return null;  // several videos: whose is whose?
    // one video: the longest stream (ads are short), else the biggest file,
    // else the newest
    const timed = usable.filter((s) => s.duration > 0 && !s.live);
    if (timed.length) return timed.reduce((a, b) => (b.duration > a.duration ? b : a));
    const sized = usable.filter((s) => s.bytes > 0);
    if (sized.length) return sized.reduce((a, b) => (b.bytes > a.bytes ? b : a));
    return usable[0];
  }

  globalThis.grabIsAdHost = isAdHost;
  globalThis.grabIsAdUrl = isAdUrl;
  globalThis.grabPickStream = pickStream;
})();
