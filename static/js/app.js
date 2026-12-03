/* Fajr Streak — shared helpers */

/* ---- API helper --------------------------------------------------------- */
async function api(path, options = {}) {
  const opts = { ...options };
  if (opts.body && !(opts.body instanceof FormData)) {
    opts.headers = Object.assign({ 'Content-Type': 'application/json' }, opts.headers || {});
    opts.body = JSON.stringify(opts.body);
  }
  const method = (opts.method || 'GET').toUpperCase();
  const maxAttempts = method === 'GET' ? 2 : 1;
  let res;
  let data = null;

  for (let attempt = 0; attempt < maxAttempts; attempt++) {
    try {
      res = await fetch(path, opts);
    } catch (err) {
      if (attempt + 1 < maxAttempts) {
        await new Promise((r) => setTimeout(r, 250));
        continue;
      }
      throw new Error('No internet connection. Please check your network.');
    }
    data = null;
    try { data = await res.json(); } catch (e) { /* no body */ }
    if (!res.ok && attempt + 1 < maxAttempts && (res.status === 502 || res.status === 503 || res.status === 504)) {
      await new Promise((r) => setTimeout(r, 250));
      continue;
    }
    break;
  }

  if (!res.ok) {
    if (res.status === 401 && !window.location.pathname.startsWith('/login')) {
      clearCachedApi();
      window.location.href = '/login';
      throw new Error('redirect');
    }
    throw new Error((data && (data.error || data.message)) || 'Something went wrong. Please try again.');
  }
  return data;
}

function syncTimezoneHint(serverTz) {
  try {
    const tz = Intl.DateTimeFormat().resolvedOptions().timeZone;
    if (tz && serverTz === tz) {
      sessionStorage.setItem('fs-tz', tz);
    }
  } catch (e) { /* ignore */ }
}

const FS_CACHE_PREFIX = 'fs-cache-v1:';
function getCachedApi(key, maxAgeMs) {
  try {
    const raw = localStorage.getItem(FS_CACHE_PREFIX + key);
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    if (!parsed || typeof parsed !== 'object') return null;
    if (maxAgeMs && parsed.ts && (Date.now() - parsed.ts > maxAgeMs)) return null;
    return parsed.data;
  } catch (e) {
    return null;
  }
}

function setCachedApi(key, data) {
  try {
    localStorage.setItem(FS_CACHE_PREFIX + key, JSON.stringify({ ts: Date.now(), data: data }));
  } catch (e) { /* ignore quota errors */ }
}

function clearCachedApi() {
  try {
    for (let i = localStorage.length - 1; i >= 0; i--) {
      const k = localStorage.key(i);
      if (k && k.indexOf(FS_CACHE_PREFIX) === 0) localStorage.removeItem(k);
    }
    sessionStorage.removeItem('fs-avatar');
    sessionStorage.removeItem('fs-tz');
  } catch (e) {}
}

/* ---- Toast -------------------------------------------------------------- */
let toastTimer = null;
function toast(message, type = 'info') {
  const el = document.getElementById('toast');
  if (!el) return;
  el.textContent = message;
  el.className = 'toast show ' + type;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { el.className = 'toast'; }, 3200);
}

/* ---- Avatar rendering ---------------------------------------------------- */
function initialFor(name) {
  return (name || '?').trim().charAt(0).toUpperCase() || '?';
}

function renderAvatar(el, data) {
  if (!el) return;
  el.textContent = '';
  el.dataset.initial = initialFor(data.name);
  const initial = document.createTextNode(el.dataset.initial);
  if (data.avatar_url) {
    const img = document.createElement('img');
    img.src = data.avatar_url;
    img.alt = data.name;
    img.onerror = function () { el.textContent = ''; el.appendChild(document.createTextNode(initial.textContent)); };
    el.appendChild(img);
  } else {
    el.appendChild(initial);
  }
}

