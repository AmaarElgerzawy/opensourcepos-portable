# PyInstaller spec for the portable OSPOS launcher (onedir, no console).
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files

LAUNCHER_DIR = Path(SPECPATH)
PACKAGE_DIR = LAUNCHER_DIR / "ospos_launcher"

a = Analysis(
    [str(PACKAGE_DIR / "__main__.py")],
    pathex=[str(LAUNCHER_DIR)],
    datas=[
        (str(PACKAGE_DIR / "setup.html"), "ospos_launcher"),
        (str(PACKAGE_DIR / "print_settings.html"), "ospos_launcher"),
        *collect_data_files("webview"),
    ],
    hiddenimports=["webview.platforms.winforms", "webview.platforms.edgechromium", "clr"],
    excludes=["webview.platforms.qt", "webview.platforms.gtk", "webview.platforms.cef", "webview.platforms.cocoa"],
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="OSPOS",
    console=False,
    icon=str(LAUNCHER_DIR / "ospos.ico"),
)
coll = COLLECT(exe, a.binaries, a.datas, name="OSPOS")
