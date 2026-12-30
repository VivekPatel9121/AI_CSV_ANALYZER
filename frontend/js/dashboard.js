/* Dashboard: loads analysis data and renders overview, preview, quality and statistics. */
(function () {
  "use strict";

  function esc(value) {
    return window.App.escapeHtml(value);
  }

  function fmtNumber(value, format, currencyCode) {
    if (value === null || value === undefined || value === "") return "—";
    var n = typeof value === "number" ? value : Number(value);
    if (isNaN(n)) return String(value);
    if (format === "currency" && currencyCode) {
      if (window.App.charts && window.App.charts.formatCurrency) {
        return window.App.charts.formatCurrency(n, currencyCode);
      }
    }
    if (Math.abs(n) >= 1000000) return n.toLocaleString(undefined, { maximumFractionDigits: 2 });
    if (Math.abs(n) >= 100) return n.toLocaleString(undefined, { maximumFractionDigits: 0 });
    return n.toLocaleString(undefined, { maximumFractionDigits: 3 });
  }

  function fmtValue(value, format, currencyCode) {
    if (value === null || value === undefined || value === "") return "—";
    if (typeof value === "boolean") return value ? "true" : "false";
    return fmtNumber(value, format, currencyCode);
  }

  function typeBadge(type) {
    var map = { numeric: "numeric", categorical: "categorical", date: "date", boolean: "boolean", text: "text", constant: "constant" };
    var label = map[type] || "text";
    return '<span class="badge-soft badge-' + label + '">' + label + "</span>";
  }

  var kpiIcons = {
    table: "table", columns: "layout-three-columns", exclamation: "exclamation-triangle",
    copy: "files", cash: "cash-stack", "graph-up": "graph-up-arrow", boxes: "boxes",
    tag: "tag", trophy: "trophy", calendar: "calendar"
  };

  // ---------- Load & overview ---------- //
  function load(datasetId) {
    if (!datasetId) return Promise.resolve(false);
    var sequence = ++loadSequence;
    previewOffset = 0;
    window.App.showLoading();
    return Promise.all([
      window.App.api.get("/api/datasets/" + datasetId + "/analysis"),
      window.App.datasets.refresh()
    ])
      .then(function (results) {
        if (sequence !== loadSequence) return false;
        var analysis = results[0] && results[0].data;
        var datasets = results[1] || [];
        var meta = datasets.filter(function (d) { return d.id === datasetId; })[0];
        if (!analysis || !analysis.metadata || !meta) {
          throw new Error("The dataset analysis could not be loaded completely.");
        }

        window.App.state.currentAnalysis = analysis;
        window.App.state.currentDatasetId = datasetId;
        window.App.state.currentDatasetMeta = meta;
        window.App.saveLastDatasetId(datasetId);
        renderOverview();
        renderQuality();
        renderStatistics();
        window.App.insights.render();
        document.getElementById("dataset-chip-name").textContent =
          (meta.is_demo ? "(Demo) " : "") + meta.original_filename;
        var analyzed = meta.analysis_status === "completed" || meta.analysis_status === "analyzed";
        var overviewBtn = document.getElementById("overview-report-btn");
        if (overviewBtn) overviewBtn.disabled = !analyzed;
        if (window.App.reports && window.App.reports.updateState) {
          window.App.reports.updateState();
        }
        return true;
      })
      .finally(function () {
        window.App.hideLoading();
      });
  }

  function renderOverview() {
    var analysis = window.App.state.currentAnalysis;
    if (!analysis) return;

    var meta = analysis.metadata || {};
    document.getElementById("overview-subtitle").textContent =
      analysis.dataset && analysis.dataset.original_filename
        ? analysis.dataset.original_filename + " — " + meta.row_count.toLocaleString() + " rows, " + meta.column_count + " columns"
        : meta.row_count.toLocaleString() + " rows, " + meta.column_count + " columns";

    // KPI cards
    var kpis = analysis.kpis || [];
    var colorPool = ["#d4a900", "#0ea5e9", "#10b981", "#f59e0b", "#ef4444", "#8b5cf6", "#06b6d4", "#ec4899"];
    document.getElementById("kpi-grid").innerHTML = kpis.map(function (kpi, i) {
      var color = colorPool[i % colorPool.length];
      var icon = kpiIcons[kpi.icon] || "info-circle";
      var label = kpi.label || "";
      if (/^best category$/i.test(label)) label = "Top Category";
      if (/^(sum|average)\b/i.test(label) && kpi.column && !/\b(revenue|price|cost|amount|sales|salary|income|total)\b/i.test(kpi.column)) {
        label = label.replace(/^sum\b/i, "Sum of").replace(/^average\b/i, "Average of") + " " + kpi.column;
      }
      var shown = typeof kpi.value === "number" && isFinite(kpi.value)
        ? kpi.value.toLocaleString(undefined, { maximumFractionDigits: 2 })
        : fmtValue(kpi.value, kpi.format);
      return (
        '<div class="kpi-card">' +
        '<div class="kpi-icon" style="background:' + color + "1f;color:" + color + '"><i class="bi bi-' + icon + '"></i></div>' +
        '<div class="kpi-label" title="' + esc(label) + '">' + esc(label) + "</div>" +
        '<div class="kpi-value" title="' + esc(shown) + '">' + esc(shown) + "</div>" +
        (kpi.hint ? '<div class="kpi-hint">' + esc(kpi.hint) + "</div>" : "") +
        "</div>"
      );
    }).join("");

    // Column types
    var columns = analysis.columns || [];
    var counts = {};
    columns.forEach(function (c) { counts[c.inferred_type] = (counts[c.inferred_type] || 0) + 1; });
    var typeSummary = Object.keys(counts).map(function (t) {
      return '<span class="badge-soft badge-' + t + ' me-1">' + t + " × " + counts[t] + "</span>";
    }).join(" ");

    document.getElementById("overview-column-types").innerHTML =
      columns.length
        ? '<ul class="column-type-list">' +
          columns.map(function (c) {
            return (
              "<li><span class='ct-name' title='" + esc(c.name) + "'>" + esc(c.name) + "</span>" +
              "<span class='ct-meta'>" + typeBadge(c.inferred_type) + " &middot; " + c.unique_count.toLocaleString() + " unique &middot; " + c.missing_pct + "% missing</span></li>"
            );
          }).join("") + "</ul>" +
          '<div class="mt-2">' + typeSummary + "</div>"
        : '<div class="empty-state"><p>No columns detected.</p></div>';

    // Dataset info
    var quality = analysis.quality || {};
    document.getElementById("overview-dataset-info").innerHTML =
      '<ul class="column-type-list">' +
      "<li><span class='ct-name'>Rows</span><span class='ct-meta'>" + meta.row_count.toLocaleString() + "</span></li>" +
      "<li><span class='ct-name'>Columns</span><span class='ct-meta'>" + meta.column_count + "</span></li>" +
      "<li><span class='ct-name'>Encoding</span><span class='ct-meta'>" + esc(meta.encoding || "utf-8") + "</span></li>" +
      "<li><span class='ct-name'>Delimiter</span><span class='ct-meta'>" + esc(meta.delimiter || ",") + "</span></li>" +
      "<li><span class='ct-name'>Data health score</span><span class='ct-meta'>" + (quality.health_score || 0) + " / 100</span></li>" +
      "<li><span class='ct-name'>Missing cells</span><span class='ct-meta'>" + (quality.total_missing || 0).toLocaleString() + " (" + (quality.missing_pct || 0) + "%)</span></li>" +
      "<li><span class='ct-name'>Duplicate rows</span><span class='ct-meta'>" + (quality.duplicate_rows || 0).toLocaleString() + "</span></li>" +
      "</ul>";

    // Semantics
    var semantics = analysis.semantics || {};
    var semanticList = Object.keys(semantics).filter(function (k) { return semantics[k]; });
    document.getElementById("overview-semantics").innerHTML = semanticList.length
      ? '<div class="semantic-grid">' +
        semanticList.map(function (role) {
          return (
            '<div class="semantic-tag" title="' + esc(role) + " → " + esc(semantics[role]) + '">' +
            '<i class="bi bi-crosshair"></i><span class="st-role">' + esc(role) + "</span>" +
            '<span class="st-name">' + esc(semantics[role]) + "</span></div>"
          );
        }).join("") + "</div>"
      : '<div class="empty-state"><p>No semantic roles detected for this dataset.</p></div>';

    // Correlations
    var correlations = analysis.correlations || [];
    document.getElementById("overview-correlations").innerHTML = correlations.length
      ? correlations.slice(0, 8).map(function (pair) {
        var a = pair[0], b = pair[1], r = pair[2];
        var width = Math.min(100, Math.abs(r) * 100);
        return (
          '<div class="corr-item">' +
          '<div class="corr-label">' + esc(a) + " / " + esc(b) + "</div>" +
          '<div class="corr-bar"><span style="width:' + width + '%"></span></div>' +
          "<div class='corr-r'><b>" + (r > 0 ? "+" : "") + r.toFixed(2) + "</b></div>" +
          "</div>"
        );
      }).join("")
      : '<div class="empty-state"><p>Not enough numeric columns to compute correlations.</p></div>';
  }

  // ---------- Data quality ---------- //
  function renderQuality() {
    var analysis = window.App.state.currentAnalysis;
    if (!analysis) return;
    var quality = analysis.quality || {};
    var score = quality.health_score || 0;

    var ring = document.querySelector("#quality-ring .ring");
    ring.style.setProperty("--p", score);
    ring.querySelector("span").textContent = Math.round(score);
    document.getElementById("quality-ring-label").textContent = score >= 85 ? "Excellent quality" : score >= 70 ? "Good quality" : score >= 50 ? "Fair quality" : "Poor quality";

    var comps = quality.components || {};
    var labels = { completeness: "Completeness", duplicates: "Duplicates", consistency: "Type consistency", uniqueness: "Uniqueness" };
    document.getElementById("quality-components").innerHTML = Object.keys(labels).map(function (key) {
      var value = comps[key] !== undefined ? comps[key] : 0;
      return (
        '<div class="component-row">' +
        '<div class="comp-name">' + labels[key] + "</div>" +
        '<div class="comp-track"><span style="width:' + value + '%"></span></div>' +
        '<div class="comp-value">' + Math.round(value) + "</div></div>"
      );
    }).join("");

    var warnings = quality.warnings || [];
    var warnHtml = warnings.length
      ? warnings.map(function (w) {
        var icons = { danger: "bi-x-octagon", warning: "bi-exclamation-triangle", info: "bi-info-circle" };
        return (
          '<div class="warning-item ' + w.severity + '">' +
          '<div class="wi-icon"><i class="bi ' + (icons[w.severity] || icons.info) + '"></i></div>' +
          '<div class="wi-msg">' + esc(w.message) + "</div></div>"
        );
      }).join("")
      : '<div class="empty-state"><i class="bi bi-shield-check"></i><p>No data-quality warnings found. Your dataset looks clean.</p></div>';
    document.getElementById("quality-warnings").innerHTML = warnHtml;
  }

  // ---------- Preview (paginated) ---------- //
  var previewOffset = 0;
  var previewLimit = 15;
  var loadSequence = 0;

  function renderPreview() {
    var id = window.App.state.currentDatasetId;
    if (!id) return;
    var analysis = window.App.state.currentAnalysis || {};
    var monetaryColumns = (analysis.metadata || {}).monetary_columns || [];
    var currencyByColumn = (analysis.metadata || {}).currency_by_column || {};
    var wrap = document.getElementById("preview-table-wrap");
    var metaEl = document.getElementById("preview-meta");
    wrap.innerHTML = '<div class="skeleton" style="height:220px"></div>';

    window.App.api.get("/api/datasets/" + id + "/preview", { query: { offset: previewOffset, limit: previewLimit } })
      .then(function (data) {
        if (id !== window.App.state.currentDatasetId) return;
        metaEl.innerHTML = '<span class="badge-soft badge-text">' + data.total_rows.toLocaleString() + " rows</span> <span class='badge-soft badge-numeric'>" + data.headers.length + " columns</span>";

        var html = '<table class="table"><thead><tr><th>#</th>' +
          data.headers.map(function (h) { return "<th>" + esc(h) + "</th>"; }).join("") + "</tr></thead><tbody>" +
          data.rows.map(function (row) {
            return "<tr><td>" + row.index + "</td>" + row.cells.map(function (c, columnIndex) {
              var columnName = data.headers[columnIndex];
              var isMoney = monetaryColumns.indexOf(columnName) >= 0;
              var text = c === null || c === undefined ? '<span class="text-muted">NULL</span>' : esc(isMoney ? fmtNumber(c, "currency", currencyByColumn[columnName]) : String(c));
              return "<td>" + text + "</td>";
            }).join("") + "</tr>";
          }).join("") + "</tbody></table>";

        if (!data.rows.length) {
          html = '<div class="empty-state"><p>No rows in this page.</p></div>';
        }
        wrap.innerHTML = html;

        var pageInfo = data.total_rows
          ? (data.offset + 1) + "–" + Math.min(data.offset + data.limit, data.total_rows) + " of " + data.total_rows.toLocaleString()
          : "0 of 0";
        document.getElementById("preview-pagination").innerHTML =
          '<small>' + pageInfo + "</small>" +
          '<div class="d-flex gap-2">' +
          '<button class="btn btn-sm btn-outline-secondary" id="prev-page"' + (previewOffset === 0 ? " disabled" : "") + '><i class="bi bi-chevron-left"></i> Previous</button>' +
          '<button class="btn btn-sm btn-outline-secondary" id="next-page"' + (data.has_more ? "" : " disabled") + '>Next <i class="bi bi-chevron-right"></i></button>' +
          "</div>";
        document.getElementById("prev-page").addEventListener("click", function () {
          previewOffset = Math.max(0, previewOffset - previewLimit);
          renderPreview();
        });
        document.getElementById("next-page").addEventListener("click", function () {
          previewOffset += previewLimit;
          renderPreview();
        });
      })
      .catch(function (err) {
        wrap.innerHTML = '<div class="empty-state"><p>' + esc(err.message) + "</p></div>";
      });
  }

  // ---------- Statistics tables ---------- //
  function renderStatistics() {
    var analysis = window.App.state.currentAnalysis;
    var body = document.getElementById("statistics-body");
    if (!analysis) {
      body.innerHTML = '<div class="empty-state"><p>No data.</p></div>';
      return;
    }
    var stats = analysis.statistics || {};
    var blocks = "";

    var numeric = stats.numeric || {};
    if (Object.keys(numeric).length) {
      blocks += '<div class="stat-block"><h3><i class="bi bi-calculator me-1"></i>Numeric columns</h3>' +
        '<div class="table-responsive"><table class="stat-table table"><thead><tr>' +
        "<th>Column</th><th>Count</th><th>Mean</th><th>Median</th><th>Std dev</th><th>Min</th><th>Q1</th><th>Q3</th><th>Max</th><th>Sum</th><th>Outliers</th></tr></thead><tbody>" +
        Object.keys(numeric).map(function (name) {
          var s = numeric[name];
          return "<tr>" +
            "<td><b>" + esc(name) + "</b>" + currencySelector(name, analysis) + "</td>" +
            "<td>" + fmtNumber(s.count) + "</td>" +
            "<td>" + fmtNumber(s.mean, "currency", (analysis.metadata.currency_by_column || {})[name]) + "</td>" +
            "<td>" + fmtNumber(s.median, "currency", (analysis.metadata.currency_by_column || {})[name]) + "</td>" +
            "<td>" + fmtNumber(s.std, "currency", (analysis.metadata.currency_by_column || {})[name]) + "</td>" +
            "<td>" + fmtNumber(s.min, "currency", (analysis.metadata.currency_by_column || {})[name]) + "</td>" +
            "<td>" + fmtNumber(s.q1, "currency", (analysis.metadata.currency_by_column || {})[name]) + "</td>" +
            "<td>" + fmtNumber(s.q3, "currency", (analysis.metadata.currency_by_column || {})[name]) + "</td>" +
            "<td>" + fmtNumber(s.max, "currency", (analysis.metadata.currency_by_column || {})[name]) + "</td>" +
            "<td>" + fmtNumber(s.sum, "currency", (analysis.metadata.currency_by_column || {})[name]) + "</td>" +
            "<td>" + fmtNumber(s.outliers, "integer") + "</td></tr>";
        }).join("") + "</tbody></table></div></div>";
    }

    var categorical = stats.categorical || {};
    if (Object.keys(categorical).length) {
      blocks += '<div class="stat-block"><h3><i class="bi bi-tags me-1"></i>Categorical columns</h3>' +
        '<div class="table-responsive"><table class="stat-table table"><thead><tr>' +
        "<th>Column</th><th>Unique</th><th>Most frequent</th><th>Count</th><th>Share</th></tr></thead><tbody>" +
        Object.keys(categorical).map(function (name) {
          var s = categorical[name];
          return "<tr>" +
            "<td><b>" + esc(name) + "</b></td>" +
            "<td>" + fmtNumber(s.unique) + "</td>" +
            "<td>" + esc(s.mode) + "</td>" +
            "<td>" + fmtNumber(s.mode_count) + "</td>" +
            "<td>" + fmtNumber(s.mode_pct) + "%</td></tr>";
        }).join("") + "</tbody></table></div></div>";
    }

    var dates = stats.date || {};
    if (Object.keys(dates).length) {
      blocks += '<div class="stat-block"><h3><i class="bi bi-calendar3 me-1"></i>Date columns</h3>' +
        '<div class="table-responsive"><table class="stat-table table"><thead><tr>' +
        "<th>Column</th><th>Min</th><th>Max</th><th>Span (days)</th><th>Count</th></tr></thead><tbody>" +
        Object.keys(dates).map(function (name) {
          var s = dates[name];
          return "<tr>" +
            "<td><b>" + esc(name) + "</b></td>" +
            "<td>" + esc((s.min || "").slice(0, 10)) + "</td>" +
            "<td>" + esc((s.max || "").slice(0, 10)) + "</td>" +
            "<td>" + fmtNumber(s.range_days) + "</td>" +
            "<td>" + fmtNumber(s.count) + "</td></tr>";
        }).join("") + "</tbody></table></div></div>";
    }

    var booleans = stats.boolean || {};
    if (Object.keys(booleans).length) {
      blocks += '<div class="stat-block"><h3><i class="bi bi-toggle-on me-1"></i>Boolean columns</h3>' +
        '<div class="table-responsive"><table class="stat-table table"><thead><tr>' +
        "<th>Column</th><th>True</th><th>False</th><th>Missing</th></tr></thead><tbody>" +
        Object.keys(booleans).map(function (name) {
          var s = booleans[name];
          return "<tr><td><b>" + esc(name) + "</b></td><td>" + fmtNumber(s.true_count) + "</td><td>" + fmtNumber(s.false_count) + "</td><td>" + fmtNumber(s.missing) + "</td></tr>";
        }).join("") + "</tbody></table></div></div>";
    }

    if (!blocks) {
      blocks = '<div class="empty-state"><p>No statistics available.</p></div>';
    }
    body.innerHTML = blocks;
    Array.prototype.forEach.call(body.querySelectorAll(".currency-select"), function (select) {
      select.addEventListener("change", function () {
        var map = Object.assign({}, analysis.metadata.currency_by_column || {});
        map[select.getAttribute("data-column")] = select.value || null;
        select.disabled = true;
        window.App.api.post("/api/datasets/" + window.App.state.currentDatasetId + "/currency", { currency_by_column: map })
          .then(function (response) {
            analysis.metadata.currency_by_column = response.currency_by_column;
            analysis.kpis.forEach(function (kpi) { if (kpi.column) kpi.currency_code = response.currency_by_column[kpi.column] || null; });
            if (response.insights) analysis.insights = response.insights;
            renderOverview();
            window.App.insights.render();
            renderStatistics();
          })
          .catch(function (error) { window.App.toast(error.message, "error"); renderStatistics(); })
          .finally(function () { select.disabled = false; });
      });
    });
  }

  function currencySelector(name, analysis) {
    if ((analysis.metadata.monetary_columns || []).indexOf(name) < 0) return "";
    var selected = (analysis.metadata.currency_by_column || {})[name] || "";
    var options = [["", "Unknown"], ["INR", "INR"], ["USD", "USD"], ["EUR", "EUR"], ["GBP", "GBP"], ["AED", "AED"]];
    return '<select class="form-select form-select-sm d-inline-block ms-2 currency-select" style="width:auto" aria-label="Currency for ' + esc(name) + '" data-column="' + esc(name) + '">' + options.map(function (item) { return '<option value="' + item[0] + '"' + (selected === item[0] ? " selected" : "") + '>' + item[1] + "</option>"; }).join("") + "</select>";
  }

  document.addEventListener("DOMContentLoaded", function () {
    var build = document.getElementById("chart-build-btn");
    if (build) build.addEventListener("click", function () {
      window.App.charts.buildCustomChart();
    });
    var reset = document.getElementById("chart-reset-btn");
    if (reset) reset.addEventListener("click", function () {
      var wrap = document.getElementById("chart-custom-wrap");
      wrap.hidden = true;
      window.App.charts.destroy("custom");
      window.App.charts.populateSelectors();
    });
  });

  window.App = window.App || {};
  window.App.dashboard = {
    load: load,
    renderOverview: renderOverview,
    renderQuality: renderQuality,
    renderStatistics: renderStatistics,
    renderPreview: renderPreview,
    fmtNumber: fmtNumber,
    fmtValue: fmtValue,
    esc: esc,
    typeBadge: typeBadge
  };
})();
