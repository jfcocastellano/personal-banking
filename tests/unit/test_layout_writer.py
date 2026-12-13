"""Tests for banking.sheets.layout.LayoutWriter — fake worksheet/client only.

The fake worksheet is a guard as much as a recorder: on an existing tab it
refuses any write or clear outside the expense block ``B3:E403`` and the
summary/balances panel ``J12:K30``, and it refuses a second full-sheet write.
Those are exactly the properties that protect hand-typed shared amounts in
``G:H`` and hand-typed income amounts in ``K4:K10`` (spec FR-009) while letting
the panel refresh (FR-004).
"""

import logging
import re
from datetime import date
from decimal import Decimal
from typing import Any, cast
from unittest.mock import Mock

import gspread
import pytest

from banking.sheets.layout import (
    _RAW_HEADERS,
    CATEGORIES,
    AccountBalance,
    ExpenseRow,
    LayoutWriter,
    RawTabCollisionError,
    layout_tab_name,
)
from banking.sheets.writer import SheetsAccessError, SheetsQuotaExceededError

EXPENSE_REGION = "B3:E403"
# The API's exclusive ``endRowIndex`` for row 403, the shape the style ranges use.
EXPENSE_LAST_ROW = 403
COLUMN_LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
EXPENSE_HEADERS = ["FECHA", "BANCO", "DESCRIPCIÓN", "IMPORTE"]
MONEY_FORMAT = {"numberFormat": {"type": "NUMBER", "pattern": '#,##0.00 "€"'}}
BOLD = {"textFormat": {"bold": True}}
INCOME_TITLE_ROW = 2
INCOME_FIRST_ROW = 4
INCOME_LAST_ROW = 10
SUMMARY_TITLE_ROW = 12
SUMMARY_HEADER_ROW = 13
SUMMARY_INCOME_ROW = 14
SUMMARY_EXPENSE_ROW = 15
SUMMARY_SHARED_ROW = 16
SUMMARY_TOTAL_ROW = 17
BALANCE_TITLE_ROW = 19
BALANCE_HEADER_ROW = 20
BALANCE_FIRST_ROW = 21
# Fixed floor the update path clears: four connectors today, eight slots in the
# panel, so a panel that shrank never leaves a stale row behind.
SUMMARY_LAST_ROW = 29
SUMMARY_CLEAR = f"J{SUMMARY_TITLE_ROW}:K{SUMMARY_LAST_ROW}"
SUMMARY_WRITE = f"J{SUMMARY_TITLE_ROW}"
# A tab still in the pre-022 geometry is reset once from the income title down.
INCOME_RESET_CLEAR = f"J{INCOME_TITLE_ROW}:K{SUMMARY_LAST_ROW}"
INCOME_RESET_WRITE = f"J{INCOME_TITLE_ROW}"
INCOME_TOTAL_FORMULA = "=SUM(K4:K10)"
OWN_EXPENSE_FORMULA = "=-SUM($E$4:$E$403)"
SUMMARY_TOTAL_FORMULA = "=K14-K15-K16"


class FakeWorksheet:
    """Records gspread calls and enforces the region contract."""

    def __init__(self, title: str, sheet_id: int = 1) -> None:
        self.title = title
        self.id = sheet_id
        # A created tab is born with the layout's own geometry: 403 rows, A..K.
        self.row_count = 403
        self.col_count = 11
        self.cells: dict[tuple[int, int], Any] = {}
        self.full_updates: list[list[list[Any]]] = []
        self.region_updates: list[list[list[Any]]] = []
        self.region_ranges: list[str] = []
        self.region_raw_flags: list[bool] = []
        self.panel_updates: list[list[list[Any]]] = []
        self.panel_ranges: list[str] = []
        self.panel_raw_flags: list[bool] = []
        self.cleared: list[str] = []
        self.formats: list[tuple[str, dict[str, Any]]] = []
        self.merged: list[str] = []
        self.raw_flags: list[bool] = []
        self._full_update_used = False
        self.update_error: Exception | None = None

    def _store(self, start_row: int, start_col: int, rows: list[list[Any]]) -> None:
        for row_offset, row in enumerate(rows):
            for col_offset, value in enumerate(row):
                key = (start_row + row_offset, start_col + col_offset)
                if value is None:
                    # A blank cell is an absent cell, exactly like the real sheet.
                    self.cells.pop(key, None)
                else:
                    self.cells[key] = value

    def _delete(self, first_row: int, last_row: int, first_col: int, last_col: int) -> None:
        for cell in [
            key
            for key in self.cells
            if first_col <= key[1] <= last_col and first_row <= key[0] <= last_row
        ]:
            del self.cells[cell]

    def update(
        self,
        values: Any,
        range_name: str | None = None,
        raw: bool = True,
        **kwargs: Any,
    ) -> None:
        if self.update_error is not None:
            raise self.update_error
        rows = [list(row) for row in values]
        self.raw_flags.append(raw)
        if range_name in (None, "A1"):
            if self._full_update_used:
                raise AssertionError("a second full-sheet update would wipe hand edits")
            self._full_update_used = True
            self.full_updates.append(rows)
            self._store(1, 1, rows)
            return

        if range_name in (SUMMARY_WRITE, INCOME_RESET_WRITE):
            if any(len(row) != 2 for row in rows):
                raise AssertionError(
                    f"summary write must be exactly columns J and K: {range_name!r}"
                )
            first_row = int(range_name[1:])
            self.panel_updates.append(rows)
            self.panel_ranges.append(range_name)
            self.panel_raw_flags.append(raw)
            self._store(first_row, 10, rows)
            return

        if not range_name.startswith("B3"):
            raise AssertionError(f"write outside the writable regions: {range_name!r}")
        # 400 expense rows plus the header row that travels with them.
        if len(rows) > 401 or any(len(row) > 4 for row in rows):
            raise AssertionError(f"write escapes B3:E403: {range_name!r} {len(rows)} rows")
        self.region_updates.append(rows)
        self.region_ranges.append(range_name)
        self.region_raw_flags.append(raw)
        self._store(3, 2, rows)

    def batch_clear(self, ranges: Any) -> None:
        names = ranges if isinstance(ranges, list) else [str(ranges)]
        for range_name in names:
            if range_name == EXPENSE_REGION:
                self.cleared.append(range_name)
                self._delete(3, 403, 2, 5)
                continue
            panel = re.fullmatch(r"J(\d+):K(\d+)", range_name)
            if panel is None:
                raise AssertionError(f"clear outside the writable regions: {range_name!r}")
            first_row, last_row = int(panel.group(1)), int(panel.group(2))
            if first_row not in (INCOME_TITLE_ROW, SUMMARY_TITLE_ROW):
                raise AssertionError(
                    f"panel clear must start at J{INCOME_TITLE_ROW} or "
                    f"J{SUMMARY_TITLE_ROW}: {range_name!r}"
                )
            self.cleared.append(range_name)
            self._delete(first_row, last_row, 10, 11)

    def get_all_values(self) -> list[list[str]]:
        """The used range as text, like the real ``get_all_values`` does."""
        max_row = max((row for row, _column in self.cells), default=0)
        max_col = max((column for _row, column in self.cells), default=0)
        return [
            [str(self.cells.get((row, column), "")) for column in range(1, max_col + 1)]
            for row in range(1, max_row + 1)
        ]

    def row_values(self, row: int) -> list[Any]:
        """Row as gspread returns it: from column A to the last filled cell, gaps as ""."""
        filled = [column for (row_index, column) in self.cells if row_index == row]
        if not filled:
            return []
        return [self.cells.get((row, column), "") for column in range(1, max(filled) + 1)]

    def clear(self) -> None:
        raise AssertionError("clear() would wipe the whole tab, including hand edits")

    def format(self, ranges: Any, format: dict[str, Any]) -> None:
        names = ranges if isinstance(ranges, list) else [str(ranges)]
        for name in names:
            self.formats.append((name, format))


