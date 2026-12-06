import json
import os
import secrets
from dataclasses import asdict, dataclass, fields
from pathlib import Path
from typing import Any, Literal


def write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


@dataclass(frozen=True)
class Secrets:
    db_password: str
    encryption_key: str
    root_password: str = ""

    @classmethod
    def load_or_create(cls, path: Path) -> "Secrets":
        if path.exists():
            raw = json.loads(path.read_text(encoding="utf-8"))
            loaded = cls(
                db_password=raw["db_password"],
                encryption_key=raw["encryption_key"],
                root_password=raw.get("root_password", ""),
            )
            if loaded.root_password:
                return loaded
            upgraded = cls(loaded.db_password, loaded.encryption_key, secrets.token_urlsafe(24))
            write_json_atomic(path, asdict(upgraded))
            return upgraded
        created = cls(
            db_password=secrets.token_urlsafe(24),
            encryption_key="hex2bin:" + secrets.token_hex(32),
            root_password=secrets.token_urlsafe(24),
        )
        write_json_atomic(path, asdict(created))
        return created


@dataclass
class DesktopSettings:
    print_mode: Literal["dialog", "direct"] = "dialog"
    printer_name: str | None = None
    window: dict[str, Any] | None = None

    @classmethod
    def load(cls, path: Path) -> "DesktopSettings":
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return cls()
        if not isinstance(raw, dict):
            return cls()
        known = {f.name for f in fields(cls)}
        settings = cls(**{k: v for k, v in raw.items() if k in known})
        if settings.print_mode not in ("dialog", "direct"):
            settings.print_mode = "dialog"
        return settings

    def save(self, path: Path) -> None:
        write_json_atomic(path, asdict(self))
