"""Focused unit checks for the generic cleaning helpers."""

import pandas as pd

from backend.api.cleaning import _apply_operations, _formula_safe_dataframe, _read_dataframe
from backend.services.data_cleaner import automatic_clean, changed_cells, parse_number


def test_numeric_parser_and_formula_safe_preview_helper():
    assert [parse_number(value) for value in ("$70,000", "1,200", "45%", "(300)")] == [70000, 1200, 45, -300]
    source = pd.DataFrame({"Text": ["=1+1", "+cmd"], "Count": [1, 2]})
    safe = _formula_safe_dataframe(source)
    assert safe["Text"].tolist() == ["'=1+1", "'+cmd"]
    assert source["Text"].tolist() == ["=1+1", "+cmd"]


def test_automatic_clean_flags_outliers_without_changing_values():
    source = pd.DataFrame({"Measure": [10, 11, 12, 13, 14, 15, 16, 1000]})
    cleaned, report = automatic_clean(source)
    assert cleaned["Measure"].tolist() == source["Measure"].tolist()
    assert report["outliers_flagged"] >= 1
    assert report["non_missing_cells_changed"] == 0


def test_configured_manual_fill_only_changes_missing_cell():
    source = pd.DataFrame({"Value": ["001", "", "003"]})
    cleaned = _apply_operations(source, {"fill_missing": {"column": "Value", "method": "custom", "value": "Unknown"}})
    assert cleaned["Value"].tolist() == ["001", "Unknown", "003"]


def test_changed_cells_reports_every_change_without_default_truncation():
    before = pd.DataFrame({"Value": list(range(250))})
    changes = changed_cells(before, before + 1)
    assert len(changes) == 250
    assert changes[0] == {"row": 0, "column": "Value", "before": "0", "after": "1"}


def test_reader_preserves_leading_zero_identifiers(tmp_path):
    path = tmp_path / "codes.csv"
    path.write_text("code,value\n001,yes\n002,no\n", encoding="utf-8")
    df = _read_dataframe(path)
    assert df["code"].tolist() == ["001", "002"]
    assert df["value"].tolist() == ["yes", "no"]
