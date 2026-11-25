/* App shell: routing, theme, toasts, shared state, boot sequence. */
(function () {
  "use strict";

  var THEME_KEY = "acs_theme";
  var SIDEBAR_KEY = "acs_sidebar_state";
  var LAST_DATASET_KEY = "acs_last_dataset_id";

  var state = {
    currentDatasetId: null,
    currentAnalysis: null,
    currentDatasetMeta: null,
    datasets: [],
    currentSection: "overview",
    chartInstances: {}
  };

  // ---------- Toasts ---------- //
  function toast(message, kind) {
    var container = document.getElementById("toast-container");
    if (!container) return;
    var normalizedMessage = String(message || "");
    if (Array.prototype.some.call(container.querySelectorAll(".toast-body"), function (body) {
      return body.textContent === normalizedMessage;
    })) return;
    var icons = { success: "bi-check-circle", error: "bi-x-circle", warning: "bi-exclamation-triangle", info: "bi-info-circle" };
    var el = document.createElement("div");
    el.className = "toast-item " + (kind || "info");
    el.setAttribute("role", "status");
    el.innerHTML =
      '<i class="bi ' + (icons[kind] || icons.info) + '"></i>' +
      '<div class="toast-body"></div>' +
      '<button class="toast-close" aria-label="Dismiss"><i class="bi bi-x"></i></button>';
    el.querySelector(".toast-body").textContent = normalizedMessage;
    container.appendChild(el);
    var close = function () {
      el.classList.add("out");
      setTimeout(function () { el.remove(); }, 200);
    };
    el.querySelector(".toast-close").addEventListener("click", close);
    setTimeout(close, kind === "error" ? 6000 : 3800);
  }

  // ---------- Loading overlay ---------- //
  var overlayCounter = 0;
  function showLoading() {
    overlayCounter++;
    document.getElementById("loading-overlay").hidden = false;
  }
  function hideLoading() {
    overlayCounter = Math.max(0, overlayCounter - 1);
    if (overlayCounter === 0) document.getElementById("loading-overlay").hidden = true;
  }

  // ---------- Theme ---------- //
  function applyTheme(theme) {
    document.documentElement.setAttribute("data-theme", theme);
    var icon = document.getElementById("theme-icon");
    if (icon) icon.className = theme === "dark" ? "bi bi-sun" : "bi bi-moon-stars";
    try { localStorage.setItem(THEME_KEY, theme); } catch (e) { /* ignore */ }
    // Refresh charts so grid/axis colors match the new theme.
    window.App.charts.refresh();
  }
  function toggleTheme() {
    var current = document.documentElement.getAttribute("data-theme") || "light";
    applyTheme(current === "dark" ? "light" : "dark");
  }

  function getLastDatasetId() {
    try {
      var id = parseInt(localStorage.getItem(LAST_DATASET_KEY), 10);
      return isNaN(id) ? null : id;
    } catch (e) {
      return null;
    }
  }

  function saveLastDatasetId(id) {
    try { localStorage.setItem(LAST_DATASET_KEY, String(id)); } catch (e) { /* storage may be unavailable */ }
  }

  // ---------- Views & routing ---------- //
  function showView(view) {
    document.body.dataset.appView = view;
    document.body.classList.toggle("dashboard-mode", view === "dashboard");
    document.body.classList.toggle("auth-mode", view === "account");
    document.getElementById("view-landing").classList.toggle("active", view === "landing");
    document.getElementById("view-dashboard").classList.toggle("active", view === "dashboard");
    var accountView = document.getElementById("view-account");
    if (accountView) accountView.classList.toggle("active", view === "account");
    var mobileLanding = document.getElementById("mobile-drawer-landing");
    var mobileDashboard = document.getElementById("mobile-drawer-dashboard");
    var mobileAdmin = document.getElementById("mobile-drawer-admin");
    var account = window.App.accounts && window.App.accounts.currentUser();
    var isAdmin = !!account && account.role === "ADMIN";
    if (mobileLanding && mobileDashboard) {
      mobileLanding.hidden = view !== "landing" || isAdmin;
      mobileDashboard.hidden = view !== "dashboard" || isAdmin;
    }
    if (mobileAdmin) mobileAdmin.hidden = !(isAdmin && view === "account" && /^(admin|admin-users|admin-usage)$/.test(document.body.dataset.accountPage || ""));
  }

  function parseHash() {
    var hash = window.location.hash || "#/";
    if (hash === "#/" || hash === "#" || hash === "") {
      return { view: "landing" };
    }
    var accountMatch = hash.match(/^#\/?(login|register|signup|profile|admin(?:\/login|\/users|\/usage)?|cleaning)$/);
    if (accountMatch) {
      var page = accountMatch[1];
      if (page === "signup") page = "register";
      if (page === "admin/login") page = "admin-login";
      if (page === "admin/users") page = "admin-users";
      if (page === "admin/usage") page = "admin-usage";
      return { view: "account", page: page };
    }
    // Accept both "#dashboard/section" and "#/dashboard/section" forms.
    var match = hash.match(/^#\/?dashboard(?:\/([a-z0-9-]+))?/);
    if (match) {
      return { view: "dashboard", section: match[1] || "overview" };
    }
    return { view: "landing" };
  }

  function route() {
    var route = parseHash();
    if (route.view === "account" && route.page === "cleaning") {
      route = { view: "dashboard", section: "cleaning" };
    }
    if (route.view === "account") {
      document.body.dataset.accountPage = route.page;
      showView("account");
      if (window.App.accounts) window.App.accounts.mount();
      document.getElementById("dataset-chip-wrap").hidden = true;
      if (window.App.accounts) window.App.accounts.render(route.page);
      return;
    }
    document.body.dataset.accountPage = "";
    var sections = ["overview", "preview", "quality", "statistics", "visualizations", "ai-insights", "chat", "reports", "cleaning"];
    if (route.view === "landing") {
      showView("landing");
      if (window.App.accounts) window.App.accounts.mount();
      document.getElementById("dataset-chip-wrap").hidden = true;
      return;
    }
    var id = state.currentDatasetId;
    if (!id && route.section !== "cleaning") {
      showView("landing");
      return;
    }
    showView("dashboard");
    if (window.App.accounts) window.App.accounts.mount();
    document.getElementById("dataset-chip-wrap").hidden = !state.currentDatasetId;
    var section = sections.indexOf(route.section) >= 0 ? route.section : "overview";
    activateSection(section);
  }

  function activateSection(section) {
    state.currentSection = section;
    document.querySelectorAll(".dash-section").forEach(function (s) { s.classList.remove("active"); });
    var target = document.getElementById("section-" + section);
    if (target) target.classList.add("active");
    document.querySelectorAll(".nav-item").forEach(function (n) {
      n.classList.toggle("active", n.getAttribute("data-section") === section);
    });
    document.querySelectorAll("#mobile-drawer-dashboard .mobile-nav-item").forEach(function (n) {
      n.classList.toggle("active", n.getAttribute("data-section") === section);
    });
    document.querySelectorAll("[data-dashboard-cleaning]").forEach(function (n) { n.classList.remove("active"); });
    try { localStorage.setItem("acs_last_section", section); } catch (e) { /* ignore */ }
    // Lazy-render content per section.
    if (section === "visualizations") window.App.charts.renderAutoCharts();
    if (section === "ai-insights") window.App.insights.render();
    if (section === "chat") window.App.chat.render();
    if (section === "reports") window.App.reports.render();
    if (section === "statistics") window.App.dashboard.renderStatistics();
    if (section === "preview") window.App.dashboard.renderPreview();
    if (section === "cleaning" && window.App.accounts) window.App.accounts.render("cleaning");
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  // ---------- Dataset selector ---------- //
  function updateDatasetChip() {
    var chipWrap = document.getElementById("dataset-chip-wrap");
    if (!state.currentDatasetMeta) { chipWrap.hidden = true; return; }
    chipWrap.hidden = false;
    var name = document.getElementById("dataset-chip-name");
    name.textContent = (state.currentDatasetMeta.is_demo ? "(Demo) " : "") + state.currentDatasetMeta.original_filename;
    document.getElementById("dataset-chip").title = state.currentDatasetMeta.original_filename;
  }

  function openDatasetModal() {
    var modalEl = document.getElementById("dataset-modal");
    var body = document.getElementById("dataset-modal-body");
    if (!state.datasets.length) {
      body.innerHTML = '<div class="empty-state"><i class="bi bi-folder2-open"></i><p>No datasets yet. Upload a CSV to get started.</p></div>';
    } else {
      body.innerHTML = state.datasets.map(function (d) {
        var active = d.id === state.currentDatasetId ? " style='border-color:var(--primary);background:var(--primary-soft)'" : "";
        return (
          '<div class="modal-dataset-item" data-id="' + d.id + '"' + active + ">" +
          '<i class="bi ' + (d.is_demo ? "bi-magic text-warning" : "bi-file-earmark-spreadsheet") + ' fs-4"></i>' +
          '<div class="min-w-0"><div class="mi-name">' + escapeHtml(d.original_filename) + (d.is_demo ? ' <span class="badge badge-warning bg-warning text-dark">Demo</span>' : "") + "</div>" +
          '<div class="mi-meta">' + d.row_count.toLocaleString() + " rows &middot; " + d.column_count + " cols</div></div>" +
          '<button class="btn btn-sm btn-outline-danger ms-auto" data-delete="' + d.id + '" aria-label="Delete dataset"><i class="bi bi-trash"></i></button>' +
          "</div>"
        );
      }).join("");
      body.querySelectorAll(".modal-dataset-item").forEach(function (item) {
        item.addEventListener("click", function (e) {
          if (e.target.closest("[data-delete]")) return;
          var newId = parseInt(item.getAttribute("data-id"), 10);
          bootstrap.Modal.getInstance(modalEl).hide();
          window.App.dashboard.load(newId).then(function (loaded) {
            if (!loaded) return;
            if (window.App.chat && window.App.chat.resetForNewDataset) {
              window.App.chat.resetForNewDataset(newId);
            }
            route();
          }).catch(function (err) {
            window.App.toast(err.message, "error");
          });
        });
        var del = item.querySelector("[data-delete]");
        if (del) del.addEventListener("click", function (e) {
          e.stopPropagation();
          var id = parseInt(del.getAttribute("data-delete"), 10);
          confirmDelete(id);
        });
      });
    }
    bootstrap.Modal.getOrCreateInstance(modalEl).show();
  }

  function confirmDelete(id) {
    var modalEl = document.getElementById("confirm-modal");
    document.getElementById("confirm-modal-title").textContent = "Delete dataset";
    document.getElementById("confirm-modal-body").innerHTML = "This will permanently delete the dataset and its stored file. This cannot be undone.";
    var okBtn = document.getElementById("confirm-modal-ok");
    okBtn.onclick = function () {
      window.App.api.del("/api/datasets/" + id).then(function () {
        window.App.toast("Dataset deleted.", "success");
        bootstrap.Modal.getInstance(modalEl).hide();
        window.App.datasets.refresh().then(function () {
          if (state.currentDatasetId === id) {
            state.currentDatasetId = null;
            state.currentAnalysis = null;
            state.currentDatasetMeta = null;
            window.location.hash = "#/";
          }
        });
      }).catch(function (err) {
        window.App.toast(err.message, "error");
      });
    };
    bootstrap.Modal.getOrCreateInstance(modalEl).show();
  }

  function escapeHtml(value) {
    var div = document.createElement("div");
    div.textContent = value == null ? "" : String(value);
    return div.innerHTML.replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }

  // ---------- Datasets ---------- //
  var datasets = {
    refresh: function () {
      return window.App.api.get("/api/datasets").then(function (data) {
        state.datasets = data.datasets || [];
        return state.datasets;
      });
    }
  };

  // ---------- Boot ---------- //
  function boot() {
    // Theme
    var savedTheme = "light";
    try { savedTheme = localStorage.getItem(THEME_KEY) || "light"; } catch (e) { /* ignore */ }
    applyTheme(savedTheme === "dark" ? "dark" : "light");

    // Mobile drawer toggle
    var navToggle = document.getElementById("nav-toggle");
    var drawerClose = document.getElementById("drawer-close");
    var backdrop = document.getElementById("mobile-drawer-backdrop");

    function openDrawer() {
      document.body.classList.add("drawer-open");
      navToggle.setAttribute("aria-expanded", "true");
      document.getElementById("mobile-drawer").setAttribute("aria-hidden", "false");
      document.body.style.overflow = "hidden";
    }
    function closeDrawer() {
      document.body.classList.remove("drawer-open");
      document.body.classList.remove("sidebar-open");
      navToggle.setAttribute("aria-expanded", "false");
      document.getElementById("mobile-drawer").setAttribute("aria-hidden", "true");
      document.body.style.overflow = "";
    }
    function toggleDrawer() {
      if (document.body.classList.contains("drawer-open")) closeDrawer(); else openDrawer();
    }

    navToggle.addEventListener("click", toggleDrawer);
    drawerClose.addEventListener("click", closeDrawer);
    backdrop.addEventListener("click", closeDrawer);

    // Close drawer on ESC
    document.addEventListener("keydown", function (e) {
      if (e.key === "Escape" && document.body.classList.contains("drawer-open")) closeDrawer();
    });

    // Close drawer when any mobile nav item is clicked
    document.querySelectorAll(".mobile-nav-item").forEach(function (item) {
      item.addEventListener("click", function () {
        closeDrawer();
      });
    });

    // Close drawer when sidebar nav item is clicked (mobile)
    document.querySelectorAll(".sidebar .nav-item").forEach(function (item) {
      item.addEventListener("click", function () {
        closeDrawer();
      });
    });

    // Close drawer when brand link inside drawer is clicked
    var drawerBrand = document.querySelector(".mobile-drawer-header .brand");
    if (drawerBrand) {
      drawerBrand.addEventListener("click", function () {
        closeDrawer();
      });
    }

    // Drawer upload button
    document.getElementById("drawer-new-upload").addEventListener("click", function () {
      closeDrawer();
      document.getElementById("file-input").click();
    });

    // Scroll to section on landing page nav links
    document.querySelectorAll(".mobile-nav-item[data-scroll]").forEach(function (item) {
      item.addEventListener("click", function (e) {
        var href = item.getAttribute("href");
        if (href && href.startsWith("#") && href.length > 2) {
          e.preventDefault();
          closeDrawer();
          if (href === "#upload-panel" && window.App.accounts && !window.App.accounts.requireSignIn()) return;
          window.location.hash = "#/";
          setTimeout(function () {
            var target = document.getElementById(href.substring(1));
            if (target) target.scrollIntoView({ behavior: "smooth", block: "start" });
          }, 120);
        }
      });
    });

    // Desktop nav scroll links
    document.querySelectorAll(".desktop-nav-item[data-scroll]").forEach(function (item) {
      item.addEventListener("click", function (e) {
        var href = item.getAttribute("href");
        if (href && href.startsWith("#") && href.length > 2) {
          e.preventDefault();
          if (href === "#upload-panel" && window.App.accounts && !window.App.accounts.requireSignIn()) return;
          window.location.hash = "#/";
          setTimeout(function () {
            var target = document.getElementById(href.substring(1));
            if (target) target.scrollIntoView({ behavior: "smooth", block: "start" });
          }, 120);
        }
      });
    });

    // Home links: ensure scroll to top on landing page
    document.querySelectorAll('a[href="#/"]').forEach(function (item) {
      item.addEventListener("click", function (e) {
        if (window.location.hash === "#/" || window.location.hash === "#" || !window.location.hash) {
          e.preventDefault();
          window.scrollTo({ top: 0, behavior: "smooth" });
        }
      });
    });

    // Landing buttons
    document.getElementById("landing-upload-btn").addEventListener("click", function () {
      document.getElementById("file-input").click();
    });
    document.getElementById("landing-demo-btn").addEventListener("click", function () {
      window.App.upload.createDemo();
    });
    document.getElementById("sidebar-new-upload").addEventListener("click", function () {
      document.getElementById("file-input").click();
    });
    document.getElementById("dataset-modal-upload").addEventListener("click", function () {
      bootstrap.Modal.getInstance(document.getElementById("dataset-modal")).hide();
      document.getElementById("file-input").click();
    });

    // Theme toggle
    document.getElementById("theme-toggle").addEventListener("click", toggleTheme);

    // Dataset chip
    document.getElementById("dataset-chip").addEventListener("click", openDatasetModal);

    // Overview -> Reports quick action
    var overviewReportBtn = document.getElementById("overview-report-btn");
    if (overviewReportBtn) overviewReportBtn.addEventListener("click", function () {
      window.location.hash = "#dashboard/reports";
    });

    // Admin-only AI setup stays on the Admin Dashboard.
    ["ai-gate-connect", "chat-gate-connect"].forEach(function (id) {
      var el = document.getElementById(id);
      if (el) el.addEventListener("click", function () {
        var user = window.App.accounts && window.App.accounts.currentUser();
        if (!user || user.is_guest || user.role !== "ADMIN") return;
        window.location.hash = "#/admin";
      });
    });

    if (window.App.accounts) window.App.accounts.mount();
    var sessionCheck = window.App.accounts ? window.App.accounts.initialize() : Promise.resolve(true);
    sessionCheck.then(function (authenticated) {
      // Wait until the saved session has been restored before the first route render.
      window.addEventListener("hashchange", route);
      var initialRoute = parseHash();
      route();
      if (initialRoute.view === "account" && initialRoute.page !== "cleaning") return null;
      if (!authenticated) {
        if (initialRoute.view === "dashboard") window.location.hash = "#/login";
        route();
        return null;
      }
      if (window.App.accounts && !window.App.accounts.isSignedIn()) {
        if (initialRoute.view === "dashboard") window.location.hash = "#/";
        route();
        return null;
      }
      return window.App.settings.checkServerConfig().then(function () {
        return window.App.datasets.refresh();
      });
    }).then(function (datasets) {
      if (!datasets) {
        route();
        return;
      }
      if (!state.datasets.length) {
        route();
        return;
      }

      var savedId = getLastDatasetId();
      var dataset = state.datasets.filter(function (item) { return item.id === savedId; })[0] || state.datasets[0];
      return window.App.dashboard.load(dataset.id).then(function (loaded) {
        if (!loaded) return;
        var restoredRoute = parseHash();
        if (restoredRoute.view === "dashboard" || (restoredRoute.view === "account" && restoredRoute.page === "cleaning")) {
          route();
        } else {
          window.location.hash = "#dashboard/visualizations";
        }
      });
    }).catch(function (err) {
      route();
      toast(err.message || "The application could not be initialized.", "error");
    });
  }

  document.addEventListener("DOMContentLoaded", boot);

  window.App = window.App || {};
  window.App.state = state;
  window.App.toast = toast;
  window.App.showLoading = showLoading;
  window.App.hideLoading = hideLoading;
  window.App.toggleTheme = toggleTheme;
  window.App.escapeHtml = escapeHtml;
  window.App.route = route;
  window.App.openDatasetModal = openDatasetModal;
  window.App.confirmDelete = confirmDelete;
  window.App.saveLastDatasetId = saveLastDatasetId;
  window.App.datasets = datasets;
})();
