from pathlib import Path

from ospos_launcher.state import DesktopSettings, Secrets


def test_secrets_created_once_then_reused(tmp_path: Path) -> None:
    secrets_file = tmp_path / "secrets.json"
    first = Secrets.load_or_create(secrets_file)
    second = Secrets.load_or_create(secrets_file)
    assert first == second
    assert len(first.db_password) >= 24
    assert first.encryption_key.startswith("hex2bin:")


def test_settings_missing_file_returns_defaults(tmp_path: Path) -> None:
    assert DesktopSettings.load(tmp_path / "none.json") == DesktopSettings()


def test_settings_corrupt_file_returns_defaults(tmp_path: Path) -> None:
    settings_file = tmp_path / "s.json"
    settings_file.write_text("{not json", encoding="utf-8")
    assert DesktopSettings.load(settings_file) == DesktopSettings()


def test_settings_roundtrip(tmp_path: Path) -> None:
    settings_file = tmp_path / "s.json"
    DesktopSettings(print_mode="direct", printer_name="XP-80").save(settings_file)
    loaded = DesktopSettings.load(settings_file)
    assert loaded.print_mode == "direct"
    assert loaded.printer_name == "XP-80"