class FakeSpreadsheet:
    def __init__(self) -> None:
        self.sheets: dict[str, FakeWorksheet] = {}
        self.added: list[tuple[str, int, int]] = []
        self.batch_updates: list[dict[str, Any]] = []

    def batch_update(self, body: dict[str, Any]) -> None:
        self.batch_updates.append(body)
        for request in body.get("requests", []):
            merge = request.get("mergeCells")
            if merge is not None:
                sheet = self._sheet_by_id(merge["range"]["sheetId"])
                first_row = merge["range"]["startRowIndex"] + 1
                first_col = merge["range"]["startColumnIndex"] + 1
                name = (
                    f"{COLUMN_LETTERS[first_col - 1]}{first_row}:"
                    f"{COLUMN_LETTERS[merge['range']['endColumnIndex'] - 1]}"
                    f"{merge['range']['endRowIndex']}"
                )
                if sheet._full_update_used and not sheet.cells.get((first_row, first_col)):
                    raise AssertionError(
                        f"merging {name} after the grid write but with no label in it"
                    )
                sheet.merged.append(name)
                continue
            append = request.get("appendDimension")
            if append is not None:
                sheet = self._sheet_by_id(append["sheetId"])
                if append["dimension"] == "COLUMNS":
                    sheet.col_count += append["length"]

    def _sheet_by_id(self, sheet_id: int) -> FakeWorksheet:
        for sheet in self.sheets.values():
            if sheet.id == sheet_id:
                return sheet
        raise AssertionError(f"no worksheet with id {sheet_id}")

    def worksheet(self, title: str) -> FakeWorksheet:
        try:
            return self.sheets[title]
        except KeyError:
            raise gspread.exceptions.WorksheetNotFound

    def add_worksheet(self, title: str, rows: int, cols: int) -> FakeWorksheet:
        sheet = FakeWorksheet(title, sheet_id=len(self.sheets) + 1)
        sheet.row_count = rows
        sheet.col_count = cols
        self.sheets[title] = sheet
        self.added.append((title, rows, cols))
        return sheet


class FakeClient:
    def __init__(self, spreadsheet: FakeSpreadsheet | None = None) -> None:
        self._spreadsheet = spreadsheet
        self.opened: list[str] = []

    def open_by_key(self, document_id: str) -> FakeSpreadsheet:
        self.opened.append(document_id)
        if self._spreadsheet is None:
            raise gspread.exceptions.SpreadsheetNotFound
        return self._spreadsheet


def _writer(spreadsheet: FakeSpreadsheet | None) -> tuple[LayoutWriter, FakeClient]:
    client = FakeClient(spreadsheet)
    return LayoutWriter(client=cast(gspread.Client, client)), client


def _widths(spreadsheet: FakeSpreadsheet) -> dict[int, int]:
    """Column widths from the last ``batch_update`` the writer issued."""
    requests = spreadsheet.batch_updates[-1]["requests"]
    return {
        request["updateDimensionProperties"]["range"]["startIndex"] + 1: request[
            "updateDimensionProperties"
        ]["properties"]["pixelSize"]
        for request in requests
        if "updateDimensionProperties" in request
    }


def _style_requests(spreadsheet: FakeSpreadsheet) -> list[dict[str, Any]]:
    """The style batch: every ``repeatCell`` that sets the ledger's font."""
    return [
        request
        for body in spreadsheet.batch_updates
        for request in body["requests"]
        if "repeatCell" in request
        and (
            (request["repeatCell"]["cell"].get("userEnteredFormat") or {}).get("textFormat") or {}
        ).get("fontFamily")
    ]


def _indented_rows(spreadsheet: FakeSpreadsheet) -> set[int]:
    """Rows the last ``batch_update`` indented, plus the column it touched."""
    requests = [
        request["repeatCell"]
        for request in spreadsheet.batch_updates[-1]["requests"]
        if "repeatCell" in request
    ]
    assert {request["range"]["startColumnIndex"] for request in requests} == {6}  # G
    return {request["range"]["startRowIndex"] + 1 for request in requests}


