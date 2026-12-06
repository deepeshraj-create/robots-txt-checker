"""Stage 9c: untrusted robots.txt text is made safe for spreadsheets, and nothing else changes."""

from __future__ import annotations

import pytest

from robots_intel.infrastructure.reporting.exports import XLSX_CELL_LIMIT, _xlsx_text, defuse
from robots_intel.infrastructure.reporting.tables import TABLES


@pytest.mark.parametrize("dangerous", ["=1+1", "+1", "-1+1", "@SUM(A1)", "\tx", "\rx"])
def test_a_cell_a_spreadsheet_would_run_is_prefixed(dangerous: str) -> None:
    assert defuse(dangerous) == "'" + dangerous


@pytest.mark.parametrize("value", ["/admin", "Disallow", "", None, 3, 1.5, True, "a=b"])
def test_every_other_value_is_unchanged(value: str | int | float | bool | None) -> None:
    assert defuse(value) == value


def test_xml_illegal_characters_are_replaced_not_dropped() -> None:
    assert _xlsx_text("a\x00b\x1fc\td\n") == "a�b�c\td\n"


def test_an_over_long_value_is_cut_and_says_so() -> None:
    cut = _xlsx_text("x" * (XLSX_CELL_LIMIT + 10))
    assert len(cut) == XLSX_CELL_LIMIT
    assert cut.endswith("[truncated: longer than an Excel cell holds]")


def test_table_columns_are_unique_and_name_the_unverifiable_honestly() -> None:
    for table in TABLES:
        assert len(set(table.columns)) == len(table.columns), table.name
    names = {column for table in TABLES for column in table.columns}
    assert "provider_indicated" in names
    assert "provider" not in names, "a provider is only ever indicated"
    assert "sitemaps_declared_never_fetched" in names


def test_committed_report_schema_matches_the_code() -> None:
    """``docs/api/report.schema.json`` is generated, not hand-edited, and names no URL."""
    from pathlib import Path  # noqa: PLC0415

    from scripts.export_report_schema import DEFAULT_OUTPUT, render  # noqa: PLC0415

    committed = (Path(__file__).resolve().parents[2] / DEFAULT_OUTPUT).read_bytes().decode("utf-8")
    assert committed.replace("\r\n", "\n") == render()
    assert "http://" not in committed
    assert "https://" not in committed
