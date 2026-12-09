/* Fajr Streak — direct camera attendance page */

document.addEventListener('DOMContentLoaded', function () {
  const $ = function (id) { return document.getElementById(id); };
  const uploadCard = $('uploadCard');
  const cameraError = $('cameraError');
  const cameraStartWrap = $('cameraStartWrap');
  const cameraLiveWrap = $('cameraLiveWrap');
  const previewWrap = $('previewWrap');

  const openCameraBtn = $('openCameraBtn');
  const switchCameraBtn = $('switchCameraBtn');
  const captureBtn = $('captureBtn');
  const closeCameraBtn = $('closeCameraBtn');
  const retakeBtn = $('retakeBtn');
  const submitBtn = $('submitBtn');

  const video = $('cameraVideo');
  const cameraModeTag = $('cameraModeTag');
  const cameraClock = $('cameraClock');
  const preview = $('preview');
  const snapInfo = $('snapInfo');

  let activeStream = null;
  let facingMode = 'environment'; // default back camera
  let capturedBlob = null;
  let previewObjectUrl = null;
  let clockTimer = null;
  let userTimezone = '';

  function formatLocalTimestamp(isoStr, tz) {
    if (!isoStr) return '';
    const d = new Date(isoStr);
    if (Number.isNaN(d.getTime())) return isoStr;
    const opts = {
      day: 'numeric',
      month: 'short',
      year: 'numeric',
      hour: 'numeric',
      minute: '2-digit',
      second: '2-digit'
    };
    if (tz) {
      try {
        return new Intl.DateTimeFormat(undefined, Object.assign({}, opts, { timeZone: tz })).format(d);
      } catch (e) { /* fall back to browser timezone */ }
    }
    return new Intl.DateTimeFormat(undefined, opts).format(d);
  }

  function showCameraError(msg) {
    cameraError.textContent = msg;
    cameraError.hidden = false;
  }
  function clearCameraError() {
    cameraError.hidden = true;
    cameraError.textContent = '';
  }

  function stopStream() {
    if (clockTimer) {
      clearInterval(clockTimer);
      clockTimer = null;
    }
    if (activeStream) {
      activeStream.getTracks().forEach(function (t) { t.stop(); });
      activeStream = null;
    }
    video.srcObject = null;
  }

  function updateClock() {
    const now = new Date();
    cameraClock.textContent = now.toLocaleTimeString(undefined, {
      hour: '2-digit', minute: '2-digit', second: '2-digit'
    });
  }

  function isLocalhostHost(hostname) {
    const h = (hostname || '').toLowerCase();
    return h === 'localhost' || h === '127.0.0.1' || h === '[::1]' || h === '::1' || h.endsWith('.localhost');
  }

  async function startCamera(requestedFacing) {
    clearCameraError();
    const isLocal = isLocalhostHost(window.location.hostname);
    if (window.isSecureContext === false && !isLocal) {
      if (window.location.hostname === '0.0.0.0') {
        const portPart = window.location.port ? ':' + window.location.port : '';
        showCameraError('Camera access is blocked on 0.0.0.0. Please open http://localhost' + portPart + '/attendance or use HTTPS.');
      } else {
        showCameraError('Camera access requires HTTPS (or localhost). Please open this site over HTTPS.');
      }
      return;
    }
    if (!navigator.mediaDevices || typeof navigator.mediaDevices.getUserMedia !== 'function') {
      if (window.location.protocol !== 'https:' && !isLocal) {
        showCameraError('Camera access requires HTTPS (or localhost). Please open this site over HTTPS.');
      } else {
        showCameraError('This browser does not support camera access (getUserMedia is unavailable).');
      }
      return;
    }

    stopStream();
    facingMode = requestedFacing;
    openCameraBtn.disabled = true;
    switchCameraBtn.disabled = true;
    captureBtn.disabled = true;

    // Show viewfinder immediately so click feels instant while camera hardware warms up
    cameraStartWrap.hidden = true;
    previewWrap.hidden = true;
    cameraLiveWrap.hidden = false;
    cameraModeTag.textContent = 'Starting camera…';
    updateClock();
    clockTimer = setInterval(updateClock, 1000);

    try {
      let stream;
      try {
        stream = await navigator.mediaDevices.getUserMedia({
          video: { facingMode: { ideal: facingMode }, width: { ideal: 960 }, height: { ideal: 720 } },
          audio: false
        });
      } catch (innerErr) {
        // Fallback if device only has one camera and rejected facingMode constraint
        if (innerErr && (innerErr.name === 'OverconstrainedError' || innerErr.name === 'ConstraintNotSatisfiedError')) {
          stream = await navigator.mediaDevices.getUserMedia({ video: true, audio: false });
        } else {
          throw innerErr;
        }
      }

      activeStream = stream;
      video.srcObject = stream;
      video.classList.toggle('is-mirrored', facingMode === 'user');
      cameraModeTag.textContent = facingMode === 'user' ? 'Front Camera' : 'Back Camera';
      captureBtn.disabled = false;

      video.play().catch(function () {});
    } catch (err) {
      stopStream();
      cameraLiveWrap.hidden = true;
      cameraStartWrap.hidden = false;
      if (err && (err.name === 'NotAllowedError' || err.name === 'PermissionDeniedError')) {
        showCameraError('Camera permission was denied. Please allow camera access in your browser settings and try again.');
      } else if (err && (err.name === 'NotFoundError' || err.name === 'DevicesNotFoundError')) {
        showCameraError('No camera was detected on this device.');
      } else if (err && (err.name === 'NotReadableError' || err.name === 'TrackStartError')) {
        showCameraError('Your camera is currently in use by another application.');
      } else {
        showCameraError('Could not access your camera: ' + (err && err.message ? err.message : 'unknown error'));
      }
    } finally {
      openCameraBtn.disabled = false;
      switchCameraBtn.disabled = false;
    }
  }

  function resetToStart() {
    stopStream();
    capturedBlob = null;
    if (previewObjectUrl) {
      URL.revokeObjectURL(previewObjectUrl);
      previewObjectUrl = null;
    }
    preview.removeAttribute('src');
    submitBtn.disabled = true;
    submitBtn.textContent = 'Submit Fajr Attendance';
    retakeBtn.disabled = false;
    previewWrap.hidden = true;
    cameraLiveWrap.hidden = true;
    cameraStartWrap.hidden = false;
  }

  // ---- Load today's status + history (lite dashboard + instant cache) ------
  function applyAttendancePayload(dashboard, history) {
    userTimezone = history.timezone || dashboard.timezone || '';
    renderStatus(dashboard);
    renderHistory(history.dates || [], dashboard.today);
    renderHistoryList(history.entries || [], userTimezone);
  }

  async function loadAttendanceData() {
    const cachedDash = getCachedApi('dashboard-lite', 25 * 60 * 1000) || getCachedApi('dashboard', 25 * 60 * 1000);
    const cachedHist = getCachedApi('attendance-history', 25 * 60 * 1000);
    if (cachedDash && cachedHist) {
      applyAttendancePayload(cachedDash, cachedHist);
    }
    const results = await Promise.allSettled([
      api('/api/dashboard?lite=1'),
      api('/api/attendance/history')
    ]);
    const dashboard = results[0].status === 'fulfilled' ? results[0].value : null;
    const history = results[1].status === 'fulfilled' ? results[1].value : null;
    if (dashboard) {
      syncTimezoneHint(dashboard.timezone);
      setCachedApi('dashboard-lite', dashboard);
    }
    if (history) {
      setCachedApi('attendance-history', history);
    }
    if (dashboard || history) {
      applyAttendancePayload(
        dashboard || cachedDash || { today: localIsoDate(new Date()), timezone: '', today_status: 'pending', start_time: '02:00', deadline: '06:35' },
        history || cachedHist || { dates: [], entries: [], timezone: '' }
      );
    }
    const firstRejected = results.find(function (r) { return r.status === 'rejected'; });
    if (firstRejected && !dashboard && !history) {
      throw firstRejected.reason;
    }
  }

  // Kick off background load AFTER registering all click handlers below
  loadAttendanceData().catch(function (err) {
    if (err.message !== 'redirect') toast(err.message, 'error');
  });

  function renderStatus(data) {
    const pill = $('statusPill');
    const text = $('statusText');
    const tsEl = $('todayTimestamp');
    const proofWrap = $('proofPhotoWrap');
    const windowClosedBox = $('windowClosedBox');
    const startLabel = data.start_time || '02:00';
    const endLabel = data.deadline || '06:35';

    if (data.today_status === 'completed') {
      stopStream();
      pill.className = 'pill pill-completed';
      pill.textContent = 'Completed';
      text.textContent = 'Alhamdulillah! Your Fajr attendance for ' + data.today + ' is recorded. One submission is allowed per day.';
      if (data.today_submitted_at) {
        tsEl.textContent = 'Submitted at: ' + formatLocalTimestamp(data.today_submitted_at, userTimezone);
        tsEl.hidden = false;
      } else {
        tsEl.hidden = true;
      }
      if (windowClosedBox) windowClosedBox.hidden = true;
      uploadCard.hidden = true;
      if (data.photo_url) {
        $('proofPhoto').src = data.photo_url;
        proofWrap.hidden = false;
      }
    } else if (data.today_status === 'missed') {
      resetToStart();
      pill.className = 'pill pill-missed';
      pill.textContent = 'Deadline Over';
      text.textContent = "Today's deadline (" + endLabel + ') is over — snap cannot be sent. From tomorrow, insha\'Allah, don\'t miss!';
      tsEl.hidden = true;
      uploadCard.hidden = false;
      cameraStartWrap.hidden = true;
      if (windowClosedBox) {
        windowClosedBox.textContent = "Snap closed after " + endLabel + ". Today's deadline is over — from tomorrow (" + startLabel + " – " + endLabel + "), insha'Allah, don't miss!";
        windowClosedBox.hidden = false;
      }
    } else if (data.window_open === false) {
      resetToStart();
      pill.className = 'pill pill-pending';
      pill.textContent = 'Opens ' + startLabel;
      text.textContent = "Today's Fajr snap window opens at " + startLabel + ' and closes at ' + endLabel + ' local time.';
      tsEl.hidden = true;
      uploadCard.hidden = false;
      cameraStartWrap.hidden = true;
      if (windowClosedBox) {
        windowClosedBox.textContent = 'Camera snap opens at ' + startLabel + ' and closes at ' + endLabel + ' local time.';
        windowClosedBox.hidden = false;
      }
    } else {
      pill.className = 'pill pill-pending';
      pill.textContent = 'Pending';
      text.textContent = 'Prayed Fajr today? Open the camera and snap a mosque photo between ' + startLabel + ' and ' + endLabel + ' local time.';
      tsEl.hidden = true;
      if (windowClosedBox) windowClosedBox.hidden = true;
      uploadCard.hidden = false;
      if (cameraLiveWrap.hidden && previewWrap.hidden) {
        cameraStartWrap.hidden = false;
      }
    }
  }

  function renderHistory(dates, todayStr) {
    const grid = $('historyGrid');
    const done = new Set(dates);
    const days = [];
    for (let i = 6; i >= 0; i--) {
      const d = new Date();
      d.setHours(12, 0, 0, 0);
      d.setDate(d.getDate() - i);
      days.push(d);
    }
    grid.innerHTML = days.map(function (d) {
      const iso = localIsoDate(d);
      const isToday = iso === todayStr;
      const isDone = done.has(iso);
      const dayName = d.toLocaleDateString(undefined, { weekday: 'narrow' });
      const dayNum = d.getDate();
      const mark = isDone ? '✓' : '·';
      return (
        '<div class="history-day' + (isDone ? ' done' : '') + (isToday ? ' today' : '') + '">' +
        '<span>' + dayName + '</span><b>' + dayNum + '</b><span class="mark">' + mark + '</span>' +
        '</div>'
      );
    }).join('');
  }

  function renderHistoryList(entries, tz) {
    const list = $('historyList');
    const empty = $('historyEmpty');
    if (!entries.length) {
      list.innerHTML = '';
      empty.hidden = false;
      return;
    }
    empty.hidden = true;
    list.innerHTML = entries.map(function (item) {
      const ts = formatLocalDateTime(item.created_at, tz);
      let mediaHtml = '';
      if (item.expired) {
        mediaHtml = '<div class="expired-photo-note">Photo expired after 30 days (attendance record preserved).</div>';
      } else if (item.thumb_url) {
        mediaHtml =
          '<button type="button" class="history-thumb-btn" title="Open full photo"' +
          ' data-history-id="' + escapeHtml(item.id || '') + '"' +
          ' data-history-thumb="' + escapeHtml(item.thumb_url) + '"' +
          ' data-history-date="' + escapeHtml(item.attendance_date) + '"' +
          ' data-history-time="' + escapeHtml(item.created_at || '') + '">' +
          '<img class="history-thumb" src="' + escapeHtml(item.thumb_url) + '" alt="Mosque proof thumbnail for ' + escapeHtml(item.attendance_date) + '" loading="lazy">' +
          '<span class="muted small">Tap thumbnail to open full photo</span>' +
          '</button>';
      }
      return (
        '<article class="history-entry">' +
          '<div class="history-entry-head">' +
            '<div>' +
              '<b>' + escapeHtml(item.attendance_date) + '</b>' +
              (ts ? '<div class="muted small">Submitted: ' + escapeHtml(ts) + '</div>' : '') +
            '</div>' +
            '<span class="pill pill-completed">Completed</span>' +
          '</div>' +
          mediaHtml +
        '</article>'
      );
    }).join('');
  }

  $('historyList').addEventListener('click', function (e) {
    const btn = e.target.closest('[data-history-id]');
    if (!btn || !btn.dataset.historyId) return;
    openAttendanceSnap(
      btn.dataset.historyId,
      'Fajr ' + (btn.dataset.historyDate || ''),
      btn.dataset.historyThumb,
      btn.dataset.historyTime,
      userTimezone
    );
  });

  function localIsoDate(d) {
    const y = d.getFullYear();
    const m = String(d.getMonth() + 1).padStart(2, '0');
    const day = String(d.getDate()).padStart(2, '0');
    return y + '-' + m + '-' + day;
  }

  // ---- Camera controls -----------------------------------------------------
  openCameraBtn.addEventListener('click', function () {
    startCamera(facingMode);
  });

  switchCameraBtn.addEventListener('click', function () {
    const next = facingMode === 'environment' ? 'user' : 'environment';
    startCamera(next);
  });

  closeCameraBtn.addEventListener('click', function () {
    clearCameraError();
    resetToStart();
  });

  function compressCapturedCanvas(sourceVideo, onDone) {
    const TARGET_BYTES = 220 * 1024; // fast mobile upload & quick snap view
    const MAX_DIM = 960;
    let w = sourceVideo.videoWidth;
    let h = sourceVideo.videoHeight;
    if (Math.max(w, h) > MAX_DIM) {
      const scale = MAX_DIM / Math.max(w, h);
      w = Math.round(w * scale);
      h = Math.round(h * scale);
    }

    const canvas = document.createElement('canvas');
    canvas.width = w;
    canvas.height = h;
    canvas.getContext('2d').drawImage(sourceVideo, 0, 0, w, h);

    const qualities = [0.82, 0.72, 0.62];
    function tryQuality(idx) {
      canvas.toBlob(function (blob) {
        if (!blob) return onDone(null);
        // Skip extra steps if photo is already small enough
        if (blob.size <= TARGET_BYTES || idx >= qualities.length - 1) {
          if (blob.size > TARGET_BYTES && Math.max(w, h) > 960) {
            const scale2 = 960 / Math.max(w, h);
            const c2 = document.createElement('canvas');
            c2.width = Math.round(w * scale2);
            c2.height = Math.round(h * scale2);
            c2.getContext('2d').drawImage(canvas, 0, 0, c2.width, c2.height);
            return c2.toBlob(onDone, 'image/jpeg', 0.72);
          }
          return onDone(blob);
        }
        tryQuality(idx + 1);
      }, 'image/jpeg', qualities[idx]);
    }
    tryQuality(0);
  }

  captureBtn.addEventListener('click', function () {
    if (!video.videoWidth || !video.videoHeight || video.readyState < 2) {
      showCameraError('Camera stream is not ready yet. Please wait a second and try again.');
      return;
    }
    captureBtn.disabled = true;
    compressCapturedCanvas(video, function (blob) {
      captureBtn.disabled = false;
      if (!blob) {
        showCameraError('Could not capture photo from camera.');
        return;
      }
      if (blob.size > 4 * 1024 * 1024) {
        showCameraError('Captured photo is too large to upload. Please retake in better framing.');
        return;
      }
      capturedBlob = blob;
      if (previewObjectUrl) URL.revokeObjectURL(previewObjectUrl);
      previewObjectUrl = URL.createObjectURL(blob);
      preview.src = previewObjectUrl;

      const kb = Math.round(blob.size / 1024);
      const deviceTime = new Date().toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit', second: '2-digit' });
      snapInfo.textContent =
        (facingMode === 'user' ? 'Front camera' : 'Back camera') +
        ' · ' + kb + ' KB JPEG · Captured at ' + deviceTime +
        ' (official submission time is recorded by the server on Submit).';

      stopStream();
      cameraLiveWrap.hidden = true;
      previewWrap.hidden = false;
      submitBtn.disabled = false;
    });
  });

  retakeBtn.addEventListener('click', function () {
    capturedBlob = null;
    if (previewObjectUrl) {
      URL.revokeObjectURL(previewObjectUrl);
      previewObjectUrl = null;
    }
    preview.removeAttribute('src');
    submitBtn.disabled = true;
    startCamera(facingMode);
  });

  // ---- Submit --------------------------------------------------------------
  submitBtn.addEventListener('click', async function () {
    if (!capturedBlob) return;
    submitBtn.disabled = true;
    retakeBtn.disabled = true;
    submitBtn.innerHTML = '<span class="spinner"></span>';
    try {
      const fd = new FormData();
      fd.append('photo', capturedBlob, 'mosque-snap.jpg');
      const res = await api('/api/attendance/submit', { method: 'POST', body: fd });
      clearCachedApi();
      toast('Alhamdulillah! Fajr attendance recorded. 🔥', 'success');
      resetToStart();
      renderStatus({
        today: res.attendance_date,
        today_status: res.today_status || 'completed',
        today_submitted_at: res.created_at,
        photo_url: res.photo_url,
        deadline: '',
        pending_sadaqah_count: 0
      });
      loadAttendanceData().catch(function () {});
    } catch (err) {
      if (err.message !== 'redirect') toast(err.message, 'error');
      submitBtn.disabled = false;
      retakeBtn.disabled = false;
      submitBtn.textContent = 'Submit Fajr Attendance';
    }
  });

  window.addEventListener('beforeunload', stopStream);
  window.addEventListener('pagehide', stopStream);
  document.addEventListener('visibilitychange', function () {
    if (document.hidden) stopStream();
  });
});
