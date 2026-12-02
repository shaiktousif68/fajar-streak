/* Fajr Streak — add friend page */

document.addEventListener('DOMContentLoaded', function () {
  const $ = function (id) { return document.getElementById(id); };
  const form = $('addFriendForm');
  const input = $('friendCodeInput');
  const submitBtn = form.querySelector('button[type="submit"]');

  // Load my code + pending requests without blocking button handlers
  api('/api/profile').then(function (profile) {
    $('myCode').textContent = profile.friend_code || '———';
    return loadOutgoing();
  }).catch(function (err) {
    if (err.message !== 'redirect') toast(err.message, 'error');
  });

  async function loadOutgoing() {
    try {
      const data = await api('/api/friend/requests');
      const card = $('outgoingCard');
      const list = $('outgoingList');
      if (!data.outgoing.length) {
        card.hidden = true;
        return;
      }
      card.hidden = false;
      list.innerHTML = data.outgoing.map(function (r) {
        return (
          '<div class="request-item">' +
          avatarHtml(r.receiver_name, null, 'avatar avatar-md') +
          '<div class="friend-meta"><div class="friend-name">' + escapeHtml(r.receiver_name) + '</div>' +
          '<div class="friend-sub">request pending · ' + timeAgo(r.created_at) + '</div></div>' +
          '<span class="pill pill-pending">Pending</span>' +
          '</div>'
        );
      }).join('');
    } catch (err) { /* non-fatal */ }
  }

  input.addEventListener('input', function () {
    input.value = input.value.toUpperCase().replace(/[^A-Z0-9]/g, '').slice(0, 6);
  });

  form.addEventListener('submit', async function (e) {
    e.preventDefault();
    const code = input.value.trim();
    if (!/^[A-Z0-9]{6}$/.test(code)) {
      toast('Please enter a valid 6-character friend code.', 'error');
      return;
    }
    submitBtn.disabled = true;
    submitBtn.innerHTML = '<span class="spinner"></span>';
    try {
      const data = await api('/api/friend/request', { method: 'POST', body: { friend_code: code } });
      toast(data.message || 'Friend request sent!', 'success');
      input.value = '';
      await loadOutgoing();
    } catch (err) {
      if (err.message !== 'redirect') toast(err.message, 'error');
    } finally {
      submitBtn.disabled = false;
      submitBtn.textContent = 'Send Friend Request';
    }
  });

  $('copyCodeBtn').addEventListener('click', function () {
    copyText($('myCode').textContent.trim(), 'Friend code copied!');
  });

  $('shareCodeBtn').addEventListener('click', function () {
    const code = $('myCode').textContent.trim();
    shareText('Join me on Fajr Streak! My friend code is ' + code + ' — pray Fajr with me every day.', 'Friend code copied — share it with your friend!');
  });
});
