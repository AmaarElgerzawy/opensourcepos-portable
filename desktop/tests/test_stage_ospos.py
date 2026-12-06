from pathlib import Path

import pytest

from ospos_launcher.php import ensure_uploads_link, is_junction
from stage_ospos import PatchError, patch_paths

ORIGINAL = """<?php
class Paths
{
    public string $writableDirectory = __DIR__ . '/../../writable';
}
"""


def test_patch_paths_relocates_writable(tmp_path: Path) -> None:
    paths_php = tmp_path / "Paths.php"
    paths_php.write_text(ORIGINAL, encoding="utf-8")
    patch_paths(paths_php)
    text = paths_php.read_text(encoding="utf-8")
    assert "__DIR__ . '/../../../data/writable'" in text
    assert "'/../../writable'" not in text


def test_patch_paths_fails_loudly_when_line_changed(tmp_path: Path) -> None:
    paths_php = tmp_path / "Paths.php"
    paths_php.write_text("<?php // nothing", encoding="utf-8")
    with pytest.raises(PatchError):
        patch_paths(paths_php)


def test_ensure_uploads_link_moves_existing_files_and_links(tmp_path: Path) -> None:
    public = tmp_path / "public"
    (public / "uploads" / "item_pics").mkdir(parents=True)
    (public / "uploads" / "logo.png").write_bytes(b"x")
    data_uploads = tmp_path / "data" / "uploads"
    assert ensure_uploads_link(public, data_uploads)
    assert is_junction(public / "uploads")
    assert (data_uploads / "logo.png").read_bytes() == b"x"
    assert (public / "uploads" / "logo.png").exists()
    assert (data_uploads / "item_pics").is_dir()


def test_ensure_uploads_link_is_idempotent(tmp_path: Path) -> None:
    public = tmp_path / "public"
    (public / "uploads").mkdir(parents=True)
    data_uploads = tmp_path / "data" / "uploads"
    assert ensure_uploads_link(public, data_uploads)
    (data_uploads / "a.png").write_bytes(b"a")
    assert ensure_uploads_link(public, data_uploads)
    assert (public / "uploads" / "a.png").read_bytes() == b"a"


def test_ensure_uploads_link_keeps_data_copy_on_name_clash(tmp_path: Path) -> None:
    public = tmp_path / "public"
    (public / "uploads").mkdir(parents=True)
    (public / "uploads" / "logo.png").write_bytes(b"shipped")
    data_uploads = tmp_path / "data" / "uploads"
    data_uploads.mkdir(parents=True)
    (data_uploads / "logo.png").write_bytes(b"customer")
    assert ensure_uploads_link(public, data_uploads)
    assert (data_uploads / "logo.png").read_bytes() == b"customer"
