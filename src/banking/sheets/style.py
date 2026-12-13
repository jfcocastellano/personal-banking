"""Sheet styling taken from the owner's ledger workbook (task 022).

The reference is `Gastos 2026 hasta 31 octubre inclusive.xlsx`, sheet `Plantilla`: Arial,
row height 12.75, no borders, no banding, three vertical blocks each with its own accent,
body in Arial 12 bold, amounts as ``#,##0.00 _€``.

The payload is built by a pure function so the requests can be inspected before any of
them touches the document.
"""

from __future__ import annotations

from typing import Any

from banking.sheets.layout import (
    _BALANCE_FIRST_ROW,
    _BALANCE_HEADER_ROW,
    _BALANCE_TITLE_ROW,
    _COL_B,
    _COL_E,
    _COL_G,
    _COL_H,
    _COL_J,
    _COL_K,
    _EXPENSE_LAST_ROW,
    _INCOME_FIRST_ROW,
    _INCOME_HEADER_ROW,
    _INCOME_LAST_ROW,
    _INCOME_TITLE_ROW,
    _SUMMARY_HEADER_ROW,
    _SUMMARY_INCOME_ROW,
    _SUMMARY_TITLE_ROW,
    _SUMMARY_TOTAL_ROW,
    _TITLE_ROW,
)

ARIAL = "Arial"
BODY_SIZE = 12
AMOUNT_FORMAT = "#,##0.00 _€"


def _hex(red: int, green: int, blue: int) -> dict[str, float]:
    """Colour the Sheets API accepts from the ``RRGGBB`` of the owner's capture."""
    return {"red": red / 255, "green": green / 255, "blue": blue / 255}


RED = _hex(0xFF, 0x00, 0x00)
WHITE = _hex(0xFF, 0xFF, 0xFF)
# The green of the shared-expenses catalogue (``G:H``) in the capture.
LIGHT_ORANGE = _hex(0xFA, 0xBF, 0x8F)

# Right-hand panel, taken from the capture the owner sent (task 022). The owner has
# since asked for each block to be one colour, title and header included: ``GREEN`` for
# INGRESOS, ``SALMON_TITLE`` for SALDO CUENTAS. ``BLUE_TITLE``/``BLUE_HEADER`` keep the
# two tones of his capture, and ``LIGHT_ORANGE`` is the accent of the shared-expenses
# block (``G:H``).
GREEN = _hex(0x9B, 0xBB, 0x59)
BLUE_TITLE = _hex(0x4F, 0x81, 0xBD)
BLUE_HEADER = _hex(0x54, 0x8D, 0xD4)
SALMON_TITLE = _hex(0xC0, 0x50, 0x4D)

# Every row is the same height: the owner picked a real row (2026-11-05, ``DELICIES
# ALBAL``) that happened to carry the header height and asked for the whole sheet to
# look like that. 28 px over the reference's 17 keeps the bold labels from looking
# cramped.
_ROW_HEIGHT = 28
# Column widths are not set here: ``layout.content_width_requests`` measures the
# widest rendered cell in each column, hand-typed content included.


def _cell_format(
    *,
    background: dict[str, float] | None = None,
    bold: bool = False,
    color: dict[str, float] | None = None,
    halign: str | None = None,
    number_format: str | None = None,
) -> dict[str, Any]:
    """One ``userEnteredFormat``, with only the properties that were asked for."""
    text: dict[str, Any] = {"fontFamily": ARIAL, "fontSize": BODY_SIZE, "bold": bold}
    if color is not None:
        text["foregroundColor"] = color
    fmt: dict[str, Any] = {"textFormat": text}
    if background is not None:
        fmt["backgroundColor"] = background
    if halign is not None:
        fmt["horizontalAlignment"] = halign
    if number_format is not None:
        fmt["numberFormat"] = {"type": "NUMBER", "pattern": number_format}
    return fmt


def _repeat(
    sheet_id: int, start_row: int, end_row: int, start_col: int, end_col: int, fmt: dict[str, Any]
) -> dict[str, Any]:
    """A ``repeatCell`` over a half-open grid range, touching format only."""
    return {
        "repeatCell": {
            "range": {
                "sheetId": sheet_id,
                "startRowIndex": start_row - 1,
                "endRowIndex": end_row,
                "startColumnIndex": start_col - 1,
                "endColumnIndex": end_col,
            },
            "cell": {"userEnteredFormat": fmt},
            "fields": "userEnteredFormat(" + ",".join(sorted(fmt)) + ")",
        }
    }


