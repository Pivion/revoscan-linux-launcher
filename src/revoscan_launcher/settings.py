"""The launcher's own remembered choices.

Only what the user ticked last time: the USB box, the "Report GPU as" box and
its target. Nothing here is a default that turns mapping on; a missing,
unreadable or invalid file means everything off.
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass
from pathlib import Path

from .gpu import AMD_TARGETS, DEFAULT_TARGET_KEY


@dataclass(frozen=True)
class Settings:
    usb_enabled: bool = False
    mapping_enabled: bool = False
    target_key: str = DEFAULT_TARGET_KEY


def default_path(env: dict[str, str] | None = None) -> Path:
    env = dict(os.environ) if env is None else env
    base = env.get("XDG_CONFIG_HOME") or str(Path(env.get("HOME", str(Path.home()))) / ".config")
    return Path(base) / "revoscan-linux-launcher" / "settings.json"


def load(path: Path) -> Settings:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return Settings()
    if not isinstance(data, dict):
        return Settings()
    target = data.get("target_key")
    return Settings(
        usb_enabled=data.get("usb_enabled") is True,
        mapping_enabled=data.get("mapping_enabled") is True,
        target_key=target if isinstance(target, str) and target in AMD_TARGETS else DEFAULT_TARGET_KEY,
    )


def save(path: Path, settings: Settings) -> bool:
    """Write atomically. Returns False instead of raising: remembering a
    checkbox must never stop the launcher from working."""
    path = Path(path)
    temporary = path.with_name(path.name + ".tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary.write_text(json.dumps(asdict(settings), indent=2) + "\n", encoding="utf-8")
        os.replace(temporary, path)
    except OSError:
        try:
            temporary.unlink()
        except OSError:
            pass
        return False
    return True
