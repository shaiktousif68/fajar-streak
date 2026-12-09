/* Fajr Streak — dashboard */

document.addEventListener('DOMContentLoaded', async function () {
  const $ = function (id) { return document.getElementById(id); };
  let userTimezone = '';

  function applyDashboard(data) {
    userTimezone = data.timezone || '';

    // Greeting + visible Friend ID
    $('greetName').textContent = data.name || 'friend';
    if ($('dashFriendCode')) {
      $('dashFriendCode').textContent = data.friend_code || '———';
    }
    const today = new Date();
    $('dateLine').textContent = today.toLocaleDateString(undefined, { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' });
    const hijri = hijriToday();
    $('hijriLine').textContent = hijri ? 'Hijri: ' + hijri : '';

    // Streaks
    $('streakCount').textContent = data.streak;
    $('bestCount').textContent = data.longest_streak;
    $('totalCount').textContent = data.total_prayers;
    $('streakCaption').textContent = data.streak === 1 ? 'Your current Fajr streak' : 'Keep the streak alive!';

    // Today status
    const pill = $('statusPill');
    const todayText = $('todayText');
    const tsEl = $('todayTimestamp');
    const action = $('todayAction');
    const proofWrap = $('proofPhotoWrap');
    const sadaqahAlert = $('sadaqahAlert');
    const sadaqahAlertText = $('sadaqahAlertText');

    if (data.pending_sadaqah_count > 0) {
      const n = data.pending_sadaqah_count;
      sadaqahAlertText.textContent =
        'Missed Fajr penalty: you have ' + n + ' unpaid ' + (n === 1 ? 'day' : 'days') +
        '. Pay ₹10 or ₹20 Sadaqah and upload the bill/payment photo.';
      sadaqahAlert.hidden = false;
    } else {
      sadaqahAlert.hidden = true;
    }

    if (data.today_status === 'completed') {
      pill.className = 'pill pill-completed';
      pill.textContent = 'Completed';
      todayText.textContent = 'Alhamdulillah! Your Fajr attendance for ' + data.today + ' is recorded.';
      if (data.today_submitted_at) {
        tsEl.textContent = 'Submitted at: ' + formatLocalDateTime(data.today_submitted_at, userTimezone);
        tsEl.hidden = false;
      }
      action.textContent = 'View Attendance';
      action.href = '/attendance';
      if (data.photo_url) {
        $('proofPhoto').src = data.photo_url;
        proofWrap.hidden = false;
      }
    } else if (data.today_status === 'missed') {
      pill.className = 'pill pill-missed';
      pill.textContent = (data.streak || 0) > 0 ? 'Missed · Streak On Hold' : 'Missed';
      todayText.textContent = (data.streak || 0) > 0
        ? "Today's deadline (" + (data.deadline || '06:35') + ") is over — your streak is on hold for 1 missed day. Don't miss tomorrow or it breaks!"
        : "Today's deadline (" + (data.deadline || '06:35') + ") is over — snap cannot be sent. From tomorrow, insha'Allah, don't miss!";
      action.textContent = 'View Fajr Attendance';
      action.href = '/attendance';
    } else if (data.window_open === false) {
      pill.className = 'pill pill-pending';
      pill.textContent = 'Opens ' + (data.start_time || '02:00');
      todayText.textContent = 'Fajr snap window is ' + (data.start_time || '02:00') + ' – ' + (data.deadline || '06:35') + ' local time. Opens at ' + (data.start_time || '02:00') + '.';
      action.textContent = 'Go to Fajr Attendance';
      action.href = '/attendance';
    } else {
      pill.className = 'pill pill-pending';
      pill.textContent = 'Pending';
      todayText.textContent = 'Have you prayed Fajr today? Snap your mosque photo between ' + (data.start_time || '02:00') + ' and ' + (data.deadline || '06:35') + ' local time.';
      action.textContent = 'Open Camera & Snap';
      action.href = '/attendance';
    }

    // Avatar
    const avatarEl = document.querySelector('.js-avatar-link');
    if (avatarEl) {
      renderAvatar(avatarEl, data);
      sessionStorage.setItem('fs-avatar', avatarEl.innerHTML);
    }

    // Incoming friend requests
    const incoming = data.incoming_requests || [];
    updateNavRequestBadge(incoming.length);
    renderIncomingRequests(incoming);

    // Friends list
    const friends = data.friends || [];
    const list = $('friendList');
    const empty = $('friendEmpty');
    $('friendCount').textContent = friends.length;
    if (!friends.length) {
      empty.hidden = false;
      list.innerHTML = '';
    } else {
      empty.hidden = true;
      list.innerHTML = friends.slice(0, 5).map(function (f) {
        return friendRowHtml(f);
      }).join('');
    }

    // Leaderboard (You + Friends)
    const lbRows = data.leaderboard || [];
    const lb = $('leaderboard');
    const lbEmpty = $('leaderboardEmpty');
    if (!lbRows.length) {
      lbEmpty.hidden = false;
      lb.innerHTML = '';
    } else {
      lbEmpty.hidden = true;
      lb.innerHTML = lbRows.map(function (entry, i) {
        const rank = i + 1;
        const displayName = escapeHtml(entry.name) + (entry.is_self ? ' (You)' : '');
        const sadBadge = sadaqahBadgeHtml(entry.sadaqah_status, entry.pending_sadaqah_count, entry.total_sadaqah_paid_inr);
        const snapBtn = snapThumbButtonHtml(entry);
        return (
          '<li>' +
          '<div class="lb-row-top">' +
            '<span class="rank rank-' + (rank <= 3 ? rank : 'x') + '">' + rank + '</span>' +
            avatarHtml(entry.name, entry.avatar_url, 'avatar avatar-sm') +
            '<div class="lb-meta friend-meta">' +
              '<div class="friend-name">' + displayName + '</div>' +
            '</div>' +
            '<span class="lb-streak">' + streakHtml(entry.streak, entry.longest_streak, entry.today_status) + '</span>' +
          '</div>' +
          '<div class="lb-row-bottom">' +
            '<div class="friend-sub">' + statusLabel(entry.today_status, entry.streak, entry.longest_streak) + (sadBadge ? ' · ' + sadBadge : '') + '</div>' +
            snapBtn +
          '</div>' +
          '</li>'
        );
      }).join('');
    }
  }

  async function loadDashboard() {
    const cached = getCachedApi('dashboard', 25 * 60 * 1000);
    if (cached) applyDashboard(cached);
    try {
      const data = await api('/api/dashboard');
      syncTimezoneHint(data.timezone);
      setCachedApi('dashboard', data);
      applyDashboard(data);
    } catch (err) {
      if (err.message !== 'redirect') {
        toast('Could not load the dashboard: ' + err.message, 'error');
      }
    }
  }

  function renderIncomingRequests(incoming) {
    const card = $('dashRequestsCard');
    const list = $('dashRequestsList');
    $('dashRequestsCount').textContent = incoming.length;
    if (!incoming.length) {
      card.hidden = true;
      list.innerHTML = '';
      return;
    }
    card.hidden = false;
    list.innerHTML = incoming.map(function (r) {
      return (
        '<div class="request-item">' +
          avatarHtml(r.sender_name, null, 'avatar avatar-md') +
          '<div class="friend-meta">' +
            '<div class="friend-name">' + escapeHtml(r.sender_name) + '</div>' +
            '<div class="friend-sub">wants to add you · ' + timeAgo(r.created_at) + '</div>' +
          '</div>' +
          '<div class="request-actions">' +
            '<button type="button" class="btn btn-primary btn-sm" data-accept="' + escapeHtml(r.id) + '">Accept</button>' +
            '<button type="button" class="btn btn-ghost btn-sm" data-reject="' + escapeHtml(r.id) + '">Decline</button>' +
          '</div>' +
        '</div>'
      );
    }).join('');
  }

  if ($('dashCopyCodeBtn')) {
    $('dashCopyCodeBtn').addEventListener('click', function () {
      const code = ($('dashFriendCode').textContent || '').trim();
      if (code && code !== '———') copyText(code, 'Friend ID copied!');
    });
  }

  $('dashRequestsList').addEventListener('click', async function (e) {
    const accept = e.target.closest('[data-accept]');
    const reject = e.target.closest('[data-reject]');
    if (!accept && !reject) return;
    try {
      if (accept) {
        await api('/api/friend/request/' + accept.dataset.accept + '/accept', { method: 'POST' });
        toast('Friend request accepted! 🎉', 'success');
      } else {
        await api('/api/friend/request/' + reject.dataset.reject + '/reject', { method: 'POST' });
        toast('Request declined.', 'info');
      }
      await loadDashboard();
    } catch (err) {
      if (err.message !== 'redirect') toast(err.message, 'error');
    }
  });

  document.addEventListener('click', function (e) {
    const thumbBtn = e.target.closest('[data-snap-id]');
    if (thumbBtn) {
      openAttendanceSnap(
        thumbBtn.dataset.snapId,
        thumbBtn.dataset.snapName,
        thumbBtn.dataset.snapThumb,
        thumbBtn.dataset.snapTime,
        userTimezone
      );
      return;
    }
    const btn = e.target.closest('[data-snap-url]');
    if (!btn) return;
    openSnapModal(btn.dataset.snapName, btn.dataset.snapUrl, btn.dataset.snapTime, userTimezone);
  });

  await loadDashboard();
});

function friendRowHtml(f) {
  const sadBadge = sadaqahBadgeHtml(f.sadaqah_status, f.pending_sadaqah_count, f.total_sadaqah_paid_inr);
  const snapBtn = snapThumbButtonHtml(f);
  return (
    '<div class="friend-item">' +
    '<div class="friend-row-top">' +
      avatarHtml(f.name, f.avatar_url, 'avatar avatar-md') +
      '<div class="friend-meta">' +
        '<div class="friend-name">' + escapeHtml(f.name) + '</div>' +
      '</div>' +
      '<span class="friend-streak">' + streakHtml(f.streak, f.longest_streak, f.today_status) + '</span>' +
      '<span class="status-dot ' + f.today_status + '" title="' + statusLabel(f.today_status) + '"></span>' +
    '</div>' +
    '<div class="friend-row-bottom">' +
      '<div class="friend-sub">' + statusLabel(f.today_status, f.streak, f.longest_streak) + (sadBadge ? ' · ' + sadBadge : '') + '</div>' +
      snapBtn +
    '</div>' +
    '</div>'
  );
}

function streakHtml(n, longest, todayStatus) {
  if (n > 0) return '<span class="flame">🔥</span> ' + n + ' days';
  if (todayStatus === 'missed' || (longest && longest > 0)) {
    return '<span class="streak-lost">0 days · Streak Broken</span>';
  }
  return '0 days';
}

function statusLabel(status, streak, longest) {
  if (status === 'completed') return 'Done today ✓';
  if (status === 'missed') {
    return (streak || 0) > 0 ? 'Missed today · Streak on hold' : 'Missed Fajr · Streak Broken';
  }
  if (streak === 0 && longest > 0) return 'Streak Broken (best ' + longest + ')';
  return 'Not yet today';
}
