/* Registration, login, profile, administration and CSV-cleaning screens. */
(function () {
  "use strict";

  var TOKEN_KEY = "acs_user_auth_token";
  var currentUser = null;
  var cleaningJob = null;
  var cleaningDatasetId = null;
  var cleaningReport = null;
  var cleaningFilename = "";
  var cleaningPreviewOperations = null;
  var cleaningInProgress = false;
  var pendingPostLoginAction = null;
  var pendingAdminReturn = "#/admin";
  var adminSearch = "";
  var adminRole = "";
  var adminStatus = "";

  function esc(value) {
    return window.App.escapeHtml(value == null ? "" : String(value));
  }

  function token() {
    try { return window.sessionStorage.getItem(TOKEN_KEY); } catch (e) { return null; }
  }

  function saveToken(value) {
    try {
      if (value) window.sessionStorage.setItem(TOKEN_KEY, value);
      else window.sessionStorage.removeItem(TOKEN_KEY);
    } catch (e) { /* storage may be unavailable */ }
  }

  function formatDate(value) {
    if (!value) return "—";
    var date = new Date(value);
    return isNaN(date.getTime()) ? esc(value) : date.toLocaleString();
  }

  function ensureRoot() {
    var root = document.getElementById("view-account");
    if (root) return root;
    root = document.createElement("section");
    root.id = "view-account";
    root.className = "view";
    root.innerHTML = '<div class="container py-4 py-lg-5"><div id="account-content"></div></div>';
    document.getElementById("main-content").appendChild(root);
    return root;
  }

  function addNavLink(nav, href, label, icon, className) {
    if (!nav || nav.querySelector('[href="' + href + '"]')) return;
    var anchor = document.createElement("a");
    anchor.href = href;
    anchor.className = className;
    anchor.innerHTML = '<i class="bi bi-' + icon + '"></i> <span>' + label + "</span>";
    nav.appendChild(anchor);
  }

  function updateAccountActions() {
    var isGuest = !!currentUser && !!currentUser.is_guest;
    var isAdmin = !!currentUser && currentUser.role === "ADMIN";
    var signedIn = !!currentUser && !isGuest && currentUser.role !== "GUEST";
    var isSignedOut = !signedIn && !isAdmin;
    document.querySelectorAll("[data-guest-action]").forEach(function (link) {
      link.hidden = !isSignedOut;
    });
    document.querySelectorAll("[data-user-action]").forEach(function (link) {
      link.hidden = !signedIn || isAdmin;
    });
    document.querySelectorAll("[data-signout-action]").forEach(function (link) { link.hidden = !signedIn || isAdmin; });
    document.querySelectorAll("[data-guest-signout]").forEach(function (link) { link.hidden = !isGuest; });
    document.querySelectorAll("[data-admin-action]").forEach(function (link) { link.hidden = !isAdmin; });
    document.querySelectorAll("[data-profile-action]").forEach(function (link) { link.hidden = !signedIn || isAdmin; });
    var signedOutActions = document.getElementById("account-signed-out-actions");
    if (signedOutActions) signedOutActions.hidden = signedIn || isAdmin;
    var mobileActions = document.getElementById("mobile-account-actions");
    if (mobileActions) mobileActions.hidden = isAdmin;
    var menuButton = document.getElementById("account-menu-button");
    var menuAvatar = document.getElementById("account-menu-avatar");
    var menuLabel = document.getElementById("account-menu-label");
    if (menuButton && menuLabel) {
      var displayName = currentUser && (currentUser.full_name || currentUser.username) || "Account";
      var firstName = String(displayName).trim().split(/\s+/)[0] || "Account";
      menuLabel.textContent = signedIn ? firstName : "Account";
      menuButton.setAttribute("aria-label", signedIn ? "Account menu for " + displayName : "Account menu");
      if (menuAvatar) {
        menuAvatar.textContent = signedIn ? profileInitials(displayName) : "";
        menuAvatar.hidden = !signedIn;
      }
    }
    var headerMenu = document.getElementById("account-menu");
    if (headerMenu) headerMenu.hidden = isSignedOut;
    var publicNav = document.getElementById("public-nav");
    var adminNav = document.getElementById("admin-nav");
    var view = document.body.dataset.appView || "landing";
    var page = document.body.dataset.accountPage || "";
    var isAdminPage = isAdmin && /^(admin|admin-users|admin-usage)$/.test(page);
    if (publicNav) publicNav.hidden = view !== "landing" || isAdmin;
    if (adminNav) adminNav.hidden = !isAdminPage;
    if (headerMenu) headerMenu.hidden = isSignedOut || (view === "account" && /^(login|register|admin-login)$/.test(page));
  }

  function isSignedIn() {
    return !!currentUser && !currentUser.is_guest && currentUser.role !== "GUEST";
  }

  function requireSignIn(action) {
    if (isSignedIn()) return true;
    pendingPostLoginAction = action === "upload" ? "upload" : null;
    var modal = document.getElementById("auth-required-modal");
    if (modal && window.bootstrap) bootstrap.Modal.getOrCreateInstance(modal).show();
    else window.location.hash = "#/login";
    return false;
  }

  function mount() {
    ensureRoot();
    updateAccountActions();
    var authModal = document.getElementById("auth-required-modal");
    if (authModal && !authModal.dataset.navigationBound) {
      authModal.dataset.navigationBound = "true";
      authModal.querySelectorAll("[data-auth-route]").forEach(function (link) {
        link.addEventListener("click", function (event) {
          event.preventDefault();
          var destination = link.getAttribute("href");
          var instance = window.bootstrap && window.bootstrap.Modal.getInstance(authModal);
          var navigate = function () {
            authModal.removeEventListener("hidden.bs.modal", navigate);
            window.location.hash = destination;
          };
          if (instance) {
            authModal.addEventListener("hidden.bs.modal", navigate, { once: true });
            instance.hide();
          } else {
            navigate();
          }
        });
      });
    }
    var logoutButton = document.getElementById("header-logout");
    bindSignOut(logoutButton, "#/");
    bindSignOut(document.getElementById("header-guest-logout"), "#/");
    bindSignOut(document.getElementById("mobile-logout"), "#/");
    bindSignOut(document.getElementById("mobile-guest-logout"), "#/");
    var adminLogout = document.getElementById("header-admin-logout");
    if (adminLogout && !adminLogout.dataset.bound) {
      adminLogout.dataset.bound = "true";
      adminLogout.addEventListener("click", function () {
        window.App.api.post("/api/auth/logout", {}).catch(function () {}).finally(function () {
          saveToken(null);
          currentUser = null;
          updateAccountActions();
          window.location.hash = "#/";
        });
      });
    }
  }

  function startGuestSession() {
    return window.App.api.post("/api/auth/guest", {}).then(function (result) {
      saveToken(result.token);
      currentUser = result.user;
      updateAccountActions();
      return true;
    });
  }

  function initialize() {
    if (!token()) {
      currentUser = null;
      updateAccountActions();
      return startGuestSession().catch(function () { return false; });
    }
    return window.App.api.get("/api/auth/me").then(function (result) {
      currentUser = result.user;
      updateAccountActions();
      return true;
    }).catch(function () {
      saveToken(null);
      currentUser = null;
      updateAccountActions();
      return startGuestSession().catch(function () { return false; });
    });
  }

  function retireGuestSession() {
    if (!currentUser || !currentUser.is_guest) return Promise.resolve();
    return window.App.api.post("/api/auth/logout", {}).catch(function () {});
  }

  function pageShell(title, subtitle, content) {
    return '<div class="account-shell">' +
      '<div class="dash-header"><div><h1>' + title + '</h1><p>' + subtitle + '</p></div>' +
      '<div><a class="btn btn-outline-secondary" href="#/">Home</a></div></div>' + content + "</div>";
  }

  function authShell(title, content) {
    return '<div class="auth-page-shell"><div class="card account-card auth-card"><div class="card-body p-4 p-md-5">' +
      '<a href="#/" class="brand auth-brand" aria-label="AI CSV Analyzer home"><span class="brand-mark"><i class="bi bi-graph-up-arrow"></i></span><span class="brand-text">AI CSV <strong>Analyzer</strong></span></a>' +
      '<h1>' + title + '</h1>' + content + '<a class="auth-back" href="#/"><i class="bi bi-arrow-left me-1"></i>Back to Home</a></div></div></div>';
  }

  function bindLogout() {
    var button = document.getElementById("account-logout");
    if (!button || button.dataset.bound) return;
    button.dataset.bound = "true";
    bindSignOut(button, "#/login");
  }

  function bindSignOut(button, destination) {
    if (!button || button.dataset.bound) return;
    button.dataset.bound = "true";
    button.addEventListener("click", function () {
      if (currentUser && currentUser.is_guest && !window.confirm("Guest data will be deleted when you sign out. Continue?")) return;
      button.disabled = true;
      window.App.api.post("/api/auth/logout", {}).catch(function () {}).finally(function () {
        clearClientAccountState();
        window.App.toast("You've been signed out", "success");
        window.location.hash = destination;
        window.App.route();
      });
    });
  }

  function clearClientAccountState() {
    saveToken(null);
    currentUser = null;
    var appState = window.App.state;
    if (appState) {
      Object.keys(appState.chartInstances || {}).forEach(function (id) {
        try { window.App.charts.destroy(id); } catch (e) { /* chart may already be gone */ }
      });
      appState.currentDatasetId = null;
      appState.currentAnalysis = null;
      appState.currentDatasetMeta = null;
      appState.datasets = [];
      appState.currentSection = "overview";
    }
    try { window.localStorage.removeItem("acs_last_dataset_id"); } catch (e) { /* storage may be unavailable */ }
    if (window.App.chat && window.App.chat.resetForNewDataset) window.App.chat.resetForNewDataset(null);
    cleaningJob = null;
    cleaningDatasetId = null;
    cleaningReport = null;
    cleaningFilename = "";
    cleaningPreviewOperations = null;
    cleaningInProgress = false;
    document.body.classList.remove("drawer-open", "sidebar-open");
    document.body.style.overflow = "";
    var drawer = document.getElementById("mobile-drawer");
    if (drawer) drawer.setAttribute("aria-hidden", "true");
    var navToggle = document.getElementById("nav-toggle");
    if (navToggle) navToggle.setAttribute("aria-expanded", "false");
    updateAccountActions();
  }

  function bindPasswordToggle() {
    document.querySelectorAll("[data-password-toggle]").forEach(function (button) {
      button.addEventListener("click", function () {
        var input = document.getElementById(button.getAttribute("data-password-toggle"));
        if (!input) return;
        input.type = input.type === "password" ? "text" : "password";
        button.innerHTML = '<i class="bi bi-' + (input.type === "password" ? "eye" : "eye-slash") + '"></i>';
        var confirmField = input.id.indexOf("confirm") >= 0;
        button.setAttribute("aria-label", (input.type === "password" ? "Show " : "Hide ") + (confirmField ? "confirm password" : "password"));
      });
    });
  }

  function renderLogin(isAdmin) {
    var title = isAdmin ? "Administrator Sign In" : "Welcome Back";
    var caption = isAdmin ? "Use your administrator account to manage users." : "Sign in to your private analysis workspace.";
    var path = isAdmin ? "/api/auth/admin/login" : "/api/auth/login";
    document.getElementById("account-content").innerHTML = authShell(title,
      '<p class="auth-caption">' + caption + '</p>' +
      '<form id="account-login-form"><div class="mb-3"><label class="form-label" for="login-identifier">Email or username</label><input class="form-control" id="login-identifier" autocomplete="username" required></div>' +
      '<div class="mb-3"><label class="form-label" for="login-password">Password</label><div class="input-group"><input class="form-control" id="login-password" type="password" autocomplete="current-password" required><button class="btn btn-outline-secondary" type="button" data-password-toggle="login-password" aria-label="Show password"><i class="bi bi-eye"></i></button></div></div>' +
      '<div class="small text-danger mb-3" id="login-error" role="alert"></div><button class="btn btn-primary w-100" id="login-submit" type="submit">Sign In</button></form>' +
      (!isAdmin ? '<p class="text-center mt-4 mb-0">Don\'t have an account? <a href="#/register">Create Account</a></p>' : ""));
    bindLogout();
    bindPasswordToggle();
    document.getElementById("account-login-form").addEventListener("submit", function (event) {
      event.preventDefault();
      var submit = document.getElementById("login-submit");
      var message = document.getElementById("login-error");
      submit.disabled = true;
      submit.textContent = "Signing in…";
      window.App.api.post(path, {
        identifier: document.getElementById("login-identifier").value.trim(),
        password: document.getElementById("login-password").value
      }).then(function (result) {
        return retireGuestSession().then(function () {
          saveToken(result.token);
          currentUser = result.user;
          updateAccountActions();
          window.App.toast("Login successful.", "success");
          if (isAdmin) {
            window.location.hash = pendingAdminReturn || "#/admin";
            pendingAdminReturn = "#/admin";
            window.App.route();
          } else {
            var resumeUpload = pendingPostLoginAction === "upload";
            pendingPostLoginAction = null;
            window.App.datasets.refresh().then(function (items) {
              if (items.length) {
                window.App.dashboard.load(items[0].id).then(function () {
                  window.location.hash = resumeUpload ? "#/" : "#dashboard/overview";
                  window.App.route();
                  if (resumeUpload) window.setTimeout(function () {
                    var picker = document.getElementById("file-input");
                    if (picker) picker.click();
                  }, 0);
                });
              } else {
                window.location.hash = "#/";
                window.App.route();
                if (resumeUpload) window.setTimeout(function () {
                  var picker = document.getElementById("file-input");
                  if (picker) picker.click();
                }, 0);
              }
            }).catch(function (error) { window.App.toast(error.message, "error"); });
          }
        });
      }).catch(function (error) {
        message.textContent = error.message || "Sign in failed.";
      }).finally(function () {
        submit.disabled = false;
        submit.textContent = isAdmin ? "Admin Login" : "Sign In";
      });
    });
  }

  function renderRegister() {
    var accountContent = document.getElementById("account-content");
    accountContent.innerHTML = '<div class="register-page-shell"><aside class="register-promo" aria-label="AI CSV Analyzer benefits">' +
      '<a href="#/" class="brand register-promo-brand" aria-label="AI CSV Analyzer home"><span class="brand-mark"><i class="bi bi-graph-up-arrow"></i></span><span class="brand-text">AI CSV <strong>Analyzer</strong></span></a>' +
      '<div class="register-promo-copy"><span class="register-eyebrow"><i class="bi bi-stars"></i> YOUR DATA WORKSPACE</span><h1>Upload. Clean. Analyze.</h1><p>Make every CSV easier to understand and put to work.</p>' +
      '<ul><li><i class="bi bi-upload"></i><span>Bring your data together in one place.</span></li><li><i class="bi bi-stars"></i><span>Find clear patterns and useful insights.</span></li><li><i class="bi bi-shield-check"></i><span>Keep your workspace tied to your account.</span></li></ul></div></aside>' +
      '<section class="card account-card auth-card register-card"><div class="card-body"><a href="#/" class="brand auth-brand register-mobile-brand" aria-label="AI CSV Analyzer home"><span class="brand-mark"><i class="bi bi-graph-up-arrow"></i></span><span class="brand-text">AI CSV <strong>Analyzer</strong></span></a>' +
      '<h1>Create your account</h1><p class="auth-caption">Your datasets and analysis history, together.</p>' +
      '<form id="register-form" novalidate>' +
      '<div class="register-field mb-3"><label class="form-label" for="register-name">Full name</label><div class="input-group"><span class="input-group-text"><i class="bi bi-person"></i></span><input class="form-control" id="register-name" type="text" autocomplete="name" required maxlength="255" aria-describedby="register-name-error"></div><div class="invalid-feedback" id="register-name-error"></div></div>' +
      '<div class="register-field mb-3"><label class="form-label" for="register-username">Username</label><div class="input-group"><span class="input-group-text"><i class="bi bi-at"></i></span><input class="form-control" id="register-username" type="text" required minlength="3" maxlength="80" autocomplete="username" aria-describedby="register-username-error"></div><div class="invalid-feedback" id="register-username-error"></div></div>' +
      '<div class="register-field mb-3"><label class="form-label" for="register-email">Email</label><div class="input-group"><span class="input-group-text"><i class="bi bi-envelope"></i></span><input class="form-control" id="register-email" type="email" required autocomplete="email" aria-describedby="register-email-error"></div><div class="invalid-feedback" id="register-email-error"></div></div>' +
      '<div class="register-field mb-3"><label class="form-label" for="register-password">Password</label><div class="input-group"><span class="input-group-text"><i class="bi bi-lock"></i></span><input class="form-control" id="register-password" type="password" required minlength="8" autocomplete="new-password" aria-describedby="register-password-error register-strength-text"><button class="btn btn-outline-secondary" type="button" data-password-toggle="register-password" aria-label="Show password"><i class="bi bi-eye"></i></button></div><div class="invalid-feedback" id="register-password-error"></div><div class="register-strength mt-2" aria-live="polite"><div class="register-strength-track"><span id="register-strength-bar"></span></div><span id="register-strength-text" class="small text-muted">Password strength: not entered</span></div>' +
      '<ul class="register-checklist" id="register-password-checklist"><li data-check="length"><i class="bi bi-circle"></i>8 characters required · 12+ recommended</li><li data-check="case"><i class="bi bi-circle"></i>Upper and lower case</li><li data-check="number"><i class="bi bi-circle"></i>At least one number</li><li data-check="symbol"><i class="bi bi-circle"></i>At least one symbol</li></ul></div>' +
      '<div class="register-field mb-3"><label class="form-label" for="register-confirm">Confirm password</label><div class="input-group"><span class="input-group-text"><i class="bi bi-lock-fill"></i></span><input class="form-control" id="register-confirm" type="password" required minlength="8" autocomplete="new-password" aria-describedby="register-confirm-error register-match-status"><button class="btn btn-outline-secondary" type="button" data-password-toggle="register-confirm" aria-label="Show confirm password"><i class="bi bi-eye"></i></button></div><div class="invalid-feedback" id="register-confirm-error"></div><div id="register-match-status" class="small text-muted mt-1" aria-live="polite">Enter your password again to confirm.</div></div>' +
      '<div class="form-check register-terms mb-3"><input class="form-check-input" id="register-terms" type="checkbox" required aria-describedby="register-terms-error"><label class="form-check-label" for="register-terms">I agree to the Terms and Privacy Policy.</label><div class="invalid-feedback" id="register-terms-error"></div></div>' +
      '<div class="small text-danger mb-3" id="register-error" role="alert" aria-live="assertive"></div><button class="btn btn-primary w-100 register-submit" id="register-submit" type="submit"><span class="register-submit-label">Create account</span><span class="spinner-border spinner-border-sm ms-2" aria-hidden="true" hidden></span></button></form>' +
      '<p class="text-center mt-4 mb-0">Already have an account? <a href="#/login">Sign in</a></p><a class="auth-back" href="#/"><i class="bi bi-arrow-left me-1"></i>Back to Home</a></div></section></div>';
    bindLogout();
    bindPasswordToggle();
    var form = document.getElementById("register-form");
    var fieldIds = ["register-name", "register-username", "register-email", "register-password", "register-confirm"];
    var messages = {
      "register-name": "Enter your full name.",
      "register-username": "Use 3–80 letters, numbers, dots, underscores or hyphens.",
      "register-email": "Enter a valid email address.",
      "register-password": "Use at least 8 characters.",
      "register-confirm": "Passwords do not match."
    };
    function validateField(id) {
      var input = document.getElementById(id);
      var value = input.value.trim();
      var message = "";
      if (!value) message = id === "register-confirm" ? "Confirm your password." : (id === "register-password" ? "Enter a password." : messages[id]);
      else if (id === "register-username" && !/^[A-Za-z0-9_.-]{3,80}$/.test(value)) message = messages[id];
      else if (id === "register-email" && !/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(value)) message = messages[id];
      else if (id === "register-password" && input.value.length < 8) message = messages[id];
      else if (id === "register-confirm" && input.value !== document.getElementById("register-password").value) message = messages[id];
      input.classList.toggle("is-invalid", !!message);
      input.classList.toggle("is-valid", !message && !!value);
      document.getElementById(id + "-error").textContent = message;
      return !message;
    }
    function updatePasswordGuidance() {
      var value = document.getElementById("register-password").value;
      var checks = { length: value.length >= 8, case: /[a-z]/.test(value) && /[A-Z]/.test(value), number: /\d/.test(value), symbol: /[^A-Za-z0-9]/.test(value) };
      var score = Object.keys(checks).filter(function (key) { return checks[key]; }).length + (value.length >= 12 ? 1 : 0);
      var level = value.length < 8 || score <= 2 ? "Weak" : (score >= 5 ? "Strong" : "Fair");
      var bar = document.getElementById("register-strength-bar");
      bar.className = "strength-" + level.toLowerCase();
      bar.style.width = value ? (level === "Weak" ? "33%" : (level === "Fair" ? "66%" : "100%")) : "0";
      document.getElementById("register-strength-text").textContent = "Password strength: " + (value ? level.toLowerCase() : "not entered");
      document.querySelectorAll("#register-password-checklist [data-check]").forEach(function (item) {
        var passed = checks[item.getAttribute("data-check")];
        item.classList.toggle("is-met", passed);
        item.querySelector("i").className = "bi " + (passed ? "bi-check-circle-fill" : "bi-circle");
      });
      var confirm = document.getElementById("register-confirm").value;
      var status = document.getElementById("register-match-status");
      var matches = !!confirm && confirm === value;
      status.textContent = !confirm ? "Enter your password again to confirm." : (matches ? "Passwords match." : "Passwords do not match yet.");
      status.className = "small mt-1 " + (matches ? "text-success" : (confirm ? "text-danger" : "text-muted"));
    }
    fieldIds.forEach(function (id) {
      var field = document.getElementById(id);
      field.addEventListener("blur", function () { validateField(id); });
      field.addEventListener("input", function () {
        if (field.classList.contains("is-invalid") || field.classList.contains("is-valid")) validateField(id);
        if (id === "register-password" || id === "register-confirm") updatePasswordGuidance();
      });
    });
    updatePasswordGuidance();
    document.getElementById("register-form").addEventListener("submit", function (event) {
      event.preventDefault();
      var error = document.getElementById("register-error");
      error.textContent = "";
      var firstInvalid = null;
      fieldIds.forEach(function (id) {
        if (!validateField(id) && !firstInvalid) firstInvalid = document.getElementById(id);
      });
      var terms = document.getElementById("register-terms");
      var termsError = document.getElementById("register-terms-error");
      terms.classList.toggle("is-invalid", !terms.checked);
      termsError.textContent = terms.checked ? "" : "Please agree before creating your account.";
      if (!terms.checked && !firstInvalid) firstInvalid = terms;
      if (firstInvalid) {
        firstInvalid.focus();
        return;
      }
      var submit = document.getElementById("register-submit");
      var spinner = submit.querySelector(".spinner-border");
      submit.querySelector(".register-submit-label").textContent = "Creating account…";
      spinner.hidden = false;
      submit.disabled = true;
      var password = document.getElementById("register-password").value;
      var confirm = document.getElementById("register-confirm").value;
      window.App.api.post("/api/auth/register", {
        full_name: document.getElementById("register-name").value.trim(),
        username: document.getElementById("register-username").value.trim(),
        email: document.getElementById("register-email").value.trim(),
        password: password,
        confirm_password: confirm
      }).then(function (result) {
        return retireGuestSession().then(function () {
          saveToken(result.token);
          currentUser = result.user;
          updateAccountActions();
          window.App.toast("Account created successfully.", "success");
          window.location.hash = "#/";
          if (pendingPostLoginAction === "upload") {
            pendingPostLoginAction = null;
            window.setTimeout(function () {
              var picker = document.getElementById("file-input");
              if (picker) picker.click();
            }, 0);
          }
        });
      }).catch(function (err) {
        var message = err.message || "Registration failed. Please review your details and try again.";
        error.textContent = message;
        if (/email/i.test(message)) document.getElementById("register-email").focus();
        else if (/username/i.test(message)) document.getElementById("register-username").focus();
      }).finally(function () {
        submit.disabled = false;
        spinner.hidden = true;
        submit.querySelector(".register-submit-label").textContent = "Create account";
      });
    });
  }

  function renderProfile() {
    if (!currentUser || currentUser.is_guest) {
      document.getElementById("account-content").innerHTML = pageShell("Create a free account", "Save datasets and analysis history to a personal account.",
        '<div class="card account-card profile-guest-card"><div class="card-body"><span class="profile-guest-icon"><i class="bi bi-person-circle"></i></span><h2 class="h4">Your account is ready when you are</h2><p class="mb-3">This temporary guest session has no personal profile. Create an account or sign in to view account details.</p><div class="d-flex flex-wrap gap-2"><a class="btn btn-primary" href="#/register">Create a free account</a><a class="btn btn-outline-secondary" href="#/login">Sign in</a><button class="btn btn-outline-secondary" id="account-logout" type="button"><i class="bi bi-box-arrow-right me-1" aria-hidden="true"></i>Sign out</button></div></div></div>');
      bindLogout();
      return;
    }
    var content = document.getElementById("account-content");
    content.innerHTML = pageShell("Your profile", "Your account details and workspace activity.",
      '<div class="profile-skeleton" role="status" aria-label="Loading profile"><div class="card account-card"><div class="card-body"><div class="profile-skeleton-head"><span class="profile-skeleton-avatar"></span><div><span class="profile-skeleton-line wide"></span><span class="profile-skeleton-line"></span></div></div><div class="profile-skeleton-grid"><span></span><span></span><span></span><span></span></div></div></div><span class="visually-hidden">Loading your profile…</span></div>');
    window.App.api.get("/api/auth/profile").then(function (result) {
      var profile = result.profile;
      currentUser = profile;
      var fullName = profile.full_name || "Account holder";
      var initials = profileInitials(fullName);
      var avatarColor = profileAvatarColor(fullName);
      var memberSince = profile.created_at ? '<span class="profile-member-since"><i class="bi bi-calendar3 me-1"></i>Member since ' + esc(new Date(profile.created_at).toLocaleDateString(undefined, { year: "numeric", month: "long" })) + '</span>' : "";
      var role = String(profile.role || "USER").toUpperCase();
      var roleLabel = role === "ADMIN" ? "Administrator" : "Member";
      content.innerHTML = pageShell("Your profile", "Your account details and workspace activity.",
        '<div class="profile-layout"><section class="card account-card profile-identity-card"><div class="card-body"><div class="profile-identity-main"><div class="profile-avatar" style="--profile-avatar-bg:' + avatarColor + '" aria-hidden="true">' + esc(initials) + '</div><div class="profile-identity-copy"><h2>' + esc(fullName) + '</h2><p class="profile-username">@' + esc(profile.username || "") + '</p><p class="profile-email"><i class="bi bi-envelope me-1" aria-hidden="true"></i>' + esc(profile.email || "") + '</p><span class="badge profile-role-badge">' + esc(roleLabel) + '</span>' + memberSince + '</div></div></div></section>' +
        '<section class="profile-stats" aria-label="Account usage">' +
        profileStat("bi-cloud-arrow-up", "Datasets uploaded", profile.datasets_uploaded) +
        profileStat("bi-graph-up-arrow", "Analyses performed", profile.analyses_performed) +
        profileStat("bi-stars", "Data Cleaner jobs", profile.csv_cleaning_operations) + '</section>' +
        '<section class="card account-card profile-details-card"><div class="card-header"><h2 class="h5 mb-0">Account details</h2></div><div class="card-body"><dl class="profile-details-list">' +
        profileDetail("Full name", profile.full_name) + profileDetail("Username", profile.username ? "@" + profile.username : "") +
        profileDetail("Email", profile.email) + profileDetail("Role", roleLabel) + '</dl></div></section>' +
        '<section class="card account-card profile-actions-card"><div class="card-body"><div><h2 class="h5 mb-1">Quick actions</h2><p class="text-muted mb-0">Pick up where you left off.</p></div><div class="profile-action-buttons"><a class="btn btn-outline-secondary" href="#dashboard/overview"><i class="bi bi-speedometer2 me-2" aria-hidden="true"></i>Go to dashboard</a><button class="btn btn-outline-primary" id="profile-upload-csv" type="button"><i class="bi bi-upload me-2" aria-hidden="true"></i>Upload a CSV</button><button class="btn btn-primary profile-signout-button" id="account-logout" type="button"><i class="bi bi-box-arrow-right me-2" aria-hidden="true"></i>Sign out</button></div></div></section></div>');
      bindLogout();
      var uploadButton = document.getElementById("profile-upload-csv");
      if (uploadButton) uploadButton.addEventListener("click", function () {
        window.location.hash = "#/";
        var picker = document.getElementById("file-input");
        if (picker) picker.click();
      });
    }).catch(function (error) {
      content.innerHTML = pageShell("Your profile", "Your account details and workspace activity.",
        '<div class="card account-card profile-error-card"><div class="card-body"><span class="profile-error-icon"><i class="bi bi-exclamation-circle"></i></span><h2 class="h5">We couldn’t load your profile</h2><p class="text-muted">Please check your connection and try again.</p><button type="button" class="btn btn-primary" id="profile-retry">Try again</button></div></div>');
      var retry = document.getElementById("profile-retry");
      if (retry) retry.addEventListener("click", renderProfile);
      if (error && error.status === 401) window.App.toast(error.message || "Your session has expired. Please sign in again.", "warning");
    });
  }

  function profileInitials(name) {
    var parts = String(name || "").trim().split(/\s+/).filter(Boolean);
    return parts.length > 1 ? (parts[0].charAt(0) + parts[parts.length - 1].charAt(0)).toUpperCase() : (parts[0] || "A").slice(0, 2).toUpperCase();
  }

  function profileAvatarColor(name) {
    var palette = ["#755600", "#145b55", "#4a438a", "#87402d", "#245b84", "#73506e"];
    var hash = 0;
    String(name || "").split("").forEach(function (character) { hash = (hash * 31 + character.charCodeAt(0)) >>> 0; });
    return palette[hash % palette.length];
  }

  function profileStat(icon, label, value) {
    return '<article class="card account-stat-card profile-stat-card"><div class="card-body"><span class="profile-stat-icon"><i class="bi ' + icon + '" aria-hidden="true"></i></span><div><span class="profile-stat-label">' + esc(label) + '</span><strong>' + esc(value == null ? 0 : value) + '</strong></div></div></article>';
  }

  function profileDetail(label, value) {
    return '<div class="profile-detail"><dt>' + esc(label) + '</dt><dd>' + (value == null || value === "" ? '<span class="text-muted">Not provided</span>' : esc(value)) + '</dd></div>';
  }

  function renderAdmin(section) {
    if (currentUser && !currentUser.is_guest && currentUser.role !== "ADMIN") {
      document.getElementById("account-content").innerHTML = pageShell("Access denied", "This page is available to administrator accounts only.", '<a class="btn btn-outline-primary" href="#/">Return home</a>');
      return;
    }
    if (!token() || !currentUser || currentUser.is_guest || currentUser.role !== "ADMIN") {
      pendingAdminReturn = "#/admin";
      if (window.location.hash !== "#/admin/login") window.location.hash = "#/admin/login";
      return;
    }
    document.getElementById("account-content").innerHTML = pageShell("Admin dashboard", "Manage accounts and review live application usage.",
      '<div class="row g-3 mb-4" id="admin-stats"><div class="col-12"><div class="card"><div class="card-body">Loading statistics…</div></div></div></div>' +
      '<section class="card mb-4" id="admin-ai-config"><div class="card-header d-flex flex-wrap gap-2 justify-content-between align-items-center"><strong>AI Configuration</strong><span class="badge text-bg-secondary" id="admin-ai-status">Checking status…</span></div>' +
      '<div class="card-body"><p class="text-muted">Manage the server AI connection. The key is stored on the server and shown only in masked form.</p>' +
      '<label class="form-label" for="admin-ai-key">Groq API key</label><div class="input-group mb-2"><input type="password" class="form-control" id="admin-ai-key" autocomplete="new-password" placeholder="Enter a key to save or replace"><button class="btn btn-outline-secondary" id="admin-ai-toggle" type="button" aria-label="Show or hide key"><i class="bi bi-eye"></i></button></div>' +
      '<div id="admin-ai-saved-key" class="small text-muted mb-3"></div><div class="d-flex flex-wrap gap-2 mb-3"><button class="btn btn-outline-primary" id="admin-ai-test" type="button"><i class="bi bi-plug me-1"></i>Test connection</button><button class="btn btn-primary" id="admin-ai-save" type="button"><i class="bi bi-check-lg me-1"></i>Save</button><button class="btn btn-primary" id="admin-ai-replace" type="button" hidden><i class="bi bi-arrow-repeat me-1"></i>Replace</button><button class="btn btn-outline-danger" id="admin-ai-remove" type="button" hidden>Remove</button></div><div id="admin-ai-message" class="small" role="status" aria-live="polite"></div></div></section>' +
      '<div class="card" id="admin-users-card"><div class="card-header d-flex flex-wrap gap-2 justify-content-between align-items-center"><strong>User management</strong>' +
      '<div class="d-flex flex-wrap gap-2"><input class="form-control form-control-sm" id="admin-search" placeholder="Search name, username or email">' +
      '<select class="form-select form-select-sm" id="admin-role"><option value="">All roles</option><option>USER</option><option>ADMIN</option></select>' +
      '<select class="form-select form-select-sm" id="admin-status"><option value="">All statuses</option><option>ACTIVE</option><option>DISABLED</option></select></div></div>' +
      '<div class="card-body border-bottom"><h2 class="h6 mb-3">Admin Accounts <span class="badge text-bg-primary" id="admin-count">0</span></h2><div class="table-responsive"><table class="table table-hover align-middle mb-0"><thead><tr><th>#</th><th>Name</th><th>Username</th><th>Email</th><th>Role</th><th>Registered</th><th>Status</th><th>Usage</th><th>Actions</th></tr></thead><tbody id="admin-users"><tr><td colspan="9">Loading users…</td></tr></tbody></table></div></div>' +
      '<div class="card-body"><h2 class="h6 mb-3">Regular Users <span class="badge text-bg-secondary" id="regular-count">0</span></h2><div class="table-responsive"><table class="table table-hover align-middle mb-0"><thead><tr><th>#</th><th>Name</th><th>Username</th><th>Email</th><th>Role</th><th>Registered</th><th>Status</th><th>Usage</th><th>Actions</th></tr></thead><tbody id="regular-users"><tr><td colspan="9">Loading users…</td></tr></tbody></table></div></div></div>' +
      '<div class="card mt-3"><div class="card-header">User details and recent activity</div><div class="card-body" id="admin-user-details">Choose View on a user to inspect their activity.</div></div>');
    bindLogout();
    document.getElementById("admin-search").value = adminSearch;
    document.getElementById("admin-role").value = adminRole;
    document.getElementById("admin-status").value = adminStatus;
    document.getElementById("admin-search").addEventListener("input", debounceAdminFilter);
    document.getElementById("admin-role").addEventListener("change", function () { adminRole = this.value; loadAdminUsers(); });
    document.getElementById("admin-status").addEventListener("change", function () { adminStatus = this.value; loadAdminUsers(); });
    if (window.App.settings) window.App.settings.initAdminAiConfigUI();
    loadAdminStats();
    loadAdminUsers();
    if (section === "users" || section === "usage") {
      window.requestAnimationFrame(function () {
        var target = document.getElementById(section === "users" ? "admin-users-card" : "admin-stats");
        if (target) target.scrollIntoView({ behavior: "smooth", block: "start" });
      });
    }
  }

  function loadAdminStats() {
    if (!document.getElementById("admin-stats")) return;
    window.App.api.get("/api/admin/dashboard").then(function (result) {
      var labels = {
        total_users: "Registered users", total_active_users: "Active users",
        total_disabled_users: "Disabled users",
        total_datasets_uploaded: "Datasets uploaded", total_analyses_performed: "Analyses performed",
        total_csv_files_cleaned: "Cleaned CSV files", total_admin_accounts: "Admin accounts"
      };
      var stats = document.getElementById("admin-stats");
      if (!stats) return;
      stats.innerHTML = Object.keys(labels).map(function (key) {
        return '<div class="col-sm-6 col-xl-4"><div class="card account-stat-card"><div class="card-body"><div class="text-muted small">' +
          labels[key] + '</div><div class="display-6 fw-semibold">' + esc(result.data[key]) + "</div></div></div></div>";
      }).join("");
    }).catch(function (error) { window.App.toast(error.message, "error"); });
  }

  var adminFilterTimer;
  function debounceAdminFilter() {
    window.clearTimeout(adminFilterTimer);
    adminFilterTimer = window.setTimeout(function () {
      adminSearch = document.getElementById("admin-search").value.trim();
      loadAdminUsers();
    }, 250);
  }

  function loadAdminUsers() {
    var body = document.getElementById("admin-users");
    var regularBody = document.getElementById("regular-users");
    if (!body || !regularBody) return;
    window.App.api.get("/api/admin/users", { query: { search: adminSearch, role: adminRole || undefined, status: adminStatus || undefined } })
      .then(function (result) {
        var admins = result.data.filter(function (user) { return user.role === "ADMIN"; });
        var regulars = result.data.filter(function (user) { return user.role !== "ADMIN"; });
        document.getElementById("admin-count").textContent = admins.length;
        document.getElementById("regular-count").textContent = regulars.length;
        function renderRows(users) { return users.map(function (user, index) {
          var self = currentUser && Number(user.id) === Number(currentUser.id);
          var protectAdmin = user.is_last_active_admin;
          var disableBlocked = user.status === "ACTIVE" && (self || protectAdmin);
          var blockedTitle = self ? "You cannot disable your own account" + (protectAdmin ? ". This is the last active administrator." : "") : "The last active administrator cannot be disabled, deleted, or demoted";
          return '<tr><td title="Database ID: ' + esc(user.id) + '">' + (index + 1) + "</td><td>" + esc(user.full_name) + "</td><td>" + esc(user.username) + "</td><td>" + esc(user.email) +
            '</td><td><span class="badge ' + (user.role === "ADMIN" ? "text-bg-primary" : "text-bg-secondary") + '">' + (user.role === "ADMIN" ? "ADMIN" : "USER") + "</span></td><td>" + esc(formatDate(user.created_at)) +
            '</td><td><span class="badge ' + (user.status === "ACTIVE" ? "text-bg-success" : "text-bg-secondary") + '">' + esc(user.status) +
            '</span></td><td>' + esc(user.datasets_uploaded || 0) + " datasets / " + esc(user.analyses_performed || 0) + " analyses / " + esc(user.csv_cleaning_operations || 0) + " cleaned files" +
            '</td><td class="text-nowrap"><button class="btn btn-sm btn-outline-primary me-1" data-user-view="' + user.id + '">View</button>' +
            (user.role === "ADMIN" ? '<button class="btn btn-sm btn-outline-secondary me-1" data-admin-edit="' + user.id + '">Edit</button>' : '') +
            '<span title="' + (disableBlocked ? blockedTitle : '') + '"><button class="btn btn-sm ' + (user.status === "ACTIVE" ? "btn-outline-danger" : "btn-outline-success") + '" data-user-toggle="' + user.id + '" data-status="' + esc(user.status) + '" ' + (disableBlocked ? 'disabled' : '') + '>' +
            (user.status === "ACTIVE" ? "Disable" : "Enable") + "</button></span>" +
            '<span title="' + (protectAdmin ? "The last active administrator cannot be deleted" : '') + '"><button class="btn btn-sm btn-outline-danger ms-1" data-user-delete="' + user.id + '" ' + (protectAdmin ? 'disabled' : '') + '>Delete</button></span></td></tr>';
        }).join("") || '<tr><td colspan="9" class="text-center text-muted py-4">No users found.</td></tr>'; }
        body.innerHTML = renderRows(admins);
        regularBody.innerHTML = renderRows(regulars);
        [body, regularBody].forEach(function (tableBody) { tableBody.querySelectorAll("[data-user-view]").forEach(function (button) {
          button.addEventListener("click", function () { showAdminUser(button.getAttribute("data-user-view")); });
        });
        tableBody.querySelectorAll("[data-admin-edit]").forEach(function (button) {
          button.addEventListener("click", function () { editAdminUser(button.getAttribute("data-admin-edit")); });
        });
        tableBody.querySelectorAll("[data-user-toggle]").forEach(function (button) {
          button.addEventListener("click", function () { toggleAdminUser(button.getAttribute("data-user-toggle"), button.getAttribute("data-status")); });
        });
        tableBody.querySelectorAll("[data-user-delete]").forEach(function (button) {
          button.addEventListener("click", function () { deleteAdminUser(button.getAttribute("data-user-delete")); });
        }); });
      }).catch(function (error) {
        body.innerHTML = '<tr><td colspan="9" class="text-danger">' + esc(error.message) + "</td></tr>";
        regularBody.innerHTML = '<tr><td colspan="9" class="text-danger">' + esc(error.message) + "</td></tr>";
      });
  }

  function showAdminUser(id) {
    window.App.api.get("/api/admin/users/" + encodeURIComponent(id)).then(function (result) {
      var user = result.data;
      var activities = (user.activity || []).map(function (activity) {
        return "<li><strong>" + esc(activity.type) + "</strong> — " + esc(activity.details) + ' <span class="text-muted">(' + esc(formatDate(activity.created_at)) + ")</span></li>";
      }).join("");
      document.getElementById("admin-user-details").innerHTML =
        "<p>Database ID: " + esc(user.id) + "</p>" +
        '<p><strong>' + esc(user.full_name) + "</strong> (" + esc(user.username) + ") · " + esc(user.email) + "</p>" +
        "<p>" + esc(user.datasets_uploaded) + " datasets · " + esc(user.analyses_performed) + " analyses · " + esc(user.csv_cleaning_operations) +
        " cleaning jobs · Last login: " + esc(formatDate(user.last_login_at)) + "</p>" +
        (activities ? "<ul>" + activities + "</ul>" : '<p class="text-muted mb-0">No activity recorded.</p>');
    }).catch(function (error) { window.App.toast(error.message, "error"); });
  }

  function editAdminUser(id) {
    window.App.api.get("/api/admin/users/" + encodeURIComponent(id)).then(function (result) {
      var user = result.data;
      var fullName = window.prompt("Full name:", user.full_name);
      if (fullName === null) return;
      fullName = fullName.trim();
      if (!fullName || fullName.length > 100) { window.App.toast("Name must be between 1 and 100 characters.", "error"); return; }
      return window.App.api.request("/api/admin/users/" + encodeURIComponent(id), {
        method: "PATCH", body: { full_name: fullName }
      });
    }).then(function (result) {
      if (result) {
        window.App.toast("User details updated.", "success");
        var row = document.querySelector('[data-admin-edit="' + id + '"]');
        if (row) row.closest("tr").children[1].textContent = result.data.full_name;
        loadAdminStats();
      }
    }).catch(function (error) { window.App.toast(error.message, "error"); });
  }

  function deleteAdminUser(id) {
    if (!window.confirm("Delete this account permanently?")) return;
    window.App.api.del("/api/admin/users/" + encodeURIComponent(id)).then(function () {
      window.App.toast("Account deleted.", "success");
      loadAdminUsers();
      loadAdminStats();
    }).catch(function (error) { window.App.toast(error.message, "error"); });
  }

  function toggleAdminUser(id, status) {
    var enabling = status !== "ACTIVE";
    if (!enabling && !window.confirm("Disable this account? The user will be signed out on their next request.")) return;
    window.App.api.post("/api/admin/users/" + encodeURIComponent(id) + (enabling ? "/enable" : "/disable"), {})
      .then(function () {
        window.App.toast(enabling ? "Account enabled." : "Account disabled.", "success");
        loadAdminUsers();
        loadAdminStats();
      }).catch(function (error) { window.App.toast(error.message, "error"); });
  }

  function renderCleaning() {
    cleaningPreviewOperations = null;
    var root = document.getElementById("cleaning-content");
    if (!root) return;
    var dataset = window.App.state.currentDatasetMeta;
    var selectedId = window.App.state.currentDatasetId;
    root.innerHTML = '<div class="dash-header cleaning-page-header"><div><h1>Clean CSV</h1><p>Automatically clean your uploaded CSV and download a separate cleaned file.</p></div>' +
      (selectedId ? '<div class="cleaning-current-dataset"><span class="text-muted small">Current Dataset</span><strong id="cleaning-dataset-name" class="cleaning-dataset-name" title="' + esc(dataset && dataset.original_filename || "") + '">' + esc(dataset && dataset.original_filename || "Loading selected dataset…") + '</strong></div>' : '') + '</div>' +
      '<div id="clean-workspace"></div>';
    if (!selectedId) {
      root.querySelector("#clean-workspace").innerHTML = '<div class="card cleaning-no-dataset"><div class="card-body py-5"><i class="bi bi-folder2-open empty-icon" aria-hidden="true"></i><p class="text-muted mb-0">No dataset selected. Please upload a CSV file using the existing Upload CSV option.</p></div></div>';
      return;
    }
    if (cleaningDatasetId !== selectedId) {
      cleaningDatasetId = selectedId;
      cleaningJob = null;
      cleaningReport = null;
      cleaningFilename = "";
      cleaningPreviewOperations = null;
      cleaningInProgress = false;
    }
    root.querySelector("#clean-workspace").innerHTML = '<div class="card"><div class="card-body text-muted"><span class="spinner-border spinner-border-sm me-2" aria-hidden="true"></span>Inspecting the selected dataset…</div></div>';
    window.App.api.post("/api/cleaning/datasets/" + encodeURIComponent(selectedId), {}).then(function (result) {
      if (window.App.state.currentDatasetId !== selectedId || cleaningDatasetId !== selectedId) return;
      var data = result.data;
      cleaningJob = data.job_id;
      cleaningFilename = data.original_filename;
      cleaningReport = data.quality_report;
      var name = root.querySelector("#cleaning-dataset-name");
      if (name) { name.textContent = cleaningFilename; name.title = cleaningFilename; }
      renderCleaningWorkspace();
      if (data.cleaned_result && data.cleaned_result.automatic_report) {
        renderCleaningSuccess(data.cleaned_result.cleaned_filename || (cleaningFilename.replace(/\.csv$/i, "") + "_cleaned.csv"));
      }
    }).catch(function (error) {
      if (window.App.state.currentDatasetId !== selectedId) return;
      root.querySelector("#clean-workspace").innerHTML = '<div class="alert alert-danger" role="alert">Could not load the selected CSV. Please try again. <button class="btn btn-sm btn-outline-danger ms-2" id="cleaning-retry">Retry</button></div>';
      root.querySelector("#cleaning-retry").addEventListener("click", renderCleaning);
    });
  }

  function renderCleaningWorkspace(previewRows) {
    var workspace = document.getElementById("clean-workspace");
    workspace.innerHTML = '<div class="card cleaning-auto-card"><div class="card-body"><button type="button" class="btn btn-primary" id="clean-auto-btn"><i class="bi bi-stars me-2"></i>Clean &amp; Generate CSV</button><div id="clean-auto-progress" class="mt-3" role="status" aria-live="polite" hidden></div><div id="clean-auto-results" class="mt-3"></div></div></div>';
    document.getElementById("clean-auto-btn").addEventListener("click", automaticCleaning);
    return;
    var report = cleaningReport || {};
    var headers = Object.keys(previewRows[0] || {});
    var columns = headers.map(function (column) { return '<option value="' + esc(column) + '">' + esc(column) + "</option>"; }).join("");
    var numericalColumns = Object.keys(report.possible_outliers || {}).map(function (column) {
      return '<option value="' + esc(column) + '">' + esc(column) + "</option>";
    }).join("");
    var missingOptions = Object.keys(report.missing_by_column || {}).filter(function (name) {
      return report.missing_by_column[name].missing_values > 0;
    }).map(function (column) { return '<option value="' + esc(column) + '">' + esc(column) + "</option>"; }).join("");
    var missingRows = Object.keys(report.missing_by_column || {}).map(function (column) {
      var item = report.missing_by_column[column];
      var inconsistent = report.possible_inconsistent_values && report.possible_inconsistent_values[column];
      var outlier = report.possible_outliers && report.possible_outliers[column];
      var status = item.missing_percentage >= 30 || outlier ? "Review" : (item.missing_values || inconsistent ? "Check" : "Good");
      return '<tr class="' + (item.missing_percentage >= 30 ? 'table-warning' : '') + '"><td>' + esc(column) + '</td><td>' + esc(report.data_types[column]) + '</td><td>' + esc(item.missing_values) + '</td><td>' + esc(item.missing_percentage) + '%</td><td>' + esc(item.unique_values == null ? "—" : item.unique_values) + '</td><td><span class="badge ' + (status === "Good" ? 'text-bg-success' : 'text-bg-warning') + '">' + status + '</span></td></tr>';
    }).join("");
    var outlierCount = Object.keys(report.possible_outliers || {}).reduce(function (sum, column) { return sum + (report.possible_outliers[column].count || 0); }, 0);
    var invalidCount = Object.keys(report.possible_invalid_values || {}).reduce(function (sum, column) { return sum + (report.possible_invalid_values[column].count || 0); }, 0);
    function cell(value) { return value == null || value === "" ? '<span class="text-muted">—</span>' : esc(value); }
    var qualityRows = '<div class="row g-3 mb-4 cleaning-summary">' +
      metricCard("Total Rows", report.total_rows) + metricCard("Total Columns", report.total_columns) +
      metricCard("Missing values", report.missing_values) + metricCard("Duplicate rows", report.duplicate_rows) + metricCard("Potential noisy values", Object.keys(report.possible_inconsistent_values || {}).length) + metricCard("Invalid values", invalidCount) + metricCard("Potential outliers", outlierCount) + "</div>" +
      '<div class="card mb-4"><div class="card-header"><strong>Data quality report</strong><span class="text-muted small ms-2">Columns with 30% or more missing values are highlighted.</span></div><div class="table-responsive"><table class="table table-sm mb-0"><thead><tr><th>Column Name</th><th>Data Type</th><th>Missing Values</th><th>Missing Percentage</th><th>Unique Values</th><th>Quality Status</th></tr></thead><tbody>' + missingRows + '</tbody></table></div></div>' +
      '<div class="card mb-4"><div class="card-header">Duplicate records <span class="text-muted small">(' + esc(report.duplicate_rows) + ' detected; removal requires confirmation)</span></div><div class="table-responsive cleaning-table-scroll"><table class="table table-sm mb-0"><thead><tr>' + headers.map(function (header) { return '<th>' + esc(header) + '</th>'; }).join('') + '</tr></thead><tbody>' +
      ((report.duplicate_preview || []).map(function (row) {
        return "<tr>" + Object.keys(row).map(function (key) { return "<td>" + cell(row[key]) + "</td>"; }).join("") + "</tr>";
      }).join("") || '<tr><td class="text-muted">No duplicate rows detected.</td></tr>') + "</tbody></table></div></div>" +
      '<div class="row g-3 mb-4"><div class="col-lg-4"><div class="card h-100"><div class="card-header">Noisy text detected</div><div class="card-body">' + renderObjectReport(report.possible_inconsistent_values) + '</div></div></div>' +
      '<div class="col-lg-4"><div class="card h-100"><div class="card-header">Potential invalid values</div><div class="card-body">' + renderObjectReport(report.possible_invalid_values) + '</div></div></div>' +
      '<div class="col-lg-4"><div class="card h-100"><div class="card-header">Possible numerical outliers</div><div class="card-body">' + renderObjectReport(report.possible_outliers) + "</div></div></div></div>";
    var controls = '<div class="mb-3"><h2 class="h4 mb-1">Cleaning operations</h2><p class="text-muted mb-0">Choose operations, review the before-and-after preview, then confirm.</p></div><div class="card"><div class="card-body"><form id="clean-options-form">' +
      '<div class="row g-3">' +
      '<div class="col-md-6"><div class="cleaning-operation"><h3 class="h6">A. Missing value handling</h3><label class="form-label" for="clean-fill-column">Fill missing values in one column</label><div class="d-flex gap-2"><select class="form-select" id="clean-fill-column"><option value="">Choose column</option>' + columns + '</select><select class="form-select" id="clean-fill-method"><option value="">No fill</option><option value="mean">Mean</option><option value="median">Median</option><option value="zero">Zero</option><option value="mode">Mode</option><option value="custom">Custom value / text</option></select></div><input class="form-control mt-2" id="clean-fill-value" placeholder="Custom value"><div class="form-check mt-3"><input class="form-check-input" type="checkbox" id="clean-drop-missing"><label class="form-check-label" for="clean-drop-missing">Remove rows with missing values in selected columns</label></div><select class="form-select mt-2" id="clean-missing-columns" multiple aria-label="Columns for missing-row removal">' + missingOptions + '</select><label class="form-label mt-3" for="clean-remove-columns">Remove selected columns</label><select class="form-select" id="clean-remove-columns" multiple aria-label="Columns to remove">' + columns + '</select></div></div>' +
      '<div class="col-md-6"><div class="cleaning-operation"><h3 class="h6">C. Noisy text</h3><div class="form-check"><input class="form-check-input" type="checkbox" id="clean-trim"><label class="form-check-label" for="clean-trim">Trim leading/trailing whitespace</label></div><div class="form-check"><input class="form-check-input" type="checkbox" id="clean-standardize"><label class="form-check-label" for="clean-standardize">Standardize capitalization (Title Case)</label></div><p class="form-text mb-0 mt-2">Use the replacement map to standardize specific values.</p></div></div>' +
      '<div class="col-md-6"><div class="cleaning-operation"><h3 class="h6">B. Duplicate removal</h3><div class="form-check"><input class="form-check-input" type="checkbox" id="clean-duplicates"><label class="form-check-label" for="clean-duplicates">Remove fully duplicated rows</label></div><div class="form-text">Duplicates are previewed above and removal is confirmed before applying.</div></div></div>' +
      '<div class="col-md-6"><label class="form-label" for="clean-outlier-columns">Outlier handling (review flags before removing/capping)</label><select class="form-select" id="clean-outlier-columns" multiple>' + numericalColumns + "</select><div class=\"d-flex gap-2 mt-2\"><select id=\"clean-outlier-method\" class=\"form-select\"><option value=\"iqr\">IQR</option><option value=\"zscore\">Z-score (3σ)</option></select><select id=\"clean-outlier-action\" class=\"form-select\"><option value=\"keep\">Keep</option><option value=\"remove\">Remove rows</option><option value=\"cap\">Cap values to bounds</option></select></div></div>" +
      '<div class="col-md-6"><div class="cleaning-operation"><h3 class="h6">E. Data type correction</h3><p class="form-text">Invalid conversion values are shown during preview.</p><div class="d-flex gap-2"><select id="clean-convert-column" class="form-select"><option value="">Choose column</option>' + columns + '</select><select id="clean-convert-type" class="form-select"><option value="">No conversion</option><option value="numeric">Numeric</option><option value="date">Date</option><option value="text">Text</option><option value="categorical">Categorical</option></select></div></div></div>' +
      '<div class="col-12"><label class="form-label" for="clean-replacements">Replace selected inconsistent values (JSON map)</label><textarea class="form-control" id="clean-replacements" rows="2" placeholder=\'{"City":{"new york":"New York"}}\'></textarea><div class="form-text">Use a column-to-value map. Invalid JSON will be rejected before preview.</div></div>' +
      "</div><div class=\"d-flex flex-wrap gap-2 mt-4\"><button class=\"btn btn-outline-primary\" type=\"button\" id=\"clean-preview-btn\">Preview Changes</button><button class=\"btn btn-primary\" type=\"button\" id=\"clean-apply-btn\" disabled>Apply Cleaning</button><button class=\"btn btn-outline-secondary\" type=\"reset\" id=\"clean-cancel-btn\">Reset</button><button class=\"btn btn-link\" type=\"button\" id=\"clean-preview-cancel-btn\">Cancel preview</button></div></form></div></div>" +
      '<div id="clean-preview-result" class="mt-4"></div><div id="clean-result-actions" class="mt-3"></div>';
    document.getElementById("clean-workspace").innerHTML =
      '<div class="card mb-4"><div class="card-body d-flex flex-wrap justify-content-between align-items-center gap-3"><div><h2 class="h5 mb-1">Automatic cleaning</h2><p class="text-muted mb-0">Uses the full selected CSV. The original stays unchanged; potential outliers are reported and preserved.</p></div><button type="button" class="btn btn-primary" id="clean-auto-btn"><i class="bi bi-stars me-1"></i>Clean &amp; Generate CSV</button></div><div id="clean-auto-progress" class="px-3 pb-3" hidden></div></div><div id="clean-auto-results" class="mb-4"></div>' + qualityRows +
      '<div class="card mb-4"><div class="card-header">Dataset preview <span class="text-muted small">First ' + previewRows.length + ' rows</span></div><div class="table-responsive cleaning-table-scroll"><table class="table table-sm mb-0"><thead><tr>' + headers.map(function (header) { return "<th>" + esc(header) + "</th>"; }).join("") +
      "</tr></thead><tbody>" + previewRows.map(function (row) { return "<tr>" + headers.map(function (header) { return "<td>" + cell(row[header]) + "</td>"; }).join("") + "</tr>"; }).join("") + "</tbody></table></div></div>" + controls;
    document.getElementById("clean-preview-btn").addEventListener("click", previewCleaning);
    document.getElementById("clean-apply-btn").addEventListener("click", applyCleaning);
    document.getElementById("clean-auto-btn").addEventListener("click", automaticCleaning);
    document.getElementById("clean-cancel-btn").addEventListener("click", function () {
      cleaningPreviewOperations = null;
      document.getElementById("clean-preview-result").innerHTML = "";
      document.getElementById("clean-result-actions").innerHTML = "";
      document.getElementById("clean-apply-btn").disabled = true;
    });
    document.getElementById("clean-preview-cancel-btn").addEventListener("click", function () {
      cleaningPreviewOperations = null;
      document.getElementById("clean-preview-result").innerHTML = "";
      document.getElementById("clean-result-actions").innerHTML = "";
      document.getElementById("clean-apply-btn").disabled = true;
    });
    var cleaningForm = document.getElementById("clean-options-form");
    function invalidateCleaningPreview() {
      if (!cleaningPreviewOperations) return;
      cleaningPreviewOperations = null;
      document.getElementById("clean-preview-result").innerHTML = "";
      document.getElementById("clean-apply-btn").disabled = true;
    }
    cleaningForm.addEventListener("input", invalidateCleaningPreview);
    cleaningForm.addEventListener("change", invalidateCleaningPreview);
    var fillColumn = document.getElementById("clean-fill-column");
    var fillMethod = document.getElementById("clean-fill-method");
    var fillValue = document.getElementById("clean-fill-value");
    function updateFillMethods() {
      var dtype = report.data_types[fillColumn.value] || "";
      var numeric = /^(u?int|float|number|decimal)/i.test(dtype);
      var methods = numeric ? [["", "No fill"], ["mean", "Mean"], ["median", "Median"], ["zero", "Zero"], ["mode", "Mode"], ["custom", "Custom value"]] : [["", "No fill"], ["mode", "Mode"], ["custom", "Custom text"], ["unknown", "Unknown"]];
      var previous = fillMethod.value;
      fillMethod.innerHTML = methods.map(function (method) { return '<option value="' + method[0] + '">' + method[1] + '</option>'; }).join("");
      fillMethod.value = methods.some(function (method) { return method[0] === previous; }) ? previous : "";
      fillValue.disabled = fillMethod.value !== "custom";
    }
    fillColumn.addEventListener("change", updateFillMethods);
    fillMethod.addEventListener("change", updateFillMethods);
    updateFillMethods();
  }

  function metricCard(label, value) {
    return '<div class="col-6 col-md-4 col-xl"><div class="card account-stat-card"><div class="card-body"><div class="text-muted small">' + esc(label) + '</div><div class="fs-3 fw-semibold">' + esc(value) + "</div></div></div></div>";
  }

  function renderObjectReport(data) {
    var keys = Object.keys(data || {});
    if (!keys.length) return '<p class="text-muted mb-0">No issues detected.</p>';
    return "<ul class=\"mb-0\">" + keys.map(function (key) {
      var item = data[key];
      var details = item.sample_values ? item.sample_values.join(", ") : JSON.stringify(item);
      return "<li><strong>" + esc(key) + "</strong>: " + esc(details) + "</li>";
    }).join("") + "</ul>";
  }

  function selectedValues(id) {
    var select = document.getElementById(id);
    return Array.prototype.map.call(select.selectedOptions, function (option) { return option.value; });
  }

  function buildCleaningOperations() {
    var operations = {};
    var dropColumns = selectedValues("clean-remove-columns");
    if (dropColumns.length) operations.remove_columns = dropColumns;
    if (document.getElementById("clean-drop-missing").checked) {
      operations.drop_missing = { columns: selectedValues("clean-missing-columns") };
    }
    var fillColumn = document.getElementById("clean-fill-column").value;
    var fillMethod = document.getElementById("clean-fill-method").value;
    if (fillColumn && fillMethod) {
      var fill = { column: fillColumn, method: fillMethod };
      if (fillMethod === "custom") fill.value = document.getElementById("clean-fill-value").value;
      operations.fill_missing = fill;
    }
    if (document.getElementById("clean-duplicates").checked) operations.drop_duplicates = true;
    if (document.getElementById("clean-trim").checked) operations.trim_whitespace = true;
    if (document.getElementById("clean-standardize").checked) operations.standardize_text = true;
    var outlierColumns = selectedValues("clean-outlier-columns");
    if (outlierColumns.length) {
      operations.outliers = {
        columns: outlierColumns,
        method: document.getElementById("clean-outlier-method").value,
        action: document.getElementById("clean-outlier-action").value
      };
    }
    var convertColumn = document.getElementById("clean-convert-column").value;
    var convertType = document.getElementById("clean-convert-type").value;
    if (convertColumn && convertType) operations.convert_types = (function () {
      var result = {};
      result[convertColumn] = convertType;
      return result;
    })();
    var replacementsText = document.getElementById("clean-replacements").value.trim();
    if (replacementsText) {
    try {
      operations.replace_values = JSON.parse(replacementsText);
    } catch (error) {
      throw new Error("Replacement values must be valid JSON.");
    }
    }
    return operations;
  }

  function previewCleaning() {
    document.getElementById("clean-apply-btn").disabled = true;
    document.getElementById("clean-result-actions").innerHTML = "";
    try {
      cleaningPreviewOperations = buildCleaningOperations();
    } catch (error) {
      window.App.toast(error.message, "error");
      return;
    }
    window.App.api.post("/api/cleaning/" + cleaningJob + "/preview", { operations: cleaningPreviewOperations })
      .then(function (result) {
        var data = result.data;
        document.getElementById("clean-preview-result").innerHTML =
          '<div class="card"><div class="card-header">Before and proposed result</div><div class="card-body"><div class="row g-3 mb-3">' +
          metricCard("Columns", data.before_column_count + " → " + data.after_column_count) +
          metricCard("Rows", data.before_row_count + " → " + data.after_row_count) +
          metricCard("Missing cells", data.before_missing_values + " → " + data.after_missing_values) +
          metricCard("Duplicate rows", data.before_duplicate_rows + " → " + data.after_duplicate_rows) +
          metricCard("Removed rows", data.removed_rows) + '</div><p class="mb-0">Modified cells: ' + esc(data.modified_cells == null ? "column/row count changed" : data.modified_cells) +
          '</p><div class="table-responsive mt-3"><table class="table table-sm"><thead><tr>' + Object.keys(data.preview[0] || {}).map(function (key) { return "<th>" + esc(key) + "</th>"; }).join("") +
          "</tr></thead><tbody>" + data.preview.map(function (row) { return "<tr>" + Object.keys(row).map(function (key) { return "<td>" + esc(row[key]) + "</td>"; }).join("") + "</tr>"; }).join("") + "</tbody></table></div></div></div>";
        var rows = data.preview || [];
        var headers = Object.keys(rows[0] || {});
        var comparisons = [
          ["Total Rows", data.before_row_count, data.after_row_count],
          ["Total Columns", data.before_column_count, data.after_column_count],
          ["Missing Values", data.before_missing_values, data.after_missing_values],
          ["Duplicate Rows", data.before_duplicate_rows, data.after_duplicate_rows],
          ["Modified Cells", null, data.modified_cells == null ? "Not available" : data.modified_cells],
          ["Removed Rows", null, data.removed_rows]
        ];
        var cleanedTable = rows.length
          ? '<div class="table-responsive clean-preview-result"><table class="table table-sm mb-0"><thead><tr>' + headers.map(function (key) { return '<th>' + esc(key) + '</th>'; }).join("") + '</tr></thead><tbody>' + rows.map(function (row) { return '<tr>' + headers.map(function (key) { return '<td>' + (row[key] == null || row[key] === "" ? '<span class="text-muted">&mdash;</span>' : esc(row[key])) + '</td>'; }).join("") + '</tr>'; }).join("") + '</tbody></table></div>'
          : '<p class="text-muted mb-0">The cleaned dataset contains no rows to preview.</p>';
        document.getElementById("clean-preview-result").innerHTML =
          '<div class="card"><div class="card-header">Before and proposed result</div><div class="table-responsive"><table class="table table-sm mb-0 cleaning-comparison"><thead><tr><th>Metric</th><th>Original Dataset</th><th>Cleaned Dataset</th></tr></thead><tbody>' +
          comparisons.map(function (item) { return '<tr><th>' + item[0] + '</th><td>' + (item[1] == null ? '&mdash;' : esc(item[1])) + '</td><td>' + esc(item[2]) + '</td></tr>'; }).join("") +
          '</tbody></table></div><div class="card-body"><h3 class="h6">Cleaned dataset preview <span class="text-muted">First ' + rows.length + ' rows</span></h3>' + cleanedTable + '</div></div>';
        document.getElementById("clean-apply-btn").disabled = false;
        window.App.toast("Preview only. Your original file is unchanged.", "info");
      }).catch(function (error) {
        document.getElementById("clean-apply-btn").disabled = true;
        window.App.toast(error.message, "error");
      });
  }

  function applyCleaning() {
    if (!cleaningPreviewOperations) {
      window.App.toast("Preview the proposed changes before applying them.", "warning");
      return;
    }
    if (!window.confirm("Apply the previewed changes and create a separate cleaned CSV?")) return;
    window.App.api.post("/api/cleaning/" + cleaningJob + "/apply", { operations: cleaningPreviewOperations })
      .then(function (result) {
        var data = result.data;
        renderCleanedResultActions(data, false);
        document.getElementById("clean-apply-btn").disabled = true;
        window.App.toast("Data cleaning completed.", "success");
      }).catch(function (error) { window.App.toast(error.message, "error"); });
  }

  function automaticCleaning() {
    if (cleaningInProgress || !cleaningJob) return;
    cleaningInProgress = true;
    var requestDatasetId = cleaningDatasetId;
    var requestJobId = cleaningJob;
    var button = document.getElementById("clean-auto-btn");
    var progress = document.getElementById("clean-auto-progress");
    button.disabled = true;
    document.getElementById("clean-auto-results").innerHTML = "";
    progress.hidden = false;
    progress.innerHTML = '<span class="spinner-border spinner-border-sm me-2" role="status" aria-hidden="true"></span>Cleaning your CSV file…';
    window.App.api.post("/api/cleaning/" + requestJobId + "/auto-clean", {}).then(function (result) {
      if (window.App.state.currentDatasetId !== requestDatasetId || cleaningDatasetId !== requestDatasetId) return;
      renderCleaningSuccess(result.data.cleaned_filename || (cleaningFilename.replace(/\.csv$/i, "") + "_cleaned.csv"));
      window.App.toast("Cleaned CSV generated. The original dataset is preserved.", "success");
    }).catch(function (error) {
      if (window.App.state.currentDatasetId !== requestDatasetId || cleaningDatasetId !== requestDatasetId) return;
      var result = document.getElementById("clean-auto-results");
      if (result) result.innerHTML = '<div class="alert alert-danger mb-0" role="alert">Could not clean your CSV file. Please try again.</div>';
      window.App.toast("Could not clean your CSV file. Please try again.", "error");
    }).finally(function () {
      button.disabled = false;
      if (cleaningDatasetId !== requestDatasetId) return;
      cleaningInProgress = false;
      if (!document.getElementById("cleaning-success")) {
        progress.hidden = true;
        progress.innerHTML = "";
      }
    });
  }

  function renderCleaningSuccess(filename) {
    var root = document.getElementById("clean-auto-results");
    if (!root) return;
    var button = document.getElementById("clean-auto-btn");
    var progress = document.getElementById("clean-auto-progress");
    if (button) button.hidden = true;
    if (progress) { progress.hidden = true; progress.innerHTML = ""; }
    root.id = "cleaning-success";
    root.innerHTML = '<div class="alert alert-success mb-3" role="status">Your cleaned CSV has been generated successfully.</div><p class="mb-3"><strong>' + esc(filename) + '</strong></p><button type="button" class="btn btn-success" id="clean-download-btn"><i class="bi bi-download me-2"></i>Download Cleaned CSV</button>';
    document.getElementById("clean-download-btn").addEventListener("click", downloadCleaned);
  }

  function renderAutomaticResult(report, output) {
    var root = document.getElementById("clean-auto-results");
    if (!root || !report) return;
    var cards = [
      ["Original Rows", report.original_rows], ["Cleaned Rows", report.cleaned_rows],
      ["Original Columns", report.original_columns], ["Cleaned Columns", report.cleaned_columns],
      ["Missing Values Handled", report.missing_values_handled], ["Duplicates Removed", report.duplicate_rows_removed],
      ["Empty Rows Removed", report.empty_rows_removed], ["Empty Columns Removed", report.empty_columns_removed],
      ["Invalid Values Handled", report.invalid_values_handled], ["Invalid Records Removed", report.invalid_records_removed],
      ["Unresolved Invalid Values", report.unresolved_invalid_value_count || 0],
      ["Text Values Normalized", report.text_values_normalized], ["Potential Outliers Flagged", report.potential_outliers_flagged]
    ].map(function (item) { return metricCard(item[0], item[1]); }).join("");
    var detailRows = Object.keys(report.column_details || {}).map(function (column) {
      var item = report.column_details[column];
      return "<tr><td>" + esc(column) + "</td><td>" + esc(item.missing_before) + "</td><td>" + esc(item.missing_after) + "</td><td>" + esc(item.data_type) + "</td><td>" + esc(item.action) + "</td></tr>";
    }).join("");
    var operations = [
      ["Missing values handled", report.missing_values_handled], ["Duplicate rows removed", report.duplicate_rows_removed],
      ["Empty rows removed", report.empty_rows_removed], ["Empty columns removed", report.empty_columns_removed],
      ["Invalid values handled", report.invalid_values_handled], ["Invalid records removed", report.invalid_records_removed],
      ["Unresolved invalid values retained for review", report.unresolved_invalid_value_count || 0],
      ["Text values normalized", report.text_values_normalized], ["Potential outliers flagged", report.potential_outliers_flagged]
    ].map(function (item) { return "<tr><td>" + esc(item[0]) + "</td><td>" + esc(item[1]) + "</td></tr>"; }).join("");
    var rows = output.preview || [];
    var headers = Object.keys(rows[0] || {});
    var preview = rows.length ? '<div class="table-responsive cleaning-table-scroll"><table class="table table-sm mb-0"><thead><tr>' + headers.map(function (name) { return "<th>" + esc(name) + "</th>"; }).join("") + "</tr></thead><tbody>" + rows.map(function (row) { return "<tr>" + headers.map(function (name) { return "<td>" + esc(row[name] == null ? "" : row[name]) + "</td>"; }).join("") + "</tr>"; }).join("") + "</tbody></table></div>" : '<p class="text-muted p-3 mb-0">No data rows remain after cleaning. The output contains the original column headers.</p>';
    root.innerHTML = '<section class="card mb-3"><div class="card-header d-flex flex-wrap justify-content-between align-items-center gap-2"><div><h2 class="h5 mb-0">CSV Cleaning Results</h2><span class="text-muted small">' + esc(output.original_filename || cleaningFilename) + " → " + esc(output.cleaned_filename || "cleaned.csv") + '</span></div><button class="btn btn-success" id="automatic-clean-download"><i class="bi bi-download me-1"></i>Download Cleaned CSV</button></div><div class="card-body"><div class="row g-3 cleaning-summary">' + cards + '</div><div class="alert alert-light border mt-3 mb-0">The original uploaded file remains unchanged. Potential outliers are flagged for review and retained.</div></div></section>' +
      '<section class="card mb-3"><div class="card-header">Cleaning actions by column</div><div class="table-responsive"><table class="table table-sm mb-0"><thead><tr><th>Column Name</th><th>Missing Before</th><th>Missing After</th><th>Data Type</th><th>Cleaning Action</th></tr></thead><tbody>' + (detailRows || '<tr><td colspan="5" class="text-muted">No columns in this dataset.</td></tr>') + '</tbody></table></div></section>' +
      '<section class="card mb-3"><div class="card-header">Operation summary</div><div class="table-responsive"><table class="table table-sm mb-0"><thead><tr><th>Cleaning Operation</th><th>Records / Values Affected</th></tr></thead><tbody>' + operations + '</tbody></table></div></section>' +
      '<section class="card"><div class="card-header">Cleaned Dataset <span class="text-muted small">Preview of ' + rows.length + ' rows (' + esc(report.cleaned_rows) + ' total)</span></div><div class="card-body p-0">' + preview + '</div></section>';
    document.getElementById("automatic-clean-download").addEventListener("click", downloadCleaned);
  }

  function renderCleanedResultActions(data, restored) {
    var rows = data.preview || [];
    var headers = Object.keys(rows[0] || {});
    var table = rows.length
      ? '<div class="table-responsive cleaning-table-scroll"><table class="table table-sm mb-0"><thead><tr>' + headers.map(function (header) { return '<th>' + esc(header) + '</th>'; }).join("") + '</tr></thead><tbody>' + rows.map(function (row) { return '<tr>' + headers.map(function (header) { return '<td>' + (row[header] == null || row[header] === "" ? '<span class="text-muted">—</span>' : esc(row[header])) + '</td>'; }).join("") + '</tr>'; }).join("") + '</tbody></table></div>'
      : '<p class="text-muted mb-0">The cleaned dataset contains no rows to preview.</p>';
    document.getElementById("clean-result-actions").innerHTML =
      '<div class="alert alert-success d-flex flex-wrap gap-2 align-items-center"><span>' + (restored ? "A cleaned version of this dataset is available; the original is preserved." : "Cleaning completed; the original dataset is preserved.") + '</span>' +
      '<button class="btn btn-sm btn-success" id="clean-download-btn"><i class="bi bi-download me-1"></i>Download Cleaned CSV</button>' +
      '<button class="btn btn-sm btn-outline-success" id="clean-analyze-btn"><i class="bi bi-bar-chart me-1"></i>Analyze Cleaned Dataset</button></div>' +
      '<div class="card mt-3"><div class="card-header">Cleaned dataset preview <span class="text-muted small">First ' + rows.length + ' rows · ' + esc(data.row_count == null ? (data.after_row_count == null ? "" : data.after_row_count) : data.row_count) + ' total rows · ' + esc(data.column_count == null ? (data.after_column_count == null ? "" : data.after_column_count) : data.column_count) + ' columns</span></div><div class="card-body p-0">' + table + '</div></div>';
    document.getElementById("clean-download-btn").addEventListener("click", downloadCleaned);
    document.getElementById("clean-analyze-btn").addEventListener("click", analyzeCleaned);
  }

  function downloadCleaned() {
    var headers = {};
    try {
      var userToken = token();
      if (userToken) headers.Authorization = "Bearer " + userToken;
    } catch (e) { /* no token */ }
    window.App.api.authorizedFetch(window.App.api.base + "/api/cleaning/" + cleaningJob + "/download", {
      method: "GET", headers: headers
    }).then(function (response) {
      if (!response.ok) throw new Error("Unable to download the cleaned CSV.");
      return response.blob();
    }).then(function (blob) {
      var link = document.createElement("a");
      link.href = URL.createObjectURL(blob);
      var baseName = (cleaningFilename || "dataset.csv").replace(/\.csv$/i, "").replace(/[^a-zA-Z0-9_-]+/g, "_");
      link.download = baseName + "_cleaned.csv";
      link.click();
      window.setTimeout(function () { URL.revokeObjectURL(link.href); }, 1000);
      window.App.toast("Cleaned CSV downloaded.", "success");
    }).catch(function (error) { window.App.toast(error.message, "error"); });
  }

  function analyzeCleaned() {
    window.App.api.post("/api/cleaning/" + cleaningJob + "/analyze", {}).then(function (result) {
      window.App.toast("Analysis created for the cleaned CSV.", "success");
      return window.App.datasets.refresh().then(function () {
        return window.App.dashboard.load(result.data.dataset_id).then(function () {
          window.location.hash = "#dashboard/overview";
          window.App.route();
        });
      });
    }).catch(function (error) { window.App.toast(error.message, "error"); });
  }

  function render(page) {
    ensureRoot();
    if (page === "login") renderLogin(false);
    else if (page === "register") renderRegister();
    else if (page === "profile") renderProfile();
    else if (page === "admin-login") renderLogin(true);
    else if (page === "admin") renderAdmin("");
    else if (page === "admin-users") renderAdmin("users");
    else if (page === "admin-usage") renderAdmin("usage");
    else if (page === "cleaning") renderCleaning();
  }

  window.App = window.App || {};
  window.App.accounts = {
    mount: mount,
    initialize: initialize,
    render: render,
    isSignedIn: isSignedIn,
    requireSignIn: requireSignIn,
    currentUser: function () { return currentUser; }
  };
})();