function avatarHtml(name, avatarUrl, cls) {
  const clsAttr = cls ? ' class="' + cls + '"' : '';
  const letter = initialFor(name);
  if (avatarUrl) {
    return '<span' + clsAttr + '><img src="' + avatarUrl + '" alt="' + escapeHtml(name) + '"></span>';
  }
  return '<span' + clsAttr + '>' + escapeHtml(letter) + '</span>';
}

function escapeHtml(str) {
  return String(str == null ? '' : str)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}

/* ---- Time & date --------------------------------------------------------- */
function timeAgo(iso) {
  if (!iso) return '';
  const then = new Date(iso).getTime();
  if (Number.isNaN(then)) return '';
  const diff = Date.now() - then;
  const mins = Math.floor(diff / 60000);
  if (mins < 1) return 'just now';
  if (mins < 60) return mins + 'm ago';
  const hours = Math.floor(mins / 60);
  if (hours < 24) return hours + 'h ago';
  const days = Math.floor(hours / 24);
  if (days === 1) return 'yesterday';
  return days + 'd ago';
}

function hijriToday() {
  try {
    return new Intl.DateTimeFormat('en-u-ca-islamic-umalqura', {
      day: 'numeric', month: 'long', year: 'numeric'
    }).format(new Date());
  } catch (e) {
    return '';
  }
}

function formatLocalDateTime(isoStr, tz) {
  if (!isoStr) return '';
  const d = new Date(isoStr);
  if (Number.isNaN(d.getTime())) return isoStr;
  const opts = {
    day: 'numeric',
    month: 'short',
    year: 'numeric',
    hour: 'numeric',
    minute: '2-digit'
  };
  if (tz) {
    try {
      return new Intl.DateTimeFormat(undefined, Object.assign({}, opts, { timeZone: tz })).format(d);
    } catch (e) {}
  }
  return new Intl.DateTimeFormat(undefined, opts).format(d);
}

function sadaqahBadgeHtml(status, pendingCount, paidInr) {
  if (status === 'pending') {
    const label = pendingCount > 1 ? 'Pending Sadaqah (' + pendingCount + ')' : 'Pending Sadaqah';
    return '<span class="pill pill-missed pill-xs">' + escapeHtml(label) + '</span>';
  }
  if (status === 'done') {
    const label = paidInr ? 'Sadaqah Done ✓ (₹' + paidInr + ')' : 'Sadaqah Done ✓';
    return '<span class="pill pill-completed pill-xs">' + escapeHtml(label) + '</span>';
  }
  return '';
}

function openSnapModal(name, photoUrl, submittedAt, tz) {
  const modal = document.getElementById('snapModal');
  const title = document.getElementById('snapModalTitle');
  const timeEl = document.getElementById('snapModalTime');
  const img = document.getElementById('snapModalImg');
  if (!modal || !photoUrl) return;
  title.textContent = (name || 'Friend') + " — Fajr Snap";
  timeEl.textContent = submittedAt ? 'Submitted: ' + formatLocalDateTime(submittedAt, tz) : 'Submitted today';
  img.src = photoUrl;
  modal.hidden = false;
}

async function openAttendanceSnap(attendanceId, name, thumbUrl, submittedAt, tz) {
  const modal = document.getElementById('snapModal');
  const title = document.getElementById('snapModalTitle');
  const timeEl = document.getElementById('snapModalTime');
  const img = document.getElementById('snapModalImg');
  if (!modal) return;
  title.textContent = (name || 'Friend') + " — Fajr Snap";
  timeEl.textContent = (submittedAt ? 'Submitted: ' + formatLocalDateTime(submittedAt, tz) + ' · ' : '') + 'Loading full photo…';
  if (thumbUrl) {
    img.src = thumbUrl;
  } else {
    img.removeAttribute('src');
  }
  modal.hidden = false;
  try {
    const res = await api('/api/attendance/photo/' + encodeURIComponent(attendanceId));
    if (res.expired) {
      img.removeAttribute('src');
      timeEl.textContent = res.message || 'This photo expired after 30 days. The attendance record is preserved.';
      return;
    }
    if (res.photo_url) {
      img.src = res.photo_url;
      timeEl.textContent = submittedAt ? 'Submitted: ' + formatLocalDateTime(submittedAt, tz) : 'Original photo';
    }
  } catch (err) {
    if (err.message !== 'redirect') toast(err.message, 'error');
  }
}

