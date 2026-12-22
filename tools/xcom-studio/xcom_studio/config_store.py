"""Persistent JSON configuration & preset storage."""

import json
import os
from pathlib import Path
from typing import Any, Dict, List


DEFAULT_PRESETS: List[Dict[str, Any]] = [
    {"enabled": True, "name": "AT 测试", "payload": "AT", "is_hex": False, "newline": True},
    {"enabled": True, "name": "查询版本", "payload": "AT+VER?", "is_hex": False, "newline": True},
    {"enabled": True, "name": "系统状态", "payload": "AT+STATUS?", "is_hex": False, "newline": True},
    {"enabled": True, "name": "Modbus 读寄存器", "payload": "01 03 00 00 00 02 C4 0B", "is_hex": True, "newline": False},
    {"enabled": False, "name": "重启设备", "payload": "AT+RST", "is_hex": False, "newline": True},
    {"enabled": False, "name": "波形高速 40Hz", "payload": "RATE 40", "is_hex": False, "newline": True},
    {"enabled": False, "name": "波形标准 20Hz", "payload": "RATE 20", "is_hex": False, "newline": True},
]


def get_config_dir() -> Path:
    appdata = os.environ.get("APPDATA")
    if appdata:
        base = Path(appdata) / "XCOM-Studio"
    else:
        base = Path.home() / ".xcom-studio"
    base.mkdir(parents=True, exist_ok=True)
    return base


def get_config_path() -> Path:
    return get_config_dir() / "config.json"


class ConfigStore:
    """Loads and saves user preferences (theme, dark/light mode, presets)."""

    def __init__(self) -> None:
        self.path = get_config_path()
        self.data: Dict[str, Any] = self._load()

    def _load(self) -> Dict[str, Any]:
        defaults: Dict[str, Any] = {
            "theme_id": "claude",
            "theme_mode": "light",
            "presets": list(DEFAULT_PRESETS),
            "baudrate": 115200,
        }
        if self.path.exists():
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    defaults.update(raw)
            except Exception:
                pass
        return defaults

    def save(self) -> None:
        try:
            self.path.write_text(
                json.dumps(self.data, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except Exception:
            pass

    @property
    def theme_id(self) -> str:
        return str(self.data.get("theme_id", "claude"))

    @theme_id.setter
    def theme_id(self, value: str) -> None:
        self.data["theme_id"] = value
        self.save()

    @property
    def theme_mode(self) -> str:
        return str(self.data.get("theme_mode", "light"))

    @theme_mode.setter
    def theme_mode(self, value: str) -> None:
        self.data["theme_mode"] = value
        self.save()

    @property
    def presets(self) -> List[Dict[str, Any]]:
        return list(self.data.get("presets", DEFAULT_PRESETS))

    @presets.setter
    def presets(self, items: List[Dict[str, Any]]) -> None:
        self.data["presets"] = items
        self.save()
