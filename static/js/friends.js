/* Fajr Streak — friends page (list + incoming requests + today snaps) */

document.addEventListener('DOMContentLoaded', async function () {
  const $ = function (id) { return document.getElementById(id); };

  function applyFriendsPayload(friendsData, requestsData, profileData) {
    if ($('friendsMyCode') && profileData && profileData.friend_code) {
      $('friendsMyCode').textContent = profileData.friend_code;
    }
    renderFriends(friendsData.friends || []);
    renderRequests(requestsData.incoming || []);
    updateNavRequestBadge((requestsData.incoming || []).length);
  }

  async function loadAll() {
    const cf = getCachedApi('friends', 25 * 60 * 1000);
    const cr = getCachedApi('friend-requests', 25 * 60 * 1000);
    const cp = getCachedApi('profile', 25 * 60 * 1000);
    if (cf && cr) applyFriendsPayload(cf, cr, cp);
    const results = await Promise.allSettled([
      api('/api/friends'),
      api('/api/friend/requests'),
      api('/api/profile')
    ]);
    const friendsRes = results[0].status === 'fulfilled' ? results[0].value : null;
    const reqsRes = results[1].status === 'fulfilled' ? results[1].value : null;
    const profRes = results[2].status === 'fulfilled' ? results[2].value : null;

    if (friendsRes) setCachedApi('friends', friendsRes);
    if (reqsRes) setCachedApi('friend-requests', reqsRes);
    if (profRes) {
      syncTimezoneHint(profRes.timezone);
      setCachedApi('profile', profRes);
    }

    if (friendsRes || reqsRes || profRes) {
      applyFriendsPayload(
        friendsRes || cf || { friends: [] },
        reqsRes || cr || { incoming: [] },
        profRes || cp || {}
      );
    }

    const firstRejected = results.find(function (r) { return r.status === 'rejected'; });
    if (firstRejected && (!friendsRes || !reqsRes)) {
      const err = firstRejected.reason;
      if (err && err.message !== 'redirect') toast(err.message, 'error');
    }
  }

  function renderFriends(friends) {
    const list = $('friendList');
    const empty = $('friendEmpty');
    $('friendCount').textContent = friends.length;
    if (!friends.length) {
      empty.hidden = false;
      list.innerHTML = '';
      return;
    }
    empty.hidden = true;
    list.innerHTML = friends.map(function (f) {
      const sadBadge = sadaqahBadgeHtml(f.sadaqah_status, f.pending_sadaqah_count, f.total_sadaqah_paid_inr);
      const snapBtn = snapThumbButtonHtml(f);
      return (
        '<div class="friend-item">' +
        avatarHtml(f.name, f.avatar_url, 'avatar avatar-md') +
        '<div class="friend-meta">' +
          '<div class="friend-name">' + escapeHtml(f.name) + '</div>' +
          '<div class="friend-sub">' + statusLabel(f.today_status, f.streak, f.longest_streak) + ' · best ' + f.longest_streak + ' days' +
            (sadBadge ? ' · ' + sadBadge : '') +
          '</div>' +
        '</div>' +
        snapBtn +
        '<span class="friend-streak">' + streakHtml(f.streak, f.longest_streak, f.today_status) + '</span>' +
        '<span class="status-dot ' + f.today_status + '" title="' + statusLabel(f.today_status) + '"></span>' +
        '<button type="button" class="btn btn-danger btn-xs" data-remove="' + escapeHtml(f.id) + '" title="Remove friend">Remove</button>' +
        '</div>'
      );
    }).join('');
  }

  function renderRequests(incoming) {
    const card = $('requestsCard');
    const list = $('requestsList');
    $('requestsCount').textContent = incoming.length;
    if (!incoming.length) {
      card.hidden = true;
      list.innerHTML = '';
      return;
    }
    card.hidden = false;
    list.innerHTML = incoming.map(function (r) {
      return (
        '<div class="request-item" data-request="' + escapeHtml(r.id) + '">' +
        avatarHtml(r.sender_name, null, 'avatar avatar-md') +
        '<div class="friend-meta"><div class="friend-name">' + escapeHtml(r.sender_name) + '</div>' +
        '<div class="friend-sub">wants to add you · ' + timeAgo(r.created_at) + '</div></div>' +
        '<div class="request-actions">' +
        '<button type="button" class="btn btn-primary btn-sm" data-accept="' + escapeHtml(r.id) + '">Accept</button>' +
        '<button type="button" class="btn btn-ghost btn-sm" data-reject="' + escapeHtml(r.id) + '">Decline</button>' +
        '</div></div>'
      );
    }).join('');
  }

  if ($('friendsCopyCodeBtn')) {
    $('friendsCopyCodeBtn').addEventListener('click', function () {
      const code = ($('friendsMyCode').textContent || '').trim();
      if (code && code !== '———') copyText(code, 'Friend ID copied!');
    });
  }

  $('friendList').addEventListener('click', async function (e) {
    const snapThumb = e.target.closest('[data-snap-id]');
    if (snapThumb) {
      openAttendanceSnap(
        snapThumb.dataset.snapId,
        snapThumb.dataset.snapName,
        snapThumb.dataset.snapThumb,
        snapThumb.dataset.snapTime,
        ''
      );
      return;
    }
    const snapBtn = e.target.closest('[data-snap-url]');
    if (snapBtn) {
      openSnapModal(snapBtn.dataset.snapName, snapBtn.dataset.snapUrl, snapBtn.dataset.snapTime, '');
      return;
    }
    const btn = e.target.closest('[data-remove]');
    if (!btn) return;
    if (!window.confirm('Remove this friend?')) return;
    try {
      await api('/api/friend/remove', { method: 'POST', body: { friend_id: btn.dataset.remove } });
      toast('Friend removed.', 'success');
      loadAll();
    } catch (err) {
      if (err.message !== 'redirect') toast(err.message, 'error');
    }
  });

  $('requestsList').addEventListener('click', async function (e) {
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
      loadAll();
    } catch (err) {
      if (err.message !== 'redirect') toast(err.message, 'error');
    }
  });

  loadAll();
});

function streakHtml(n, longest, todayStatus) {
  if (n > 0) return '<span class="flame">🔥</span> ' + n + ' days';
  if (todayStatus === 'missed' || (longest && longest > 0)) {
    return '<span class="streak-lost">0 days · Streak Broken</span>';
  }
  return '0 days';
}

function statusLabel(status, streak, longest) {
  if (status === 'completed') return 'Done today ✓';
  if (status === 'missed') return 'Missed Fajr · Streak Broken';
  if (streak === 0 && longest > 0) return 'Streak Broken';
  return 'Not yet today';
}
