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
    const controller = !opts.signal && typeof AbortController !== 'undefined' ? new AbortController() : null;
    const timer = controller ? setTimeout(function () { controller.abort(); }, opts.timeoutMs || 15000) : null;
    try {
      res = await fetch(path, controller ? Object.assign({}, opts, { signal: controller.signal }) : opts);
    } catch (err) {
      if (timer) clearTimeout(timer);
      if (err && err.name === 'AbortError') {
        throw new Error('Request timed out. Please try again.');
      }
      if (attempt + 1 < maxAttempts) {
        await new Promise((r) => setTimeout(r, 250));
        continue;
      }
      throw new Error('No internet connection. Please check your network.');
    }
    if (timer) clearTimeout(timer);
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
    const label = pendingCount > 1 ? 'Not Paid · Pending (' + pendingCount + ')' : 'Not Paid · Payment Pending';
    return '<span class="pill pill-missed pill-xs">' + escapeHtml(label) + '</span>';
  }
  if (status === 'done') {
    const label = paidInr ? 'Paid ₹' + paidInr + ' · Done ✓' : 'Paid · Done ✓';
    return '<span class="pill pill-completed pill-xs">' + escapeHtml(label) + '</span>';
  }
  return '';
}

const FS_VIEWED_SNAPS_KEY = 'fs-viewed-snaps-v2';
const MAX_FRIEND_SNAP_VIEWS = 2;
const _memLocalSnapViews = {};
const _snapInFlight = new Set();

function getViewedSnapsMap() {
  try {
    const raw = localStorage.getItem(FS_VIEWED_SNAPS_KEY);
    const obj = raw ? JSON.parse(raw) : {};
    return obj && typeof obj === 'object' ? obj : {};
  } catch (e) {
    return {};
  }
}

function getSnapViewCountLocally(attendanceId) {
  if (!attendanceId) return 0;
  return Math.max(Number(getViewedSnapsMap()[attendanceId] || 0), Number(_memLocalSnapViews[attendanceId] || 0));
}

function setSnapViewCountLocally(attendanceId, count) {
  if (!attendanceId) return;
  const nextCount = Math.max(Number(count || 0), Number(_memLocalSnapViews[attendanceId] || 0));
  _memLocalSnapViews[attendanceId] = nextCount;
  try {
    const map = getViewedSnapsMap();
    map[attendanceId] = nextCount;
    const keys = Object.keys(map);
    if (keys.length > 100) {
      keys.slice(0, keys.length - 100).forEach(function (k) { delete map[k]; });
    }
    localStorage.setItem(FS_VIEWED_SNAPS_KEY, JSON.stringify(map));
  } catch (e) {}

  document.querySelectorAll('[data-snap-id="' + CSS.escape(attendanceId) + '"]').forEach(function (btn) {
    if (nextCount >= MAX_FRIEND_SNAP_VIEWS) {
      const badge = document.createElement('span');
      badge.className = 'pill pill-viewed pill-xs';
      badge.textContent = 'Viewed (2/2) ✓';
      btn.replaceWith(badge);
    } else {
      const left = MAX_FRIEND_SNAP_VIEWS - nextCount;
      btn.textContent = '👁 View Snap (' + left + ' left)';
    }
  });
}

function setSnapModalState(statusText, isError) {
  const statusEl = document.getElementById('snapModalStatus');
  if (!statusEl) return;
  if (statusText) {
    statusEl.textContent = statusText;
    statusEl.classList.toggle('is-error', Boolean(isError));
    statusEl.hidden = false;
  } else {
    statusEl.hidden = true;
    statusEl.classList.remove('is-error');
    statusEl.textContent = '';
  }
}

let _activeSnapToken = 0;

