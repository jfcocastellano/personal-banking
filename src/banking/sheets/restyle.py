"""Repaint existing month tabs with the owner's ledger look (task 022).

The daily writer already paints the tab it writes, so the current month heals on its
next refresh and a month created today is born styled. This module is the path for the
tabs no writer will ever touch again: it walks the layout tabs of the document and sends
the same pure payload to each one, without writing a single value.

A tab counts as a layout tab when its header row holds the expense labels. The name
cannot decide it — the raw grid of an archived month is called after the bare month,
exactly like the layout tab that replaced it — so the check reads row 3. Raw tabs are
skipped on purpose: they keep the five-column grid of the old pipeline, where
``B:E``/``G:H``/``J:K`` hold movements, not blocks, and painting them would put the
ledger accents on top of data.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass

import gspread

from banking.sheets.layout import (
    _EXPENSE_HEADERS,
    _HEADER_ROW,
    _apply_geometry,
    _apply_style,
    _panel_is_current,
)

logger = logging.getLogger(__name__)


class NotALayoutTabError(Exception):
    """Raised when a tab was asked for by name but is not a layout tab."""


@dataclass(frozen=True)
class RestyledTab:
    """One tab of the document and what the pass did to it.

    ``styled`` is ``False`` for the tabs the pass leaves alone, and ``reason`` says why
    so the command can report the skip instead of hiding it.
    """

    tab_name: str
    styled: bool
    reason: str | None = None


def is_current_panel(worksheet: gspread.Worksheet) -> bool:
    """Whether the tab already holds the 022 panel the style is written for."""
    return _panel_is_current(worksheet)


def is_layout_tab(worksheet: gspread.Worksheet) -> bool:
    """Whether the tab carries the expense header row, i.e. the layout geometry.

    gspread returns a row from column A, so an empty ``A3`` arrives as a leading blank;
    the labels are compared from the first filled cell, the same rule the collision
    guard uses.
    """
    values = worksheet.row_values(_HEADER_ROW)
    while values and not str(values[0]).strip():
        values = values[1:]
    return [str(cell).strip() for cell in values[: len(_EXPENSE_HEADERS)]] == list(_EXPENSE_HEADERS)


def restyle_tab(worksheet: gspread.Worksheet, spreadsheet: gspread.Spreadsheet) -> None:
    """Paint one tab: the style payload, then the widths its content asks for."""
    _apply_style(worksheet, spreadsheet)
    _apply_geometry(worksheet, spreadsheet)


def restyle(
    spreadsheet: gspread.Spreadsheet,
    tabs: Sequence[str] = (),
) -> list[RestyledTab]:
    """Style the layout tabs of ``spreadsheet``, every one of them by default.

    Idempotent: the payload only formats, never writes a value, and every request in it
    can be replayed (merging an already merged band is a no-op).

    Args:
        spreadsheet: The open document.
        tabs: Tabs asked for by name. Empty means every layout tab in the document.

    Returns:
        One entry per tab considered, in document order.

    Raises:
        NotALayoutTabError: a named tab is missing or is not a layout tab.
    """
    if tabs:
        worksheets = [_named_layout_worksheet(spreadsheet, name) for name in tabs]
    else:
        worksheets = _layout_worksheets(spreadsheet)

    results: list[RestyledTab] = []
    for worksheet in worksheets:
        if not is_layout_tab(worksheet):
            # Only the walk can end up here: a tab asked for by name was already
            # checked, so this is the raw grid of an archived month.
            results.append(
                RestyledTab(
                    tab_name=worksheet.title,
                    styled=False,
                    reason="no tiene la cabecera de gastos del layout",
                )
            )
            continue
        if not _panel_is_current(worksheet):
            # The panel of a tab written before 022 sits on other rows, so painting the
            # new bands would leave it half-migrated: the pass refuses instead of
            # guessing, and the tab is migrated by the writer or by hand first.
            results.append(
                RestyledTab(
                    tab_name=worksheet.title,
                    styled=False,
                    reason="su panel es el de antes de 022; hay que migrarlo primero",
                )
            )
            continue
        restyle_tab(worksheet, spreadsheet)
        results.append(RestyledTab(tab_name=worksheet.title, styled=True))
        logger.info("Restyle: tab=%s status=styled", worksheet.title)
    return results


def _layout_worksheets(spreadsheet: gspread.Spreadsheet) -> list[gspread.Worksheet]:
    """Every tab of the document, in the order the owner sees them."""
    try:
        return list(spreadsheet.worksheets())
    except gspread.exceptions.APIError as exc:
        raise NotALayoutTabError(f"no se pudieron leer las pestañas: {exc}") from exc


def _named_layout_worksheet(spreadsheet: gspread.Spreadsheet, tab_name: str) -> gspread.Worksheet:
    """A tab asked for by name, checked before anything is painted.

    Naming a raw tab is an error rather than a skip: the owner asked for that tab and
    the pass cannot honour it, so silence would look like success.
    """
    try:
        worksheet = spreadsheet.worksheet(tab_name)
    except gspread.exceptions.WorksheetNotFound as exc:
        raise NotALayoutTabError(f"no existe la pestaña «{tab_name}»") from exc
    if not is_layout_tab(worksheet):
        raise NotALayoutTabError(
            f"la pestaña «{tab_name}» no es de layout: no tiene la cabecera de gastos"
        )
    if not is_current_panel(worksheet):
        raise NotALayoutTabError(
            f"la pestaña «{tab_name}» tiene el panel anterior a 022; migra ese panel "
            f"antes de pintarla"
        )
    return worksheet
