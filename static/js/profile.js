/* Fajr Streak — profile page */

document.addEventListener('DOMContentLoaded', function () {
  const $ = function (id) { return document.getElementById(id); };

  api('/api/profile').then(function (p) {
    syncTimezoneHint(p.timezone);
    $('profileName').textContent = p.name;
    $('profileEmail').textContent = p.email;
    $('profileTz').textContent = p.timezone || 'UTC';
    $('pStreak').textContent = p.streak;
    $('pBest').textContent = p.longest_streak;
    $('pTotal').textContent = p.total_prayers;
    if (p.joined_at) {
      $('profileJoined').textContent = 'Joined ' + new Date(p.joined_at).toLocaleDateString(undefined, { day: 'numeric', month: 'long', year: 'numeric' });
    }

    $('nameInput').value = p.name;
    $('profileCode').textContent = p.friend_code || '———';

    // Avatar
    const avatarEl = $('avatarEl');
    renderAvatar(avatarEl, p);
    sessionStorage.setItem('fs-avatar', avatarEl.innerHTML);
    const navAvatar = document.querySelector('.js-avatar-link');
    if (navAvatar) {
      renderAvatar(navAvatar, p);
    }
  }).catch(function (err) {
    if (err.message !== 'redirect') toast(err.message, 'error');
  });

  // Name form
  $('nameForm').addEventListener('submit', async function (e) {
    e.preventDefault();
    const name = $('nameInput').value.trim();
    if (!name) return toast('Please enter your name.', 'error');
    if (name.length > 60) return toast('Name is too long (max 60 characters).', 'error');
    const btn = this.querySelector('button[type="submit"]');
    btn.disabled = true;
    btn.innerHTML = '<span class="spinner"></span>';
    try {
      await api('/api/profile', { method: 'POST', body: { name: name } });
      $('profileName').textContent = name;
      toast('Profile updated.', 'success');
    } catch (err) {
      if (err.message !== 'redirect') toast(err.message, 'error');
    } finally {
      btn.disabled = false;
      btn.textContent = 'Save Name';
    }
  });

  // Avatar upload (<label for="avatarInput"> triggers the file picker natively)
  const avatarInput = $('avatarInput');
  avatarInput.addEventListener('change', async function () {
    if (!avatarInput.files || !avatarInput.files.length) return;
    const file = avatarInput.files[0];
    const okTypes = ['image/png', 'image/jpeg', 'image/webp'];
    if (okTypes.indexOf(file.type) === -1) return toast('Only PNG, JPG or WEBP images are allowed.', 'error');
    if (file.size > 5 * 1024 * 1024) return toast('Image is too large (max 5 MB).', 'error');

    try {
      const fd = new FormData();
      fd.append('avatar', file);
      const data = await api('/api/profile/avatar', { method: 'POST', body: fd });
      const sep = data.avatar_url.indexOf('?') === -1 ? '?' : '&';
      const freshUrl = data.avatar_url + sep + 'v=' + Date.now();
      const displayName = $('profileName').textContent || '';
      const avatarEl = $('avatarEl');
      renderAvatar(avatarEl, { name: displayName, avatar_url: freshUrl });
      sessionStorage.setItem('fs-avatar', avatarEl.innerHTML);
      const navAvatar = document.querySelector('.js-avatar-link');
      if (navAvatar) renderAvatar(navAvatar, { name: displayName, avatar_url: freshUrl });
      toast('Profile photo updated.', 'success');
    } catch (err) {
      if (err.message !== 'redirect') toast(err.message, 'error');
    }
    avatarInput.value = '';
  });

  // Copy friend code
  $('profileCopyBtn').addEventListener('click', function () {
    copyText($('profileCode').textContent.trim(), 'Friend code copied!');
  });

  // Logout
  $('logoutBtn').addEventListener('click', async function () {
    const btn = this;
    btn.disabled = true;
    try {
      await api('/api/auth/logout', { method: 'POST' });
      clearCachedApi();
      window.location.href = '/login';
    } catch (err) {
      btn.disabled = false;
      window.location.href = '/login';
    }
  });
});
