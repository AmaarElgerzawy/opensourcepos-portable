from pathlib import Path

import pytest

from build import REQUIRED_PATHS, LayoutError, assert_layout


def _complete_tree(root: Path) -> Path:
    for relative in REQUIRED_PATHS:
        target = root / relative
        if relative.endswith("/"):
            target.mkdir(parents=True, exist_ok=True)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("x", encoding="utf-8")
    paths_php = root / "ospos" / "app" / "Config" / "Paths.php"
    paths_php.write_text("__DIR__ . '/../../../data/writable'", encoding="utf-8")
    return root


def test_assert_layout_accepts_complete_tree(tmp_path: Path) -> None:
    assert_layout(_complete_tree(tmp_path / "OSPOS-Portable"))


def test_assert_layout_rejects_missing_runtime(tmp_path: Path) -> None:
    root = _complete_tree(tmp_path / "OSPOS-Portable")
    (root / "runtime" / "mariadb" / "bin" / "mariadbd.exe").unlink()
    with pytest.raises(LayoutError, match="mariadbd.exe"):
        assert_layout(root)


@pytest.mark.parametrize("leak", ["data/secrets.json", "ospos/.env"])
def test_assert_layout_rejects_shipped_data_or_env(tmp_path: Path, leak: str) -> None:
    root = _complete_tree(tmp_path / "OSPOS-Portable")
    (root / leak).parent.mkdir(parents=True, exist_ok=True)
    (root / leak).write_text("secret", encoding="utf-8")
    with pytest.raises(LayoutError):
        assert_layout(root)


def test_assert_layout_rejects_unpatched_paths(tmp_path: Path) -> None:
    root = _complete_tree(tmp_path / "OSPOS-Portable")
    (root / "ospos" / "app" / "Config" / "Paths.php").write_text("'/../../writable'", encoding="utf-8")
    with pytest.raises(LayoutError, match="Paths.php"):
        assert_layout(root)