function snapThumbButtonHtml(entry) {
  if (entry.today_photo_expired) {
    return '<span class="sub">Photo expired</span>';
  }
  if (!entry.today_thumb_url || !entry.today_attendance_id) return '';
  return (
    '<button type="button" class="snap-thumb-btn" title="Open full Fajr snap"' +
    ' data-snap-id="' + escapeHtml(entry.today_attendance_id) + '"' +
    ' data-snap-thumb="' + escapeHtml(entry.today_thumb_url) + '"' +
    ' data-snap-name="' + escapeHtml(entry.name || 'Friend') + '"' +
    ' data-snap-time="' + escapeHtml(entry.today_submitted_at || '') + '">' +
    '<img class="snap-thumb" src="' + escapeHtml(entry.today_thumb_url) + '" alt="' + escapeHtml(entry.name || 'Friend') + ' snap" loading="lazy">' +
    '</button>'
  );
}

function updateNavRequestBadge(count) {
  const badge = document.getElementById('navReqBadge');
  if (!badge) return;
  if (count > 0) {
    badge.textContent = count > 9 ? '9+' : String(count);
    badge.hidden = false;
  } else {
    badge.hidden = true;
  }
}

/* ---- Copy / share --------------------------------------------------------- */
async function copyText(text, okMessage) {
  try {
    await navigator.clipboard.writeText(text);
    toast(okMessage || 'Copied!', 'success');
  } catch (e) {
    // fallback for older browsers / non-secure contexts
    const ta = document.createElement('textarea');
    ta.value = text;
    ta.style.position = 'fixed';
    ta.style.opacity = '0';
    document.body.appendChild(ta);
    ta.select();
    try { document.execCommand('copy'); toast(okMessage || 'Copied!', 'success'); }
    catch (err) { toast('Could not copy. Please copy manually.', 'error'); }
    document.body.removeChild(ta);
  }
}

async function shareText(text, fallbackMessage) {
  if (navigator.share) {
    try {
      await navigator.share({ text: text });
      return;
    } catch (e) { /* user cancelled */ }
  }
  await copyText(text, fallbackMessage || 'Friend code copied — share it with your friend!');
}

/* ---- Page init ------------------------------------------------------------ */
document.addEventListener('DOMContentLoaded', function () {
  // highlight active nav item
  const path = window.location.pathname;
  document.querySelectorAll('.bottom-nav a').forEach(function (a) {
    if (a.getAttribute('data-nav') && path.startsWith(a.getAttribute('href'))) {
      a.classList.add('is-active');
    }
  });

  // refresh avatar on every authenticated page
  const avatarEl = document.querySelector('.js-avatar-link');
  if (avatarEl) {
    const stored = sessionStorage.getItem('fs-avatar') || '';
    if (stored) {
      avatarEl.innerHTML = stored;
    } else {
      avatarEl.textContent = avatarEl.dataset.initial || '?';
    }
  }

  // snap modal close
  const snapModal = document.getElementById('snapModal');
  const snapClose = document.getElementById('snapModalClose');
  if (snapModal && snapClose) {
    snapClose.addEventListener('click', function () { snapModal.hidden = true; });
    snapModal.addEventListener('click', function (e) {
      if (e.target === snapModal) snapModal.hidden = true;
    });
  }

  // sync browser timezone once per session without racing primary page data fetches
  if (avatarEl) {
    setTimeout(function () {
      try {
        const tz = Intl.DateTimeFormat().resolvedOptions().timeZone;
        if (tz && sessionStorage.getItem('fs-tz') !== tz) {
          api('/api/profile/timezone', { method: 'POST', body: { timezone: tz } })
            .then(function () { sessionStorage.setItem('fs-tz', tz); })
            .catch(function () {});
        }
      } catch (e) { /* ignore */ }
    }, 900);
  }
});
