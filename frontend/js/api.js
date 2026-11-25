/* API layer: central fetch wrapper with consistent error handling. */
(function () {
  "use strict";

  // Optional backend base URL override (e.g. for a separately hosted backend).
  // Supported configurations:
  //   window.APP_CONFIG = { API_BASE_URL: "https://your-backend.example.com" }
  //   window.__APP_CONFIG__ = { API_BASE: "https://your-backend.example.com" }
  var cfg = window.APP_CONFIG || window.__APP_CONFIG__ || {};
  var API_BASE = cfg.API_BASE_URL || cfg.API_BASE || "";
  var ACCESS_TOKEN_KEY = "acs_app_access_token";
  var appAccessToken = null;
  var pendingTokenPrompt = null;

  try {
    appAccessToken = window.sessionStorage.getItem(ACCESS_TOKEN_KEY);
  } catch (e) { /* private mode etc. */ }

  function ApiError(message, code, status) {
    this.message = message || "Request failed.";
    this.code = code || "HTTP_ERROR";
    this.status = status || 0;
    this.name = "ApiError";
  }
  ApiError.prototype = Object.create(Error.prototype);
  ApiError.prototype.constructor = ApiError;

  function buildQuery(params) {
    var qs = Object.keys(params || {})
      .filter(function (k) { return params[k] !== undefined && params[k] !== null; })
      .map(function (k) { return encodeURIComponent(k) + "=" + encodeURIComponent(params[k]); });
    return qs.length ? "?" + qs.join("&") : "";
  }

  function saveAccessToken(token) {
    appAccessToken = token || null;
    try {
      if (appAccessToken) window.sessionStorage.setItem(ACCESS_TOKEN_KEY, appAccessToken);
      else window.sessionStorage.removeItem(ACCESS_TOKEN_KEY);
    } catch (e) { /* private mode etc. */ }
  }

  function requestAccessToken() {
    if (pendingTokenPrompt) return pendingTokenPrompt;

    pendingTokenPrompt = new Promise(function (resolve) {
      var modalEl = document.getElementById("app-access-modal");
      var form = document.getElementById("app-access-form");
      var input = document.getElementById("app-access-token");
      var status = document.getElementById("app-access-status");
      if (!modalEl || !form || !input || !window.bootstrap) {
        resolve(null);
        return;
      }

      var modal = window.bootstrap.Modal.getOrCreateInstance(modalEl, { backdrop: "static" });
      var settled = false;
      function focusInput() {
        input.focus();
      }
      function finish(token) {
        if (settled) return;
        settled = true;
        form.removeEventListener("submit", submit);
        modalEl.removeEventListener("hidden.bs.modal", dismiss);
        modalEl.removeEventListener("shown.bs.modal", focusInput);
        modal.hide();
        resolve(token);
      }
      function submit(event) {
        event.preventDefault();
        var token = input.value.trim();
        if (!token) {
          status.textContent = "Enter the workspace access token to continue.";
          return;
        }
        status.textContent = "";
        finish(token);
      }
      function dismiss() {
        finish(null);
      }

      input.value = "";
      status.textContent = "";
      form.addEventListener("submit", submit);
      modalEl.addEventListener("hidden.bs.modal", dismiss, { once: true });
      modalEl.addEventListener("shown.bs.modal", focusInput, { once: true });
      modal.show();
    }).then(function (token) {
      pendingTokenPrompt = null;
      return token;
    });

    return pendingTokenPrompt;
  }

  function authorizedFetch(url, options, retries) {
    options = options || {};
    retries = retries || 0;
    var headers = Object.assign({}, options.headers || {});
    var sentToken = appAccessToken;
    if (sentToken) headers["X-App-Access-Token"] = sentToken;
    try {
      var userToken = window.sessionStorage.getItem("acs_user_auth_token");
      if (userToken) headers.Authorization = "Bearer " + userToken;
    } catch (e) { /* session storage may be unavailable */ }
    var fetchOptions = Object.assign({}, options, { headers: headers });

    return fetch(url, fetchOptions).then(function (response) {
      if (response.status !== 401) return response;
      return response.clone().text().then(function (text) {
        var data = null;
        try { data = text ? JSON.parse(text) : null; } catch (e) { data = null; }
        if (!data || !data.error || data.error.code !== "APP_ACCESS_REQUIRED") return response;

        if (appAccessToken !== sentToken) {
          return retries < 1 ? authorizedFetch(url, options, retries + 1) : response;
        }
        if (retries >= 1) {
          saveAccessToken(null);
          if (window.App && window.App.toast) {
            window.App.toast("The workspace access token was not accepted.", "error");
          }
          return response;
        }

        return requestAccessToken().then(function (token) {
          if (!token) return response;
          saveAccessToken(token);
          return authorizedFetch(url, options, retries + 1);
        });
      });
    });
  }

  function request(path, options) {
    options = options || {};
    var method = options.method || "GET";
    var headers = Object.assign({}, options.headers || {});

    var body = options.body;
    if (body && typeof body !== "string" && !(body instanceof FormData)) {
      headers["Content-Type"] = "application/json";
      body = JSON.stringify(body);
    }

    var url = API_BASE + path + buildQuery(options.query);
    var full = new URL(url, window.location.origin);
    var fetchOptions = { method: method, headers: headers, body: body, credentials: "same-origin" };
    if (options.timeoutMs) {
      fetchOptions.signal = AbortSignal.timeout(options.timeoutMs);
    }

    return authorizedFetch(full.toString(), fetchOptions).then(function (response) {
      return response.text().then(function (text) {
        var data = null;
        try { data = text ? JSON.parse(text) : null; } catch (e) { data = null; }

        if (!response.ok) {
          var err = data && data.error ? data.error : { code: "HTTP_ERROR", message: "Server responded with status " + response.status };
          if (response.status === 401 && (err.code === "TOKEN_EXPIRED" || err.code === "INVALID_TOKEN")) {
            try { window.sessionStorage.removeItem("acs_user_auth_token"); } catch (e) { /* storage may be unavailable */ }
            if (window.App && window.App.toast) {
              window.App.toast("Your session expired. Please sign in again.", "warning");
            }
            window.location.hash = "#/login";
          }
          var friendlyMessages = {
            INVALID_API_KEY: "The Groq API key could not be authenticated. Check the key and try again.",
            FORBIDDEN: "The Groq API key does not have permission for this request. Check your Groq account access.",
            RATE_LIMITED: "Groq rate or usage limits were reached. Wait before retrying or check your Groq Console limits.",
            USAGE_LIMIT: "The Groq account has reached a usage or credit limit. Review your Groq Console usage and limits.",
            MODEL_NOT_FOUND: "The configured Groq model is unavailable. Check your model setting and Groq model access.",
            AI_TIMEOUT: "The Groq request timed out. Please try again.",
            AI_UNAVAILABLE: "The Groq service could not be reached. Check your connection and try again.",
            AI_ERROR: "Groq could not complete this request. Please check the model settings and try again."
          };
          throw new ApiError(friendlyMessages[err.code] || err.message, err.code, response.status);
        }
        return data;
      });
    });
  }

  // Convenience helpers.
  function get(path, options) { return request(path, Object.assign({ method: "GET" }, options)); }
  function post(path, body, options) {
    return request(path, Object.assign({ method: "POST", body: body }, options));
  }
  function del(path, options) { return request(path, Object.assign({ method: "DELETE" }, options)); }

  window.App = window.App || {};
  window.App.api = {
    base: API_BASE,
    request: request,
    get: get,
    post: post,
    del: del,
    authorizedFetch: authorizedFetch,
    ApiError: ApiError,
    buildQuery: buildQuery
  };
})();
