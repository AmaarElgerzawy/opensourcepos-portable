import os
from pathlib import Path

from ospos_launcher.ports import HOST
from ospos_launcher.state import Secrets

DB_NAME = "ospos"
DB_USER = "ospos"


def _quote(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace("'", "\\'")
    return f"'{escaped}'"


def render_env(db_port: int, php_port: int, secrets: Secrets) -> str:
    lines = [
        "CI_ENVIRONMENT=production",
        f"app.allowedHostnames={_quote(f'{HOST}:{php_port}')}",
        f"database.default.hostname={_quote(HOST)}",
        f"database.default.port={db_port}",
        f"database.default.username={_quote(DB_USER)}",
        f"database.default.password={_quote(secrets.db_password)}",
        f"database.default.database={_quote(DB_NAME)}",
        "database.default.DBDriver='MySQLi'",
        "database.default.DBPrefix='ospos_'",
        f"encryption.key={secrets.encryption_key}",
    ]
    return "\n".join(lines) + "\n"


def write_env(path: Path, content: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(content.encode("utf-8"))
    os.replace(tmp, path)
