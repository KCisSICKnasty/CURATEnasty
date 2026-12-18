"""Centralized logging helper for MO2 Python Plugins.

Writes to:
1. Dedicated file inside MO2's logs directory (<MO2>/logs/<filename>, flushed immediately)
2. Native MO2 log via qInfo / qWarning / qCritical (appears in MO2 GUI Log pane)
"""

from __future__ import annotations

import datetime
import os
import tempfile
from pathlib import Path
from typing import Optional

try:
    from PyQt6.QtCore import qCritical, qDebug, qInfo, qWarning
except ImportError:
    qInfo = qWarning = qCritical = qDebug = None


def _resolve_mo2_log_dir() -> Path:
    """Resolves the MO2 logs directory relative to this plugin file, with a writable fallback."""
    here = Path(__file__).resolve().parent
    if here.parent.name.lower() == "plugins":
        candidate = here.parent.parent / "logs"
    elif here.name.lower() == "plugins":
        candidate = here.parent / "logs"
    else:
        candidate = here / "logs"

    try:
        candidate.mkdir(parents=True, exist_ok=True)
        probe = candidate / ".write_test"
        probe.touch(exist_ok=True)
        probe.unlink(missing_ok=True)
        return candidate
    except Exception:
        local_app = os.environ.get("LOCALAPPDATA")
        fallback = (
            Path(local_app) / "ModOrganizer" / "logs"
            if local_app
            else Path(tempfile.gettempdir()) / "ModOrganizer" / "logs"
        )
        try:
            fallback.mkdir(parents=True, exist_ok=True)
        except Exception:
            pass
        return fallback


class PluginLogger:
    def __init__(self, name: str, filename: str = "auto_download_retry.log"):
        self.name = name
        self.log_dir = _resolve_mo2_log_dir()
        self.log_file = self.log_dir / filename

    def _write(self, level: str, msg: str):
        now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
        line = f"[{now}] [{level}] [{self.name}] {msg}\n"

        # 1. Write to dedicated log file
        try:
            with open(self.log_file, "a", encoding="utf-8", errors="replace") as f:
                f.write(line)
                f.flush()
                try:
                    os.fsync(f.fileno())
                except Exception:
                    pass
        except Exception:
            pass

        # 2. Forward to MO2 native logger (only error/critical to avoid mo_interface.log spam loops)
        formatted_msg = f"[{self.name}] {msg}"
        if level == "ERROR" and qCritical:
            qCritical(formatted_msg)

    def info(self, msg: str):
        self._write("INFO", msg)

    def warn(self, msg: str):
        self._write("WARN", msg)

    def error(self, msg: str):
        self._write("ERROR", msg)

    def debug(self, msg: str):
        self._write("DEBUG", msg)

