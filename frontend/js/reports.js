/* Reports: generate, preview and download PDF/CSV reports.
 *
 * Flow states for the primary "Generate Report" button:
 *   idle       — no dataset or dataset not analyzed yet (button disabled)
 *   generating — request in flight (button disabled, spinner)
 *   success    — report generated (Download Report shown)
 *   error      — generation failed (friendly message, button re-enabled)
 */
(function () {
  "use strict";

  function esc(value) { return window.App.escapeHtml(value); }

  var flowState = { phase: "idle", report: null, errorMessage: "" };
  var lastDatasetId = null;

  // ---------- Helpers ---------- //
  function currentDatasetId() {
    return window.App.state.currentDatasetId;
  }

  function isAnalyzed() {
    var meta = window.App.state.currentDatasetMeta;
    if (meta) {
      return meta.analysis_status === "completed" || meta.analysis_status === "analyzed";
    }
    return !!window.App.state.currentAnalysis;
  }

  function setPhase(phase, report, errorMessage) {
    flowState.phase = phase;
    flowState.report = report || null;
    flowState.errorMessage = errorMessage || "";
  }

  // ---------- Rendering ---------- //
  function render() {
    var id = currentDatasetId();
    if (id !== lastDatasetId) {
      setPhase("idle", null);
      lastDatasetId = id;
    }
    renderFlow();
    renderHistory();
    renderPreview();
    wireQuickExport();
  }

  function renderFlow() {
    var btn = document.getElementById("generate-report");
    var statusEl = document.getElementById("report-status");
    var downloadBtn = document.getElementById("download-report");
    if (!btn || !statusEl) return;

    var analyzed = isAnalyzed();
    var id = currentDatasetId();

    if (flowState.phase === "generating") {
      btn.disabled = true;
      btn.innerHTML = '<span class="spinner-border spinner-border-sm me-1"></span>Generating Report...';
      statusEl.innerHTML =
        '<div class="report-message working"><i class="bi bi-hourglass-split me-1"></i>Generating your report from the analyzed dataset...</div>';
      if (downloadBtn) downloadBtn.hidden = true;
      return;
    }

    btn.innerHTML = '<i class="bi bi-file-earmark-arrow-down me-1"></i>Generate Report';

    if (!id || !analyzed) {
      btn.disabled = true;
      statusEl.innerHTML =
        '<div class="report-message muted"><i class="bi bi-info-circle me-1"></i>Analyze a dataset first to generate a report.</div>';
      if (downloadBtn) downloadBtn.hidden = true;
      return;
    }

    if (flowState.phase === "success" && flowState.report) {
      btn.disabled = false;
      statusEl.innerHTML =
        '<div class="report-message success"><i class="bi bi-check-circle me-1"></i>Report generated successfully.</div>';
      if (downloadBtn) {
        downloadBtn.hidden = false;
        downloadBtn.onclick = function () { downloadReport(flowState.report); };
      }
      return;
    }

    if (flowState.phase === "error") {
      btn.disabled = false;
      statusEl.innerHTML =
        '<div class="report-message error"><i class="bi bi-exclamation-circle me-1"></i>' +
        esc(flowState.errorMessage || "Unable to generate report. Please try again.") + "</div>";
      if (downloadBtn) downloadBtn.hidden = true;
      return;
    }

    // Default analyzed/idle state.
    btn.disabled = false;
    statusEl.innerHTML =
      '<div class="report-message success"><i class="bi bi-check-circle me-1"></i>Analysis completed successfully. Your dataset has been analyzed and your report is ready to be generated.</div>';
    if (downloadBtn) downloadBtn.hidden = true;
  }

  function renderPreview() {
    var preview = document.getElementById("report-preview");
    if (!preview) return;
    var analysis = window.App.state.currentAnalysis;
    if (!analysis) {
      preview.innerHTML = '<div class="empty-state"><p>No dataset loaded.</p></div>';
      return;
    }
    var report = buildPreviewObject(analysis);
    preview.innerHTML = '<div class="report-preview-body">' + esc(JSON.stringify(report, null, 2)) + "</div>";
  }

  function renderHistory() {
    var wrap = document.getElementById("report-history");
    var id = currentDatasetId();
    if (!wrap) return;
    if (!id) {
      wrap.innerHTML = '<div class="empty-state"><p>No reports generated for this dataset yet.</p></div>';
      return;
    }
    window.App.api.get("/api/reports", { query: { dataset_id: id } })
      .then(function (data) {
        var reports = data.reports || [];
        if (!reports.length) {
          wrap.innerHTML = '<div class="empty-state"><p>No reports generated for this dataset yet.</p></div>';
          return;
        }
        wrap.innerHTML = reports.map(function (r) {
          var when = r.created_at ? new Date(r.created_at).toLocaleString() : "";
          return (
            '<div class="report-history-item">' +
            '<i class="bi bi-file-earmark-' + (r.report_format === "pdf" ? "pdf" : "text") + ' report-history-icon"></i>' +
            '<div class="min-w-0"><div class="rh-name">' + esc(r.filename) + "</div>" +
            '<div class="rh-meta">' + esc((r.report_format || "pdf").toUpperCase()) + " &middot; " + esc(when || "unknown date") + "</div></div>" +
            '<button class="btn btn-sm btn-outline-primary ms-auto report-history-download" data-id="' + r.id + '" data-name="' + esc(r.filename) + '"><i class="bi bi-download me-1"></i>Download</button>' +
            "</div>"
          );
        }).join("");
        wrap.querySelectorAll(".report-history-download").forEach(function (btn) {
          btn.addEventListener("click", function () {
            downloadReport({
              id: parseInt(btn.getAttribute("data-id"), 10),
              filename: btn.getAttribute("data-name") || "AI_CSV_Analysis_Report.pdf"
            });
          });
        });
      })
      .catch(function (err) {
        wrap.innerHTML = '<div class="empty-state"><p>' + esc(err.message || "Could not load report history.") + "</p></div>";
      });
  }

  function wireQuickExport() {
    var buttons = document.querySelectorAll(".report-download");
    buttons.forEach(function (btn) {
      btn.onclick = function () { download(btn.getAttribute("data-format")); };
    });
  }

  // ---------- Generate flow ---------- //
  function generateReport() {
    var id = currentDatasetId();
    if (!id || !isAnalyzed()) {
      setPhase("error", null);
      renderFlow();
      window.App.toast("Analyze a dataset first to generate a report.", "warning");
      return;
    }
    setReportLoading();
    window.App.api.post("/api/reports/generate", { dataset_id: id }, { timeoutMs: 120000 })
      .then(function (data) {
        showReportSuccess({
          id: data.report_id,
          filename: data.filename,
          download_url: data.download_url
        });
      })
      .catch(function (err) {
        showReportError(err);
      });
  }

  function setReportLoading() {
    setPhase("generating", null);
    renderFlow();
  }

  function showReportSuccess(report) {
    setPhase("success", report);
    renderFlow();
    renderHistory();
    window.App.toast("Report generated successfully.", "success");
  }

  function showReportError(error) {
    var message = error && error.message ? error.message : "Unable to generate report. Please try again.";
    setPhase("error", null, message);
    renderFlow();
    window.App.toast(message, "error");
  }

  // ---------- Download ---------- //
  function downloadReport(report) {
    if (!report || !report.id) {
      window.App.toast("No report available to download.", "warning");
      return;
    }
    var url = window.App.api.base + "/api/reports/download/" + report.id;
    window.App.showLoading();
    fetchBlob(url, "GET")
      .then(function (blob) {
        var a = document.createElement("a");
        var objUrl = URL.createObjectURL(blob);
        a.href = objUrl;
        a.download = report.filename || "AI_CSV_Analysis_Report.pdf";
        document.body.appendChild(a);
        a.click();
        a.remove();
        setTimeout(function () { URL.revokeObjectURL(objUrl); }, 4000);
        window.App.toast("Report downloaded.", "success");
      })
      .catch(function (err) {
        window.App.toast(err.message || "Download failed.", "error");
      })
      .finally(function () {
        window.App.hideLoading();
      });
  }

  // Quick-export cards (PDF / CSV) streamed directly from the backend.
  function download(format) {
    var id = currentDatasetId();
    if (!id) { window.App.toast("No dataset selected.", "warning"); return; }
    if (!isAnalyzed()) {
      window.App.toast("Analyze a dataset first to generate a report.", "warning");
      return;
    }
    window.App.showLoading();
    var url = window.App.api.base + "/api/reports?dataset_id=" + id + "&report_format=" + encodeURIComponent(format);
    fetchBlob(url, "POST")
      .then(function (blob) {
        var a = document.createElement("a");
        var objUrl = URL.createObjectURL(blob);
        a.href = objUrl;
        a.download = "AI_CSV_Analysis_Report." + format;
        document.body.appendChild(a);
        a.click();
        a.remove();
        setTimeout(function () { URL.revokeObjectURL(objUrl); }, 4000);
        window.App.toast(format.toUpperCase() + " report downloaded.", "success");
      })
      .catch(function (err) {
        window.App.toast(err.message || "Download failed.", "error");
      })
      .finally(function () {
        window.App.hideLoading();
      });
  }

  function fetchBlob(url, method) {
    var full = new URL(url, window.location.origin);
    return window.App.api.authorizedFetch(full.toString(), {
      method: method || "GET",
      credentials: "same-origin"
    })
      .then(function (response) {
        if (!response.ok) {
          return response.text().then(function (t) {
            var data = null;
            try { data = JSON.parse(t); } catch (e) { /* not json */ }
            var err = data && data.error ? data.error : { message: "Download failed (" + response.status + ")" };
            throw new Error(err.message);
          });
        }
        return response.blob();
      });
  }

  function buildPreviewObject(analysis) {
    return {
      report: "AI CSV Analyzer",
      dataset: analysis.dataset || {},
      metadata: analysis.metadata || {},
      quality: analysis.quality || {},
      kpis: analysis.kpis || [],
      correlations: analysis.correlations || [],
      insights: (analysis.insights || {}).insights || [],
      ai_analysis: analysis.ai_analysis || null
    };
  }

  // ---------- Boot ---------- //
  document.addEventListener("DOMContentLoaded", function () {
    var generateBtn = document.getElementById("generate-report");
    if (generateBtn) generateBtn.addEventListener("click", generateReport);
  });

  window.App = window.App || {};
  window.App.reports = {
    render: render,
    updateState: renderFlow,
    generateReport: generateReport,
    downloadReport: downloadReport,
    setReportLoading: setReportLoading,
    showReportSuccess: showReportSuccess,
    showReportError: showReportError,
    download: download,
    buildPreviewObject: buildPreviewObject,
    isAnalyzed: isAnalyzed
  };
})();