def _expense(day: int = 1, bank: str = "ING España", description: str = "Compra") -> ExpenseRow:
    return ExpenseRow(
        booking_date=date(2026, 8, day),
        bank=bank,
        description=description,
        amount=Decimal("-10.00"),
    )


def _api_error(status_code: int) -> gspread.exceptions.APIError:
    response = Mock()
    response.status_code = status_code
    response.json.return_value = {
        "error": {"code": status_code, "message": "boom", "status": "ERROR"}
    }
    return gspread.exceptions.APIError(response)


def _balance(bank: str = "ING España", amount: str | None = "1234.50") -> AccountBalance:
    return AccountBalance(
        bank=bank,
        amount=None if amount is None else Decimal(amount),
        reference_date=date(2026, 8, 31),
    )


# --- creation path ----------------------------------------------------------


def test_creation_writes_every_block_and_applies_formatting() -> None:
    spreadsheet = FakeSpreadsheet()
    writer, client = _writer(spreadsheet)
    balances = [_balance(), _balance(bank="Revolut", amount="99.99")]

    writer.write("doc-1", "2026-08 Gastos", [_expense()], balances)

    assert client.opened == ["doc-1"]
    title, rows, cols = spreadsheet.added[0]
    assert title == "2026-08 Gastos"
    assert rows >= 403  # the expense block must fit
    assert cols >= 11  # A..K

    sheet = spreadsheet.sheets["2026-08 Gastos"]
    assert len(sheet.full_updates) == 1
    # The expense block is rewritten RAW right after the full USER_ENTERED grid.
    assert sheet.region_updates == [
        [EXPENSE_HEADERS, ["2026-08-01", "ING España", "Compra", -10.0]]
    ]
    assert sheet.cleared == [EXPENSE_REGION]
    assert sheet.raw_flags == [False, True]  # grid interpreted, expenses verbatim

    assert sheet.cells[(2, 2)] == "GASTOS"
    assert sheet.cells[(2, 7)] == "GASTOS COMUNES"
    assert sheet.cells[(2, 10)] == "INGRESOS"
    assert sheet.cells[(3, 2)] == "FECHA"
    assert sheet.cells[(3, 4)] == "DESCRIPCIÓN"
    assert sheet.cells[(3, 8)] == "TOTAL"
    assert sheet.cells[(3, 11)] == "CANTIDAD"

    assert sheet.cells[(4, 2)] == "2026-08-01"
    assert sheet.cells[(4, 3)] == "ING España"
    assert sheet.cells[(4, 4)] == "Compra"
    assert sheet.cells[(4, 5)] == -10.0

    assert sheet.cells[(4, 7)] == "Alimentación"
    assert sheet.cells[(52, 7)] == "*Otros"
    assert sheet.cells[(53, 7)] == "Total"
    assert sheet.cells[(53, 8)] == "=SUM(H4:H52)"

    assert sheet.cells[(4, 10)] == "Nómina"
    assert sheet.cells[(10, 10)] == "Parking"
    assert sheet.cells.get((4, 11)) is None  # income amounts are typed by the owner

    assert sheet.cells[(SUMMARY_TITLE_ROW, 10)] == "RESUMEN MES"
    assert sheet.cells[(SUMMARY_HEADER_ROW, 10)] == "CONCEPTO"
    assert sheet.cells[(SUMMARY_HEADER_ROW, 11)] == "CANTIDAD"
    assert sheet.cells[(SUMMARY_INCOME_ROW, 10)] == "Ingresos totales"
    assert sheet.cells[(SUMMARY_INCOME_ROW, 11)] == "=SUM(K4:K10)"
    assert sheet.cells[(SUMMARY_SHARED_ROW, 11)] == "=H53"
    assert sheet.cells[(SUMMARY_TOTAL_ROW, 11)] == "=K14-K15-K16"

    assert sheet.cells[(BALANCE_TITLE_ROW, 10)] == "SALDO CUENTAS"
    assert sheet.cells[(BALANCE_FIRST_ROW, 10)] == "ING España"
    assert sheet.cells[(BALANCE_FIRST_ROW, 11)] == 1234.5
    assert sheet.cells[(BALANCE_FIRST_ROW + 1, 11)] == 99.99


def test_creation_paints_the_tab_with_the_style_payload() -> None:
    """A tab born today gets the owner's ledger look, not a flat bold title."""
    spreadsheet = FakeSpreadsheet()
    writer, _client = _writer(spreadsheet)

    writer.write("doc-1", "2026-08 Gastos", [_expense()], [_balance()])

    sheet = spreadsheet.sheets["2026-08 Gastos"]
    # The style is the same pure payload the ``banking style`` entry point uses, so
    # the whole look arrives at once: fonts, amounts, accents and alignments.
    formats = _style_requests(spreadsheet)
    assert formats
    assert {request["repeatCell"]["range"]["sheetId"] for request in formats} == {sheet.id}
    fonts = {
        request["repeatCell"]["cell"]["userEnteredFormat"]["textFormat"].get("fontFamily")
        for request in formats
        if request["repeatCell"]["cell"]["userEnteredFormat"].get("textFormat")
    }
    assert fonts == {"Arial"}
    # Only the expense block is cleared (to rewrite it raw); no whole-sheet clear,
    # and no title band is left unmerged.
    assert sheet.cleared == [EXPENSE_REGION]
    assert sheet.merged == ["B2:E2", "G2:H2", "J2:K2", "J12:K12", "J19:K19"]


