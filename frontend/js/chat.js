/* Chat: AI Data Analyst conversation UI.

Key architecture:
- Chat session is always scoped to the current dataset.
- When the dataset changes, session is reset and old requests are cancelled.
- Error messages are categorized and user-friendly.
- Duplicate requests are prevented via a sending flag.
*/
(function () {
  "use strict";

  var currentSessionId = null;
  var activeDatasetId = null;  // tracks which dataset the chat is for
  var sending = false;
  var pendingAbort = null;  // AbortController for in-flight request

  function esc(value) { return window.App.escapeHtml(value); }

  function isNearBottom(el, threshold) {
    if (!el) return true;
    threshold = threshold || 120;
    return el.scrollHeight - el.scrollTop - el.clientHeight < threshold;
  }

  function scrollToBottom(el, smooth) {
    if (!el) return;
    if (smooth) {
      el.scrollTo({ top: el.scrollHeight, behavior: "smooth" });
    } else {
      el.scrollTop = el.scrollHeight;
    }
  }

  /* ---- Error categorization ---- */
  function categorizeError(err) {
    var code = (err.code || "").toUpperCase();
    var msg = err.message || "";

    if (code === "RATE_LIMITED" || msg.indexOf("rate limit") !== -1) {
      return "Groq rate or usage limits were reached. Wait before retrying or check your Groq Console limits.";
    }
    if (code === "INVALID_API_KEY" || code === "MISSING_API_KEY") {
      return "The Groq API key is invalid or unavailable. Use the AI connection control to update it.";
    }
    if (code === "MODEL_NOT_FOUND") {
      return "The configured Groq model is unavailable. Check your model setting and Groq model access.";
    }
    if (code === "AI_UNAVAILABLE" || code === "AI_TIMEOUT") {
      return "The AI service is temporarily unavailable. Please try again shortly.";
    }
    if (code === "AI_ERROR" && msg.indexOf("too large") !== -1) {
      return "The request is too large. Try asking a simpler question.";
    }
    if (code === "FORBIDDEN") {
      return "Access denied. Please check your Groq API key permissions.";
    }
    if (msg.indexOf("Failed to fetch") !== -1 || msg.indexOf("NetworkError") !== -1 || msg.indexOf("ERR_NETWORK") !== -1) {
      return "Unable to reach the AI service. Please check your connection and try again.";
    }
    if (msg.indexOf("timeout") !== -1 || msg.indexOf("AbortError") !== -1) {
      return "The request timed out. Please try again.";
    }
    return msg || "Something went wrong. Please try again.";
  }

  /* ---- Dataset change handling ---- */
  function resetForNewDataset(newDatasetId) {
    if (activeDatasetId === newDatasetId) return;
    // Cancel any in-flight request
    if (pendingAbort) {
      pendingAbort.abort();
      pendingAbort = null;
    }
    sending = false;
    currentSessionId = null;
    activeDatasetId = newDatasetId;
    // Clear the chat UI
    var wrap = document.getElementById("chat-messages");
    if (wrap) {
      wrap.innerHTML = '<div class="empty-state"><i class="bi bi-chat-square-text"></i><p>Start a conversation about this dataset.</p></div>';
    }
    // Re-enable send button if it was disabled
    var btn = document.getElementById("chat-send-btn");
    if (btn) {
      btn.disabled = false;
      btn.innerHTML = '<i class="bi bi-send"></i>';
    }
  }

  function render() {
    var gate = document.getElementById("chat-gate");
    var layout = document.getElementById("chat-layout");
    if (!window.App.settings.hasApiKey()) {
      var user = window.App.accounts && window.App.accounts.currentUser();
      var admin = !!user && !user.is_guest && user.role === "ADMIN";
      var gateTitle = gate && gate.querySelector("h3");
      var gateMessage = gate && gate.querySelector("p");
      var connectButton = document.getElementById("chat-gate-connect");
      if (!admin) {
        if (gateTitle) gateTitle.textContent = "AI features are currently unavailable.";
        if (gateMessage) gateMessage.textContent = "Please contact the administrator.";
        if (connectButton) connectButton.hidden = true;
      } else {
        if (gateTitle) gateTitle.textContent = "AI features are unavailable until a Groq API key is configured.";
        if (gateMessage) gateMessage.textContent = "Connect your Groq API key to start chatting with your data.";
        if (connectButton) connectButton.hidden = false;
      }
      gate.hidden = false;
      layout.hidden = true;
      return;
    }
    gate.hidden = true;
    layout.hidden = false;

    var currentId = window.App.state.currentDatasetId;
    // Reset session if dataset changed
    resetForNewDataset(currentId);

    loadSuggestions();
    if (!currentSessionId) {
      loadLatestSession();
    }
  }

  function loadSuggestions() {
    var id = window.App.state.currentDatasetId;
    var wrap = document.getElementById("chat-suggestions");
    wrap.innerHTML = '<div class="skeleton" style="height:60px"></div>';
    window.App.api.get("/api/chat/suggestions", { query: { dataset_id: id } })
      .then(function (data) {
        wrap.innerHTML = (data.suggestions || []).map(function (s) {
          return '<button type="button" class="suggestion-chip" data-q="' + esc(s) + '">' + esc(s) + "</button>";
        }).join("");
        wrap.querySelectorAll(".suggestion-chip").forEach(function (btn) {
          btn.addEventListener("click", function () {
            document.getElementById("chat-message-input").value = btn.getAttribute("data-q");
            document.getElementById("chat-form").dispatchEvent(new Event("submit", { cancelable: true }));
          });
        });
      })
      .catch(function () {
        wrap.innerHTML = '<p class="text-muted small">Suggestions unavailable.</p>';
      });
  }

  function loadLatestSession() {
    var id = window.App.state.currentDatasetId;
    window.App.api.get("/api/chat/sessions", { query: { dataset_id: id } })
      .then(function (data) {
        var sessions = data.sessions || [];
        if (!sessions.length) return;
        currentSessionId = sessions[0].id;
        window.App.api.get("/api/chat/" + currentSessionId).then(function (hist) {
          renderMessages(hist.messages || []);
        });
      })
      .catch(function () { /* ignore */ });
  }

  function renderMessages(messages) {
    var wrap = document.getElementById("chat-messages");
    if (!messages.length) {
      wrap.innerHTML = '<div class="empty-state"><i class="bi bi-chat-square-text"></i><p>Start a conversation with your data analyst.</p></div>';
      return;
    }
    wrap.innerHTML = messages.map(function (m) {
      var cls = m.role === "user" ? "user" : "assistant";
      var avatar = m.role === "user" ? '<div class="avatar"><i class="bi bi-person"></i></div>' : '<div class="avatar"><i class="bi bi-robot"></i></div>';
      var content = m.role === "assistant" ? window.App.insights.renderMarkdown(m.message) : esc(m.message).replace(/\n/g, "<br>");
      return (
        '<div class="msg ' + cls + '">' + avatar +
        '<div class="bubble">' +
        (m.role === "assistant" ? '<div class="meta">AI Data Analyst</div>' : "") +
        content + "</div></div>"
      );
    }).join("");
    scrollToBottom(wrap);
  }

  function appendMessage(role, content, markdown, raw) {
    var wrap = document.getElementById("chat-messages");
    var empty = wrap.querySelector(".empty-state");
    if (empty) wrap.innerHTML = "";
    var cls = role === "user" ? "user" : "assistant";
    var avatar = role === "user" ? '<div class="avatar"><i class="bi bi-person"></i></div>' : '<div class="avatar"><i class="bi bi-robot"></i></div>';
    var body;
    if (raw) {
      body = content;
    } else if (markdown !== false && role === "assistant") {
      body = window.App.insights.renderMarkdown(content);
    } else {
      body = esc(content).replace(/\n/g, "<br>");
    }
    var el = document.createElement("div");
    el.className = "msg " + cls;
    el.innerHTML = avatar + '<div class="bubble">' + body + "</div>";
    wrap.appendChild(el);
    scrollToBottom(wrap);
    return el;
  }

  function sendMessage(text) {
    if (sending) return;
    var id = window.App.state.currentDatasetId;
    if (!text.trim()) return;
    sending = true;
    activeDatasetId = id;
    appendMessage("user", text.trim(), false);
    var typingEl = appendMessage("assistant", '<span class="typing-indicator"><span></span><span></span><span></span></span>', false, true);
    var messagesEl = document.getElementById("chat-messages");
    var wasNearBottom = isNearBottom(messagesEl);
    var input = document.getElementById("chat-message-input");

    var btn = document.getElementById("chat-send-btn");
    btn.disabled = true;
    btn.innerHTML = '<span class="spinner-border spinner-border-sm"></span>';

    // Create AbortController for stale request cancellation
    var controller = new AbortController();
    pendingAbort = controller;

    window.App.api.post("/api/chat", {
      dataset_id: id,
      message: text.trim(),
      session_id: currentSessionId
    }, { timeoutMs: 120000 })
      .then(function (data) {
        // Stale response check: if dataset changed while request was in flight, ignore response
        if (data.dataset_id !== activeDatasetId) {
          return;
        }
        currentSessionId = data.session_id;
        if (typingEl) typingEl.remove();
        renderMessages(data.messages || []);
        if (wasNearBottom) scrollToBottom(messagesEl, true);
      })
      .catch(function (err) {
        // Stale response check
        if (activeDatasetId !== id) return;
        if (typingEl) typingEl.remove();
        var friendlyMsg = categorizeError(err);
        var errorEl = appendMessage("assistant", friendlyMsg);
        // Add retry button for recoverable errors
        var code = (err.code || "").toUpperCase();
        if (code === "RATE_LIMITED" || code === "AI_UNAVAILABLE" || code === "AI_TIMEOUT" || code === "AI_ERROR") {
          var retryBtn = document.createElement("button");
          retryBtn.className = "btn btn-sm btn-outline-primary mt-2";
          retryBtn.innerHTML = '<i class="bi bi-arrow-clockwise me-1"></i>Retry';
          retryBtn.addEventListener("click", function () {
            errorEl.remove();
            sendMessage(text);
          });
          errorEl.querySelector(".bubble").appendChild(retryBtn);
        }
        scrollToBottom(messagesEl, true);
      })
      .finally(function () {
        sending = false;
        pendingAbort = null;
        btn.disabled = false;
        btn.innerHTML = '<i class="bi bi-send"></i>';
        if (input) input.focus();
      });
  }

  document.addEventListener("DOMContentLoaded", function () {
    var form = document.getElementById("chat-form");
    var input = document.getElementById("chat-message-input");
    form.addEventListener("submit", function (e) {
      e.preventDefault();
      var text = input.value;
      input.value = "";
      input.style.height = "auto";
      sendMessage(text);
    });
    input.addEventListener("input", function () {
      input.style.height = "auto";
      input.style.height = Math.min(input.scrollHeight, 140) + "px";
    });
    input.addEventListener("keydown", function (e) {
      if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
        form.dispatchEvent(new Event("submit", { cancelable: true }));
      }
    });
  });

  window.App = window.App || {};
  window.App.chat = {
    render: render,
    sendMessage: sendMessage,
    renderMessages: renderMessages,
    resetForNewDataset: resetForNewDataset
  };
})();
