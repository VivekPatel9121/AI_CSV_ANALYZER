/* Insights: rule-based findings list + AI-generated analysis. */
(function () {
  "use strict";

  function esc(value) { return window.App.escapeHtml(value); }

  var generating = false;

  var insightIcons = {
    overview: "bi-clipboard-data",
    data_quality: "bi-shield-exclamation",
    statistics: "bi-calculator",
    business: "bi-graph-up-arrow",
    distribution: "bi-pie-chart",
    correlation: "bi-link-45deg"
  };

  function renderInsight(item) {
    var icon = insightIcons[item.category] || "bi-lightbulb";
    return (
      '<div class="insight-item ' + esc(item.severity || "info") + '">' +
      '<div class="ii-icon"><i class="bi ' + icon + '"></i></div>' +
      '<div class="ii-body"><div class="ii-title">' + esc(item.title || "") + "</div>" +
      '<div class="ii-msg">' + esc(item.message || "") + "</div></div></div>"
    );
  }

  function render() {
    var analysis = window.App.state.currentAnalysis;
    var gate = document.getElementById("ai-insights-gate");
    var content = document.getElementById("ai-insights-content");
    var aiCard = document.getElementById("ai-analysis-card");
    var aiBody = document.getElementById("ai-analysis-body");
    var btn = document.getElementById("ai-generate-btn");

    if (!analysis) { return; }

    // Rule-based insights never require an API key.
    var insights = (analysis.insights || {}).insights || [];
    var list = document.getElementById("rule-insights-list");
    list.innerHTML = insights.length
      ? insights.map(renderInsight).join("")
      : '<div class="empty-state"><p>No rule-based insights available.</p></div>';

    if (window.App.settings.hasApiKey()) {
      gate.hidden = true;
      content.hidden = false;
      if (aiCard) aiCard.hidden = false;
    } else {
      var user = window.App.accounts && window.App.accounts.currentUser();
      var admin = !!user && !user.is_guest && user.role === "ADMIN";
      var gateTitle = gate && gate.querySelector("h3");
      var gateMessage = gate && gate.querySelector("p");
      var connectButton = document.getElementById("ai-gate-connect");
      if (!admin) {
        if (gateTitle) gateTitle.textContent = "AI features are currently unavailable.";
        if (gateMessage) gateMessage.textContent = "Please contact the administrator.";
        if (connectButton) connectButton.hidden = true;
      } else {
        if (gateTitle) gateTitle.textContent = "AI features are unavailable until a Groq API key is configured.";
        if (gateMessage) gateMessage.textContent = "Connect your Groq API key to unlock AI insights and chat.";
        if (connectButton) connectButton.hidden = false;
      }
      // Keep the rule-based insights visible, only hide the AI-generated card.
      gate.hidden = false;
      content.hidden = false;
      if (aiCard) aiCard.hidden = true;
    }

    // Show cached AI analysis if present.
    if (analysis.ai_analysis && aiBody) {
      aiBody.innerHTML = renderMarkdown(analysis.ai_analysis);
    }
  }

  function generate() {
    var id = window.App.state.currentDatasetId;
    var btn = document.getElementById("ai-generate-btn");
    var body = document.getElementById("ai-analysis-body");
    if (!id || generating) return;
    generating = true;
    btn.disabled = true;
    btn.innerHTML = '<span class="spinner-border spinner-border-sm me-1"></span>Analyzing…';
    body.innerHTML = '<div class="d-flex align-items-center gap-2 py-3"><div class="spinner-border spinner-border-sm"></div><span>Generating AI analysis from your data summary…</span></div>';

    window.App.api.post("/api/ai/insights", { dataset_id: id }, { timeoutMs: 120000 })
      .then(function (data) {
        body.innerHTML = renderMarkdown(data.content);
        if (data.sections && data.sections.length) {
          body.innerHTML = data.sections.map(function (s) {
            return '<div class="ai-section"><h4>' + esc(s.title) + "</h4><p>" + renderMarkdown(s.body) + "</p></div>";
          }).join("");
        }
        window.App.state.currentAnalysis.ai_analysis = data.content;
        window.App.toast("AI analysis generated.", "success");
      })
      .catch(function (err) {
        body.innerHTML = '<div class="alert-soft danger"><i class="bi bi-exclamation-circle me-1"></i>' + esc(err.message) + "</div>";
        window.App.toast(err.message, "error");
      })
      .finally(function () {
        generating = false;
        btn.disabled = false;
        btn.innerHTML = '<i class="bi bi-magic me-1"></i>Generate AI Analysis';
      });
  }

  /* Minimal safe markdown-ish renderer (bold, italic, bullets, headings, code). */
  function renderMarkdown(text) {
    if (!text) return "";
    var lines = esc(text).split(/\n/);
    var out = [];
    var inList = false;
    lines.forEach(function (line) {
      line = line.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
      line = line.replace(/\*([^*]+)\*/g, "<em>$1</em>");
      line = line.replace(/`([^`]+)`/g, "<code>$1</code>");
      if (/^\s*[-*•]\s+/.test(line)) {
        if (!inList) { out.push("<ul>"); inList = true; }
        out.push("<li>" + line.replace(/^\s*[-*•]\s+/, "") + "</li>");
        return;
      }
      if (inList) { out.push("</ul>"); inList = false; }
      if (/^\s*#{1,3}\s+/.test(line)) {
        out.push("<h4>" + line.replace(/^\s*#{1,3}\s+/, "") + "</h4>");
      } else if (/^\d+\.\s+/.test(line)) {
        out.push("<p>" + line + "</p>");
      } else if (line.trim() === "") {
        out.push("");
      } else {
        out.push("<p>" + line + "</p>");
      }
    });
    if (inList) out.push("</ul>");
    return out.join("\n");
  }

  document.addEventListener("DOMContentLoaded", function () {
    var btn = document.getElementById("ai-generate-btn");
    if (btn) btn.addEventListener("click", generate);
  });

  window.App = window.App || {};
  window.App.insights = {
    render: render,
    generate: generate,
    renderMarkdown: renderMarkdown
  };
})();
