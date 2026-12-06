from pathlib import Path

from ospos_launcher.envfile import render_env, write_env
from ospos_launcher.state import Secrets


def test_render_env_contains_required_keys() -> None:
    env = render_env(3307, 8765, Secrets("pw", "hex2bin:ab"))
    assert "CI_ENVIRONMENT=production" in env
    assert "app.allowedHostnames='127.0.0.1:8765'" in env
    assert "database.default.hostname='127.0.0.1'" in env
    assert "database.default.port=3307" in env
    assert "database.default.username='ospos'" in env
    assert "database.default.password='pw'" in env
    assert "database.default.database='ospos'" in env
    assert "encryption.key=hex2bin:ab" in env


def test_render_env_escapes_quote_in_password() -> None:
    assert "database.default.password='pw\\'x'" in render_env(3307, 8765, Secrets("pw'x", "k"))


def test_write_env_is_utf8_without_bom_in_arabic_path(tmp_path: Path) -> None:
    target = tmp_path / "سطح المكتب" / "ospos" / ".env"
    target.parent.mkdir(parents=True)
    write_env(target, "A=1\n")
    assert target.read_bytes() == b"A=1\n"
