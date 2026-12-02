"""CLI handler for the ``banking style`` subcommand.

``banking style`` repaints month tabs with the owner's ledger look (task 022) without
writing a single value: the same pure payload the daily writer sends to the tab it
writes, applied to every layout tab of the document — or to the ones named with
``--sheet``, which must exist and must be layout tabs.

It is the path for the tabs no writer will touch again: the current month is already
repainted by every daily pass, and a month created today is born styled. Raw tabs (the
archived five-column grids) are reported as skipped, never painted.

Exit codes: ``0`` when every layout tab was painted, ``1`` when a paint failed, ``2``
when a named tab does not exist or is not a layout tab.
"""

from __future__ import annotations

import argparse
import sys
import time

from banking.config.secret_store import SecretStore
from banking.sheets.restyle import NotALayoutTabError, RestyledTab, restyle
from banking.sheets.writer import _build_client, _open_spreadsheet

_SHEET_ID_KEY = "GOOGLE_SHEET_ID"

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_UNKNOWN_TAB = 2


def add_parser(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Register the ``style`` subcommand.

    Args:
        subparsers: The subparsers action from the parent ArgumentParser.
    """
    parser = subparsers.add_parser(
        "style",
        help="Aplica el estilo del libro a las pestañas de layout (no escribe valores)",
    )
    parser.add_argument(
        "--sheet",
        metavar="NOMBRE",
        action="append",
        default=None,
        help="Pestaña concreta, repetible (por defecto: todas las pestañas de layout)",
    )


def handle(args: argparse.Namespace) -> int:
    """Paint the requested tabs and report what happened to each one.

    Args:
        args: Parsed CLI arguments; ``--sheet`` is a list of names or ``None``.

    Returns:
        Exit code: ``0`` when every layout tab was painted, ``1`` when a paint
        failed, ``2`` when a named tab is missing or is not a layout tab.
    """
    start = time.monotonic()
    tabs = tuple(getattr(args, "sheet", None) or ())

    try:
        spreadsheet = _open_spreadsheet(_build_client(), SecretStore().get(_SHEET_ID_KEY))
        results = restyle(spreadsheet, tabs)
    except NotALayoutTabError as exc:
        print(f"ERROR (style): {exc}", file=sys.stderr)
        return EXIT_UNKNOWN_TAB
    except Exception as exc:
        print(f"ERROR (style): no se pudo aplicar el estilo: {exc}", file=sys.stderr)
        return EXIT_FAILED

    _print_report(results)
    styled = [result.tab_name for result in results if result.styled]
    if not styled:
        print("No hay ninguna pestaña de layout en el documento")
        return EXIT_OK
    skipped = len(results) - len(styled)
    print(
        f"Estilo aplicado a {len(styled)} pestaña{'s' if len(styled) != 1 else ''} "
        f"({', '.join(styled)})"
        + (f", {skipped} sin tocar" if skipped else "")
        + f" — {time.monotonic() - start:.2f}s"
    )
    return EXIT_OK


def _print_report(results: list[RestyledTab]) -> None:
    for result in results:
        if result.styled:
            print(f"  - {result.tab_name}: repintada")
        else:
            print(f"  - {result.tab_name}: sin tocar — {result.reason}")
