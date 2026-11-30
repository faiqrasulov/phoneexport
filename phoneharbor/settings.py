"""Small persistent settings (where backups go, and every place backups have ever gone)."""
from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

from . import paths

_lock = threading.Lock()


def _file() -> Path:
    return paths.APP_SUPPORT / "settings.json"


def load() -> dict[str, Any]:
    try:
        return json.loads(_file().read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return {}


def save(data: dict[str, Any]) -> None:
    with _lock:
        _file().parent.mkdir(parents=True, exist_ok=True)
        tmp = _file().with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        tmp.replace(_file())


def backup_root() -> Path:
    """Where new backups are written. Default: inside this Mac's Application Support."""
    chosen = load().get("backup_dir")
    return Path(chosen) if chosen else paths.BACKUPS


def set_backup_root(path: Path | None) -> None:
    data = load()
    if path is None or Path(path) == paths.BACKUPS:
        data.pop("backup_dir", None)
    else:
        data["backup_dir"] = str(path)
        known = data.setdefault("backup_dirs", [])
        if str(path) not in known:
            known.append(str(path))
    save(data)


def known_backup_roots() -> list[Path]:
    """Every folder PhoneExport has backed up to, so old backups on an external drive stay listed."""
    roots = [paths.BACKUPS] + [Path(p) for p in load().get("backup_dirs", [])]
    seen: list[Path] = []
    for r in roots:
        if r not in seen:
            seen.append(r)
    return seen
