"""Tests for the `banking style` CLI subcommand (no network, no spreadsheet).

``_build_client``, ``SecretStore`` and ``restyle`` are always patched: a test that opened
a real document would be a bug in this file.
"""

import subprocess
import sys
from typing import Any

import pytest

from banking.__main__ import _build_parser
from banking.cli import style as style_cli
from banking.sheets.restyle import NotALayoutTabError, RestyledTab


class _FakeSecretStore:
    """Stands in for SecretStore so no encrypted configuration is read."""

    def __init__(self, *args: object, **kwargs: object) -> None:
        pass

    def get(self, key: str) -> str:
        assert key == "GOOGLE_SHEET_ID"
        return "fake-document-id"


class _FakeClient:
    def open_by_key(self, document_id: str) -> str:
        return f"spreadsheet:{document_id}"


def _install(
    monkeypatch: pytest.MonkeyPatch,
    *,
    results: list[RestyledTab] | None = None,
    error: Exception | None = None,
) -> list[dict[str, Any]]:
    """Patch the three collaborators and record what the handler asked for."""
    calls: list[dict[str, Any]] = []

    def fake_restyle(spreadsheet: Any, tabs: tuple[str, ...] = ()) -> list[RestyledTab]:
        calls.append({"spreadsheet": spreadsheet, "tabs": tabs})
        if error is not None:
            raise error
        return results if results is not None else []

    monkeypatch.setattr(style_cli, "SecretStore", _FakeSecretStore)
    monkeypatch.setattr(style_cli, "_build_client", lambda: _FakeClient())
    monkeypatch.setattr(style_cli, "restyle", fake_restyle)
    return calls


def test_style_subcommand_is_registered() -> None:
    args = _build_parser().parse_args(["style"])

    assert args.command == "style"
    assert args.sheet is None


def test_style_accepts_repeated_sheet_arguments() -> None:
    args = _build_parser().parse_args(["style", "--sheet", "2026-11", "--sheet", "2026-12"])

    assert args.sheet == ["2026-11", "2026-12"]


def test_style_appears_in_the_usage_listing() -> None:
    result = subprocess.run([sys.executable, "-m", "banking"], capture_output=True, text=True)

    assert result.returncode == 0
    assert "style" in result.stdout


def test_style_help_documents_the_sheet_option() -> None:
    result = subprocess.run(
        [sys.executable, "-m", "banking", "style", "--help"], capture_output=True, text=True
    )

    assert result.returncode == 0
    assert "--sheet" in result.stdout


def test_the_default_paints_every_layout_tab(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    calls = _install(
        monkeypatch,
        results=[
            RestyledTab(tab_name="2026-10", styled=False, reason="no es de layout"),
            RestyledTab(tab_name="2026-11", styled=True),
            RestyledTab(tab_name="2026-12", styled=True),
        ],
    )

    assert style_cli.handle(_build_parser().parse_args(["style"])) == 0

    assert calls == [{"spreadsheet": "spreadsheet:fake-document-id", "tabs": ()}]
    captured = capsys.readouterr()
    assert "2026-11: repintada" in captured.out
    assert "2026-10: sin tocar — no es de layout" in captured.out
    assert "Estilo aplicado a 2 pestañas (2026-11, 2026-12), 1 sin tocar" in captured.out


def test_named_tabs_are_passed_through(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    calls = _install(monkeypatch, results=[RestyledTab(tab_name="2026-12", styled=True)])

    exit_code = style_cli.handle(_build_parser().parse_args(["style", "--sheet", "2026-12"]))

    assert exit_code == 0
    assert calls[0]["tabs"] == ("2026-12",)
    assert "Estilo aplicado a 1 pestaña (2026-12)" in capsys.readouterr().out


def test_a_document_without_layout_tabs_says_so(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _install(monkeypatch, results=[RestyledTab(tab_name="2026-10", styled=False, reason="crudo")])

    exit_code = style_cli.handle(_build_parser().parse_args(["style"]))

    assert exit_code == 0
    assert "No hay ninguna pestaña de layout en el documento" in capsys.readouterr().out


def test_an_unknown_tab_exits_two(monkeypatch: pytest.MonkeyPatch) -> None:
    _install(monkeypatch, error=NotALayoutTabError("no existe la pestaña «2026-13»"))

    exit_code = style_cli.handle(_build_parser().parse_args(["style", "--sheet", "2026-13"]))

    assert exit_code == 2


def test_a_failed_paint_exits_one(monkeypatch: pytest.MonkeyPatch) -> None:
    _install(monkeypatch, error=RuntimeError("quota exceeded"))

    exit_code = style_cli.handle(_build_parser().parse_args(["style"]))

    assert exit_code == 1


def test_the_unknown_tab_error_names_the_tab_on_stderr(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _install(monkeypatch, error=NotALayoutTabError("no existe la pestaña «2026-13»"))

    style_cli.handle(_build_parser().parse_args(["style", "--sheet", "2026-13"]))

    captured = capsys.readouterr()
    assert "ERROR (style)" in captured.err
    assert "2026-13" in captured.err
