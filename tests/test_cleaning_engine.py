from pathlib import Path

import pandas as pd

from backend.api.cleaning import _apply_operations, _formula_safe_dataframe, _read_dataframe
from backend.services.data_cleaner import automatic_clean, changed_cells, parse_number


def test_messy_fixture_is_cleaned_and_source_bytes_stay_unchanged():
    path = Path(__file__).parent / "fixtures" / "messy_sample.csv"
    original_bytes = path.read_bytes()
    source = _read_dataframe(path)
    cleaned, report = automatic_clean(source)

    assert path.read_bytes() == original_bytes
    assert cleaned.loc[cleaned["ID"] == 1, "Salary"].iloc[0] == 70000
    assert "Unknown" in cleaned["Name"].tolist()
    assert cleaned.loc[cleaned["ID"] == 2, "Join Date"].isna().all()
    assert cleaned["Age"].between(0, 120).all()
    assert report["duplicate_rows_removed"] == 1
    assert report["empty_rows_removed"] == 1
    assert report["invalid_dates_blanked"] == 1
    assert report["placeholders_converted"] >= 3
    assert report["quality_score_before"] >= 0
    assert report["quality_score_after"] >= 0
    assert str(cleaned["ID"].dtype) == "Int64"
    assert cleaned["City"].isna().sum() == 0
    assert cleaned["Gender"].eq("Female").all()


def test_number_parser_and_formula_escape_preserve_numeric_columns():
    source = pd.DataFrame({"Text": ["=1+1", "+cmd", "-formula", "@value"], "Amount": [1, 2, 3, 4]})
    safe = _formula_safe_dataframe(source)
    assert safe["Text"].tolist() == ["'=1+1", "'+cmd", "'-formula", "'@value"]
    assert safe["Amount"].tolist() == [1, 2, 3, 4]
    assert [parse_number(value) for value in ("$70,000", "1,200", "45%", "(300)")] == [70000, 1200, 45, -300]


def test_formula_escape_keeps_plain_numbers_and_phone_patterns():
    source = pd.DataFrame({
        "Value": ["+1 (555) 123-4567", "-1.25", "+44 20 7946 0958", "=1+1", "@SUM(A1:A2)", "+cmd", "-formula"]
    })
    safe = _formula_safe_dataframe(source)
    assert safe["Value"].tolist() == [
        "+1 (555) 123-4567", "-1.25", "+44 20 7946 0958", "'=1+1", "'@SUM(A1:A2)", "'+cmd", "'-formula"
    ]


def test_all_requested_placeholder_spellings_are_recognized_and_reported():
    placeholders = ["?", "-", "--", "n/a", "na", "nan", "null", "none", "missing", "unknown", "#n/a"]
    cleaned, report = automatic_clean(pd.DataFrame({"City": placeholders + ["Paris"]}))
    assert report["placeholders_converted"] == len(placeholders)
    assert cleaned["City"].eq("Paris").all()


def test_standardize_text_skips_identifiers_emails_and_urls():
    source = pd.DataFrame({
        "Name": ["alice smith", "ALICE@EXAMPLE.COM", "HTTP://EXAMPLE.COM/PATH"],
        "Email Address": ["ALICE@EXAMPLE.COM"] * 3,
        "Product SKU": ["ab-123"] * 3,
        "Source Code": ["ab-cd"] * 3,
        "Website URL": ["http://example.com/Path"] * 3,
        "Customer ID": ["abc-123"] * 3,
    })
    manual = _apply_operations(source, {"standardize_text": True})
    assert manual["Name"].tolist() == ["Alice Smith", "ALICE@EXAMPLE.COM", "HTTP://EXAMPLE.COM/PATH"]
    assert manual["Email Address"].eq("ALICE@EXAMPLE.COM").all()
    assert manual["Product SKU"].eq("ab-123").all()
    assert manual["Source Code"].eq("ab-cd").all()
    assert manual["Website URL"].eq("http://example.com/Path").all()
    assert manual["Customer ID"].eq("abc-123").all()

    automatic, _ = automatic_clean(source)
    assert automatic["Name"].tolist() == ["Alice Smith", "ALICE@EXAMPLE.COM", "HTTP://EXAMPLE.COM/PATH"]
    assert automatic["Email Address"].eq("ALICE@EXAMPLE.COM").all()
    assert automatic["Product SKU"].eq("ab-123").all()
    assert automatic["Source Code"].eq("ab-cd").all()
    assert automatic["Website URL"].eq("http://example.com/Path").all()
    assert automatic["Customer ID"].eq("abc-123").all()


def test_changed_cells_are_capped_at_two_hundred():
    before = pd.DataFrame({"Value": list(range(250))})
    after = before + 1
    changes = changed_cells(before, after)
    assert len(changes) == 200
    assert changes[0] == {"row": 1, "column": "Value", "before": "0", "after": "1"}


def test_reader_detects_semicolon_and_latin1(tmp_path):
    path = tmp_path / "regional.csv"
    path.write_bytes("Name;City\nJos\u00e9;Montr\u00e9al\n".encode("latin-1"))
    df = _read_dataframe(path)
    assert df.iloc[0].tolist() == ["José", "Montréal"]


def test_header_only_empty_columns_and_single_row_are_supported():
    one, report = automatic_clean(pd.DataFrame({"ID": [1], "Empty": [pd.NA]}))
    assert one.columns.tolist() == ["ID"]
    assert report["empty_columns_removed"] == 1
    header_only, _ = automatic_clean(pd.DataFrame(columns=["ID", "Name"]))
    assert header_only.empty