function showSnapImage(photoUrl, onErrorMessage, previewUrl) {
  const modal = document.getElementById('snapModal');
  const img = document.getElementById('snapModalImg');
  if (!img || !photoUrl) return;
  const token = ++_activeSnapToken;
  const fastSrc = previewUrl && previewUrl !== photoUrl ? previewUrl : photoUrl;
  img.onload = function () {
    if (_activeSnapToken !== token) return;
    img.hidden = false;
    setSnapModalState('', false);
  };
  img.onerror = function () {
    if (_activeSnapToken !== token) return;
    if (fastSrc !== photoUrl) {
      img.onerror = function () {
        if (_activeSnapToken !== token) return;
        img.hidden = true;
        img.removeAttribute('src');
        setSnapModalState(onErrorMessage || 'Could not load this Fajr snap image. Please try again.', true);
      };
      img.src = photoUrl;
      return;
    }
    img.hidden = true;
    img.removeAttribute('src');
    setSnapModalState(onErrorMessage || 'Could not load this Fajr snap image. Please try again.', true);
  };
  img.hidden = true;
  img.src = fastSrc;
  if (fastSrc !== photoUrl) {
    const hiRes = new Image();
    hiRes.onload = function () {
      if (_activeSnapToken !== token || !modal || modal.hidden) return;
      img.hidden = false;
      setSnapModalState('', false);
      img.src = photoUrl;
    };
    hiRes.src = photoUrl;
  }
}

function openSnapModal(name, photoUrl, submittedAt, tz) {
  const modal = document.getElementById('snapModal');
  const title = document.getElementById('snapModalTitle');
  const timeEl = document.getElementById('snapModalTime');
  const img = document.getElementById('snapModalImg');
  if (!modal || !photoUrl) return;
  title.textContent = (name || 'Friend') + " — Fajr Snap";
  timeEl.textContent = submittedAt ? 'Submitted: ' + formatLocalDateTime(submittedAt, tz) : 'Submitted today';
  if (img) {
    img.onload = null;
    img.onerror = null;
    img.hidden = true;
    img.removeAttribute('src');
  }
  setSnapModalState('Loading photo…', false);
  modal.hidden = false;
  showSnapImage(photoUrl, 'Could not load this photo. Please try again.');
}