def test_the_panel_money_format_reaches_the_last_row_of_the_tab() -> None:
    """The style payload is pure, so it paints the whole ``K`` body, not a guess."""
    spreadsheet = FakeSpreadsheet()
    writer, _client = _writer(spreadsheet)

    writer.write("doc-1", "2026-08 Gastos", [_expense()], [_balance()])

    money = {
        (
            request["repeatCell"]["range"]["startRowIndex"],
            request["repeatCell"]["range"]["endRowIndex"],
        )
        for request in _style_requests(spreadsheet)
        if request["repeatCell"]["range"]["startColumnIndex"] == 10  # K
        and request["repeatCell"]["cell"]["userEnteredFormat"].get("numberFormat")
    }
    # The balances block grows with the accounts, so its money range stops only at
    # the last expense row; a panel taller than the eight-row cap is still covered.
    assert (BALANCE_FIRST_ROW - 1, EXPENSE_LAST_ROW) in money


def test_creation_merges_the_five_title_ranges() -> None:
    spreadsheet = FakeSpreadsheet()
    writer, _client = _writer(spreadsheet)

    writer.write("doc-1", "2026-08 Gastos", [_expense()], [_balance()])

    sheet = spreadsheet.sheets["2026-08 Gastos"]
    assert sheet.merged == ["B2:E2", "G2:H2", "J2:K2", "J12:K12", "J19:K19"]


def test_creation_with_an_empty_month_also_merges_the_titles() -> None:
    spreadsheet = FakeSpreadsheet()
    writer, _client = _writer(spreadsheet)

    writer.write("doc-1", "2026-08 Gastos", [], [])

    assert spreadsheet.sheets["2026-08 Gastos"].merged == [
        "B2:E2",
        "G2:H2",
        "J2:K2",
        "J12:K12",
        "J19:K19",
    ]


def test_creation_merges_after_the_grid_write_and_keeps_the_title_text() -> None:
    spreadsheet = FakeSpreadsheet()
    writer, _client = _writer(spreadsheet)

    writer.write("doc-1", "2026-08 Gastos", [], [])

    sheet = spreadsheet.sheets["2026-08 Gastos"]
    assert sheet.merged == ["B2:E2", "G2:H2", "J2:K2", "J12:K12", "J19:K19"]
    assert sheet.cells[(2, 2)] == "GASTOS"
    assert sheet.cells[(2, 7)] == "GASTOS COMUNES"
    assert sheet.cells[(2, 10)] == "INGRESOS"


# --- update path ------------------------------------------------------------


def test_every_write_re_merges_the_title_bands_idempotently() -> None:
    """Merging an already merged band is a no-op, so the style self-heals."""
    spreadsheet = FakeSpreadsheet()
    writer, _client = _writer(spreadsheet)
    writer.write("doc-1", "2026-08 Gastos", [_expense(day=1)], [_balance()])
    sheet = spreadsheet.sheets["2026-08 Gastos"]
    bands = ["B2:E2", "G2:H2", "J2:K2", "J12:K12", "J19:K19"]
    creation_merges = list(sheet.merged)

    writer.write("doc-1", "2026-08 Gastos", [_expense(day=2)], [_balance()])

    assert creation_merges == bands
    assert sheet.merged == bands * 2
    assert sheet.cleared == [EXPENSE_REGION, EXPENSE_REGION, SUMMARY_CLEAR]


def test_second_run_clears_and_rewrites_the_expense_region_and_the_panel() -> None:
    spreadsheet = FakeSpreadsheet()
    writer, _client = _writer(spreadsheet)
    writer.write("doc-1", "2026-08 Gastos", [_expense(day=1)], [_balance()])
    sheet = spreadsheet.sheets["2026-08 Gastos"]

    writer.write(
        "doc-1",
        "2026-08 Gastos",
        [_expense(day=2), _expense(day=3)],
        [_balance()],
    )

    assert len(sheet.full_updates) == 1  # never a second full-sheet write
    assert sheet.cleared == [EXPENSE_REGION, EXPENSE_REGION, SUMMARY_CLEAR]
    assert len(sheet.region_updates) == 2
    region_rows = sheet.region_updates[-1]
    # The header travels with the block: row 3 is rewritten, expenses start at 4.
    assert region_rows[0] == EXPENSE_HEADERS
    assert region_rows[1] == ["2026-08-02", "ING España", "Compra", -10.0]
    assert region_rows[2] == ["2026-08-03", "ING España", "Compra", -10.0]
    assert sheet.cells[(3, 2)] == "FECHA"
    assert sheet.cells[(4, 2)] == "2026-08-02"
    assert sheet.cells[(5, 2)] == "2026-08-03"

    # The panel is refreshed on the update path too, with at least one update.
    assert sheet.panel_ranges == [SUMMARY_WRITE]

    # Everything outside B4:E403 and J:K keeps its value.
    assert sheet.cells[(2, 2)] == "GASTOS"
    assert sheet.cells[(3, 2)] == "FECHA"
    assert sheet.cells[(4, 7)] == "Alimentación"
    assert sheet.cells[(53, 8)] == "=SUM(H4:H52)"
    assert sheet.cells[(4, 10)] == "Nómina"  # income table untouched, not rewritten
    assert sheet.cells[(SUMMARY_TOTAL_ROW, 11)] == "=K14-K15-K16"
    assert sheet.cells[(BALANCE_TITLE_ROW, 10)] == "SALDO CUENTAS"
    # Only the panel's own money format goes through ``format``: the tab style now
    # travels in the ``batch_update`` payload, which never rewrites a value.
    assert sheet.formats == [(f"K{INCOME_FIRST_ROW}:K{SUMMARY_LAST_ROW}", MONEY_FORMAT)]


