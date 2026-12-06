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


def test_layout_requires_shipped_writable_template() -> None:
    assert "ospos/writable/uploads/importCustomers.csv" in REQUIRED_PATHS


def test_assemble_refuses_to_delete_a_bundle_holding_user_data(tmp_path: Path) -> None:
    from build import assemble

    bundle = tmp_path / "OSPOS-Portable"
    (bundle / "data").mkdir(parents=True)
    (bundle / "data" / "secrets.json").write_text("{}", encoding="utf-8")
    with pytest.raises(LayoutError):
        assemble(tmp_path / "l", tmp_path / "r", tmp_path / "o", bundle)
    assert (bundle / "data" / "secrets.json").exists()
