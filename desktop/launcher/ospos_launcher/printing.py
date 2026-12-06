import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ospos_launcher import messages
from ospos_launcher.state import DesktopSettings

log = logging.getLogger("ospos_launcher")

PRINT_SETTINGS_PAGE = Path(__file__).with_name("print_settings.html")
ORIGINAL_PRINT_JS = "window.__osposPrint()"

# Installed before page scripts run, so OSPOS's own print-after-sale call is routed too.
PRINT_OVERRIDE_JS = """
(function () {
  if (window.__osposPrint) { return; }
  window.__osposPrint = window.print.bind(window);
  window.print = function () {
    const send = () => window.pywebview.api.print_page();
    if (window.pywebview && window.pywebview.api && window.pywebview.api.print_page) {
      send();
    } else {
      window.addEventListener("pywebviewready", send, { once: true });
    }
  };
})();
"""


def list_printers() -> list[str]:
    import clr

    clr.AddReference("System.Drawing")
    from System.Drawing.Printing import PrinterSettings

    return [str(name) for name in PrinterSettings.InstalledPrinters]


def silent_print(window: Any, printer_name: str) -> None:
    from System import Action

    form = window.native

    def print_on_ui_thread() -> None:
        core = form.browser.webview.CoreWebView2
        settings = core.Environment.CreatePrintSettings()
        settings.PrinterName = printer_name
        settings.ShouldPrintBackgrounds = True
        settings.ShouldPrintHeaderAndFooter = False
        core.PrintAsync(settings)

    form.Invoke(Action(print_on_ui_thread))


def install_print_override(window: Any) -> None:
    from System import Action

    form = window.native

    def add_script() -> None:
        form.browser.webview.CoreWebView2.AddScriptToExecuteOnDocumentCreatedAsync(PRINT_OVERRIDE_JS)

    form.Invoke(Action(add_script))
    window.evaluate_js(PRINT_OVERRIDE_JS)


def render_print_settings_page() -> str:
    return PRINT_SETTINGS_PAGE.read_text(encoding="utf-8")


class PrintApi:
    def __init__(
        self,
        settings: DesktopSettings,
        settings_file: Path,
        get_window: Callable[[], Any],
        list_printers: Callable[[], list[str]] = list_printers,
        silent_print: Callable[[Any, str], None] = silent_print,
        notify: Callable[[str], None] | None = None,
    ) -> None:
        self._settings = settings
        self._settings_file = settings_file
        self._get_window = get_window
        self._list_printers = list_printers
        self._silent_print = silent_print
        self._notify = notify or (lambda text: None)

    def _print_with_dialog(self) -> None:
        self._get_window().evaluate_js(ORIGINAL_PRINT_JS)

    def print_page(self) -> dict[str, bool]:
        printer = self._settings.printer_name
        if self._settings.print_mode != "direct" or not printer:
            self._print_with_dialog()
            return {"ok": True, "fallback": False}
        if printer not in self._list_printers():
            self._notify(messages.PRINTER_MISSING.format(printer=printer))
            self._settings.print_mode = "dialog"
            self._settings.save(self._settings_file)
            self._print_with_dialog()
            return {"ok": True, "fallback": True}
        try:
            self._silent_print(self._get_window(), printer)
        except Exception:
            log.exception("direct print to %s failed", printer)
            self._print_with_dialog()
            return {"ok": True, "fallback": True}
        return {"ok": True, "fallback": False}

    def get_settings(self) -> dict[str, Any]:
        return {
            "mode": self._settings.print_mode,
            "printer": self._settings.printer_name,
            "printers": self._list_printers(),
        }

    def save_settings(self, mode: str, printer: str | None) -> dict[str, Any]:
        if mode == "dialog":
            self._settings.print_mode = "dialog"
        elif mode == "direct" and printer and printer in self._list_printers():
            self._settings.print_mode = "direct"
            self._settings.printer_name = printer
        else:
            return {"ok": False, "error": messages.PRINT_SETTINGS_INVALID}
        self._settings.save(self._settings_file)
        return {"ok": True}