def test_second_run_rewrites_the_panel_with_user_entered_so_formulas_evaluate() -> None:
    spreadsheet = FakeSpreadsheet()
    writer, _client = _writer(spreadsheet)
    writer.write("doc-1", "2026-08 Gastos", [_expense()], [_balance()])
    sheet = spreadsheet.sheets["2026-08 Gastos"]

    writer.write("doc-1", "2026-08 Gastos", [_expense(day=2)], [_balance()])

    assert sheet.panel_ranges == [SUMMARY_WRITE]
    assert sheet.panel_raw_flags == [False]
    rows = sheet.panel_updates[-1]
    # One row per sheet row from the summary title to the fixed panel floor, two
    # columns wide. The income table above it is out of this region on purpose.
    assert len(rows) == SUMMARY_LAST_ROW - SUMMARY_TITLE_ROW + 1
    assert all(len(row) == 2 for row in rows)
    assert rows[0] == ["RESUMEN MES", None]
    assert rows[1] == ["CONCEPTO", "CANTIDAD"]
    assert rows[2] == ["Ingresos totales", INCOME_TOTAL_FORMULA]
    assert rows[3] == ["Gastos míos", OWN_EXPENSE_FORMULA]
    assert rows[4] == ["Gastos comunes", "=H53"]
    # No blank row between "Gastos comunes" and "Total", as the owner asked.
    assert rows[5] == ["Total", SUMMARY_TOTAL_FORMULA]
    assert rows[BALANCE_TITLE_ROW - SUMMARY_TITLE_ROW] == ["SALDO CUENTAS", None]
    assert rows[BALANCE_FIRST_ROW - SUMMARY_TITLE_ROW] == ["ING España", 1234.5]
    assert rows[BALANCE_FIRST_ROW - SUMMARY_TITLE_ROW + 1] == ["TOTAL", "=SUM(K21:K21)"]
    assert rows[BALANCE_FIRST_ROW - SUMMARY_TITLE_ROW + 2] == [None, None]
    assert rows[-1] == [None, None]


def test_second_run_with_different_balances_changes_the_panel_values() -> None:
    spreadsheet = FakeSpreadsheet()
    writer, _client = _writer(spreadsheet)
    writer.write("doc-1", "2026-08 Gastos", [_expense()], [_balance()])
    sheet = spreadsheet.sheets["2026-08 Gastos"]
    assert sheet.cells[(BALANCE_FIRST_ROW, 11)] == 1234.5

    writer.write(
        "doc-1",
        "2026-08 Gastos",
        [_expense(day=2)],
        [_balance(amount="77.25"), _balance(bank="Revolut", amount="5.00")],
    )

    assert sheet.cells[(BALANCE_FIRST_ROW, 10)] == "ING España"
    assert sheet.cells[(BALANCE_FIRST_ROW, 11)] == 77.25
    assert sheet.cells[(BALANCE_FIRST_ROW + 1, 10)] == "Revolut"
    assert sheet.cells[(BALANCE_FIRST_ROW + 1, 11)] == 5.0
    assert sheet.cells[(BALANCE_FIRST_ROW + 2, 11)] == "=SUM(K21:K22)"


def test_panel_that_shrank_clears_the_rows_of_dropped_accounts() -> None:
    spreadsheet = FakeSpreadsheet()
    writer, _client = _writer(spreadsheet)
    full_panel = [_balance(bank=f"Banco {index}", amount=f"{index}0.00") for index in range(1, 9)]
    writer.write("doc-1", "2026-08 Gastos", [_expense()], full_panel)
    sheet = spreadsheet.sheets["2026-08 Gastos"]
    old_last_balance_row = BALANCE_FIRST_ROW + len(full_panel) - 1
    old_last_panel_row = old_last_balance_row + 1  # the balances total
    assert old_last_panel_row == SUMMARY_LAST_ROW  # the panel filled the floor
    assert sheet.cells[(old_last_balance_row, 10)] == "Banco 8"

    writer.write(
        "doc-1",
        "2026-08 Gastos",
        [_expense(day=2)],
        [_balance(bank="ING España", amount="11.00"), _balance(bank="Revolut", amount="21.00")],
    )

    # The clear range still covers every row the previous panel occupied.
    assert sheet.cleared[-1] == SUMMARY_CLEAR
    panel_clear = re.fullmatch(r"J12:K(\d+)", sheet.cleared[-1])
    assert panel_clear is not None
    assert int(panel_clear.group(1)) >= old_last_panel_row
    # Every dropped account is gone, not just the last one.
    assert all(
        not (isinstance(value, str) and value.startswith("Banco "))
        for value in sheet.cells.values()
    )
    # The new panel ends at its own total row; the rest is blank.
    new_total_row = BALANCE_FIRST_ROW + 2
    assert all(
        (row, column) not in sheet.cells
        for row in range(new_total_row + 1, SUMMARY_LAST_ROW + 1)
        for column in (10, 11)
    )
    assert sheet.cells[(BALANCE_FIRST_ROW, 10)] == "ING España"
    assert sheet.cells[(BALANCE_FIRST_ROW, 11)] == 11.0
    assert sheet.cells[(BALANCE_FIRST_ROW + 1, 10)] == "Revolut"
    assert sheet.cells[(BALANCE_FIRST_ROW + 2, 10)] == "TOTAL"


def test_empty_month_still_refreshes_the_panel() -> None:
    spreadsheet = FakeSpreadsheet()
    writer, _client = _writer(spreadsheet)
    writer.write("doc-1", "2026-08 Gastos", [_expense()], [_balance()])
    sheet = spreadsheet.sheets["2026-08 Gastos"]

    writer.write("doc-1", "2026-08 Gastos", [], [_balance(bank="Revolut", amount="9.99")])

    assert sheet.panel_ranges == [SUMMARY_WRITE]
    assert sheet.cells[(BALANCE_FIRST_ROW, 10)] == "Revolut"
    assert sheet.cells[(BALANCE_FIRST_ROW, 11)] == 9.99
    assert sheet.cells.get((4, 2)) is None  # the expense block really is empty


