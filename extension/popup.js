// Grab — toolbar popup: download list and settings.

const $ = (id) => document.getElementById(id);
const native = (msg) => chrome.runtime.sendMessage({ cmd: 'native', msg });

function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text != null) e.textContent = text;
  return e;
}

function describe(job) {
  switch (job.status) {
    case 'queued': return 'Starting…';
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

function render(jobs) {
  const box = $('jobs');
  box.replaceChildren();
  if (!jobs.length) {
    box.appendChild(el('div', 'empty', 'No downloads yet. Hover a video and press Download, or right-click an image.'));
    return;
  }
  for (const job of jobs) {
    const row = el('div', `job ${job.status}`);
    const name = job.file ? job.file.split('/').pop() : (job.title || job.url);
    const title = el('div', 'title', name);
    title.title = job.url;
    row.appendChild(title);

    const bar = el('div', 'bar');
    const fill = el('div');
    fill.style.width = `${job.status === 'done' ? 100 : (job.percent || 0)}%`;
    bar.appendChild(fill);
    row.appendChild(bar);

    const meta = el('div', 'meta');
    meta.appendChild(el('span', '', job.kind === 'file' ? 'File' : (job.quality === 'audio' ? 'Audio' : 'Video')));
    meta.appendChild(el('span', 'grow', describe(job)));
    const action = (text, cmd, title) => {
      const b = el('button', '', text);
      if (title) b.title = title;
      b.onclick = async () => {
        b.disabled = true;
        const res = await native({ cmd, id: job.id });
        if (res && !res.ok && res.error) alert(res.error);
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
      action('Resume', 'resume');
      action('Cancel', 'cancel', 'Stop for good (the partial file is kept)');
    } else if (job.status === 'error' || job.status === 'cancelled') {
      action('Retry', 'resume', 'Try again, continuing from any partial download');
    } else if (job.status === 'done' && job.file) {
      const play = el('button', '', 'Open');
      play.onclick = () => native({ cmd: 'open', id: job.id, file: true });
      const dir = el('button', '', 'Folder');
      dir.onclick = () => native({ cmd: 'open', id: job.id });
      meta.append(play, dir);
    }
    row.appendChild(meta);
    if (job.status === 'error' && job.error) row.appendChild(el('div', 'err', job.error));
    box.appendChild(row);
  }
}

async function refresh() {
  const res = await native({ cmd: 'list' });
  if (res && res.ok) render(res.jobs);
}

async function checkHelper() {
  const s = $('status');
  const res = await native({ cmd: 'ping' });
  if (!res || !res.ok) {
    s.className = 'status bad';
    s.textContent = (res && res.error) || 'Helper not reachable';
    return false;
  }
  const missing = [];
  if (!res.ytdlp) missing.push('yt-dlp');
  if (!res.aria2) missing.push('aria2');
  if (!res.ffmpeg) missing.push('ffmpeg');
  if (missing.length) {
    s.className = 'status bad';
    s.textContent = res.platform === 'windows'
      ? `Missing: ${missing.join(', ')} — run windows\\install.cmd again, then restart Chrome`
      : `Missing: ${missing.join(', ')} — see INSTALL.md, then run ./install.sh again`;
  } else {
    s.className = 'status';
    s.textContent = `Saving to ${res.outDir}`;
  }
  return true;
}

// ---------- settings ----------

async function loadSettings() {
  const s = await chrome.runtime.sendMessage({ cmd: 'settings' });
  $('menu').checked = !!s.menu;
  $('cookies').value = s.cookies || '';
  $('blocklist').value = (s.blocklist || []).join('\n');
}

async function saveSettings() {
  const settings = {
    menu: $('menu').checked,
    cookies: $('cookies').value,
    blocklist: $('blocklist').value.split('\n').map((l) => l.trim()).filter(Boolean),
  };
  await chrome.storage.local.set({ settings });
}

$('menu').onchange = saveSettings;
$('cookies').onchange = saveSettings;
$('blocklist').onchange = saveSettings;
$('open').onclick = () => native({ cmd: 'open' });
$('clear').onclick = async () => { await native({ cmd: 'clear' }); refresh(); };

(async () => {
  await loadSettings();
  if (await checkHelper()) {
    await refresh();
    setInterval(refresh, 1000);
  }
})();
