from pathlib import Path

import pytest

from ospos_launcher import messages, printing
from ospos_launcher.printing import PRINT_OVERRIDE_JS, PrintApi, render_print_settings_page
from ospos_launcher.state import DesktopSettings


class FakeWindow:
    def __init__(self) -> None:
        self.scripts: list[str] = []

    def evaluate_js(self, script: str) -> None:
        self.scripts.append(script)


class Harness:
    def __init__(self, tmp_path: Path, settings: DesktopSettings, printers: list[str]) -> None:
        self.settings_file = tmp_path / "desktop-settings.json"
        settings.save(self.settings_file)
        self.window = FakeWindow()
        self.silent: list[str] = []
        self.notices: list[str] = []
        self.api = PrintApi(
            settings, self.settings_file, lambda: self.window,
            list_printers=lambda: printers,
            silent_print=lambda window, name: self.silent.append(name),
            notify=self.notices.append,
        )


def test_dialog_mode_uses_original_print(tmp_path: Path) -> None:
    harness = Harness(tmp_path, DesktopSettings(), ["XP-80"])
    assert harness.api.print_page() == {"ok": True, "fallback": False}
    assert harness.window.scripts == ["window.__osposPrint()"]
    assert harness.silent == []


def test_direct_mode_prints_silently_to_chosen_printer(tmp_path: Path) -> None:
    harness = Harness(tmp_path, DesktopSettings(print_mode="direct", printer_name="XP-80"), ["XP-80"])
    assert harness.api.print_page() == {"ok": True, "fallback": False}
    assert harness.silent == ["XP-80"]
    assert harness.window.scripts == []


def test_missing_printer_falls_back_to_dialog(tmp_path: Path) -> None:
    harness = Harness(tmp_path, DesktopSettings(print_mode="direct", printer_name="XP-80"), ["Microsoft Print to PDF"])
    assert harness.api.print_page() == {"ok": True, "fallback": True}
    assert harness.window.scripts == ["window.__osposPrint()"]
    assert harness.notices == [messages.PRINTER_MISSING.format(printer="XP-80")]
    assert DesktopSettings.load(harness.settings_file).print_mode == "dialog"


def test_silent_print_error_falls_back_to_dialog(tmp_path: Path) -> None:
    harness = Harness(tmp_path, DesktopSettings(print_mode="direct", printer_name="XP-80"), ["XP-80"])

    def broken(window: object, name: str) -> None:
        raise RuntimeError("spooler down")

    harness.api._silent_print = broken
    assert harness.api.print_page() == {"ok": True, "fallback": True}
    assert harness.window.scripts == ["window.__osposPrint()"]


def test_save_settings_accepts_direct_with_known_printer(tmp_path: Path) -> None:
    harness = Harness(tmp_path, DesktopSettings(), ["XP-80"])
    assert harness.api.save_settings("direct", "XP-80") == {"ok": True}
    saved = DesktopSettings.load(harness.settings_file)
    assert (saved.print_mode, saved.printer_name) == ("direct", "XP-80")


@pytest.mark.parametrize(("mode", "printer"), [("direct", "Ghost"), ("direct", None), ("silent", "XP-80")])
def test_save_settings_rejects_invalid_choice(tmp_path: Path, mode: str, printer: str | None) -> None:
    harness = Harness(tmp_path, DesktopSettings(), ["XP-80"])
    assert harness.api.save_settings(mode, printer)["ok"] is False
    assert DesktopSettings.load(harness.settings_file).print_mode == "dialog"


def test_get_settings_lists_printers(tmp_path: Path) -> None:
    harness = Harness(tmp_path, DesktopSettings(print_mode="direct", printer_name="XP-80"), ["XP-80", "PDF"])
    assert harness.api.get_settings() == {"mode": "direct", "printer": "XP-80", "printers": ["XP-80", "PDF"]}


def test_override_script_waits_for_pywebview_and_keeps_original() -> None:
    assert "window.__osposPrint" in PRINT_OVERRIDE_JS
    assert "pywebviewready" in PRINT_OVERRIDE_JS
    assert "print_page" in PRINT_OVERRIDE_JS


def test_print_settings_page_is_rtl() -> None:
    page = render_print_settings_page()
    assert 'dir="rtl"' in page
    assert "save_settings" in page


def test_list_printers_returns_installed_printer_names() -> None:
    names = printing.list_printers()
    assert isinstance(names, list)
    assert all(isinstance(name, str) for name in names)