def test_expense_region_is_written_the_same_way_on_creation_and_update() -> None:
    spreadsheet = FakeSpreadsheet()
    writer, _client = _writer(spreadsheet)
    transactions = [_expense(day=1), _expense(day=2)]

    writer.write("doc-1", "2026-08 Gastos", transactions, [_balance()])
    sheet = spreadsheet.sheets["2026-08 Gastos"]
    creation_rows = sheet.region_updates[-1]

    writer.write("doc-1", "2026-08 Gastos", transactions, [_balance()])

    # Same input option (RAW) and same values on both paths, so a month never
    # changes cell type between the first run and a later one.
    assert sheet.region_raw_flags == [True, True]
    assert sheet.region_updates[1] == creation_rows
    assert sheet.cells[(4, 2)] == "2026-08-01"
    assert sheet.raw_flags == [False, True, True, False]  # grid, expenses, panel
    assert sheet.panel_raw_flags == [False]


def test_hand_typed_shared_amount_survives_a_second_run() -> None:
    spreadsheet = FakeSpreadsheet()
    writer, _client = _writer(spreadsheet)
    writer.write("doc-1", "2026-08 Gastos", [_expense()], [])
    sheet = spreadsheet.sheets["2026-08 Gastos"]
    sheet.cells[(20, 7)] = "Mercadona"  # user-corrected category label
    sheet.cells[(20, 8)] = 42.5  # hand-typed shared amount

    writer.write("doc-1", "2026-08 Gastos", [_expense(day=9)], [_balance()])

    assert sheet.cells[(20, 7)] == "Mercadona"
    assert sheet.cells[(20, 8)] == 42.5
    assert sheet.cells[(53, 7)] == "Total"
    assert sheet.cells[(53, 8)] == "=SUM(H4:H52)"
    assert sheet.cells[(4, 2)] == "2026-08-09"
    # No clear or write recorded on the second run mentions the manual block.
    touched = {
        match.group(1)
        for name in [*sheet.cleared, *sheet.region_ranges, *sheet.panel_ranges]
        for match in re.finditer(r"([A-Z]+)\d", name)
    }
    assert "G" not in touched
    assert "H" not in touched


def test_hand_typed_cell_inside_the_summary_panel_is_replaced_by_the_refresh() -> None:
    """From the summary down, J:K belongs to the sheet: a hand edit is not kept."""
    spreadsheet = FakeSpreadsheet()
    writer, _client = _writer(spreadsheet)
    writer.write("doc-1", "2026-08 Gastos", [_expense()], [])
    sheet = spreadsheet.sheets["2026-08 Gastos"]
    sheet.cells[(SUMMARY_EXPENSE_ROW, 10)] = "Gastos corregido a mano"

    writer.write("doc-1", "2026-08 Gastos", [_expense(day=9)], [_balance()])

    assert sheet.cells[(SUMMARY_EXPENSE_ROW, 10)] == "Gastos míos"


def test_hand_typed_income_amounts_survive_every_refresh() -> None:
    """K4:K10 is the owner's data, like the shared model in G:H (FR-009)."""
    spreadsheet = FakeSpreadsheet()
    writer, _client = _writer(spreadsheet)
    writer.write("doc-1", "2026-08 Gastos", [_expense()], [])
    sheet = spreadsheet.sheets["2026-08 Gastos"]
    sheet.cells[(INCOME_FIRST_ROW, 11)] = 2500.0  # Nómina
    sheet.cells[(SUMMARY_INCOME_ROW, 11)] = 3100.0  # the summary total stays calculated

    writer.write("doc-1", "2026-08 Gastos", [_expense(day=9)], [_balance()])

    assert sheet.cells[(INCOME_FIRST_ROW, 11)] == 2500.0
    assert sheet.cells[(SUMMARY_INCOME_ROW, 11)] == INCOME_TOTAL_FORMULA
    # No clear or write reaches the income table on a refresh that is already migrated.
    assert SUMMARY_CLEAR in sheet.cleared
    assert INCOME_RESET_CLEAR not in sheet.cleared
    assert sheet.panel_ranges == [SUMMARY_WRITE]


def test_a_tab_in_the_old_geometry_is_reset_once_from_the_income_title() -> None:
    """Migrating must not leave the old summary amounts inside the income rows.

    Before the two-table panel, J4:K6 held the summary and the balances started at
    row 8. Clearing only from the new summary title would leave those cells behind
    and read the old totals as hand-typed income, so the first run after the change
    resets the whole panel. Later runs no longer clear the income table, which is
    what keeps the owner's amounts.
    """
    spreadsheet = FakeSpreadsheet()
    writer, _client = _writer(spreadsheet)
    writer.write("doc-1", "2026-08 Gastos", [_expense()], [_balance()])
    sheet = spreadsheet.sheets["2026-08 Gastos"]
    # Rebuild the pre-022 shape by hand: summary on 4-6, balances from row 8.
    for row in range(2, SUMMARY_LAST_ROW + 1):
        for column in (10, 11):
            sheet.cells.pop((row, column), None)
    sheet.cells[(4, 10)] = "Ingresos"
    sheet.cells[(4, 11)] = "=-SUM($E$4:$E$403)"
    sheet.cells[(8, 10)] = "SALDO CUENTAS"
    sheet.cells[(10, 10)] = "ING España"
    sheet.cells[(10, 11)] = 1234.5

    writer.write("doc-1", "2026-08 Gastos", [_expense(day=9)], [_balance()])

    # The stale summary and balance cells inside the income rows are gone.
    assert sheet.cleared[-1] == INCOME_RESET_CLEAR
    assert sheet.panel_ranges == [INCOME_RESET_WRITE]
    assert sheet.cells[(4, 10)] == "Nómina"
    assert sheet.cells.get((4, 11)) is None
    assert sheet.cells[(10, 10)] == "Parking"
    assert sheet.cells.get((10, 11)) is None
    assert sheet.cells[(SUMMARY_TITLE_ROW, 10)] == "RESUMEN MES"
    assert sheet.cells[(BALANCE_FIRST_ROW, 10)] == "ING España"

    # The hand-typed amounts of the migrated table then survive the next run.
    sheet.cells[(INCOME_FIRST_ROW, 11)] = 2500.0
    writer.write("doc-1", "2026-08 Gastos", [_expense(day=10)], [_balance()])

    assert sheet.cleared[-1] == SUMMARY_CLEAR
    assert sheet.panel_ranges == [INCOME_RESET_WRITE, SUMMARY_WRITE]
    assert sheet.cells[(INCOME_FIRST_ROW, 11)] == 2500.0


