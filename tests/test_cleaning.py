from pathlib import Path
from numbers import Number

import pandas as pd

from backend.api.cleaning import _read_dataframe
from backend.services.data_cleaner import automatic_clean, classify_column, parse_number

ROOT = Path(__file__).resolve().parents[1]
ORIGINAL = Path(__file__).parent / "fixtures" / "messy_sample.csv"


def _check_dataset(source: pd.DataFrame, output_dir: Path) -> tuple[pd.DataFrame, dict]:
    cleaned, report = automatic_clean(source, output_dir=output_dir)
    assert cleaned.columns.tolist() == source.columns.tolist()
    assert len(cleaned.columns) == len(source.columns)
    assert not cleaned.isna().all(axis=0).any()
    assert report["non_missing_cells_changed"] == 0
    assert report["missing_values_after"] <= report["missing_values_before"]
    assert report["cleaning_report"] is not None
    assert (output_dir / "cleaning_report.csv").is_file()
    assert (output_dir / "duplicate_id_review.csv").is_file()

    removed = {row["row_index"] for row in report["cleaning_report"] if row["column"] == ""}

    # Compare every retained source value that was not originally missing.
    for index in cleaned.index:
        for column in source.columns:
            value = source.at[index, column]
            missing = pd.isna(value) or (isinstance(value, str) and value.strip().casefold() in {"", " ", "na", "n/a", "null", "none", "?", "-"})
            if not missing:
                actual = cleaned.at[index, column]
                if isinstance(value, Number) and not isinstance(value, bool):
                    assert float(actual) == float(value)
                else:
                    assert str(actual) == str(value)

    for column in source.columns:
        kind = report["column_types"][str(column)]
        if kind == "integer":
            assert str(cleaned[column].dtype) == "Int64"
            assert pd.to_numeric(cleaned[column], errors="coerce").dropna().mod(1).eq(0).all()
        if kind not in {"id", "datetime"}:
            assert not cleaned[column].isna().any(), f"{column} should have been imputed"
        if kind in {"integer", "numeric"}:
            original_values = pd.to_numeric(source.loc[~source.index.isin(removed), column], errors="coerce").dropna()
            final_values = pd.to_numeric(cleaned[column], errors="coerce").dropna()
            if not original_values.empty:
                assert final_values.min() == original_values.min()
                assert final_values.max() == original_values.max()

    report_df = pd.read_csv(output_dir / "cleaning_report.csv")
    assert list(report_df.columns) == ["row_index", "column", "original_value", "new_value", "reason"]
    return cleaned, report


def test_original_csv_is_cleaned_without_changing_valid_values(tmp_path):
    source = _read_dataframe(ORIGINAL)
    cleaned, report = _check_dataset(source, tmp_path)
    assert report["exact_duplicates_removed"] >= 1
    assert report["outliers_flagged"] >= 1
    assert cleaned.loc[cleaned["ID"] == "1", "Salary"].iloc[0] == "$70,000"
    assert pd.notna(cleaned.loc[cleaned["ID"] == "2", "Name"].iloc[0])
    assert cleaned.loc[cleaned["ID"] == "3", "Age"].iloc[0] == -5
    assert cleaned.loc[cleaned["ID"] == "4", "Age"].iloc[0] == 999


def test_synthetic_csv_covers_categorical_integer_ordinal_outliers_and_duplicates(tmp_path):
    source = pd.DataFrame({
        "record_id": ["a", "b", "b", "c", "d", "e", "f", "g", "h"],
        "Choice": ["Yes", "No", "Yes", "No", "Yes", "No", "Yes", "No", "Yes"],
        "Whole": [1, 2, 3, pd.NA, 5, 6, 7, 8, 5],
        "Rating": [1, 2, 3, 4, 5, 1, 2, 3, 4],
        "Measure": [10, 11, 12, 13, 14, 15, 16, 10, 1000],
    })
    # Make an exact duplicate and a conflicting duplicate ID.
    source.loc[2] = source.loc[1]
    source.loc[3, "record_id"] = "a"
    source.loc[3, "Measure"] = 13
    cleaned, report = _check_dataset(source, tmp_path)
    assert set(cleaned["Choice"]) == {"Yes", "No"}
    assert classify_column("Rating", source["Rating"]) == "integer"
    assert cleaned["Rating"].tolist() == [1, 2, 5, 1, 2, 3, 4]
    assert report["exact_duplicates_removed"] == 1
    assert report["id_duplicates_sent_to_review"] >= 1
    review = pd.read_csv(tmp_path / "duplicate_id_review.csv")
    assert not review.empty
    assert cleaned["Measure"].max() == 1000


def test_number_parser_is_available_for_legacy_callers():
    assert [parse_number(value) for value in ("$70,000", "1,200", "45%", "(300)")] == [70000, 1200, 45, -300]