def _block(
    sheet_id: int,
    *,
    accent: dict[str, float],
    title_row: int,
    header_row: int,
    first_row: int,
    last_row: int,
    first_col: int,
    last_col: int,
) -> list[dict[str, Any]]:
    """Title band, header band and body for one block, in the reference's style."""
    return [
        _repeat(
            sheet_id,
            title_row,
            title_row,
            first_col,
            last_col,
            _cell_format(background=accent, bold=True, halign="CENTER"),
        ),
        _repeat(
            sheet_id,
            header_row,
            header_row,
            first_col,
            last_col,
            _cell_format(background=accent, bold=True, color=WHITE, halign="CENTER"),
        ),
        _repeat(sheet_id, first_row, last_row, first_col, last_col, _cell_format(bold=True)),
    ]


def format_requests(sheet_id: int) -> list[dict[str, Any]]:
    """Requests that paint the month tab the way the ledger workbook looks.

    Covers every block whose geometry is fixed by ``layout.py``: expenses (``B:E``,
    rows 2-403), shared expenses (``G:H``, rows 2-53) and the right-hand panel
    (``J:K``, income table, month summary and balances). The income amounts in
    ``K4:K10`` are typed by hand, so the panel only paints them; it never writes
    a value there.
    """
    requests = _block(
        sheet_id,
        accent=RED,
        title_row=2,
        header_row=3,
        first_row=4,
        last_row=403,
        first_col=2,
        last_col=5,
    )
    # Importes: the reference centres them and gives them its own number pattern.
    requests.append(
        _repeat(
            sheet_id,
            4,
            403,
            5,
            5,
            _cell_format(bold=True, halign="CENTER", number_format=AMOUNT_FORMAT),
        )
    )
    requests.extend(
        _block(
            sheet_id,
            accent=LIGHT_ORANGE,
            title_row=2,
            header_row=3,
            first_row=4,
            last_row=53,
            first_col=7,
            last_col=8,
        )
    )
    requests.append(
        _repeat(
            sheet_id,
            4,
            53,
            8,
            8,
            _cell_format(bold=True, halign="CENTER", number_format=AMOUNT_FORMAT),
        )
    )
    requests.extend(_right_hand_panel(sheet_id))
    return requests


# The balances block grows with the accounts (the layout caps it at eight rows, but a
# tab holding more pushes the total past the fixed floor), and this payload is pure, so
# it cannot take the row count as an argument. It paints the whole ``K`` body instead:
# ``K`` only ever holds the panel, and a formatted empty cell is invisible.
_PANEL_BODY_LAST_ROW = _EXPENSE_LAST_ROW  # 403


def _right_hand_panel(sheet_id: int) -> list[dict[str, Any]]:
    """The ``J:K`` column: income table, month summary and account balances.

    Row and column boundaries come from ``layout.py`` so the bands follow what the
    writer owns. Those constants are 0-based; ``_repeat`` takes 1-based columns.
    """
    j, k = _COL_J + 1, _COL_K + 1
    return [
        # INGRESOS: the income table, green.
        _repeat(
            sheet_id,
            _INCOME_TITLE_ROW,
            _INCOME_TITLE_ROW,
            j,
            k,
            _cell_format(background=GREEN, bold=True, color=WHITE, halign="CENTER"),
        ),
        # Same green as the title above it: the owner wants the income block to read as
        # one band, like he asked for the balances.
        _repeat(
            sheet_id,
            _INCOME_HEADER_ROW,
            _INCOME_HEADER_ROW,
            j,
            k,
            _cell_format(background=GREEN, bold=True, color=WHITE, halign="LEFT"),
        ),
        _repeat(
            sheet_id,
            _INCOME_FIRST_ROW,
            _INCOME_LAST_ROW,
            j,
            k,
            _cell_format(background=WHITE, bold=True, halign="LEFT"),
        ),
        _repeat(
            sheet_id,
            _INCOME_FIRST_ROW,
            _INCOME_LAST_ROW,
            k,
            k,
            _cell_format(background=WHITE, bold=True, halign="CENTER", number_format=AMOUNT_FORMAT),
        ),
        # RESUMEN MES: blue, the month summary the owner checks at a glance.
        _repeat(
            sheet_id,
            _SUMMARY_TITLE_ROW,
            _SUMMARY_TITLE_ROW,
            j,
            k,
            _cell_format(background=BLUE_TITLE, bold=True, color=WHITE, halign="CENTER"),
        ),
        _repeat(
            sheet_id,
            _SUMMARY_HEADER_ROW,
            _SUMMARY_HEADER_ROW,
            j,
            k,
            _cell_format(background=BLUE_HEADER, bold=True, color=WHITE, halign="LEFT"),
        ),
        _repeat(
            sheet_id,
            _SUMMARY_INCOME_ROW,
            _SUMMARY_TOTAL_ROW,
            j,
            k,
            _cell_format(background=WHITE, bold=True, halign="LEFT"),
        ),
        _repeat(
            sheet_id,
            _SUMMARY_INCOME_ROW,
            _SUMMARY_TOTAL_ROW,
            k,
            k,
            _cell_format(background=WHITE, bold=True, halign="CENTER", number_format=AMOUNT_FORMAT),
        ),
        _repeat(
            sheet_id,
            _BALANCE_TITLE_ROW,
            _BALANCE_TITLE_ROW,
            j,
            k,
            _cell_format(background=SALMON_TITLE, bold=True, color=WHITE, halign="CENTER"),
        ),
        # Same colour as the title above it: the owner reads the balances block as one
        # teja band, and white letters on the lighter orange were hard to make out.
        _repeat(
            sheet_id,
            _BALANCE_HEADER_ROW,
            _BALANCE_HEADER_ROW,
            j,
            k,
            _cell_format(background=SALMON_TITLE, bold=True, color=WHITE, halign="LEFT"),
        ),
        _repeat(
            sheet_id,
            _BALANCE_FIRST_ROW,
            _PANEL_BODY_LAST_ROW,
            j,
            k,
            _cell_format(background=WHITE, bold=True, halign="LEFT"),
        ),
        _repeat(
            sheet_id,
            _BALANCE_FIRST_ROW,
            _PANEL_BODY_LAST_ROW,
            k,
            k,
            _cell_format(background=WHITE, bold=True, halign="CENTER", number_format=AMOUNT_FORMAT),
        ),
    ]