def test_second_run_drops_stale_expense_rows_and_handles_an_empty_month() -> None:
    spreadsheet = FakeSpreadsheet()
    writer, _client = _writer(spreadsheet)
    writer.write("doc-1", "2026-08 Gastos", [_expense(day=1), _expense(day=2)], [])
    sheet = spreadsheet.sheets["2026-08 Gastos"]

    writer.write("doc-1", "2026-08 Gastos", [], [])

    assert sheet.cleared == [EXPENSE_REGION, EXPENSE_REGION, SUMMARY_CLEAR]
    # The empty run still rewrites the region, but only the header survives.
    assert sheet.region_updates[-1] == [EXPENSE_HEADERS]
    assert sheet.cells[(3, 2)] == "FECHA"
    assert (4, 2) not in sheet.cells
    assert (5, 2) not in sheet.cells
    assert sheet.cells[(4, 7)] == "Alimentación"


def test_creation_with_an_empty_month_writes_the_skeleton() -> None:
    spreadsheet = FakeSpreadsheet()
    writer, _client = _writer(spreadsheet)

    writer.write("doc-1", "2026-08 Gastos", [], [])

    sheet = spreadsheet.sheets["2026-08 Gastos"]
    assert sheet.cells[(2, 2)] == "GASTOS"
    assert sheet.cells[(3, 2)] == "FECHA"
    assert sheet.cells[(4, 7)] == "Alimentación"
    assert sheet.cells[(53, 8)] == "=SUM(H4:H52)"
    assert sheet.cells.get((4, 2)) is None


def test_second_run_repairs_a_header_left_by_the_category_layout() -> None:
    """A tab created while 017/T4 was live keeps `CATEGORÍA`/`TOTAL` on row 3.

    The update path rewrites the header with the block, so the first run after the
    revert fixes the labels instead of leaving them above a movement list until the
    month is recreated.
    """
    spreadsheet = FakeSpreadsheet()
    writer, _client = _writer(spreadsheet)
    writer.write("doc-1", "2026-08 Gastos", [_expense(day=1)], [_balance()])
    sheet = spreadsheet.sheets["2026-08 Gastos"]
    sheet.cells[(3, 2)] = "CATEGORÍA"
    sheet.cells[(3, 3)] = "TOTAL"

    writer.write("doc-1", "2026-08 Gastos", [_expense(day=1)], [_balance()])

    assert sheet.cells[(3, 2)] == "FECHA"
    assert sheet.cells[(3, 3)] == "BANCO"
    assert sheet.cells[(3, 4)] == "DESCRIPCIÓN"
    assert sheet.cells[(3, 5)] == "IMPORTE"


def test_boundary_month_fills_the_region_exactly() -> None:
    spreadsheet = FakeSpreadsheet()
    writer, _client = _writer(spreadsheet)
    writer.write("doc-1", "2026-08 Gastos", [], [])
    sheet = spreadsheet.sheets["2026-08 Gastos"]

    writer.write("doc-1", "2026-08 Gastos", [_expense() for _ in range(400)], [])

    # 400 expense rows plus the header row at the top of the region.
    assert len(sheet.region_updates[-1]) == 401
    assert sheet.cells[(403, 2)] == "2026-08-01"


# --- failure paths ----------------------------------------------------------


def test_quota_error_on_update_is_translated_with_a_failure_log(
    caplog: pytest.LogCaptureFixture,
) -> None:
    spreadsheet = FakeSpreadsheet()
    writer, _client = _writer(spreadsheet)
    writer.write("doc-1", "2026-08 Gastos", [_expense()], [])
    sheet = spreadsheet.sheets["2026-08 Gastos"]
    sheet.update_error = _api_error(429)

    with caplog.at_level(logging.ERROR, logger="banking.sheets.layout"):
        with pytest.raises(SheetsQuotaExceededError, match="quota"):
            writer.write("doc-1", "2026-08 Gastos", [_expense(day=2)], [])

    errors = [record.getMessage() for record in caplog.records if record.levelno == logging.ERROR]
    assert len(errors) == 1
    assert "SheetsQuotaExceededError" in errors[0]


def test_unreachable_document_propagates_access_error() -> None:
    writer, client = _writer(None)

    with pytest.raises(SheetsAccessError, match="doc-1"):
        writer.write("doc-1", "2026-08 Gastos", [_expense()], [])

    assert client.opened == ["doc-1"]


def test_unreachable_document_logs_the_failure(caplog: pytest.LogCaptureFixture) -> None:
    writer, _client = _writer(None)

    with caplog.at_level(logging.ERROR, logger="banking.sheets.layout"):
        with pytest.raises(SheetsAccessError):
            writer.write("doc-1", "2026-08 Gastos", [], [])

    errors = [record.getMessage() for record in caplog.records if record.levelno == logging.ERROR]
    assert len(errors) == 1
    assert "tab=2026-08 Gastos" in errors[0]
    assert "SheetsAccessError" in errors[0]


def test_row_ceiling_aborts_before_touching_the_document() -> None:
    spreadsheet = FakeSpreadsheet()
    writer, client = _writer(spreadsheet)

    with pytest.raises(ValueError, match="400"):
        writer.write("doc-1", "2026-08 Gastos", [_expense() for _ in range(401)], [])

    assert client.opened == []
    assert spreadsheet.added == []


