/* Admin-managed server AI key and AI availability state. */
(function () {
  "use strict";

  var serverConfigured = false;
  var maskedKey = null;

  function getKey() { return null; }
  function setKey() { return null; }
  function clearKey() {}
  function hasKey() { return serverConfigured; }
  function hasBrowserKey() { return false; }

  function updateAdminConfig() {
    var status = document.getElementById("admin-ai-status");
    var summary = document.getElementById("admin-ai-saved-key");
    var saveButton = document.getElementById("admin-ai-save");
    var replaceButton = document.getElementById("admin-ai-replace");
    var removeButton = document.getElementById("admin-ai-remove");
    if (status) {
      status.className = "badge " + (serverConfigured ? "text-bg-success" : "text-bg-secondary");
      status.textContent = serverConfigured ? "AI Configured" : "AI Not Configured";
    }
    if (summary) summary.textContent = maskedKey ? "Saved key: " + maskedKey : "No AI key is saved on this server.";
    if (saveButton) saveButton.hidden = serverConfigured;
    if (replaceButton) replaceButton.hidden = !serverConfigured;
    if (removeButton) removeButton.hidden = !serverConfigured;
  }

  function setServerConfigured(value, masked) {
    serverConfigured = !!value;
    maskedKey = masked || null;
    updateAdminConfig();
  }

  function checkServerConfig() {
    return window.App.api.get("/api/ai/status").then(function (result) {
      var data = result && result.data || {};
      setServerConfigured(data.configured, data.masked_key);
      return serverConfigured;
    }).catch(function () {
      setServerConfigured(false, null);
      return false;
    });
  }

  function refreshCurrentAiSection() {
    var section = window.App.state && window.App.state.currentSection;
    if (section === "ai-insights" && window.App.insights) window.App.insights.render();
    if (section === "chat" && window.App.chat) window.App.chat.render();
  }

  function initAdminAiConfigUI() {
    var input = document.getElementById("admin-ai-key");
    var toggle = document.getElementById("admin-ai-toggle");
    var test = document.getElementById("admin-ai-test");
    var save = document.getElementById("admin-ai-save");
    var replace = document.getElementById("admin-ai-replace");
    var remove = document.getElementById("admin-ai-remove");
    var message = document.getElementById("admin-ai-message");
    if (!input || !toggle || !test || !save || !replace || !remove || !message) return;

    input.value = "";
    updateAdminConfig();
    message.textContent = "";

    function setMessage(kind, text) {
      message.className = "small status-line " + kind;
      message.textContent = text;
    }

    toggle.addEventListener("click", function () {
      if (input.type === "password") { input.type = "text"; toggle.innerHTML = '<i class="bi bi-eye-slash"></i>'; }
      else { input.type = "password"; toggle.innerHTML = '<i class="bi bi-eye"></i>'; }
    });

    function testConnection() {
      var key = input.value.trim();
      test.disabled = true;
      var options = key ? { headers: { "X-Groq-API-Key": key } } : undefined;
      window.App.api.post("/api/ai/test", {}, options).then(function (result) {
        setMessage("success", "Connection successful (" + window.App.escapeHtml(result.model) + ", " + result.latency_ms + " ms)." );
      }).catch(function (err) {
        setMessage("error", err.message);
      }).finally(function () { test.disabled = false; });
    }
    test.addEventListener("click", testConnection);

    function saveKey() {
      var key = input.value.trim();
      if (!key) { setMessage("error", "Enter a key first."); return; }
      save.disabled = true;
      replace.disabled = true;
      window.App.api.request("/api/ai/status", { method: "PUT", body: { api_key: key } }).then(function (result) {
        setServerConfigured(result.data.configured, result.data.masked_key);
        input.value = "";
        setMessage("success", "AI key saved on the server.");
        window.App.toast("AI key saved on the server.", "success");
        refreshCurrentAiSection();
      }).catch(function (err) {
        setMessage("error", err.message);
      }).finally(function () { save.disabled = false; replace.disabled = false; });
    }
    save.addEventListener("click", saveKey);
    replace.addEventListener("click", saveKey);

    remove.addEventListener("click", function () {
      if (!window.confirm("Remove the saved AI API key? AI Chat and AI Insights will become unavailable.")) return;
      remove.disabled = true;
      window.App.api.del("/api/ai/status").then(function (result) {
        setServerConfigured(result.data.configured, result.data.masked_key);
        input.value = "";
        setMessage("success", "Saved AI key removed.");
        window.App.toast("Saved AI key removed.", "success");
        refreshCurrentAiSection();
      }).catch(function (err) {
        setMessage("error", err.message);
      }).finally(function () { remove.disabled = false; });
    });

    checkServerConfig();
  }

  window.App = window.App || {};
  window.App.settings = {
    getApiKey: getKey,
    hasApiKey: hasKey,
    hasBrowserKey: hasBrowserKey,
    setApiKey: setKey,
    clearApiKey: clearKey,
    checkServerConfig: checkServerConfig,
    initAdminAiConfigUI: initAdminAiConfigUI
  };
})();
