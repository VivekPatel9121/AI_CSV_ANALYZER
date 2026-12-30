/* Charts: Chart.js management, automatic recommended charts, custom builder. */
(function () {
  "use strict";

  var PALETTE = ["#2563eb", "#dc2626", "#059669", "#7c3aed", "#ea580c", "#0891b2", "#be185d", "#4d7c0f", "#9333ea", "#475569"];
  var categoryColors = Object.create(null);
  var nextCategoryColor = 0;
  var autoRenderSequence = 0;

  function isDark() {
    return (document.documentElement.getAttribute("data-theme") || "light") === "dark";
  }

  function themeColors() {
    return {
      grid: isDark() ? "rgba(255,255,255,.08)" : "rgba(0,0,0,.06)",
      tick: isDark() ? "#888888" : "#6b6b6b",
      legend: isDark() ? "#f0f0f0" : "#111111"
    };
  }

  function setGlobalDefaults() {
    if (!window.Chart) return;
    var tc = themeColors();
    Chart.defaults.color = tc.tick;
    Chart.defaults.borderColor = tc.grid;
    Chart.defaults.font.family = getComputedStyle(document.body).fontFamily;
    Chart.defaults.plugins.legend.labels.usePointStyle = true;
    Chart.defaults.plugins.legend.labels.boxWidth = 8;
    Chart.defaults.plugins.tooltip.backgroundColor = isDark() ? "#161616" : "#111111";
    Chart.defaults.plugins.tooltip.titleColor = isDark() ? "#f0f0f0" : "#ffffff";
    Chart.defaults.plugins.tooltip.bodyColor = isDark() ? "#c0c0c0" : "#cccccc";
    Chart.defaults.plugins.tooltip.borderColor = isDark() ? "#333" : "#333";
    Chart.defaults.plugins.tooltip.borderWidth = 1;
    Chart.defaults.plugins.tooltip.padding = 10;
    Chart.defaults.animation.duration = 500;
  }

  function makeChart(canvasId, config) {
    var canvas = document.getElementById(canvasId);
    if (!canvas || !window.Chart) return null;
    destroy(canvasId);
    var chart = new Chart(canvas, config);
    window.App.state.chartInstances[canvasId] = chart;
    return chart;
  }

  function destroy(canvasId) {
    var inst = window.App.state.chartInstances[canvasId];
    if (inst) {
      inst.destroy();
      delete window.App.state.chartInstances[canvasId];
    }
  }

  function colorForCategory(label) {
    var key = String(label);
    if (Object.prototype.hasOwnProperty.call(categoryColors, key)) {
      return categoryColors[key];
    }
    var index = nextCategoryColor++;
    var color = index < PALETTE.length
      ? PALETTE[index]
      : "hsl(" + Math.round(((index - PALETTE.length) * 137.508) % 360) + ", 65%, 42%)";
    categoryColors[key] = color;
    return color;
  }

  function colorsForCategories(labels) {
    return labels.map(colorForCategory);
  }

  function formatCurrency(value, currencyCode) {
    var locale = { INR: "en-IN", USD: "en-US", EUR: "en-IE", GBP: "en-GB", AED: "en-AE" }[currencyCode];
    try {
      return Number(value).toLocaleString(locale, {
        style: "currency", currency: currencyCode,
        minimumFractionDigits: 2, maximumFractionDigits: 2
      });
    } catch (error) {
      return Number(value).toLocaleString(undefined, { maximumFractionDigits: 2 });
    }
  }

  function refresh() {
    setGlobalDefaults();
    Object.keys(window.App.state.chartInstances).forEach(function (id) {
      var inst = window.App.state.chartInstances[id];
      if (inst) {
        inst.options.plugins.legend.labels.color = themeColors().legend;
        inst.options.scales && inst.options.scales.x && (inst.options.scales.x.ticks.color = themeColors().tick);
        inst.options.scales && inst.options.scales.y && (inst.options.scales.y.ticks.color = themeColors().tick);
        inst.update();
      }
    });
  }

  function baseConfig(type, labels, datasets, note, currencyCode, xCurrencyCode) {
    var tc = themeColors();
    var chartType = type === "area" ? "line" : type;
    var cfg = {
      type: chartType,
      data: {
        labels: labels,
        datasets: datasets.map(function (ds, i) {
          var color = ds.color || PALETTE[i % PALETTE.length];
          var perCategory = datasets.length === 1 &&
            (chartType === "bar" || chartType === "doughnut" || chartType === "pie");
          var pointColors = perCategory ? colorsForCategories(labels) : null;
          return Object.assign({
            label: ds.label,
            data: ds.data,
            backgroundColor: ds.backgroundColor || (pointColors || (chartType === "line" ? color + "55" : color + "cc")),
            borderColor: pointColors || color,
            borderWidth: chartType === "line" ? 2.5 : 1,
            pointRadius: chartType === "line" ? 2 : 2,
            fill: type === "area"
          }, ds);
        })
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: {
          legend: {
            labels: { color: tc.legend },
            display: datasets.length > 1 || chartType === "doughnut"
          },
          tooltip: { callbacks: { label: function (context) {
            var label = context.dataset.label ? context.dataset.label + ": " : "";
            var amount = currencyCode ? window.App.dashboard.fmtNumber(context.parsed.y !== undefined ? context.parsed.y : context.parsed, "currency", currencyCode) : context.formattedValue;
            var xValue = xCurrencyCode && context.parsed.x !== undefined ? " (X: " + window.App.dashboard.fmtNumber(context.parsed.x, "currency", xCurrencyCode) + ")" : "";
            return label + amount + xValue;
          } } }
        },
        scales: (chartType === "doughnut" || chartType === "pie") ? {} : {
          x: { ticks: { color: tc.tick, maxRotation: 45, autoSkip: true, callback: function (value) { var raw = this.getLabelForValue(value); return xCurrencyCode ? window.App.dashboard.fmtNumber(raw, "currency", xCurrencyCode) : raw; } }, grid: { color: tc.grid } },
          y: { ticks: { color: tc.tick, callback: function (value) { return currencyCode ? window.App.dashboard.fmtNumber(value, "currency", currencyCode) : value; } }, grid: { color: tc.grid }, beginAtZero: true }
        }
      }
    };
    if (note) cfg.options.plugins.title = { display: true, text: note, color: tc.legend, font: { size: 12 } };
    return cfg;
  }

  // ---------- Auto-recommended charts ---------- //
  function renderAutoCharts() {
    var sequence = ++autoRenderSequence;
    var datasetId = window.App.state.currentDatasetId;
    var analysis = window.App.state.currentAnalysis;
    var wrap = document.getElementById("viz-auto");
    Object.keys(window.App.state.chartInstances).forEach(function (id) {
      if (id.indexOf("auto-chart-") === 0) destroy(id);
    });
    if (!analysis) { wrap.innerHTML = '<div class="empty-state"><p>No data.</p></div>'; return; }

    var stats = analysis.statistics || {};
    var columns = analysis.columns || [];
    var colTypes = {};
    columns.forEach(function (c) { colTypes[c.name] = c.inferred_type; });

    var numericCols = Object.keys(stats.numeric || {});
    var categoricalCols = Object.keys(stats.categorical || {});
    var dateCols = Object.keys(stats.date || {});
    var semantics = analysis.semantics || {};

    var plans = [];

    // Date + numeric -> line chart
    var dateCol = semantics.date || dateCols[0];
    var revenueCol = semantics.revenue || numericCols[0];
    if (dateCol && revenueCol && colTypes[dateCol] === "date") {
      plans.push({ chart_type: "line", x: dateCol, value: revenueCol, aggregate: "sum", title: revenueCol + " over " + dateCol, note: "Aggregated " + revenueCol + " by " + dateCol });
    }

    // Category + numeric -> bar
    var categoryCol = semantics.category || categoricalCols[0];
    if (categoryCol && revenueCol && categoryCol !== revenueCol) {
      plans.push({ chart_type: "bar", x: categoryCol, value: revenueCol, aggregate: "sum", title: revenueCol + " by " + categoryCol, note: "Top categories by total " + revenueCol });
    }

    // Category distribution -> doughnut
    if (categoryCol) {
      plans.push({ chart_type: "doughnut", x: categoryCol, value: null, aggregate: "count", title: categoryCol + " distribution", note: "Distribution of values in " + categoryCol });
    }

    // Numeric + numeric -> scatter
    if (numericCols.length >= 2) {
      plans.push({ chart_type: "scatter", x: numericCols[0], y: numericCols[1], title: numericCols[0] + " vs " + numericCols[1], note: "Relationship between " + numericCols[0] + " and " + numericCols[1] });
    }

    // Histograms for up to 3 numeric columns
    numericCols.slice(0, 3).forEach(function (col, i) {
      if (plans.length >= 5 && i > 0) return;
      plans.push({ chart_type: "histogram", value: col, title: "Distribution of " + col, note: "Histogram of " + col });
    });

    if (!plans.length) {
      wrap.innerHTML = '<div class="empty-state"><p>Not enough data to recommend charts. Use the custom builder below.</p></div>';
      return;
    }

    // De-duplicate identical plans
    var seen = {};
    plans = plans.filter(function (p) {
      var key = p.chart_type + "|" + (p.x || "") + "|" + (p.y || "") + "|" + (p.value || "");
      if (seen[key]) return false;
      seen[key] = true;
      return true;
    }).slice(0, 6);

    wrap.innerHTML = '<div class="chart-grid">' + plans.map(function (p, i) {
      return (
        '<div class="card chart-card" data-plan="' + i + '">' +
        '<div class="card-header"><span>' + esc(p.title || "Chart") + '</span></div>' +
        '<div class="chart-canvas-wrap"><canvas id="auto-chart-' + i + '"></canvas></div>' +
        '</div>'
      );
    }).join("") + "</div>";

    plans.forEach(function (p, i) {
      window.App.api.post("/api/datasets/" + datasetId + "/chart-data", {
        chart_type: p.chart_type, x: p.x || null, y: p.y || null, value: p.value || null,
        aggregate: p.aggregate || "sum", limit: 12
      }).then(function (data) {
        if (sequence !== autoRenderSequence || datasetId !== window.App.state.currentDatasetId) return;
        var labels = data.labels || [];
        var series = mapChartSeries(data);
        var cfg = baseConfig(mapChartType(data.chart_type), labels, series, data.note || p.note || "", data.currency_code, data.x_currency_code);
        makeChart("auto-chart-" + i, cfg);
      }).catch(function (err) {
        if (sequence !== autoRenderSequence || datasetId !== window.App.state.currentDatasetId) return;
        var canvas = document.getElementById("auto-chart-" + i);
        if (canvas && canvas.parentElement) {
          canvas.parentElement.innerHTML = '<div class="empty-state"><p>' + esc(err.message) + "</p></div>";
        }
      });
    });
  }

  function mapChartSeries(data) {
    return (data.datasets || []).map(function (ds) {
      var values = ds.data || [];
      if (data.chart_type === "scatter") {
        values = values.map(function (value, index) {
          return { x: (data.labels || [])[index], y: value };
        });
      }
      return { label: ds.label, data: values };
    });
  }

  function mapChartType(type) {
    if (type === "histogram") return "bar";
    if (type === "area") return "line";
    return type;
  }

  // ---------- Selectors & custom builder ---------- //
  function populateSelectors() {
    var analysis = window.App.state.currentAnalysis;
    if (!analysis) return;
    var cols = (analysis.columns || []).map(function (c) { return c.name; });
    var xSel = document.getElementById("chart-x");
    var ySel = document.getElementById("chart-y");
    xSel.innerHTML = cols.map(function (c) { return '<option value="' + esc(c) + '">' + esc(c) + "</option>"; }).join("");
    ySel.innerHTML = '<option value="">— none (count) —</option>' + cols.map(function (c) { return '<option value="' + esc(c) + '">' + esc(c) + "</option>"; }).join("");
  }

  function buildCustomChart() {
    var id = window.App.state.currentDatasetId;
    var chartType = document.getElementById("chart-type").value;
    var x = document.getElementById("chart-x").value || null;
    var y = document.getElementById("chart-y").value || null;
    var aggregate = document.getElementById("chart-aggregate").value;
    if (!x && chartType !== "histogram") {
      window.App.toast("Choose an X axis column.", "warning");
      return;
    }
    document.getElementById("chart-custom-wrap").hidden = true;
    window.App.showLoading();
    window.App.api.post("/api/datasets/" + id + "/chart-data", {
      chart_type: chartType, x: x, y: y, value: y, aggregate: aggregate, limit: 12
    }).then(function (data) {
      document.getElementById("chart-custom-wrap").hidden = false;
      document.getElementById("chart-custom-note").textContent = data.note + (data.sampled ? " (sampled)" : "");
      var cfg = baseConfig(mapChartType(data.chart_type), data.labels || [], mapChartSeries(data), data.note || "", data.currency_code, data.x_currency_code);
      makeChart("chart-custom", cfg);
    }).catch(function (err) {
      window.App.toast(err.message, "error");
    }).finally(function () {
      window.App.hideLoading();
    });
  }

  function esc(value) { return window.App.escapeHtml(value); }

  document.addEventListener("DOMContentLoaded", function () {
    setGlobalDefaults();
    var vizSection = document.getElementById("section-visualizations");
    if (vizSection) {
      var observer = new MutationObserver(function () {
        if (vizSection.classList.contains("active")) populateSelectors();
      });
      observer.observe(vizSection, { attributes: true, attributeFilter: ["class"] });
    }
  });

  window.App = window.App || {};
  window.App.charts = {
    setGlobalDefaults: setGlobalDefaults,
    makeChart: makeChart,
    destroy: destroy,
    refresh: refresh,
    renderAutoCharts: renderAutoCharts,
    populateSelectors: populateSelectors,
    buildCustomChart: buildCustomChart,
    baseConfig: baseConfig,
    colorsForCategories: colorsForCategories,
    formatCurrency: formatCurrency,
    PALETTE: PALETTE
  };
})();
