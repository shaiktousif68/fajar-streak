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
    submitForm(signupForm, signupBtn, '/api/auth/signup', { name: name, email: email, password: password }, 'Create Account');
  });
});