def test_success_logs_tab_and_row_count(caplog: pytest.LogCaptureFixture) -> None:
    spreadsheet = FakeSpreadsheet()
    writer, _client = _writer(spreadsheet)

    with caplog.at_level(logging.INFO, logger="banking.sheets.layout"):
        writer.write("doc-1", "2026-08 Gastos", [_expense(), _expense(day=2)], [])

    infos = [record.getMessage() for record in caplog.records if record.levelno == logging.INFO]
    assert len(infos) == 1
    assert "Sheets write succeeded" in infos[0]
    assert "tab=2026-08 Gastos" in infos[0]
    assert "rows_written=2" in infos[0]


# --- the raw tab is never overwritten by the layout grid --------------------
#
# Renaming the layout tab to the bare month (task 021, D4) makes ``2026-11`` the
# target while the owner is still migrating by hand: that tab holds the raw grid
# until they delete it. Writing over it would clear B3:E403 and lose the raw
# rows, so the write refuses instead of guessing.


def test_tab_name_is_the_bare_month() -> None:
    assert layout_tab_name(date(2026, 11, 1)) == "2026-11"


def test_raw_header_constant_matches_the_raw_pipeline() -> None:
    """One source of truth, pinned: two copies that drift would disarm the guard."""
    from banking import sync

    assert tuple(_RAW_HEADERS) == tuple(sync._HEADERS)


def _store_headers(worksheet: FakeWorksheet, headers: list[str]) -> None:
    for offset, header in enumerate(headers):
        worksheet.cells[(3, 2 + offset)] = header


def test_refresh_refuses_a_tab_that_still_holds_the_raw_grid() -> None:
    spreadsheet = FakeSpreadsheet()
    worksheet = FakeWorksheet("2026-11")
    _store_headers(worksheet, list(_RAW_HEADERS))
    spreadsheet.sheets["2026-11"] = worksheet
    writer, _ = _writer(spreadsheet)

    with pytest.raises(RawTabCollisionError) as excinfo:
        writer.write(
            document_id="doc",
            tab_name="2026-11",
            transactions=[_expense()],
            balances=[_balance()],
        )

    assert "raw" in str(excinfo.value)
    assert "2026-11" in str(excinfo.value)
    assert worksheet.cleared == []
    assert worksheet.region_updates == []
    assert worksheet.panel_updates == []


def test_refresh_still_runs_when_the_tab_already_holds_the_layout_headers() -> None:
    spreadsheet = FakeSpreadsheet()
    worksheet = FakeWorksheet("2026-11")
    _store_headers(worksheet, EXPENSE_HEADERS)
    spreadsheet.sheets["2026-11"] = worksheet
    writer, _ = _writer(spreadsheet)

    writer.write(
        document_id="doc",
        tab_name="2026-11",
        transactions=[_expense()],
        balances=[_balance()],
    )

    assert EXPENSE_REGION in worksheet.cleared
    assert worksheet.region_updates != []


def test_refresh_accepts_an_existing_but_empty_tab() -> None:
    spreadsheet = FakeSpreadsheet()
    worksheet = FakeWorksheet("2026-11")
    spreadsheet.sheets["2026-11"] = worksheet
    writer, _ = _writer(spreadsheet)

    writer.write(
        document_id="doc",
        tab_name="2026-11",
        transactions=[_expense()],
        balances=[_balance()],
    )

    assert EXPENSE_REGION in worksheet.cleared


def test_creation_sizes_the_content_columns_from_the_widest_cell() -> None:
    spreadsheet = FakeSpreadsheet()
    writer, _client = _writer(spreadsheet)

    writer.write("doc-1", "2026-08 Gastos", [_expense()], [_balance()])

    widths = _widths(spreadsheet)
    # Only the content columns; the spacers A, F and I keep the default width.
    assert set(widths) == {2, 3, 4, 5, 7, 8, 10, 11}
    # ``DESCRIPCIÓN`` (11 characters) is the widest cell in D: 11 * 7.8 + 28 = 114,
    # rounded up to the next 5 px.
    assert widths[4] == 115
    # J carries the summary labels, so the longest one sets the width.
    assert widths[10] >= 150


def test_a_longer_description_widens_its_column_on_the_next_run() -> None:
    spreadsheet = FakeSpreadsheet()
    writer, _client = _writer(spreadsheet)
    writer.write("doc-1", "2026-08 Gastos", [_expense()], [_balance()])
    before = _widths(spreadsheet)

    writer.write(
        "doc-1",
        "2026-08 Gastos",
        [_expense(description="Compra de material de oficina en la tienda del centro")],
        [_balance()],
    )

    after = _widths(spreadsheet)
    assert after[4] > before[4]
    # The other columns are not disturbed by a longer description.
    assert after[2] == before[2]
    assert after[7] == before[7]


def test_a_hand_typed_income_amount_widens_its_column() -> None:
    spreadsheet = FakeSpreadsheet()
    writer, _client = _writer(spreadsheet)
    writer.write("doc-1", "2026-08 Gastos", [_expense()], [])
    sheet = spreadsheet.sheets["2026-08 Gastos"]
    before = _widths(spreadsheet)
    sheet.cells[(4, 11)] = "123.456.789,00"  # the owner types Nómina by hand

    writer.write("doc-1", "2026-08 Gastos", [_expense(day=2)], [])

    after = _widths(spreadsheet)
    assert after[11] > before[11]
    assert after[11] >= len("123.456.789,00") * 7.8 + 28


def test_the_shared_expenses_are_tabulated_under_their_header() -> None:
    spreadsheet = FakeSpreadsheet()
    writer, _client = _writer(spreadsheet)

    writer.write("doc-1", "2026-08 Gastos", [_expense()], [])

    rows = _indented_rows(spreadsheet)
    labels = {row: CATEGORIES[row - 4] for row in rows}
    # A line hanging from a header: indented.
    assert labels[5] == "Mercadona" and 5 in rows
    assert labels[13] == "Petsitter" and 13 in rows
    # Its header: flush left.
    assert 4 not in rows  # Alimentación
    assert 12 not in rows  # Gatos
    assert 52 not in rows  # *Otros