def row_height_requests(sheet_id: int, rows: int) -> list[dict[str, Any]]:
    """One uniform row height for the whole tab, title and header rows included."""
    return [
        {
            "updateDimensionProperties": {
                "range": {
                    "sheetId": sheet_id,
                    "dimension": "ROWS",
                    "startIndex": 0,
                    "endIndex": rows,
                },
                "properties": {"pixelSize": _ROW_HEIGHT},
                "fields": "pixelSize",
            }
        }
    ]


def _reset_band(sheet_id: int, first_row: int, last_row: int, column: int) -> dict[str, Any]:
    """Put one column band back to the sheet's default look.

    The spacer on the far right is the panel's breathing room, not part of any block,
    but an ad-hoc paint can leave a title band bleeding into it. Dropping the whole
    ``userEnteredFormat`` is idempotent: the API resets the range and nothing else.
    """
    return {
        "repeatCell": {
            "range": {
                "sheetId": sheet_id,
                "startRowIndex": first_row - 1,
                "endRowIndex": last_row,
                "startColumnIndex": column - 1,
                "endColumnIndex": column,
            },
            "cell": {},
            "fields": "userEnteredFormat",
        }
    }


def _merge_band(sheet_id: int, row: int, first_col: int, last_col: int) -> dict[str, Any]:
    """Merge one title band across its block, so the label centres over the table."""
    return {
        "mergeCells": {
            "range": {
                "sheetId": sheet_id,
                "startRowIndex": row - 1,
                "endRowIndex": row,
                "startColumnIndex": first_col,
                "endColumnIndex": last_col + 1,
            },
            "mergeType": "MERGE_ROWS",
        }
    }


def layout_requests(sheet_id: int, *, column_count: int) -> list[dict[str, Any]]:
    """Structural touches that are not pure cell formatting.

    Merges the five title bands of the layout contract — ``B:E`` and ``G:H`` on the
    title row, plus the three ``J:K`` panel titles — and leaves one empty column on
    the far right. Merging is idempotent in the Sheets API (merging a range that is
    already merged is a no-op), so the creation path and the daily refresh can both
    send it and a tab that lost a band heals. The trailing column is only appended
    while the sheet still ends at ``K``, so running this twice does not keep adding
    columns. The spacer column itself is reset to the sheet default every run, so a
    band that bled into it from an ad-hoc paint does not survive.
    """
    j, k = _COL_J + 1, _COL_K + 1
    requests: list[dict[str, Any]] = [
        _merge_band(sheet_id, _TITLE_ROW, _COL_B, _COL_E),
        _merge_band(sheet_id, _TITLE_ROW, _COL_G, _COL_H),
        _merge_band(sheet_id, _TITLE_ROW, _COL_J, _COL_K),
    ]
    for title_row, accent in (
        (_SUMMARY_TITLE_ROW, BLUE_TITLE),
        (_BALANCE_TITLE_ROW, SALMON_TITLE),
    ):
        requests.append(_merge_band(sheet_id, title_row, _COL_J, _COL_K))
        requests.append(
            _repeat(
                sheet_id,
                title_row,
                title_row,
                j,
                k,
                _cell_format(background=accent, bold=True, color=WHITE, halign="CENTER"),
            )
        )
    if column_count <= _COL_K + 1:
        requests.append(
            {
                "appendDimension": {
                    "sheetId": sheet_id,
                    "dimension": "COLUMNS",
                    "length": 1,
                }
            }
        )
    requests.append(_reset_band(sheet_id, 1, _PANEL_BODY_LAST_ROW, _COL_K + 2))
    return requests
