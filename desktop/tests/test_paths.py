from pathlib import Path

from ospos_launcher.paths import AppPaths


def test_from_root_places_mutable_state_under_data(tmp_path: Path) -> None:
    paths = AppPaths.from_root(tmp_path)
    for attr in ("mysql_data", "writable", "uploads", "backups", "logs", "secrets_file", "settings_file"):
        assert getattr(paths, attr).is_relative_to(tmp_path / "data")
    assert paths.env_file == tmp_path / "ospos" / ".env"
    assert paths.php_exe == tmp_path / "runtime" / "php" / "php.exe"


def test_ensure_data_dirs_works_with_arabic_and_spaces(tmp_path: Path) -> None:
    root = tmp_path / "سطح المكتب" / "OSPOS Portable"
    paths = AppPaths.from_root(root)
    paths.ensure_data_dirs()
    assert (root / "data" / "writable" / "session").is_dir()
    assert (root / "data" / "uploads" / "item_pics").is_dir()


def test_is_writable_true_for_temp_dir(tmp_path: Path) -> None:
    assert AppPaths.from_root(tmp_path).is_writable()
