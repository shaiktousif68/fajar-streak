/* Fajr Streak — login / signup */

document.addEventListener('DOMContentLoaded', function () {
  const tabs = document.querySelectorAll('.auth-tab');
  const authTabs = document.getElementById('authTabs');
  const forgotHead = document.getElementById('forgotHead');
  const loginForm = document.getElementById('loginForm');
  const forgotForm = document.getElementById('forgotForm');
  const signupForm = document.getElementById('signupForm');
  const errorBox = document.getElementById('authError');
  const infoBox = document.getElementById('authInfo');
  const loginBtn = document.getElementById('loginBtn');
  const forgotBtn = document.getElementById('forgotBtn');
  const signupBtn = document.getElementById('signupBtn');
  const showForgotBtn = document.getElementById('showForgotBtn');
  const backToLoginBtn = document.getElementById('backToLoginBtn');

  function showError(msg) {
    errorBox.textContent = msg;
    errorBox.hidden = false;
    infoBox.hidden = true;
  }
  function showInfo(msg) {
    infoBox.textContent = msg;
    infoBox.hidden = false;
    errorBox.hidden = true;
  }
  function clearBoxes() {
    errorBox.hidden = true;
    infoBox.hidden = true;
  }

  // Handle Supabase email-confirmation redirects arriving directly at /login
  (async function handleAuthCallback() {
    const hashParams = new URLSearchParams((window.location.hash || '').replace(/^#/, ''));
    const queryParams = new URLSearchParams(window.location.search || '');
    const accessToken = hashParams.get('access_token') || '';
    const refreshToken = hashParams.get('refresh_token') || '';
    const tokenHash = queryParams.get('token_hash') || '';
    const code = queryParams.get('code') || '';
    const otpType = queryParams.get('type') || hashParams.get('type') || '';
    const urlErr = hashParams.get('error_description') || queryParams.get('error_description') || hashParams.get('error') || queryParams.get('error');

    if (otpType === 'recovery' && (accessToken || tokenHash || code)) {
      window.location.replace('/reset-password' + (window.location.search || '') + (window.location.hash || ''));
      return;
    }
    if (window.location.hash) {
      try { window.history.replaceState(null, '', window.location.pathname + window.location.search); } catch (e) {}
    }
    if (urlErr) {
      showError(urlErr);
      return;
    }
    if (queryParams.get('confirmed') === '1' && !accessToken && !tokenHash && !code) {
      showInfo('Email confirmed! You can now log in.');
      return;
    }
    if (accessToken || tokenHash || code) {
      showInfo('Confirming your email…');
      try {
        const res = await api('/api/auth/confirm', {
          method: 'POST',
          body: { access_token: accessToken, refresh_token: refreshToken, token_hash: tokenHash, type: otpType || 'signup', code: code }
        });
        if (res.redirect) {
          clearCachedApi();
          window.location.href = res.redirect;
          return;
        }
        showInfo(res.message || 'Email confirmed! You can now log in.');
      } catch (err) {
        showError(err.message);
      }
    }
  })();

  function switchTab(name) {
    const isForgot = name === 'forgot';
    if (authTabs) authTabs.hidden = isForgot;
    if (forgotHead) forgotHead.hidden = !isForgot;
    tabs.forEach(function (t) {
      const active = t.dataset.tab === name;
      t.classList.toggle('is-active', active);
    });
    loginForm.hidden = name !== 'login';
    forgotForm.hidden = !isForgot;
    signupForm.hidden = name !== 'signup';
    clearBoxes();
  }

  tabs.forEach(function (t) {
    t.addEventListener('click', function () { switchTab(t.dataset.tab); });
  });

  if (showForgotBtn) {
    showForgotBtn.addEventListener('click', function () {
      forgotForm.email.value = loginForm.email.value.trim();
      switchTab('forgot');
    });
  }
  if (backToLoginBtn) {
    backToLoginBtn.addEventListener('click', function () {
      switchTab('login');
    });
  }

  async function submitForm(form, button, endpoint, payload, defaultLabel) {
    button.disabled = true;
    button.innerHTML = '<span class="spinner"></span>';
    clearBoxes();
    try {
      const data = await api(endpoint, { method: 'POST', body: payload });
      if (data.message) {
        showInfo(data.message);
      } else {
        clearCachedApi();
        window.location.href = data.redirect || '/dashboard';
        return;
      }
    } catch (err) {
      if (err.message !== 'redirect') showError(err.message);
    } finally {
      button.disabled = false;
      button.textContent = defaultLabel;
    }
  }

  loginForm.addEventListener('submit', function (e) {
    e.preventDefault();
    const email = loginForm.email.value.trim();
    const password = loginForm.password.value;
    if (!email || !password) return showError('Please enter your email and password.');
    submitForm(loginForm, loginBtn, '/api/auth/login', { email: email, password: password }, 'Login');
  });

  forgotForm.addEventListener('submit', function (e) {
    e.preventDefault();
    const email = forgotForm.email.value.trim();
    if (!email || !/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(email)) return showError('Please enter a valid email address.');
    submitForm(forgotForm, forgotBtn, '/api/auth/forgot-password', { email: email }, 'Send Reset Link');
  });

  signupForm.addEventListener('submit', function (e) {
    e.preventDefault();
    const name = signupForm.name.value.trim();
    const email = signupForm.email.value.trim();
    const password = signupForm.password.value;
    if (!name) return showError('Please enter your name.');
    if (!email || !/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(email)) return showError('Please enter a valid email address.');
    if (password.length < 8) return showError('Password must be at least 8 characters.');
    let tz = 'UTC';
    try {
      tz = Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC';
    } catch (err) {}
    submitForm(signupForm, signupBtn, '/api/auth/signup', { name: name, email: email, password: password, timezone: tz }, 'Create Account');
  });
});