async function openAttendanceSnap(attendanceId, name, thumbUrl, submittedAt, tz) {
  if (!attendanceId || _snapInFlight.has(attendanceId)) return;
  const modal = document.getElementById('snapModal');
  const title = document.getElementById('snapModalTitle');
  const timeEl = document.getElementById('snapModalTime');
  const img = document.getElementById('snapModalImg');
  if (!modal) return;
  const submittedPrefix = submittedAt ? 'Submitted: ' + formatLocalDateTime(submittedAt, tz) : '';
  title.textContent = (name || 'Friend') + " — Fajr Snap";
  timeEl.textContent = (submittedPrefix ? submittedPrefix + ' · ' : '') + 'Loading snap…';
  if (img) {
    img.onload = null;
    img.onerror = null;
    if (thumbUrl) {
      img.hidden = true;
      setSnapModalState('Loading snap…', false);
      showSnapImage(thumbUrl);
    } else {
      img.hidden = true;
      img.removeAttribute('src');
      setSnapModalState('Loading snap…', false);
    }
  }
  modal.hidden = false;
  _snapInFlight.add(attendanceId);
  try {
    const res = await api('/api/attendance/photo/' + encodeURIComponent(attendanceId));
    if (res.expired) {
      if (img) { img.onload = null; img.onerror = null; img.hidden = true; img.removeAttribute('src'); }
      const msg = res.message || 'This photo expired after 30 days. The attendance record is preserved.';
      timeEl.textContent = submittedPrefix || 'Expired snap';
      setSnapModalState(msg, false);
      return;
    }
    if (res.already_viewed) {
      if (img) { img.onload = null; img.onerror = null; img.hidden = true; img.removeAttribute('src'); }
      setSnapViewCountLocally(attendanceId, res.max_views || MAX_FRIEND_SNAP_VIEWS);
      const msg = res.message || 'Already viewed 2 times — this Fajr snap is no longer available.';
      timeEl.textContent = submittedPrefix || 'Snap unavailable';
      setSnapModalState(msg, false);
      return;
    }
    if (res.photo_url) {
      if (res.limited_view) {
        const cnt = Number(res.view_count || 1);
        const maxV = Number(res.max_views || MAX_FRIEND_SNAP_VIEWS);
        const left = Number(res.views_left != null ? res.views_left : Math.max(0, maxV - cnt));
        setSnapViewCountLocally(attendanceId, cnt);
        const viewNote = left > 0
          ? 'View ' + cnt + ' of ' + maxV + ' (' + left + ' view left)'
          : 'Final view (' + cnt + ' of ' + maxV + ') — closes permanently';
        timeEl.textContent = (submittedPrefix ? submittedPrefix + ' · ' : '') + viewNote;
      } else {
        timeEl.textContent = submittedPrefix || 'Original photo';
      }
      setSnapModalState('Loading photo…', false);
      showSnapImage(
        res.photo_url,
        'Could not load this Fajr snap photo. Please close and try again.',
        res.thumb_url || thumbUrl || ''
      );
      return;
    }
    if (img) { img.onload = null; img.onerror = null; img.hidden = true; img.removeAttribute('src'); }
    timeEl.textContent = submittedPrefix || 'Snap unavailable';
    setSnapModalState((res && res.error) || 'Could not load this Fajr snap photo right now.', true);
  } catch (err) {
    if (img) { img.onload = null; img.onerror = null; img.hidden = true; img.removeAttribute('src'); }
    const errMsg = (err && err.message) || 'Could not load this Fajr snap right now.';
    timeEl.textContent = submittedPrefix || 'Snap unavailable';
    setSnapModalState(errMsg, true);
    if (errMsg !== 'redirect') toast(errMsg, 'error');
  } finally {
    _snapInFlight.delete(attendanceId);
  }
}

function snapThumbButtonHtml(entry) {
  if (entry.is_self) return '';
  if (entry.today_photo_expired) {
    return '<span class="sub">Photo expired</span>';
  }
  if (!entry.today_attendance_id) return '';
  const serverCnt = entry.today_snap_viewed ? MAX_FRIEND_SNAP_VIEWS : Number(entry.snap_view_count || 0);
  const count = Math.max(serverCnt, getSnapViewCountLocally(entry.today_attendance_id));
  if (count >= MAX_FRIEND_SNAP_VIEWS) {
    return '<span class="pill pill-viewed pill-xs">Viewed (2/2) ✓</span>';
  }
  const left = MAX_FRIEND_SNAP_VIEWS - count;
  const label = count > 0 ? '👁 View Snap (' + left + ' left)' : '👁 View Snap (2x)';
  return (
    '<button type="button" class="btn-snap-view" title="View friend Fajr snap (up to 2 times)"' +
    ' data-snap-id="' + escapeHtml(entry.today_attendance_id) + '"' +
    ' data-snap-thumb=""' +
    ' data-snap-name="' + escapeHtml(entry.name || 'Friend') + '"' +
    ' data-snap-time="' + escapeHtml(entry.today_submitted_at || '') + '">' +
    label +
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

  // snap modal close (clears one-time snap image immediately)
  const snapModal = document.getElementById('snapModal');
  const snapClose = document.getElementById('snapModalClose');
  const snapImg = document.getElementById('snapModalImg');
  function closeSnapModal() {
    _activeSnapToken += 1;
    if (snapModal) snapModal.hidden = true;
    if (snapImg) {
      snapImg.onload = null;
      snapImg.onerror = null;
      snapImg.hidden = true;
      snapImg.removeAttribute('src');
    }
    setSnapModalState('', false);
  }
  if (snapModal && snapClose) {
    snapClose.addEventListener('click', closeSnapModal);
    snapModal.addEventListener('click', function (e) {
      if (e.target === snapModal) closeSnapModal();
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
