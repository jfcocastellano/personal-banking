"""Tests for banking.sheets.restyle — fake spreadsheet only, no API, no values.

The fake is a guard as much as a recorder: it refuses any ``update``/``batch_clear``
call, so a repaint that wrote a value (which would wipe the owner's hand-typed
``G:H`` amounts and ``K4:K10`` incomes) fails the suite instead of the sheet.
"""

from __future__ import annotations

from typing import Any

import gspread
import pytest

from banking.sheets.restyle import (
    NotALayoutTabError,
    RestyledTab,
    is_layout_tab,
    restyle,
)

EXPENSE_HEADERS = ["FECHA", "BANCO", "DESCRIPCIÓN", "IMPORTE"]
RAW_HEADERS = ["Fecha de liquidación", "Banco", "Descripción", "Importe", "Divisa"]


class FakeWorksheet:
    """A tab with a header row, the cells the width pass measures, and nothing else."""

    def __init__(
        self,
        title: str,
        sheet_id: int,
        header_row: list[str],
        summary_title: str = "RESUMEN MES",
    ) -> None:
        self.title = title
        self.id = sheet_id
        self.row_count = 403
        self.col_count = 11
        self._header_row = header_row
        self._summary_title = summary_title
        self.styles: list[dict[str, Any]] = []

    def row_values(self, row: int) -> list[str]:
        if row == 3:
            return ["", *self._header_row]
        if row == 12:
            # The marker of the 022 panel; a legacy tab keeps the old summary here.
            return ["", *([""] * 8), self._summary_title]
        raise AssertionError(f"unexpected row read: {row}")

    def get_all_values(self) -> list[list[str]]:
        return [
            ["", "GASTOS", "", "", ""],
            ["", *self._header_row],
            ["", "2026-12-01", "ING España", "Recibo", "-19,99"],
        ]

    def update(self, *args: Any, **kwargs: Any) -> None:
        raise AssertionError("a repaint must never write a value")

    def batch_clear(self, *args: Any, **kwargs: Any) -> None:
        raise AssertionError("a repaint must never clear a cell")


class FakeSpreadsheet:
    def __init__(self, *sheets: FakeWorksheet) -> None:
        self._sheets = list(sheets)
        self.batch_updates: list[dict[str, Any]] = []

    def worksheets(self) -> list[FakeWorksheet]:
        return self._sheets

    def worksheet(self, title: str) -> FakeWorksheet:
        for sheet in self._sheets:
            if sheet.title == title:
                return sheet
        raise gspread.exceptions.WorksheetNotFound(title)

    def batch_update(self, body: dict[str, Any]) -> None:
        self.batch_updates.append(body)


def _sheet_ids(spreadsheet: FakeSpreadsheet) -> set[int]:
    """Every sheet a request points at, so a stray tab shows up as an extra id."""
    ids: set[int] = set()
    for body in spreadsheet.batch_updates:
        for request in body["requests"]:
            operation = next(iter(request.values()))
            ids.add(operation.get("sheetId") or operation["range"]["sheetId"])
    return ids


def _layout(title: str = "2026-12", sheet_id: int = 1) -> FakeWorksheet:
    return FakeWorksheet(title, sheet_id, EXPENSE_HEADERS)


def _legacy(title: str = "2026-10 Gastos", sheet_id: int = 8) -> FakeWorksheet:
    """A layout tab written before 022: expense headers, but the old panel."""
    return FakeWorksheet(title, sheet_id, EXPENSE_HEADERS, summary_title="INGRESOS")


def _raw(title: str = "2026-10", sheet_id: int = 9) -> FakeWorksheet:
    return FakeWorksheet(title, sheet_id, ["2026-10-31", "ING España", "Compra", "-10", "EUR"])


def test_a_layout_tab_is_the_one_with_the_expense_header_row() -> None:
    assert is_layout_tab(_layout()) is True
    assert is_layout_tab(_raw()) is False


def test_the_walk_repaints_every_layout_tab_and_leaves_the_raw_grid_alone() -> None:
    layout = _layout("2026-11", sheet_id=2)
    raw = _raw("2026-10", sheet_id=1)
    spreadsheet = FakeSpreadsheet(raw, layout)

    results = restyle(spreadsheet)

    assert results == [
        RestyledTab(
            tab_name="2026-10", styled=False, reason="no tiene la cabecera de gastos del layout"
        ),
        RestyledTab(tab_name="2026-11", styled=True),
    ]
    # Two batches per layout tab (style, then widths) and none for the raw grid.
    assert len(spreadsheet.batch_updates) == 2
    assert _sheet_ids(spreadsheet) == {2}


def test_the_walk_is_idempotent_so_a_second_pass_is_harmless() -> None:
    spreadsheet = FakeSpreadsheet(_layout())
    restyle(spreadsheet)
    first = [body["requests"] for body in spreadsheet.batch_updates]

    spreadsheet.batch_updates.clear()
    restyle(spreadsheet)

    # The same payload goes out again: merging an already merged band is a no-op and
    # the trailing column is only appended while the tab still ends at K.
    assert [body["requests"] for body in spreadsheet.batch_updates] == first


def test_naming_a_tab_paints_only_that_one() -> None:
    first, second = _layout("2026-11", sheet_id=2), _layout("2026-12", sheet_id=3)
    spreadsheet = FakeSpreadsheet(first, second)

    results = restyle(spreadsheet, ["2026-12"])

    assert results == [RestyledTab(tab_name="2026-12", styled=True)]
    assert _sheet_ids(spreadsheet) == {3}


def test_a_missing_named_tab_is_an_error() -> None:
    with pytest.raises(NotALayoutTabError, match="no existe la pestaña «2026-13»"):
        restyle(FakeSpreadsheet(_layout()), ["2026-13"])


def test_a_tab_with_the_old_panel_is_left_alone() -> None:
    """Painting the new bands over the old panel would leave it half-migrated."""
    legacy = _legacy()
    spreadsheet = FakeSpreadsheet(legacy)

    results = restyle(spreadsheet)

    assert results == [
        RestyledTab(
            tab_name="2026-10 Gastos",
            styled=False,
            reason="su panel es el de antes de 022; hay que migrarlo primero",
        )
    ]
    assert spreadsheet.batch_updates == []


def test_naming_a_tab_with_the_old_panel_is_an_error() -> None:
    with pytest.raises(NotALayoutTabError, match="panel anterior a 022"):
        restyle(FakeSpreadsheet(_legacy()), ["2026-10 Gastos"])


def test_naming_a_raw_tab_is_an_error_instead_of_a_silent_skip() -> None:
    """The owner asked for that tab, so a skip would look like success."""
    with pytest.raises(NotALayoutTabError, match="no es de layout"):
        restyle(FakeSpreadsheet(_raw()), ["2026-10"])


def test_a_document_without_layout_tabs_paints_nothing() -> None:
    spreadsheet = FakeSpreadsheet(_raw())

    skipped = RestyledTab(
        tab_name="2026-10", styled=False, reason="no tiene la cabecera de gastos del layout"
    )
    assert restyle(spreadsheet) == [skipped]
    assert spreadsheet.batch_updates == []
