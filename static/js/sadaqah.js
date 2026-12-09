/* Fajr Streak — Sadaqah accountability page */

document.addEventListener('DOMContentLoaded', async function () {
  const $ = function (id) { return document.getElementById(id); };
  const form = $('sadaqahForm');
  const noPendingBox = $('noPendingBox');
  const pendingDatesWrap = $('pendingDatesWrap');
  const pendingDatePills = $('pendingDatePills');
  const dateInput = $('sadaqahDateInput');
  const fileInput = $('screenshotInput');
  const dropzone = $('screenshotDropzone');
  const preview = $('screenshotPreview');
  const fileNameEl = $('screenshotName');
  const submitBtn = $('submitSadaqahBtn');
  const noteInput = $('sadaqahNote');

  let selectedFile = null;
  let previewUrl = null;
  let userTimezone = '';
  let todayIso = localTodayIso();

  function localTodayIso() {
    const d = new Date();
    const y = d.getFullYear();
    const m = String(d.getMonth() + 1).padStart(2, '0');
    const day = String(d.getDate()).padStart(2, '0');
    return y + '-' + m + '-' + day;
  }

  dateInput.value = todayIso;
  dateInput.max = todayIso;

  function applySadaqah(data) {
    userTimezone = data.timezone || '';
    if (data.today) {
      todayIso = data.today;
      dateInput.max = todayIso;
    }
    renderSummary(data);
    renderStatusList(data.friends_status || []);
    renderFeed(data.feed || []);
  }

  async function loadSadaqah() {
    const cached = getCachedApi('sadaqah', 25 * 60 * 1000);
    if (cached) applySadaqah(cached);
    try {
      const data = await api('/api/sadaqah');
      syncTimezoneHint(data.timezone);
      setCachedApi('sadaqah', data);
      applySadaqah(data);
    } catch (err) {
      if (err.message !== 'redirect') toast(err.message, 'error');
    }
  }

  function highlightActiveDatePill() {
    const val = dateInput.value;
    pendingDatePills.querySelectorAll('.date-pill').forEach(function (btn) {
      btn.classList.toggle('is-active', btn.dataset.date === val);
    });
  }

  function renderSummary(data) {
    const pending = data.pending_dates || [];
    const pill = $('pendingPill');
    $('missedCount').textContent = data.total_missed || 0;
    $('pendingCount').textContent = pending.length;
    $('paidTotal').textContent = '₹' + (data.total_paid_inr || 0);

    if (pending.length > 0) {
      pill.className = 'pill pill-missed';
      pill.textContent = pending.length + ' pending';
      noPendingBox.hidden = true;
      pendingDatesWrap.hidden = false;
      pendingDatePills.innerHTML = pending.map(function (d) {
        return '<button type="button" class="date-pill" data-date="' + escapeHtml(d) + '">' + escapeHtml(d) + '</button>';
      }).join('');
      dateInput.value = pending[0];
    } else {
      pill.className = 'pill pill-completed';
      pill.textContent = 'All clear';
      noPendingBox.hidden = false;
      pendingDatesWrap.hidden = true;
      pendingDatePills.innerHTML = '';
      dateInput.value = todayIso;
    }
    highlightActiveDatePill();
  }

  pendingDatePills.addEventListener('click', function (e) {
    const btn = e.target.closest('[data-date]');
    if (!btn) return;
    dateInput.value = btn.dataset.date;
    highlightActiveDatePill();
  });

  dateInput.addEventListener('change', highlightActiveDatePill);

  function renderStatusList(rows) {
    const list = $('friendsSadaqahList');
    if (!rows.length) {
      list.innerHTML = '<div class="empty-state"><p>No activity yet.</p></div>';
      return;
    }
    list.innerHTML = rows.map(function (r) {
      const who = escapeHtml(r.name) + (r.is_own ? ' (You)' : '');
      let fajrInfo = 'Fajr pending';
      if (r.today_status === 'completed') {
        fajrInfo = 'Prayed Fajr ✓ · ' + escapeHtml(r.streak || 0) + 'd streak';
      } else if (r.missed_today || r.today_status === 'missed') {
        fajrInfo = (r.streak || 0) > 0 ? 'Missed today · Streak on hold' : 'Missed Fajr · Streak Broken';
      } else if (r.total_missed > 0) {
        fajrInfo = escapeHtml(r.total_missed) + ' missed Fajr';
      }
      let badge = '<span class="pill pill-pending pill-xs">No missed Fajr</span>';
      if (r.sadaqah_status === 'pending' || r.sadaqah_status === 'done') {
        badge = sadaqahBadgeHtml(r.sadaqah_status, r.pending_sadaqah_count, r.total_sadaqah_paid_inr);
      }
      return (
        '<div class="friend-item">' +
          '<div class="friend-row-top">' +
            avatarHtml(r.name, r.avatar_url, 'avatar avatar-sm') +
            '<div class="friend-meta">' +
              '<div class="friend-name">' + who + '</div>' +
            '</div>' +
            badge +
          '</div>' +
          '<div class="friend-row-bottom sadaqah-row-bottom">' +
            '<div class="friend-sub">' + fajrInfo + ' · Total paid: ₹' + escapeHtml(r.total_sadaqah_paid_inr || 0) + '</div>' +
          '</div>' +
        '</div>'
      );
    }).join('');
  }

  function renderFeed(feed) {
    const list = $('sadaqahFeed');
    const empty = $('sadaqahFeedEmpty');
    if (!feed.length) {
      list.innerHTML = '';
      empty.hidden = false;
      return;
    }
    empty.hidden = true;
    list.innerHTML = feed.map(function (item) {
      const ts = formatLocalDateTime(item.created_at, userTimezone);
      const who = escapeHtml(item.user_name) + (item.is_own ? ' (You)' : '');
      const imgHtml = item.screenshot_url
        ? '<img class="history-photo" src="' + escapeHtml(item.screenshot_url) + '" alt="Sadaqah proof photo" decoding="async">'
        : '';
      const noteHtml = item.note
        ? '<p class="muted small" style="margin:6px 0 0;">' + escapeHtml(item.note) + '</p>'
        : '';
      return (
        '<article class="history-entry">' +
          '<div class="history-entry-head">' +
            '<div class="sadaqah-author">' +
              avatarHtml(item.user_name, item.avatar_url, 'avatar avatar-sm') +
              '<div>' +
                '<b>' + who + '</b>' +
                '<div class="muted small">Date ' + escapeHtml(item.missed_date) + (ts ? ' · Shared ' + escapeHtml(ts) : '') + '</div>' +
              '</div>' +
            '</div>' +
            '<span class="pill pill-completed">₹' + escapeHtml(item.amount_inr) + ' Done ✓</span>' +
          '</div>' +
          noteHtml +
          imgHtml +
        '</article>'
      );
    }).join('');
  }

  function selectScreenshot(file) {
    const okTypes = ['image/png', 'image/jpeg', 'image/webp'];
    if (okTypes.indexOf(file.type) === -1) {
      toast('Only PNG, JPG or WEBP images are allowed.', 'error');
      fileInput.value = '';
      return;
    }
    if (file.size > 5 * 1024 * 1024) {
      toast('Photo is too large. Maximum size is 5 MB.', 'error');
      fileInput.value = '';
      return;
    }
    selectedFile = file;
    if (previewUrl) URL.revokeObjectURL(previewUrl);
    previewUrl = URL.createObjectURL(file);
    fileNameEl.textContent = file.name + ' (' + Math.round(file.size / 1024) + ' KB)';
    fileNameEl.hidden = false;
    preview.hidden = false;
    preview.src = previewUrl;
    submitBtn.disabled = false;
  }

  fileInput.addEventListener('change', function () {
    if (fileInput.files && fileInput.files.length) selectScreenshot(fileInput.files[0]);
  });

  ['dragenter', 'dragover'].forEach(function (evt) {
    dropzone.addEventListener(evt, function (e) { e.preventDefault(); dropzone.classList.add('dragover'); });
  });
  ['dragleave', 'drop'].forEach(function (evt) {
    dropzone.addEventListener(evt, function (e) { e.preventDefault(); dropzone.classList.remove('dragover'); });
  });
  dropzone.addEventListener('drop', function (e) {
    if (e.dataTransfer.files && e.dataTransfer.files.length) selectScreenshot(e.dataTransfer.files[0]);
  });

  form.addEventListener('submit', async function (e) {
    e.preventDefault();
    if (!selectedFile) return toast('Please upload your Sadaqah payment photo or receipt.', 'error');
    const amountEl = form.querySelector('input[name="amount"]:checked');
    const amount = amountEl ? amountEl.value : '10';
    const chosenDate = (dateInput.value || '').trim();
    if (!chosenDate) return toast('Please select a valid date.', 'error');

    submitBtn.disabled = true;
    submitBtn.innerHTML = '<span class="spinner"></span>';
    try {
      const fd = new FormData();
      fd.append('missed_date', chosenDate);
      fd.append('amount', amount);
      fd.append('note', noteInput.value.trim());
      fd.append('screenshot', selectedFile);

      await api('/api/sadaqah/submit', { method: 'POST', body: fd });
      clearCachedApi();
      toast('JazakAllahu Khayran! Sadaqah proof uploaded & marked Done.', 'success');
      selectedFile = null;
      if (previewUrl) {
        URL.revokeObjectURL(previewUrl);
        previewUrl = null;
      }
      fileInput.value = '';
      fileNameEl.hidden = true;
      preview.hidden = true;
      preview.removeAttribute('src');
      noteInput.value = '';
      submitBtn.disabled = true;
      await loadSadaqah();
    } catch (err) {
      if (err.message !== 'redirect') toast(err.message, 'error');
      submitBtn.disabled = false;
    } finally {
      submitBtn.textContent = 'Upload & Share Proof';
    }
  });

  await loadSadaqah();
});
