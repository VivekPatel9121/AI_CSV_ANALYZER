from pathlib import Path


def test_escape_html_escapes_quotes():
    source = (Path(__file__).resolve().parents[1] / "frontend/js/app.js").read_text(encoding="utf-8")
    start = source.index("function escapeHtml(value)")
    end = source.index("\n  }", start)
    function = source[start:end]
    assert '.replace(/"/g, "&quot;")' in function
    assert ".replace(/'/g, \"&#39;\")" in function


def test_api_handles_only_expired_or_invalid_user_tokens_as_session_expiry():
    source = (Path(__file__).resolve().parents[1] / "frontend/js/api.js").read_text(encoding="utf-8")
    assert 'err.code === "TOKEN_EXPIRED" || err.code === "INVALID_TOKEN"' in source
    assert 'removeItem("acs_user_auth_token")' in source
    assert 'Your session expired. Please sign in again.' in source
    assert 'window.location.hash = "#/login"' in source


def test_overview_kpis_use_neutral_locale_numbers():
    source = (Path(__file__).resolve().parents[1] / "frontend/js/dashboard.js").read_text(encoding="utf-8")
    start = source.index("function renderOverview()")
    end = source.index("// Column types", start)
    overview = source[start:end]
    assert "USD" not in overview
    assert 'style: "currency"' not in source
    assert 'style: "currency"' not in overview
    assert "var money =" not in overview
    assert "maximumFractionDigits: 2" in overview
