from pathlib import Path


def test_escape_html_escapes_quotes():
    source = (Path(__file__).resolve().parents[1] / "frontend/js/app.js").read_text(encoding="utf-8")
    start = source.index("function escapeHtml(value)")
    end = source.index("\n  }", start)
    function = source[start:end]
    assert '.replace(/"/g, "&quot;")' in function
    assert ".replace(/'/g, \"&#39;\")" in function
