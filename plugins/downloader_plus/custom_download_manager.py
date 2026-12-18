"""Custom Resilient Download Manager for Mod Organizer 2 (v2.2).

Replaces MO2's built-in HTTP/2 downloader with a fault-tolerant,
HTTP/1.1 download engine and integrated download history browser featuring:
1. Pre-MO2 NXM interception via nxm_relay.exe + localhost TCP IPC, bypassing MO2's C++ queue.
2. Direct Nexus API integration using Windows Credential Manager authentication.
3. Complete metadata indexing (Mod Name, File Name, Version, Author, Category, Description).
4. Resilient HTTP/1.1 streaming with URL sanitization and automatic Range: bytes=X- resume.
5. Persistent .part + .part.json partial state for cross-restart Pause/Resume.
6. Atomic MO2 .meta file generation matching MO2's native DownloadManager format.
7. Compact, responsive Downloader+ tab showing BOTH active downloads and existing
   downloads/installed archives from downloads/, with filter, drag-drop, sort, and Install.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from dataclasses import dataclass
from datetime import datetime
import hmac
import html
import http.client
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import email.message
import sys
import threading
import time
from typing import Callable, Dict, List, Optional, Set, Tuple
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
import winreg

import mobase
from PyQt6.QtCore import (
    Q_ARG,
    QCoreApplication,
    QEvent,
    QFileSystemWatcher,
    QMetaObject,
    QMimeData,
    QObject,
    QPoint,
    QPointF,
    QRect,
    QRectF,
    QSettings,
    QStandardPaths,
    Qt,
    QTimer,
    QUrl,
    pyqtSignal,
    pyqtSlot,
)
from PyQt6.QtGui import (
    QAction,
    QBrush,
    QColor,
    QDragEnterEvent,
    QDragMoveEvent,
    QDropEvent,
    QFont,
    QIcon,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
    QResizeEvent,
)
from PyQt6.QtNetwork import (
    QHostAddress,
    QTcpServer,
    QTcpSocket,
)
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

# Ensure plugins folder is on sys.path
_PLUGIN_DIR = Path(__file__).resolve().parent
if str(_PLUGIN_DIR) not in sys.path:
    sys.path.insert(0, str(_PLUGIN_DIR))

try:
    from .retry_logger import PluginLogger
except Exception:
    from retry_logger import PluginLogger

logger = PluginLogger("CustomDownloader", "custom_download_manager.log")
logger.info("custom_download_manager.py (v2.2 Resilient Engine) module loaded.")


# ==============================================================================
# 0. Plugin Persistent Settings (Explicit INI Storage)
# ==============================================================================

_SETTINGS_FILE = _PLUGIN_DIR / "downloader_settings.ini"


def get_downloader_settings() -> QSettings:
    """Returns a QSettings instance backed by an explicit INI file."""
    return QSettings(str(_SETTINGS_FILE), QSettings.Format.IniFormat)


def get_setting_bool(key: str, default: bool = False) -> bool:
    """Safely retrieves a boolean value from the INI settings."""
    try:
        settings = get_downloader_settings()
        val = settings.value(key, default)
        if isinstance(val, bool):
            return val
        if isinstance(val, (int, float)):
            return bool(val)
        if isinstance(val, str):
            return val.strip().lower() in ("true", "1", "yes", "on")
        return bool(default)
    except Exception as e:
        logger.error(f"Error reading bool setting {key}: {e}")
        return default


def set_setting_bool(key: str, value: bool) -> None:
    """Persistently stores a boolean value and flushes to disk."""
    try:
        settings = get_downloader_settings()
        settings.setValue(key, bool(value))
        settings.sync()
    except Exception as e:
        logger.error(f"Error writing bool setting {key}: {e}")


def get_setting_str(key: str, default: str = "") -> str:
    """Safely retrieves a string value from the INI settings."""
    try:
        settings = get_downloader_settings()
        val = settings.value(key, default)
        if val is None:
            return default
        return str(val)
    except Exception as e:
        logger.error(f"Error reading str setting {key}: {e}")
        return default


def set_setting_str(key: str, value: str) -> None:
    """Persistently stores a string value and flushes to disk."""
    try:
        settings = get_downloader_settings()
        settings.setValue(key, str(value))
        settings.sync()
    except Exception as e:
        logger.error(f"Error writing str setting {key}: {e}")


def get_setting_int(key: str, default: int = 0) -> int:
    """Safely retrieves an integer value from the INI settings."""
    try:
        settings = get_downloader_settings()
        val = settings.value(key, default)
        return int(val)
    except Exception:
        return default


def set_setting_int(key: str, value: int) -> None:
    """Persistently stores an integer value and flushes to disk."""
    try:
        settings = get_downloader_settings()
        settings.setValue(key, int(value))
        settings.sync()
    except Exception as e:
        logger.error(f"Error writing int setting {key}: {e}")


# ==============================================================================
# 1. URL Sanitization, Nexus API Credentials & Client
# ==============================================================================

_VALID_PCT_ESCAPE_RE = re.compile(r"(%[0-9A-Fa-f]{2})")
_MOD_NXM_RE = re.compile(r"^nxm://([^/\s]+)/mods/(\d+)/files/(\d+)", re.IGNORECASE)


def _percent_encode_preserving_existing(text: str, safe: str) -> str:
    """Percent-encodes unsafe characters while keeping existing %XX escapes intact."""
    if not text:
        return ""
    parts = _VALID_PCT_ESCAPE_RE.split(text)
    encoded_parts: List[str] = []
    for idx, chunk in enumerate(parts):
        if not chunk:
            continue
        if idx % 2 == 1:
            encoded_parts.append(chunk)
        else:
            encoded_parts.append(urllib.parse.quote(chunk, safe=safe))
    return "".join(encoded_parts)


def sanitize_http_url(url: str) -> str:
    """Safely encodes spaces/non-ASCII/control characters in HTTP(S) CDN URLs.

    Nexus signed CDN links can return raw spaces or symbols in the filename path
    while Python's http.client rejects literal spaces with InvalidURL. Splitting on
    the first '?' preserves signed query parameters and keeps apostrophes/existing
    %XX tokens intact to avoid corrupting CDN token signatures.
    """
    if not url:
        return ""
    cleaned = re.sub(r"[\x00-\x1f\x7f]+", "", str(url)).strip()
    scheme_sep = cleaned.find("://")
    if scheme_sep < 0:
        return _percent_encode_preserving_existing(cleaned, safe="/:@!$&'()*+,;=~-._?")

    authority_start = scheme_sep + 3
    slash_idx = cleaned.find("/", authority_start)
    q_idx = cleaned.find("?", authority_start)

    if slash_idx >= 0 and (q_idx < 0 or slash_idx < q_idx):
        prefix = cleaned[:slash_idx]
        rest = cleaned[slash_idx:]
    elif q_idx >= 0:
        prefix = cleaned[:q_idx]
        rest = "/" + cleaned[q_idx:]
    else:
        return cleaned

    if "?" in rest:
        raw_path, raw_query = rest.split("?", 1)
    else:
        raw_path, raw_query = rest, ""

    safe_path = _percent_encode_preserving_existing(raw_path, safe="/:@!$&'()*+,;=~-._")
    if raw_query:
        safe_query = _percent_encode_preserving_existing(raw_query, safe="&=:+,;~-._/@")
        return f"{prefix}{safe_path}?{safe_query}"
    return f"{prefix}{safe_path}"


class _SanitizingRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Ensures HTTP 30x redirect Location targets with raw spaces remain fetchable."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        safe_url = sanitize_http_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, safe_url)


def _build_http_opener() -> urllib.request.OpenerDirector:
    return urllib.request.build_opener(_SanitizingRedirectHandler())

ARCHIVE_EXTENSIONS = {
    ".zip",
    ".7z",
    ".rar",
    ".tar",
    ".gz",
    ".xz",
    ".bz2",
    ".exe",
    ".fomod",
    ".omod",
    ".bsa",
    ".ba2",
}


def get_nexus_credentials() -> tuple[str, str]:
    """Reads user's Nexus API Key or OAuth Token directly from Windows Credential Manager."""
    try:

        class CREDENTIAL(ctypes.Structure):
            _fields_ = [
                ("Flags", wintypes.DWORD),
                ("Type", wintypes.DWORD),
                ("TargetName", wintypes.LPWSTR),
                ("Comment", wintypes.LPWSTR),
                ("LastWritten", wintypes.FILETIME),
                ("CredentialBlobSize", wintypes.DWORD),
                ("CredentialBlob", ctypes.POINTER(ctypes.c_byte)),
                ("Persist", wintypes.DWORD),
                ("AttributeCount", wintypes.DWORD),
                ("Attributes", ctypes.c_void_p),
                ("TargetAlias", wintypes.LPWSTR),
                ("UserName", wintypes.LPWSTR),
            ]

        advapi32 = ctypes.windll.advapi32
        CredReadW = advapi32.CredReadW
        CredReadW.argtypes = [
            wintypes.LPCWSTR,
            wintypes.DWORD,
            wintypes.DWORD,
            ctypes.POINTER(ctypes.POINTER(CREDENTIAL)),
        ]
        CredReadW.restype = wintypes.BOOL

        # 1. Check ModOrganizer2_APIKEY (Standard API Key)
        p_cred = ctypes.POINTER(CREDENTIAL)()
        if CredReadW("ModOrganizer2_APIKEY", 1, 0, ctypes.byref(p_cred)):
            blob = ctypes.string_at(
                p_cred.contents.CredentialBlob, p_cred.contents.CredentialBlobSize
            )
            key = blob.decode("utf-16-le", errors="ignore").strip()
            advapi32.CredFree(p_cred)
            if key:
                logger.info(
                    f"Loaded Nexus API Key from Windows Credentials (len: {len(key)})"
                )
                return "apikey", key

        # 2. Check ModOrganizer2_NEXUS_OAUTH_TOKENS (OAuth Access Token)
        p_cred = ctypes.POINTER(CREDENTIAL)()
        if CredReadW("ModOrganizer2_NEXUS_OAUTH_TOKENS", 1, 0, ctypes.byref(p_cred)):
            blob = ctypes.string_at(
                p_cred.contents.CredentialBlob, p_cred.contents.CredentialBlobSize
            )
            text = blob.decode("utf-16-le", errors="ignore").strip()
            advapi32.CredFree(p_cred)
            try:
                data = json.loads(text)
                access_token = data.get("access_token", "").strip()
                if access_token:
                    logger.info("Loaded Nexus OAuth Access Token from Windows Credentials.")
                    return "bearer", access_token
            except Exception:
                pass

    except Exception as e:
        logger.debug(f"Failed to read Windows Credentials: {e}")

    return "", ""


GAME_NEXUS_NAMES = {
    "skyrimse": "skyrimspecialedition",
    "skyrim": "skyrim",
    "fallout4": "fallout4",
    "starfield": "starfield",
    "falloutnv": "newvegas",
    "fallout3": "fallout3",
    "oblivion": "oblivion",
    "morrowind": "morrowind",
    "cyberpunk2077": "cyberpunk2077",
}

NXM_TO_MO2_GAMES = {v: k for k, v in GAME_NEXUS_NAMES.items()}
NXM_TO_MO2_GAMES.update({
    "skyrimspecialedition": "SkyrimSE",
    "skyrim": "Skyrim",
    "fallout4": "Fallout4",
    "starfield": "Starfield",
    "newvegas": "FalloutNV",
    "fallout3": "Fallout3",
    "oblivion": "Oblivion",
    "morrowind": "Morrowind",
})


def get_game_nexus_name(game: str) -> str:
    key = (game or "").strip().lower()
    return GAME_NEXUS_NAMES.get(key, key)


def get_mo2_game_name(nxm_game: str, fallback_short_name: str = "") -> str:
    key = (nxm_game or "").strip().lower()
    if key in NXM_TO_MO2_GAMES:
        return NXM_TO_MO2_GAMES[key]
    if fallback_short_name:
        return fallback_short_name
    return nxm_game


class NexusApiClient:
    BASE_URL = "https://api.nexusmods.com/v1"

    def __init__(self, auth_type: str, token: str):
        self.auth_type = auth_type
        self.token = token
        self.last_http_error: int = 0
        self._opener = _build_http_opener()

    def _request(
        self, endpoint: str, params: Optional[dict] = None, max_retries: int = 5
    ) -> Optional[dict | list]:
        query_str = ""
        if params:
            query_str = "?" + urllib.parse.urlencode(params)
        url = sanitize_http_url(f"{self.BASE_URL}{endpoint}{query_str}")
        self.last_http_error = 0

        for attempt in range(max_retries):
            try:
                headers = {
                    "User-Agent": "ModOrganizer/2.5.2 (CustomDownloadManager/2.2)",
                }
                if self.auth_type == "apikey" and self.token:
                    headers["apikey"] = self.token
                elif self.auth_type == "bearer" and self.token:
                    headers["Authorization"] = f"Bearer {self.token}"

                req = urllib.request.Request(url, headers=headers)
                with self._opener.open(req, timeout=15) as resp:
                    if resp.status == 200:
                        raw = resp.read().decode("utf-8", errors="ignore")
                        return json.loads(raw)
            except urllib.error.HTTPError as he:
                self.last_http_error = he.code
                logger.warn(f"Nexus API HTTP {he.code} on {endpoint}: {he.reason}")
                if he.code == 429:
                    time.sleep(4.0)
                    continue
                if he.code in (401, 403, 404):
                    return None
            except (http.client.InvalidURL, ValueError) as ve:
                logger.error(f"Nexus API invalid URL on {endpoint}: {ve}")
                return None
            except Exception as e:
                logger.warn(
                    f"Nexus API request error on attempt {attempt + 1}/{max_retries}: {e}"
                )
            time.sleep(1.0 * (attempt + 1))
        logger.error(
            f"Nexus API request failed after {max_retries} attempts on {endpoint}"
            + (f" (HTTP {self.last_http_error})" if self.last_http_error else "")
        )
        return None

    def get_mod_info(self, game: str, mod_id: int) -> Optional[dict]:
        game_name = get_game_nexus_name(game)
        return self._request(f"/games/{game_name}/mods/{mod_id}.json")

    def get_file_info(self, game: str, mod_id: int, file_id: int) -> Optional[dict]:
        game_name = get_game_nexus_name(game)
        return self._request(f"/games/{game_name}/mods/{mod_id}/files/{file_id}.json")

    def get_download_urls(
        self,
        game: str,
        mod_id: int,
        file_id: int,
        key: str = "",
        expires: str = "",
        user_id: str = "",
    ) -> List[str]:
        game_name = get_game_nexus_name(game)
        params = {}
        if key:
            params["key"] = key
        if expires:
            params["expires"] = expires
        if user_id:
            params["user_id"] = user_id

        data = self._request(
            f"/games/{game_name}/mods/{mod_id}/files/{file_id}/download_link.json",
            params=params,
        )
        urls: List[str] = []
        if isinstance(data, list):
            for item in data:
                if isinstance(item, dict) and item.get("URI"):
                    safe_uri = sanitize_http_url(str(item["URI"]))
                    if safe_uri:
                        urls.append(safe_uri)
        return urls


# ==============================================================================
# 2. Complete .meta File Parser & Atomic Generator
# ==============================================================================

def _strip_quotes(val: str) -> str:
    val = val.strip()
    if len(val) >= 2 and val.startswith('"') and val.endswith('"'):
        val = val[1:-1]
    return val


def parse_mo2_meta_file(meta_path: Path) -> dict:
    """Safely parses an MO2 .meta INI file written by QSettings or this plugin."""
    data = {
        "gameName": "",
        "modID": 0,
        "fileID": 0,
        "url": "",
        "name": "",
        "description": "",
        "modName": "",
        "version": "",
        "author": "",
        "category": 0,
        "fileCategory": 0,
        "repository": "",
        "installed": False,
        "uninstalled": False,
        "paused": False,
        "removed": False,
    }
    if not meta_path.exists():
        return data

    try:
        text = meta_path.read_text(encoding="utf-8", errors="ignore")
        for line in text.splitlines():
            if "=" not in line:
                continue
            k, v = line.split("=", 1)
            key = k.strip()
            if key not in data:
                continue
            val = _strip_quotes(v)
            if key in ("installed", "uninstalled", "paused", "removed"):
                data[key] = val.lower() == "true"
            elif key in ("modID", "fileID", "category", "fileCategory"):
                try:
                    data[key] = int(val)
                except ValueError:
                    data[key] = 0
            else:
                data[key] = val
    except Exception as e:
        logger.debug(f"Failed to parse meta {meta_path.name}: {e}")

    return data


def set_mo2_meta_flag(meta_path: Path, key: str, value: str) -> bool:
    """Safely updates or appends a single key=value line inside an existing .meta file."""
    try:
        if meta_path.exists():
            lines = meta_path.read_text(encoding="utf-8", errors="ignore").splitlines()
        else:
            lines = ["[General]"]

        found = False
        new_lines = []
        prefix = f"{key}="
        for line in lines:
            if line.strip().startswith(prefix):
                new_lines.append(f"{key}={value}")
                found = True
            else:
                new_lines.append(line)

        if not found:
            if not new_lines:
                new_lines.append("[General]")
            new_lines.append(f"{key}={value}")

        tmp_path = meta_path.with_suffix(".meta.tmp")
        tmp_path.write_text("\n".join(new_lines) + "\n", encoding="utf-8", errors="ignore")
        os.replace(str(tmp_path), str(meta_path))
        return True
    except Exception as e:
        logger.error(f"Failed updating meta flag {key}={value} on {meta_path}: {e}")
        return False


def write_mo2_meta_file(
    meta_path: Path,
    game_name: str,
    mod_id: int,
    file_id: int,
    url: str,
    file_display_name: str,
    file_desc: str,
    mod_name: str,
    version: str,
    category_id: int = 0,
    file_category: int = 0,
    author: str = "",
    uploader: str = "",
    uploader_url: str = "",
    repository: str = "Nexus",
):
    """Atomically writes a complete MO2 .meta INI file via .meta.tmp -> os.replace."""
    clean_desc = (
        file_desc.replace("\r\n", "<br />")
        .replace("\n", "<br />")
        .replace('"', "'")
        .strip()
    )
    lines = [
        "[General]",
        f"gameName={game_name}",
        f"modID={mod_id}",
        f"fileID={file_id}",
        f'url="{url}"',
        f"name={file_display_name}",
        f'description="{clean_desc}"',
        f"modName={mod_name}",
        f"version={version}",
        f"newestVersion={version}",
        f"fileCategory={file_category}",
        f"category={category_id}",
        f"repository={repository}",
    ]
    if author:
        lines.append(f"author={author}")
    if uploader:
        lines.append(f"uploader={uploader}")
    if uploader_url:
        lines.append(f"uploaderUrl={uploader_url}")
    lines.extend([
        "installed=false",
        "uninstalled=false",
        "paused=false",
        "removed=false",
    ])
    content = "\n".join(lines) + "\n"

    tmp_path = meta_path.with_suffix(".meta.tmp")
    try:
        with open(tmp_path, "w", encoding="utf-8", errors="ignore") as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        os.replace(str(tmp_path), str(meta_path))
        logger.info(f"Wrote full MO2 .meta file atomically: {meta_path.name}")
    except Exception as e:
        logger.error(f"Failed to write .meta file {meta_path}: {e}")
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except Exception:
            pass


# ==============================================================================
# 3. Formatting Helpers & Disk Download Entry Model
# ==============================================================================

def sanitize_filename(filename: str) -> str:
    """Removes invalid Windows filesystem characters."""
    return re.sub(r'[<>:"/\\|?*]', "_", filename).strip()


def extract_filename_from_cd(cd_header: str) -> str:
    """Extracts a clean filename from a Content-Disposition HTTP header."""
    if not cd_header:
        return ""
    try:
        msg = email.message.EmailMessage()
        msg["Content-Disposition"] = cd_header
        fn = msg.get_filename() or ""
        if fn:
            return fn.strip()
    except Exception:
        pass
    m_utf8 = re.search(r"""filename\*=(?:UTF-8|utf-8)''([^;]+)""", cd_header, re.IGNORECASE)
    if m_utf8:
        try:
            return urllib.parse.unquote(m_utf8.group(1).strip("\"' "))
        except Exception:
            pass
    m_std = re.search(r"""filename=["']?([^"';]+)["']?""", cd_header, re.IGNORECASE)
    if m_std:
        return m_std.group(1).strip("\"' ")
    return ""


def format_bytes(num_bytes: int) -> str:
    if num_bytes < 0:
        num_bytes = 0
    if num_bytes < 1024:
        return f"{num_bytes} B"
    elif num_bytes < 1024 * 1024:
        return f"{num_bytes / 1024:.1f} KB"
    elif num_bytes < 1024 * 1024 * 1024:
        return f"{num_bytes / (1024 * 1024):.1f} MB"
    else:
        return f"{num_bytes / (1024 * 1024 * 1024):.2f} GB"


def format_duration(seconds: int) -> str:
    if seconds <= 0:
        return "--"
    if seconds < 60:
        return f"{seconds}s"
    mins, secs = divmod(seconds, 60)
    if mins < 60:
        return f"{mins}m {secs:02d}s"
    hours, mins = divmod(mins, 60)
    return f"{hours}h {mins:02d}m"


def format_timestamp(ts: float) -> str:
    if ts <= 0:
        return "--"
    try:
        return datetime.fromtimestamp(ts).strftime("%m/%d %H:%M")
    except Exception:
        return "--"


def clean_html_for_tooltip(text: str, max_len: int = 360) -> str:
    if not text:
        return ""
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", "", text)
    text = html.unescape(text)
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    joined = "\n".join(lines)
    if len(joined) > max_len:
        joined = joined[: max_len - 3].rstrip() + "..."
    return html.escape(joined).replace("\n", "<br>")


@dataclass
class DiskDownloadEntry:
    archive_path: Path
    meta_path: Path
    file_name: str
    display_name: str
    mod_name: str
    nexus_file_name: str
    version: str
    mod_id: int
    file_id: int
    game_name: str
    description: str
    size_bytes: int
    mtime: float
    status: str  # Downloaded, Installed, Uninstalled, Paused, Hidden, Native Incomplete
    removed: bool = False
    is_unfinished_native: bool = False
    url: str = ""
    repository: str = ""


# ==============================================================================
# 4. Resilient Download Worker Thread (Thread-Safe Signals)
# ==============================================================================

class DownloadTask(QObject):
    # First arg is always task_id so slots on QWidget run safely in the GUI thread
    progress_updated = pyqtSignal(str, int, int, float, str)  # id, downloaded, total, speed, eta
    status_changed = pyqtSignal(str, str, str)  # id, status, message
    finished = pyqtSignal(str, bool, str)  # id, success, final_path_or_err
    duplicate_prompt_requested = pyqtSignal(str, object)  # filename, reply_holder (sync GUI prompt)

    def __init__(
        self,
        task_id: str,
        game: str,
        mod_id: int,
        file_id: int,
        key: str,
        expires: str,
        user_id: str,
        downloads_dir: Path,
        api_client: NexusApiClient,
        mo2_game_short_name: str = "",
    ):
        super().__init__()
        self.task_id = task_id
        self.game = game
        self.mo2_game_short_name = mo2_game_short_name
        self.mod_id = mod_id
        self.file_id = file_id
        self.key = key
        self.expires = expires
        self.user_id = user_id
        self.downloads_dir = downloads_dir
        self.api_client = api_client

        # Metadata
        self.mod_name: str = f"Mod {mod_id}" if mod_id else "Nexus Download"
        self.file_name: str = f"File {file_id}" if file_id else ""
        self.disk_file_name: str = ""
        self.version: str = ""
        self.description: str = ""
        self.author: str = ""
        self.uploader: str = ""
        self.uploader_url: str = ""
        self.category_id: int = 0
        self.file_category: int = 0
        self.custom_url: str = ""
        self.repository: str = "Nexus"
        self.cdn_urls: List[str] = []
        self.selected_cdn_url: str = ""

        # Runtime state
        self.status: str = "Queued"
        self.status_detail: str = "Queued"
        self.downloaded_bytes: int = 0
        self.total_bytes: int = 0
        self.speed_bps: float = 0.0
        self.eta_seconds: int = 0
        self.created_at: float = time.time()
        self.is_paused: bool = False
        self.is_cancelled: bool = False
        self._target_locked: bool = False
        self._state_lock = threading.Lock()
        self.thread: Optional[threading.Thread] = None

    def sidecar_path(self) -> Optional[Path]:
        if not self.disk_file_name:
            return None
        return self.downloads_dir / (self.disk_file_name + ".part.json")

    def part_path(self) -> Optional[Path]:
        if not self.disk_file_name:
            return None
        return self.downloads_dir / (self.disk_file_name + ".part")

    def save_sidecar(self):
        spath = self.sidecar_path()
        if not spath:
            return
        payload = {
            "task_id": self.task_id,
            "game": self.game,
            "mo2_game_short_name": self.mo2_game_short_name,
            "mod_id": self.mod_id,
            "file_id": self.file_id,
            "mod_name": self.mod_name,
            "file_name": self.file_name,
            "disk_file_name": self.disk_file_name,
            "version": self.version,
            "description": self.description,
            "author": self.author,
            "uploader": self.uploader,
            "uploader_url": self.uploader_url,
            "category_id": self.category_id,
            "file_category": self.file_category,
            "custom_url": self.custom_url,
            "repository": self.repository,
            "total_bytes": self.total_bytes,
            "cdn_urls": self.cdn_urls,
            "created_at": self.created_at,
        }
        tmp = spath.with_suffix(".json.tmp")
        try:
            tmp.write_text(json.dumps(payload, ensure_ascii=True, indent=2), encoding="utf-8")
            os.replace(str(tmp), str(spath))
        except Exception as e:
            logger.debug(f"Could not save .part.json sidecar: {e}")
            try:
                if tmp.exists():
                    tmp.unlink()
            except Exception:
                pass

    def delete_sidecar(self):
        spath = self.sidecar_path()
        if spath and spath.exists():
            try:
                spath.unlink()
            except Exception:
                pass

    @classmethod
    def _from_metadata_dict(
        cls,
        meta: dict,
        disk_name: str,
        downloaded_bytes: int,
        mtime: float,
        status_detail: str,
        downloads_dir: Path,
        api_client: NexusApiClient,
        mo2_game_short_name: str = "",
    ) -> "DownloadTask":
        task_id = meta.get("task_id") or f"part_{disk_name}"
        raw_urls = list(meta.get("cdn_urls") or [])
        safe_urls = [s for s in (sanitize_http_url(str(u)) for u in raw_urls) if s]

        task = cls(
            task_id=task_id,
            game=meta.get("game", "skyrimspecialedition"),
            mod_id=int(meta.get("mod_id", 0) or 0),
            file_id=int(meta.get("file_id", 0) or 0),
            key="",
            expires="",
            user_id="",
            downloads_dir=downloads_dir,
            api_client=api_client,
            mo2_game_short_name=meta.get("mo2_game_short_name", mo2_game_short_name),
        )
        task.disk_file_name = meta.get("disk_file_name") or disk_name
        task.mod_name = meta.get("mod_name") or disk_name
        task.file_name = meta.get("file_name") or disk_name
        task.version = str(meta.get("version") or "")
        task.description = meta.get("description") or ""
        task.author = meta.get("author") or ""
        task.uploader = meta.get("uploader") or ""
        task.uploader_url = meta.get("uploader_url") or ""
        task.category_id = int(meta.get("category_id", 0) or 0)
        task.file_category = int(meta.get("file_category", 0) or 0)
        task.custom_url = meta.get("custom_url") or ""
        task.repository = meta.get("repository") or "Nexus"
        task.total_bytes = int(meta.get("total_bytes", 0) or 0)
        task.cdn_urls = safe_urls
        task.downloaded_bytes = downloaded_bytes
        task.created_at = float(meta.get("created_at") or mtime)
        task.is_paused = True
        task._target_locked = True
        task.status = "Paused"
        task.status_detail = status_detail
        return task

    @classmethod
    def from_part_file(
        cls,
        part_file: Path,
        downloads_dir: Path,
        api_client: NexusApiClient,
        mo2_game_short_name: str = "",
    ) -> "DownloadTask":
        disk_name = part_file.name[:-5]  # strip '.part'
        sidecar = downloads_dir / (disk_name + ".part.json")
        meta = {}
        if sidecar.exists():
            try:
                meta = json.loads(sidecar.read_text(encoding="utf-8", errors="ignore"))
            except Exception:
                meta = {}

        st = part_file.stat()
        return cls._from_metadata_dict(
            meta=meta,
            disk_name=disk_name,
            downloaded_bytes=st.st_size,
            mtime=st.st_mtime,
            status_detail="Incomplete download on disk (.part) - click Resume",
            downloads_dir=downloads_dir,
            api_client=api_client,
            mo2_game_short_name=mo2_game_short_name,
        )

    @classmethod
    def from_sidecar_file(
        cls,
        sidecar_file: Path,
        downloads_dir: Path,
        api_client: NexusApiClient,
        mo2_game_short_name: str = "",
    ) -> "DownloadTask":
        disk_name = sidecar_file.name[:-10]  # strip '.part.json'
        meta = {}
        try:
            meta = json.loads(sidecar_file.read_text(encoding="utf-8", errors="ignore"))
        except Exception:
            meta = {}

        st = sidecar_file.stat()
        return cls._from_metadata_dict(
            meta=meta,
            disk_name=disk_name,
            downloaded_bytes=0,
            mtime=st.st_mtime,
            status_detail="Saved download task (.part.json) - click Resume",
            downloads_dir=downloads_dir,
            api_client=api_client,
            mo2_game_short_name=mo2_game_short_name,
        )

    def display_title(self, mode: str = "mod") -> str:
        return format_display_title(
            mod_name=self.mod_name,
            nexus_file_name=self.file_name,
            disk_file_name=self.disk_file_name,
            version=self.version,
            mode=mode,
        )

    def update_nxm_auth_and_resume(self, key: str, expires: str, user_id: str, game: str = ""):
        """Refreshes NXM token on an interrupted/paused download and resumes from .part."""
        self.key = key
        self.expires = expires
        self.user_id = user_id
        if game:
            self.game = game
        self.cdn_urls = []  # force re-querying fresh CDN signed URLs
        self.is_paused = False
        self.is_cancelled = False
        self.status = "Resuming"
        self.status_detail = "Refreshing Nexus download links..."
        self.status_changed.emit(self.task_id, "Resuming", self.status_detail)
        self.start()

    def _safe_run_download(self):
        try:
            self._run_download()
        except Exception as e:
            logger.error(f"Fatal error in download task {self.task_id}: {e}", exc_info=True)
            self.speed_bps = 0.0
            self.status = "Failed"
            self.status_detail = f"Error: {e}"
            self.status_changed.emit(self.task_id, "Failed", self.status_detail)
            self.finished.emit(self.task_id, False, str(e))

    def start(self):
        with self._state_lock:
            if self.thread and self.thread.is_alive():
                return
            self.is_paused = False
            self.is_cancelled = False
            self.thread = threading.Thread(target=self._safe_run_download, daemon=True)
            self.thread.start()

    def pause(self):
        self.is_paused = True
        self.speed_bps = 0.0
        self.status = "Paused"
        self.status_detail = "Paused by user"
        self.status_changed.emit(self.task_id, "Paused", self.status_detail)

    def resume(self):
        if self.status in ("Completed", "Cancelled"):
            return
        self.is_paused = False
        self.is_cancelled = False
        self.status = "Resuming"
        self.status_detail = "Resuming download..."
        self.status_changed.emit(self.task_id, "Resuming", self.status_detail)
        self.start()

    def cancel(self, remove_partial_files: bool = True):
        self.is_cancelled = True
        self.speed_bps = 0.0
        self.status = "Cancelled"
        self.status_detail = "Cancelled by user"
        if remove_partial_files:
            ppath = self.part_path()
            if ppath and ppath.exists():
                try:
                    ppath.unlink()
                except Exception:
                    pass
            self.delete_sidecar()
        self.status_changed.emit(self.task_id, "Cancelled", self.status_detail)

    def _fetch_metadata_and_links(self, force_urls_only: bool = False) -> bool:
        self.status = "Fetching Info"
        self.status_detail = "Querying Nexus API..."
        self.status_changed.emit(self.task_id, "Fetching Info", self.status_detail)

        if not force_urls_only:
            mod_data = self.api_client.get_mod_info(self.game, self.mod_id)
            if mod_data and isinstance(mod_data, dict):
                self.mod_name = mod_data.get("name") or self.mod_name
                self.author = str(mod_data.get("author") or "")
                self.uploader = str(mod_data.get("uploaded_by") or "")
                self.uploader_url = str(mod_data.get("uploaded_users_profile_url") or "")
                self.category_id = int(mod_data.get("category_id", 0) or 0)

            file_data = self.api_client.get_file_info(self.game, self.mod_id, self.file_id)
            if file_data and isinstance(file_data, dict):
                self.file_name = file_data.get("name") or self.file_name
                self.version = str(file_data.get("version") or "1.0")
                self.description = file_data.get("description") or ""
                if not self._target_locked:
                    self.disk_file_name = file_data.get("file_name") or ""
                self.file_category = int(file_data.get("category_id", 0) or 0)
                if "size_in_bytes" in file_data and file_data["size_in_bytes"]:
                    self.total_bytes = int(file_data["size_in_bytes"])
            # Immediately notify UI so table row updates display title from 'File <id>' to mod/file name
            self.status_changed.emit(self.task_id, self.status, self.status_detail)

        urls = self.api_client.get_download_urls(
            self.game, self.mod_id, self.file_id, self.key, self.expires, self.user_id
        )
        if urls:
            self.cdn_urls = urls
            return True
        return False

    def _prompt_duplicate_file(self, filename: str) -> bool:
        """Prompts the user on the main Qt GUI thread via signal whether to download a duplicate file."""
        app = QApplication.instance()
        if not app:
            return True

        if self.receivers(self.duplicate_prompt_requested) == 0:
            logger.warn(
                f"No GUI receiver connected for duplicate prompt ({filename}); proceeding with copy."
            )
            return True

        reply_holder = {"download": False, "event": threading.Event()}
        self.duplicate_prompt_requested.emit(filename, reply_holder)

        # Wait up to 60 seconds for user response in GUI dialog
        if not reply_holder["event"].wait(timeout=60.0):
            logger.warn(f"Duplicate download confirmation timed out for: {filename}")
            return False
        return reply_holder["download"]

    def _run_download(self):
        logger.info(
            f"Starting download task {self.task_id} (Mod {self.mod_id}, File {self.file_id})"
        )

        # Step 1: Fetch metadata & CDN links if needed
        if not self.cdn_urls:
            if self.mod_id <= 0 or self.file_id <= 0:
                msg = "Missing Mod/File ID for partial file without sidecar. Re-download from Nexus."
                logger.error(f"{self.display_title()}: {msg}")
                self.status = "Expired"
                self.status_detail = msg
                self.status_changed.emit(self.task_id, "Expired", msg)
                self.finished.emit(self.task_id, False, msg)
                return

            ok = self._fetch_metadata_and_links(force_urls_only=self._target_locked)
            if not ok:
                if self.api_client.last_http_error in (401, 403):
                    msg = "Nexus download link expired. Click Mod Manager Download on Nexus again to resume."
                    self.status = "Expired"
                else:
                    msg = "Failed to obtain CDN download links from Nexus API."
                    self.status = "Failed"
                logger.error(msg)
                self.status_detail = msg
                self.status_changed.emit(self.task_id, self.status, msg)
                self.finished.emit(self.task_id, False, msg)
                return

        if not self._target_locked:
            if not self.disk_file_name:
                if self.file_id > 0:
                    self.disk_file_name = (
                        f"{sanitize_filename(self.mod_name)}_{self.file_id}.zip"
                    )
                else:
                    self.disk_file_name = f"{sanitize_filename(self.mod_name)}.zip"
            else:
                self.disk_file_name = sanitize_filename(self.disk_file_name)

            final_path = self.downloads_dir / self.disk_file_name
            if final_path.exists():
                if get_setting_bool("warn_duplicate_download", False):
                    self.status = "Confirm"
                    self.status_detail = f"File exists ({final_path.name}). Awaiting confirmation..."
                    self.status_changed.emit(self.task_id, self.status, self.status_detail)
                    should_continue = self._prompt_duplicate_file(final_path.name)
                    if not should_continue:
                        logger.info(f"Duplicate download cancelled by user: {final_path.name}")
                        self.is_cancelled = True
                        self.speed_bps = 0.0
                        self.status = "Cancelled"
                        self.status_detail = "Cancelled: Duplicate file exists"
                        self.status_changed.emit(self.task_id, "Cancelled", self.status_detail)
                        self.finished.emit(self.task_id, False, "Cancelled by user")
                        return

                base_stem = final_path.stem
                ext = final_path.suffix
                counter = 1
                while (self.downloads_dir / f"{base_stem} ({counter}){ext}").exists():
                    counter += 1
                self.disk_file_name = f"{base_stem} ({counter}){ext}"
            self._target_locked = True
            self._target_locked = True

        final_path = self.downloads_dir / self.disk_file_name
        part_path = self.downloads_dir / (self.disk_file_name + ".part")
        meta_path = self.downloads_dir / (self.disk_file_name + ".meta")

        self.save_sidecar()
        self.selected_cdn_url = self.cdn_urls[0]
        logger.info(f"Target file: {final_path.name}, CDN mirrors: {len(self.cdn_urls)}")

        # Step 2: Resilient HTTP/1.1 Stream Download with Auto-Resume
        self.status = "Downloading"
        self.status_detail = "Downloading..."
        self.status_changed.emit(self.task_id, "Downloading", "Downloading...")

        opener = _build_http_opener()
        max_attempts = 12
        url_idx = 0
        tried_url_refresh = False
        last_error = ""

        for attempt in range(max_attempts):
            if self.is_cancelled:
                if part_path.exists():
                    try:
                        part_path.unlink()
                    except Exception:
                        pass
                self.delete_sidecar()
                return

            if self.is_paused:
                return

            raw_url = self.cdn_urls[url_idx % len(self.cdn_urls)]
            current_url = sanitize_http_url(raw_url)
            existing_bytes = part_path.stat().st_size if part_path.exists() else 0
            self.downloaded_bytes = existing_bytes

            headers = {
                "User-Agent": "ModOrganizer/2.5.2 (CustomDownloadManager/2.2)",
                "Accept-Encoding": "identity",
            }
            if existing_bytes > 0:
                headers["Range"] = f"bytes={existing_bytes}-"
                logger.info(
                    f"Attempt {attempt + 1}: Resuming {final_path.name} from byte {existing_bytes}"
                )

            try:
                if not current_url:
                    raise ValueError("Empty CDN download URL")

                req = urllib.request.Request(current_url, headers=headers)
                with opener.open(req, timeout=25) as resp:
                    if self.status != "Downloading":
                        self.status = "Downloading"
                        self.status_detail = "Downloading..."
                        self.status_changed.emit(self.task_id, "Downloading", "Downloading...")

                    status_code = resp.status
                    content_length = resp.headers.get("Content-Length")
                    if content_length:
                        try:
                            clen = int(content_length)
                            if status_code == 206:
                                self.total_bytes = existing_bytes + clen
                            elif self.total_bytes <= 0:
                                self.total_bytes = clen
                        except Exception:
                            pass

                    # Check for Content-Disposition header to get true server filename
                    cd_header = resp.headers.get("Content-Disposition", "")
                    cd_filename = extract_filename_from_cd(cd_header)
                    if cd_filename and existing_bytes == 0:
                        clean_cd = sanitize_filename(cd_filename)
                        if clean_cd and clean_cd != self.disk_file_name:
                            cand_final = self.downloads_dir / clean_cd
                            if cand_final.exists():
                                base_stem = cand_final.stem
                                ext = cand_final.suffix
                                counter = 1
                                while (self.downloads_dir / f"{base_stem} ({counter}){ext}").exists():
                                    counter += 1
                                clean_cd = f"{base_stem} ({counter}){ext}"
                            self.disk_file_name = clean_cd
                            final_path = self.downloads_dir / self.disk_file_name
                            part_path = self.downloads_dir / (self.disk_file_name + ".part")
                            meta_path = self.downloads_dir / (self.disk_file_name + ".meta")
                            if not self.file_name or self.file_name.startswith("Mod ") or self.file_name.startswith("File "):
                                self.file_name = clean_cd
                            if self.mod_name in ("MODL Download", "DwemerMods Download") or not self.mod_name:
                                self.mod_name = Path(clean_cd).stem
                            self.save_sidecar()

                    file_mode = (
                        "ab" if (status_code == 206 and existing_bytes > 0) else "wb"
                    )
                    if file_mode == "wb":
                        self.downloaded_bytes = 0

                    chunk_size = 64 * 1024
                    last_time = time.time()
                    bytes_since_last = 0

                    # Emit immediate initial progress tick
                    self.progress_updated.emit(
                        self.task_id, self.downloaded_bytes, self.total_bytes, 0.0, "--"
                    )

                    with open(part_path, file_mode) as out_f:
                        while not self.is_cancelled and not self.is_paused:
                            chunk = resp.read(chunk_size)
                            if not chunk:
                                break
                            out_f.write(chunk)
                            chunk_len = len(chunk)
                            self.downloaded_bytes += chunk_len
                            bytes_since_last += chunk_len

                            now = time.time()
                            elapsed = now - last_time
                            if elapsed >= 0.4:
                                self.speed_bps = bytes_since_last / elapsed
                                bytes_since_last = 0
                                last_time = now

                                if (
                                    self.speed_bps > 0
                                    and self.total_bytes > self.downloaded_bytes
                                ):
                                    self.eta_seconds = int(
                                        (self.total_bytes - self.downloaded_bytes)
                                        / self.speed_bps
                                    )
                                    eta_str = format_duration(self.eta_seconds)
                                else:
                                    eta_str = "--"

                                self.progress_updated.emit(
                                    self.task_id,
                                    self.downloaded_bytes,
                                    self.total_bytes,
                                    self.speed_bps,
                                    eta_str,
                                )

                    if not self.is_cancelled and not self.is_paused:
                        final_size = part_path.stat().st_size if part_path.exists() else 0
                        if self.total_bytes > 0 and final_size < self.total_bytes:
                            last_error = f"Stream closed early ({final_size}/{self.total_bytes} bytes)"
                            logger.warn(f"{last_error}. Auto-resuming...")
                            if attempt + 1 < max_attempts:
                                self.status = f"Resuming ({attempt + 1}/{max_attempts})"
                                self.status_detail = f"Retry {attempt + 1}/{max_attempts}: {last_error}"
                                self.status_changed.emit(
                                    self.task_id, self.status, self.status_detail
                                )
                                url_idx += 1
                                time.sleep(min(4.0, 1.0 + attempt * 0.5))
                            continue

                        # Finalize atomically: rename .part -> final_path, then atomic .meta replace
                        if final_path.exists():
                            try:
                                final_path.unlink()
                            except Exception:
                                pass

                        part_path.rename(final_path)
                        write_mo2_meta_file(
                            meta_path=meta_path,
                            game_name=get_mo2_game_name(
                                self.game, self.mo2_game_short_name
                            ),
                            mod_id=self.mod_id,
                            file_id=self.file_id,
                            url=self.custom_url or current_url,
                            file_display_name=self.file_name,
                            file_desc=self.description,
                            mod_name=self.mod_name,
                            version=self.version or "1.0",
                            category_id=self.category_id,
                            file_category=self.file_category,
                            author=self.author,
                            uploader=self.uploader,
                            uploader_url=self.uploader_url,
                            repository="Nexus" if self.mod_id > 0 else (getattr(self, "repository", "DwemerMods") or "DwemerMods"),
                        )
                        self.delete_sidecar()

                        self.speed_bps = 0.0
                        self.status = "Completed"
                        self.status_detail = "Downloaded"
                        self.progress_updated.emit(
                            self.task_id, final_size, final_size, 0.0, "Done"
                        )
                        self.status_changed.emit(self.task_id, "Completed", "Download complete")
                        self.finished.emit(self.task_id, True, str(final_path))
                        logger.info(f"Download complete: {final_path.name}")
                        return

            except (http.client.InvalidURL, ValueError) as ve:
                last_error = f"Invalid CDN URL: {ve}"
                logger.error(f"CDN URL error on attempt {attempt + 1} for {self.display_title()}: {last_error}")
                if not tried_url_refresh and self.mod_id > 0 and self.file_id > 0:
                    tried_url_refresh = True
                    logger.info("Attempting to refresh Nexus CDN links after URL error...")
                    if self._fetch_metadata_and_links(force_urls_only=True):
                        self.save_sidecar()
                        self.status = "Downloading"
                        self.status_detail = "Refreshed CDN link"
                        self.status_changed.emit(
                            self.task_id, "Downloading", "Refreshed CDN link"
                        )
                        url_idx = 0
                        continue
                self.speed_bps = 0.0
                self.status = "Failed"
                self.status_detail = last_error
                self.status_changed.emit(self.task_id, "Failed", last_error)
                self.finished.emit(self.task_id, False, last_error)
                return

            except urllib.error.HTTPError as he:
                last_error = f"HTTP {he.code}: {he.reason}"
                logger.warn(f"CDN HTTP {he.code} on attempt {attempt + 1}: {he.reason}")
                if he.code in (401, 403, 410) and not tried_url_refresh:
                    tried_url_refresh = True
                    if self.mod_id > 0 and self.file_id > 0:
                        logger.info("Attempting to refresh expired Nexus CDN links...")
                        if self._fetch_metadata_and_links(force_urls_only=True):
                            self.save_sidecar()
                            self.status = "Downloading"
                            self.status_detail = "Refreshed CDN link"
                            self.status_changed.emit(
                                self.task_id, "Downloading", "Refreshed CDN link"
                            )
                            url_idx = 0
                            continue
                    msg = "Download URL expired. Click Mod Manager Download on Nexus again to resume."
                    logger.error(f"{self.display_title()}: {msg}")
                    self.speed_bps = 0.0
                    self.status = "Expired"
                    self.status_detail = msg
                    self.status_changed.emit(self.task_id, "Expired", msg)
                    self.finished.emit(self.task_id, False, msg)
                    return
                url_idx += 1
            except Exception as e:
                last_error = str(e) or type(e).__name__
                logger.warn(
                    f"Stream interrupted on attempt {attempt + 1}/{max_attempts}: {e}"
                )
                url_idx += 1

            if not self.is_cancelled and not self.is_paused and (attempt + 1) < max_attempts:
                self.speed_bps = 0.0
                self.status = f"Resuming ({attempt + 1}/{max_attempts})"
                self.status_detail = (
                    f"Retry {attempt + 1}/{max_attempts}: {last_error}"
                    if last_error
                    else "Reconnecting..."
                )
                self.status_changed.emit(self.task_id, self.status, self.status_detail)
                time.sleep(min(5.0, 1.2 + attempt * 0.5))

        if not self.is_cancelled and not self.is_paused:
            detail_suffix = f" ({last_error})" if last_error else ""
            msg = f"Download failed after {max_attempts} attempts{detail_suffix}. Click Retry to resume."
            logger.error(f"{self.display_title()}: {msg}")
            self.speed_bps = 0.0
            self.status = "Failed"
            self.status_detail = msg
            self.status_changed.emit(self.task_id, "Failed", msg)
            self.finished.emit(self.task_id, False, msg)


# ==============================================================================
# 5. Custom Downloader UI Tab for MO2 (v2.1 - Full Native Parity + Resilient)
# ==============================================================================

COL_NAME = 0
COL_STATUS = 1
COL_SIZE = 2
COL_TIME = 3

ROLE_ROW_KEY = Qt.ItemDataRole.UserRole
ROLE_KIND = Qt.ItemDataRole.UserRole + 1  # "task" or "disk"
ROLE_SORT_KEY = Qt.ItemDataRole.UserRole + 2
ROLE_ARCHIVE_PATH = Qt.ItemDataRole.UserRole + 3
ROLE_PROGRESS = Qt.ItemDataRole.UserRole + 4  # dict: {pct, text, color} or None


def _make_refresh_icon(color: str = "#dcdcdc") -> QIcon:
    pix = QPixmap(16, 16)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    pen = QPen(QColor(color), 1.7, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
    p.setPen(pen)
    p.drawArc(QRectF(2.5, 2.5, 11.0, 11.0), 40 * 16, 285 * 16)
    p.setBrush(QBrush(QColor(color)))
    p.setPen(Qt.PenStyle.NoPen)
    arrow = QPolygonF([
        QPointF(14.0, 2.5),
        QPointF(14.0, 7.2),
        QPointF(9.5, 6.2),
    ])
    p.drawPolygon(arrow)
    p.end()
    return QIcon(pix)


def _make_folder_icon(color: str = "#dcdcdc") -> QIcon:
    pix = QPixmap(16, 16)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    pen = QPen(QColor(color), 1.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    p.setBrush(QBrush(QColor(color).darker(135)))
    path = QPainterPath()
    path.moveTo(1.8, 4.0)
    path.lineTo(6.2, 4.0)
    path.lineTo(7.6, 5.5)
    path.lineTo(14.2, 5.5)
    path.lineTo(14.2, 13.0)
    path.lineTo(1.8, 13.0)
    path.closeSubpath()
    p.drawPath(path)
    p.end()
    return QIcon(pix)


def _make_name_mode_icon(mode: str) -> QIcon:
    """Generates a compact 16x16 icon badge for Mod Name ('M') vs File Name ('F')."""
    pix = QPixmap(16, 16)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    if mode == "file":
        p.setPen(QPen(QColor("#0288d1"), 1.0))
        p.setBrush(QBrush(QColor("#01579b")))
        p.drawRoundedRect(QRectF(1.0, 1.0, 14.0, 14.0), 3.0, 3.0)
        p.setPen(QColor("#ffffff"))
        f = p.font()
        f.setPixelSize(10)
        f.setBold(True)
        p.setFont(f)
        p.drawText(QRectF(1.0, 1.0, 14.0, 14.0), Qt.AlignmentFlag.AlignCenter, "F")
    else:
        p.setPen(QPen(QColor("#555555"), 1.0))
        p.setBrush(QBrush(QColor("#383838")))
        p.drawRoundedRect(QRectF(1.0, 1.0, 14.0, 14.0), 3.0, 3.0)
        p.setPen(QColor("#e0e0e0"))
        f = p.font()
        f.setPixelSize(10)
        f.setBold(True)
        p.setFont(f)
        p.drawText(QRectF(1.0, 1.0, 14.0, 14.0), Qt.AlignmentFlag.AlignCenter, "M")
    p.end()
    return QIcon(pix)


def _make_gear_icon(color: str = "#dcdcdc") -> QIcon:
    """Generates a crisp 16x16 mechanical gear/cog icon for settings."""
    import math

    pix = QPixmap(16, 16)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    cx, cy = 8.0, 8.0
    n_teeth = 6
    r_outer = 6.8
    r_inner = 4.7
    r_hole = 2.2

    path = QPainterPath()
    path.setFillRule(Qt.FillRule.OddEvenFill)

    # Build outer gear contour with 6 solid mechanical trapezoidal teeth
    step = 2.0 * math.pi / n_teeth
    first = True
    for i in range(n_teeth):
        base_angle = i * step - (math.pi / 2.0)
        a1 = base_angle - step * 0.22
        a2 = base_angle - step * 0.11
        a3 = base_angle + step * 0.11
        a4 = base_angle + step * 0.22

        p1 = QPointF(cx + r_inner * math.cos(a1), cy + r_inner * math.sin(a1))
        p2 = QPointF(cx + r_outer * math.cos(a2), cy + r_outer * math.sin(a2))
        p3 = QPointF(cx + r_outer * math.cos(a3), cy + r_outer * math.sin(a3))
        p4 = QPointF(cx + r_inner * math.cos(a4), cy + r_inner * math.sin(a4))

        if first:
            path.moveTo(p1)
            first = False
        else:
            path.lineTo(p1)
        path.lineTo(p2)
        path.lineTo(p3)
        path.lineTo(p4)

    path.closeSubpath()

    # Center axle hole (creates hollow center via OddEvenFill)
    path.addEllipse(QPointF(cx, cy), r_hole, r_hole)

    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QBrush(QColor(color)))
    p.drawPath(path)
    p.end()
    return QIcon(pix)


def format_display_title(
    mod_name: str,
    nexus_file_name: str,
    disk_file_name: str,
    version: str,
    mode: str = "mod",
) -> str:
    """Formats the title according to the chosen display mode ('mod' vs 'file')."""
    mod_clean = (mod_name or "").strip()
    file_clean = (nexus_file_name or "").strip()
    disk_clean = Path(disk_file_name).stem if disk_file_name else ""

    if mode == "file":
        base = file_clean or disk_clean or mod_clean or "Unknown File"
    else:
        base = mod_clean or file_clean or disk_clean or "Unknown Mod"

    if version and version not in base and not version.startswith("0.0.0"):
        short_ver = (
            version[:-2]
            if version.endswith(".0") and version.count(".") >= 2
            else version
        )
        if short_ver and short_ver not in base:
            base = f"{base} ({short_ver})"
    return base


class SortableTableItem(QTableWidgetItem):
    """QTableWidgetItem that compares ROLE_SORT_KEY cleanly for numeric/date/status sorting."""

    def __lt__(self, other: QTableWidgetItem) -> bool:
        k1 = self.data(ROLE_SORT_KEY)
        k2 = other.data(ROLE_SORT_KEY) if isinstance(other, QTableWidgetItem) else None
        if k1 is not None and k2 is not None:
            try:
                return k1 < k2
            except TypeError:
                pass
        return self.text().lower() < (other.text().lower() if isinstance(other, QTableWidgetItem) else "")


class DownloadStatusDelegate(QStyledItemDelegate):
    """Paints high-contrast progress bars directly inside COL_STATUS cells."""

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index):
        progress = index.data(ROLE_PROGRESS)
        if isinstance(progress, dict):
            # Paint standard row/selection background cleanly first
            opt_bg = QStyleOptionViewItem(option)
            self.initStyleOption(opt_bg, index)
            opt_bg.text = ""
            super().paint(painter, opt_bg, index)

            pct = max(0, min(100, int(progress.get("pct", 0))))
            text = str(progress.get("text", f"{pct}%"))
            chunk_color = QColor(str(progress.get("color", "#0277bd")))

            bar_rect = option.rect.adjusted(3, 3, -3, -3)
            if bar_rect.width() > 6 and bar_rect.height() > 6:
                painter.save()
                try:
                    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
                    # Dark high-contrast track so white text is always sharp
                    track_path = QPainterPath()
                    track_path.addRoundedRect(QRectF(bar_rect), 3.0, 3.0)
                    painter.setPen(QPen(QColor("#525252"), 1.0))
                    painter.setBrush(QBrush(QColor("#242424")))
                    painter.drawPath(track_path)

                    # Filled chunk clipped to inner track rect
                    inner = bar_rect.adjusted(1, 1, -1, -1)
                    if pct > 0 and inner.width() > 0:
                        fill_w = max(3, int(round(inner.width() * (pct / 100.0))))
                        fill_rect = QRect(inner.left(), inner.top(), fill_w, inner.height())
                        painter.setClipPath(track_path)
                        painter.setPen(Qt.PenStyle.NoPen)
                        painter.setBrush(QBrush(chunk_color))
                        painter.drawRoundedRect(QRectF(fill_rect), 2.0, 2.0)
                        painter.setClipping(False)

                    # High-contrast bold white text
                    font = QFont(option.font)
                    font.setPixelSize(10)
                    font.setBold(True)
                    painter.setFont(font)
                    painter.setPen(QColor("#ffffff"))
                    painter.drawText(
                        bar_rect,
                        int(Qt.AlignmentFlag.AlignCenter),
                        text,
                    )
                finally:
                    painter.restore()
            return

        super().paint(painter, option, index)


class DownloadListHeader(QHeaderView):
    """Responsive header matching native MO2's DownloadListHeader."""

    def __init__(
        self,
        orientation: Qt.Orientation = Qt.Orientation.Horizontal,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(orientation, parent)
        self.setMinimumSectionSize(45)
        self.setStretchLastSection(False)
        self.setCascadingSectionResizes(True)
        self.setSortIndicatorShown(True)
        self.setSectionsClickable(True)
        self.setDefaultSectionSize(100)
        self._is_custom_resizing = False

    def custom_resize_sections(self):
        """Native MO2 customResizeSections logic: ensures columns fill the width without blank space."""
        total_count = self.count()
        if total_count <= 0:
            return

        right_visible = total_count - 1
        while right_visible > 0 and self.isSectionHidden(right_visible):
            right_visible -= 1

        w = self.width()
        total_len = self.length()
        min_size = self.minimumSectionSize()

        if total_len == w or w <= 0:
            return

        self._is_custom_resizing = True
        try:
            if self.sectionSize(right_visible) == min_size:
                for idx in range(right_visible, -1, -1):
                    if not self.isSectionHidden(idx):
                        diff = self.width() - self.length()
                        if diff != 0:
                            new_sz = max(min_size, self.sectionSize(idx) + diff)
                            self.resizeSection(idx, new_sz)
                        else:
                            break
            else:
                for idx in range(0, right_visible + 1):
                    if not self.isSectionHidden(idx):
                        diff = self.width() - self.length()
                        if diff != 0:
                            new_sz = max(min_size, self.sectionSize(idx) + diff)
                            self.resizeSection(idx, new_sz)
                        else:
                            break
        finally:
            self._is_custom_resizing = False

    def mouseReleaseEvent(self, event: QMouseEvent):
        super().mouseReleaseEvent(event)
        self.custom_resize_sections()


class DownloadTableWidget(QTableWidget):
    """QTableWidget supporting bidirectional drag-and-drop:
    - Drag an archive out onto MO2's mod list to install it.
    - Drop external archive files from Windows Explorer into downloads.
    """

    resized_signal = pyqtSignal()
    files_dropped_signal = pyqtSignal(list)

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragDrop)
        self.setDefaultDropAction(Qt.DropAction.CopyAction)

    def mimeTypes(self) -> List[str]:
        return ["text/uri-list"]

    def supportedDropActions(self) -> Qt.DropAction:
        return Qt.DropAction.CopyAction

    def mimeData(self, items: List[QTableWidgetItem]) -> Optional[QMimeData]:
        if not items:
            return None
        row = items[0].row()
        name_item = self.item(row, COL_NAME)
        if not name_item:
            return None
        archive_str = str(name_item.data(ROLE_ARCHIVE_PATH) or "").strip()
        if not archive_str:
            return None
        archive_path = Path(archive_str)
        if not archive_path.is_file():
            return None
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(archive_path))])
        return mime

    def dragEnterEvent(self, event: QDragEnterEvent):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dragMoveEvent(self, event: QDragMoveEvent):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragMoveEvent(event)

    def dropEvent(self, event: QDropEvent):
        if event.mimeData().hasUrls():
            urls = event.mimeData().urls()
            paths = [Path(u.toLocalFile()) for u in urls if u.isLocalFile()]
            file_paths = [str(p) for p in paths if p.is_file()]
            if file_paths:
                self.files_dropped_signal.emit(file_paths)
            event.acceptProposedAction()
        else:
            super().dropEvent(event)

    def resizeEvent(self, event: QResizeEvent):
        super().resizeEvent(event)
        hdr = self.horizontalHeader()
        if isinstance(hdr, DownloadListHeader):
            hdr.custom_resize_sections()
        self.resized_signal.emit()


class DownloaderSettingsDialog(QDialog):
    """Clean dark-themed modal dialog for Downloader+ user preferences."""

    def __init__(
        self,
        parent: Optional[QWidget] = None,
        modl_callback: Optional[Callable[[bool], None]] = None,
    ):
        super().__init__(parent)
        self.setObjectName("downloader_plus_settings_dialog")
        self.setWindowTitle("Downloader+ Settings")
        self.setFixedSize(440, 270)
        self._modl_callback = modl_callback
        self.setStyleSheet("""
            QDialog {
                background-color: #252526;
                color: #dcdcdc;
            }
            QCheckBox {
                color: #dcdcdc;
                font-size: 12px;
                font-weight: bold;
                spacing: 8px;
            }
            QCheckBox::indicator {
                width: 16px;
                height: 16px;
            }
            QLabel {
                color: #989898;
                font-size: 11px;
            }
            QPushButton {
                background-color: #0e639c;
                color: #ffffff;
                border: 1px solid #1177bb;
                border-radius: 3px;
                padding: 5px 18px;
                font-size: 11px;
                font-weight: bold;
            }
            QPushButton:hover {
                background-color: #1177bb;
            }
            QPushButton:pressed {
                background-color: #0d588a;
            }
        """)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(8)

        warn_dup = get_setting_bool("warn_duplicate_download", False)

        self.chk_warn_duplicate = QCheckBox("Show duplicate download warning")
        self.chk_warn_duplicate.setChecked(warn_dup)
        self.chk_warn_duplicate.toggled.connect(self._on_warn_duplicate_toggled)
        layout.addWidget(self.chk_warn_duplicate)

        lbl_desc = QLabel(
            "Prompt for confirmation before downloading a file that already exists\n"
            "in your downloads directory."
        )
        lbl_desc.setWordWrap(True)
        lbl_desc.setStyleSheet("margin-left: 24px; color: #8e8e8e; font-size: 11px; margin-bottom: 8px;")
        layout.addWidget(lbl_desc)

        intercept_modl = get_setting_bool("intercept_modl_downloads", False)

        self.chk_intercept_modl = QCheckBox("Catch DwemerMods / MODL downloads")
        self.chk_intercept_modl.setChecked(intercept_modl)
        self.chk_intercept_modl.toggled.connect(self._on_intercept_modl_toggled)
        layout.addWidget(self.chk_intercept_modl)

        lbl_modl_desc = QLabel(
            "Catch modl:// links from DwemerMods / ModPub directly into Downloader+.\n"
            "If disabled, native MO2 / modlhandler handles them without affecting Nexus."
        )
        lbl_modl_desc.setWordWrap(True)
        lbl_modl_desc.setStyleSheet("margin-left: 24px; color: #8e8e8e; font-size: 11px;")
        layout.addWidget(lbl_modl_desc)

        layout.addStretch(1)

        btn_box = QHBoxLayout()
        btn_box.addStretch(1)
        btn_close = QPushButton("Close")
        btn_close.clicked.connect(self.accept)
        btn_box.addWidget(btn_close)
        layout.addLayout(btn_box)

    def _on_warn_duplicate_toggled(self, checked: bool):
        set_setting_bool("warn_duplicate_download", checked)

    def _on_intercept_modl_toggled(self, checked: bool):
        set_setting_bool("intercept_modl_downloads", checked)
        if self._modl_callback:
            try:
                self._modl_callback(checked)
            except Exception as e:
                logger.error(f"Error invoking modl_callback: {e}")

    def accept(self):
        set_setting_bool("warn_duplicate_download", self.chk_warn_duplicate.isChecked())
        modl_checked = self.chk_intercept_modl.isChecked()
        old_modl = get_setting_bool("intercept_modl_downloads", False)
        set_setting_bool("intercept_modl_downloads", modl_checked)
        if modl_checked != old_modl and self._modl_callback:
            try:
                self._modl_callback(modl_checked)
            except Exception as e:
                logger.error(f"Error invoking modl_callback: {e}")
        super().accept()

    def closeEvent(self, event):
        set_setting_bool("warn_duplicate_download", self.chk_warn_duplicate.isChecked())
        modl_checked = self.chk_intercept_modl.isChecked()
        old_modl = get_setting_bool("intercept_modl_downloads", False)
        set_setting_bool("intercept_modl_downloads", modl_checked)
        if modl_checked != old_modl and self._modl_callback:
            try:
                self._modl_callback(modl_checked)
            except Exception as e:
                logger.error(f"Error invoking modl_callback: {e}")
        super().closeEvent(event)


class CustomDownloaderWidget(QWidget):
    task_completed_signal = pyqtSignal(str)
    install_requested_signal = pyqtSignal(str, str)  # archive_path, suggested_name
    files_imported_signal = pyqtSignal(int)

    def __init__(
        self,
        parent: Optional[QWidget],
        downloads_dir: Path,
        api_client: NexusApiClient,
        install_callback: Optional[Callable[[str, str], bool]] = None,
        mo2_game_short_name: str = "",
        modl_callback: Optional[Callable[[bool], None]] = None,
    ):
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.downloads_dir = downloads_dir
        self.api_client = api_client
        self._install_callback = install_callback
        self._mo2_game_short_name = mo2_game_short_name
        self._modl_callback = modl_callback

        self.tasks: Dict[str, DownloadTask] = {}
        self.disk_entries: List[DiskDownloadEntry] = []
        self._fs_watcher: Optional[QFileSystemWatcher] = None
        self._refresh_timer = QTimer(self)
        self._refresh_timer.setSingleShot(True)
        self._refresh_timer.setInterval(300)
        self._refresh_timer.timeout.connect(self.refresh_from_disk)

        self.files_imported_signal.connect(self._on_files_imported)
        self._programmatic_resize = False

        self.name_mode = get_setting_str("name_display_mode", "mod")
        if self.name_mode not in ("mod", "file"):
            self.name_mode = "mod"

        self._setup_ui()
        self._setup_watcher()
        self.refresh_from_disk()

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(6)

        # Single-line compact toolbar: Searchbar + Icon Refresh + Icon Name Toggle + Icon Folder + Filter + Hidden
        toolbar = QHBoxLayout()
        toolbar.setSpacing(4)

        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText("Filter downloads (name, file, mod ID)...")
        self.filter_edit.setClearButtonEnabled(True)
        self.filter_edit.setStyleSheet("padding: 3px 6px; font-size: 11px;")
        self.filter_edit.textChanged.connect(self._apply_filters)
        toolbar.addWidget(self.filter_edit, 1)

        icon_btn_style = (
            "QPushButton { padding: 2px; border: 1px solid #454545; border-radius: 3px; "
            "background-color: #2d2d30; }"
            "QPushButton:hover { background-color: #3a3a3e; border-color: #666; }"
            "QPushButton:pressed { background-color: #202022; }"
        )

        self.btn_refresh = QPushButton()
        self.btn_refresh.setIcon(_make_refresh_icon())
        self.btn_refresh.setFixedSize(24, 24)
        self.btn_refresh.setToolTip("Refresh downloads list and .meta status")
        self.btn_refresh.setStyleSheet(icon_btn_style)
        self.btn_refresh.clicked.connect(self.refresh_from_disk)
        toolbar.addWidget(self.btn_refresh)

        self.btn_toggle_name = QPushButton()
        self.btn_toggle_name.setFixedSize(24, 24)
        self.btn_toggle_name.setStyleSheet(icon_btn_style)
        self.btn_toggle_name.clicked.connect(self._toggle_name_display_mode)
        self._update_name_toggle_button()
        toolbar.addWidget(self.btn_toggle_name)

        self.btn_open_folder = QPushButton()
        self.btn_open_folder.setIcon(_make_folder_icon())
        self.btn_open_folder.setFixedSize(24, 24)
        self.btn_open_folder.setToolTip("Open downloads folder in Explorer")
        self.btn_open_folder.setStyleSheet(icon_btn_style)
        self.btn_open_folder.clicked.connect(self._open_downloads_folder)
        toolbar.addWidget(self.btn_open_folder)

        self.btn_settings = QPushButton()
        self.btn_settings.setIcon(_make_gear_icon())
        self.btn_settings.setFixedSize(24, 24)
        self.btn_settings.setToolTip("Downloader+ Settings")
        self.btn_settings.setStyleSheet(icon_btn_style)
        self.btn_settings.clicked.connect(self._open_settings_dialog)
        toolbar.addWidget(self.btn_settings)

        self.status_filter = QComboBox()
        self.status_filter.addItems([
            "All",
            "Active / Paused",
            "Downloaded",
            "Installed",
        ])
        self.status_filter.setStyleSheet("padding: 2px 5px; font-size: 11px;")
        self.status_filter.setFixedWidth(104)
        self.status_filter.currentTextChanged.connect(self._apply_filters)
        toolbar.addWidget(self.status_filter)

        self.chk_hidden = QCheckBox("Hidden")
        self.chk_hidden.setToolTip(
            "Show downloads marked hidden (removed=true in .meta without deleting archive)"
        )
        self.chk_hidden.setStyleSheet("font-size: 11px;")
        self.chk_hidden.toggled.connect(self.refresh_from_disk)
        toolbar.addWidget(self.chk_hidden)

        layout.addLayout(toolbar)

        # Main Table (4 sortable, interactive, draggable columns)
        self.table = DownloadTableWidget()
        self.table.setColumnCount(4)
        self.table.setHorizontalHeaderLabels([
            "Mod / File",
            "Status",
            "Size",
            "Date / ETA",
        ])
        self.table.setItemDelegateForColumn(COL_STATUS, DownloadStatusDelegate(self.table))
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(26)
        self.table.setWordWrap(False)
        self.table.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._on_context_menu)
        self.table.cellDoubleClicked.connect(self._on_row_double_clicked)
        self.table.files_dropped_signal.connect(self._handle_dropped_files)
        self.table.installEventFilter(self)

        header = DownloadListHeader(Qt.Orientation.Horizontal, self.table)
        self.table.setHorizontalHeader(header)

        # Fully interactive layout matching native MO2:
        # ALL columns are Interactive - user can freely resize any column!
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setSectionsClickable(True)

        name_w = get_setting_int("col_name_width", 280)
        status_w = get_setting_int("col_status_width", 140)
        size_w = get_setting_int("col_size_width", 78)
        time_w = get_setting_int("col_time_width", 100)

        self._programmatic_resize = True
        try:
            self.table.setColumnWidth(COL_NAME, max(120, name_w))
            self.table.setColumnWidth(COL_STATUS, max(80, status_w))
            self.table.setColumnWidth(COL_SIZE, max(50, size_w))
            self.table.setColumnWidth(COL_TIME, max(70, time_w))
            saved_sort_col = get_setting_int("sort_column", COL_TIME)
            saved_sort_order_val = get_setting_int("sort_order", int(Qt.SortOrder.DescendingOrder.value))
            saved_sort_order = (
                Qt.SortOrder.AscendingOrder
                if saved_sort_order_val == int(Qt.SortOrder.AscendingOrder.value)
                else Qt.SortOrder.DescendingOrder
            )
            header.setSortIndicator(saved_sort_col, saved_sort_order)
        finally:
            self._programmatic_resize = False

        header.sectionResized.connect(self._on_header_section_resized)
        header.sortIndicatorChanged.connect(self._on_sort_indicator_changed)
        self.table.setSortingEnabled(True)

        layout.addWidget(self.table)

    def _on_header_section_resized(self, logical_index: int, _old_size: int, new_size: int):
        header = self.table.horizontalHeader()
        if isinstance(header, DownloadListHeader) and header._is_custom_resizing:
            return
        if not self._programmatic_resize:
            if logical_index == COL_NAME:
                set_setting_int("col_name_width", new_size)
            elif logical_index == COL_STATUS:
                set_setting_int("col_status_width", new_size)
            elif logical_index == COL_SIZE:
                set_setting_int("col_size_width", new_size)
            elif logical_index == COL_TIME:
                set_setting_int("col_time_width", new_size)

    def _on_sort_indicator_changed(self, logical_index: int, order: Qt.SortOrder):
        if not self._programmatic_resize:
            set_setting_int("sort_column", logical_index)
            set_setting_int("sort_order", int(order.value))
        self._apply_filters()

    def _setup_watcher(self):
        try:
            if self.downloads_dir.exists():
                self._fs_watcher = QFileSystemWatcher([str(self.downloads_dir)], self)
                self._fs_watcher.directoryChanged.connect(self._schedule_disk_refresh)
        except Exception as e:
            logger.debug(f"Could not watch downloads directory: {e}")

    @pyqtSlot()
    def _schedule_disk_refresh(self):
        self._refresh_timer.start()

    # --------------------------------------------------------------------------
    # Disk Scanning & Unified Table Rebuild
    # --------------------------------------------------------------------------

    @pyqtSlot()
    def refresh_from_disk(self):
        """Loads .part resumable tasks + all downloaded/installed archives from downloads/."""
        if not self.downloads_dir.exists():
            self.disk_entries = []
            self._rebuild_table()
            return

        show_hidden = self.chk_hidden.isChecked()
        active_part_names: Set[str] = set()
        active_disk_names: Set[str] = set()
        for t in self.tasks.values():
            if t.status != "Completed" and t.disk_file_name:
                active_part_names.add((t.disk_file_name + ".part").lower())
                active_disk_names.add(t.disk_file_name.lower())

        # Remove Completed session tasks once the finalized archive exists on disk
        stale_done_ids = [
            tid
            for tid, t in self.tasks.items()
            if t.status == "Completed"
            and t.disk_file_name
            and (self.downloads_dir / t.disk_file_name).exists()
        ]
        for tid in stale_done_ids:
            self.tasks.pop(tid, None)

        entries: List[DiskDownloadEntry] = []
        seen_sidecars: List[Path] = []

        try:
            for item in self.downloads_dir.iterdir():
                if not item.is_file():
                    continue

                lname = item.name.lower()
                if lname.endswith(".part.json"):
                    seen_sidecars.append(item)
                    continue
                if lname.endswith((".meta", ".meta.tmp", ".json.tmp")):
                    continue

                # 1. Incomplete custom .part downloads -> resumable DownloadTask
                if lname.endswith(".part"):
                    if lname not in active_part_names:
                        part_task = DownloadTask.from_part_file(
                            part_file=item,
                            downloads_dir=self.downloads_dir,
                            api_client=self.api_client,
                            mo2_game_short_name=self._mo2_game_short_name,
                        )
                        if part_task.task_id not in self.tasks:
                            self._connect_task_signals(part_task)
                            self.tasks[part_task.task_id] = part_task
                            active_disk_names.add(part_task.disk_file_name.lower())
                    continue

                # 2. Incomplete native MO2 .unfinished downloads
                is_unfinished = lname.endswith(".unfinished")
                ext = item.suffix.lower()
                if not is_unfinished and ext not in ARCHIVE_EXTENSIONS:
                    continue

                meta_path = Path(str(item) + ".meta")
                meta = parse_mo2_meta_file(meta_path)
                removed = bool(meta.get("removed", False))
                if removed and not show_hidden:
                    continue

                mod_name = meta.get("modName", "").strip()
                file_display = meta.get("name", "").strip()
                version = meta.get("version", "").strip()

                display = format_display_title(
                    mod_name=mod_name,
                    nexus_file_name=file_display,
                    disk_file_name=item.name,
                    version=version,
                    mode=self.name_mode,
                )

                if is_unfinished:
                    status = "Incomplete (Native)"
                elif meta.get("paused", False):
                    status = "Paused"
                elif meta.get("uninstalled", False):
                    status = "Uninstalled"
                elif meta.get("installed", False):
                    status = "Installed"
                else:
                    status = "Downloaded"

                try:
                    st = item.stat()
                    size_bytes = st.st_size
                    mtime = st.st_mtime
                except Exception:
                    size_bytes = 0
                    mtime = 0.0

                entries.append(
                    DiskDownloadEntry(
                        archive_path=item,
                        meta_path=meta_path,
                        file_name=item.name,
                        display_name=display,
                        mod_name=mod_name or file_display or item.stem,
                        nexus_file_name=file_display or item.stem,
                        version=version,
                        mod_id=int(meta.get("modID", 0) or 0),
                        file_id=int(meta.get("fileID", 0) or 0),
                        game_name=meta.get("gameName", ""),
                        description=meta.get("description", ""),
                        size_bytes=size_bytes,
                        mtime=mtime,
                        status=status,
                        removed=removed,
                        is_unfinished_native=is_unfinished,
                        url=str(meta.get("url") or ""),
                        repository=str(meta.get("repository") or ""),
                    )
                )

            # 3. Recover saved .part.json tasks that failed at 0 bytes before .part was written
            finalized_names = {e.file_name.lower() for e in entries}
            for sc in seen_sidecars:
                base_name = sc.name[:-10]  # strip '.part.json'
                lbase = base_name.lower()
                if (
                    lbase in active_disk_names
                    or lbase in finalized_names
                    or (self.downloads_dir / (base_name + ".part")).exists()
                ):
                    continue
                sidecar_task = DownloadTask.from_sidecar_file(
                    sidecar_file=sc,
                    downloads_dir=self.downloads_dir,
                    api_client=self.api_client,
                    mo2_game_short_name=self._mo2_game_short_name,
                )
                if sidecar_task.task_id not in self.tasks:
                    self._connect_task_signals(sidecar_task)
                    self.tasks[sidecar_task.task_id] = sidecar_task
                    active_disk_names.add(lbase)
        except Exception as e:
            logger.error(f"Error scanning downloads folder: {e}")

        entries.sort(key=lambda e: e.mtime, reverse=True)
        self.disk_entries = entries
        self._rebuild_table()

    def _connect_task_signals(self, task: DownloadTask):
        task.progress_updated.connect(self._on_progress)
        task.status_changed.connect(self._on_status)
        task.finished.connect(self._on_finished)
        task.duplicate_prompt_requested.connect(self._on_duplicate_prompt)

    def find_resumable_task_for_nxm(self, mod_id: int, file_id: int) -> Optional[DownloadTask]:
        """Finds an existing paused/failed/expired task for (mod_id, file_id) to resume in-place."""
        if mod_id <= 0 or file_id <= 0:
            return None
        for task in self.tasks.values():
            if (
                task.mod_id == mod_id
                and task.file_id == file_id
                and task.status not in ("Completed", "Cancelled")
            ):
                return task
        return None

    def find_resumable_task_for_url(self, url: str) -> Optional[DownloadTask]:
        """Finds an existing paused/failed/expired task with matching direct URL."""
        if not url:
            return None
        for task in self.tasks.values():
            if (
                url in task.cdn_urls
                and task.status not in ("Completed", "Cancelled")
            ):
                return task
        return None

    def add_task(self, task: DownloadTask):
        existing = None
        if task.mod_id > 0 and task.file_id > 0:
            existing = self.find_resumable_task_for_nxm(task.mod_id, task.file_id)
        elif task.cdn_urls:
            existing = self.find_resumable_task_for_url(task.cdn_urls[0])

        if existing is not None:
            if (
                existing.status in ("Downloading", "Fetching Info", "Queued", "Confirm")
                or "Resuming" in existing.status
            ):
                logger.info(
                    f"Task {existing.display_title()} already active; ignoring duplicate."
                )
                return
            logger.info(
                f"Resuming existing partial task {existing.display_title()} from byte {existing.downloaded_bytes}"
            )
            if task.mod_id > 0:
                existing.update_nxm_auth_and_resume(
                    task.key, task.expires, task.user_id, task.game
                )
            else:
                existing.resume()
            self._rebuild_table()
            return

        self.tasks[task.task_id] = task
        self._connect_task_signals(task)
        self._rebuild_table()
        task.start()

    def _rebuild_table(self):
        selected_key = self._selected_row_key()
        scroll_val = self.table.verticalScrollBar().value()
        header = self.table.horizontalHeader()
        sort_col = header.sortIndicatorSection()
        sort_order = header.sortIndicatorOrder()

        self.table.setUpdatesEnabled(False)
        self.table.setSortingEnabled(False)
        try:
            self.table.setRowCount(0)

            ordered_tasks = sorted(
                self.tasks.values(),
                key=lambda t: (
                    0
                    if (t.status in ("Downloading", "Fetching Info", "Queued", "Confirm") or "Resuming" in t.status)
                    else 1,
                    -t.created_at,
                ),
            )
            for task in ordered_tasks:
                self._insert_task_row(task)

            for entry in self.disk_entries:
                self._insert_disk_row(entry)

            self.table.setSortingEnabled(True)
            if sort_col >= 0:
                header.setSortIndicator(sort_col, sort_order)
                self.table.sortItems(sort_col, sort_order)
            self._apply_filters()

            if selected_key:
                r = self._find_row_by_key(selected_key)
                if r >= 0:
                    self.table.selectRow(r)
        finally:
            if not self.table.isSortingEnabled():
                self.table.setSortingEnabled(True)
            self.table.setUpdatesEnabled(True)

        self.table.verticalScrollBar().setValue(scroll_val)

    def _set_row_draggable(self, items: List[QTableWidgetItem], draggable: bool):
        for it in items:
            flags = it.flags()
            if draggable:
                it.setFlags(flags | Qt.ItemFlag.ItemIsDragEnabled)
            else:
                it.setFlags(flags & ~Qt.ItemFlag.ItemIsDragEnabled)

    def _task_status_sort_key(self, task: DownloadTask, pct: int) -> Tuple[int, float, str]:
        if task.status in ("Downloading", "Fetching Info", "Queued", "Confirm") or "Resuming" in task.status:
            return (0, float(pct), task.status.lower())
        if task.status == "Paused" or task.is_paused:
            return (1, float(pct), "paused")
        if task.status == "Completed":
            return (3, -float(task.created_at), "completed")
        return (2, 0.0, task.status.lower())

    def _disk_status_sort_key(self, entry: DiskDownloadEntry) -> Tuple[int, float, str]:
        if entry.status == "Downloaded":
            rank = 3
        elif entry.status == "Installed":
            rank = 4
        elif entry.status == "Uninstalled":
            rank = 5
        elif "Paused" in entry.status:
            rank = 1
        else:
            rank = 6
        return (rank, -float(entry.mtime), entry.status.lower())

    def _insert_task_row(self, task: DownloadTask):
        row = self.table.rowCount()
        self.table.insertRow(row)
        row_key = f"task:{task.task_id}"

        title = task.display_title(self.name_mode)
        item_name = SortableTableItem(title)
        font = item_name.font()
        font.setBold(True)
        item_name.setFont(font)
        item_name.setData(ROLE_ROW_KEY, row_key)
        item_name.setData(ROLE_KIND, "task")
        item_name.setData(ROLE_SORT_KEY, title.lower())
        draggable = (
            task.status == "Completed"
            and bool(task.disk_file_name)
            and (self.downloads_dir / task.disk_file_name).is_file()
        )
        item_name.setData(
            ROLE_ARCHIVE_PATH,
            str(self.downloads_dir / task.disk_file_name) if draggable else "",
        )
        item_name.setToolTip(self._build_task_tooltip(task))
        self.table.setItem(row, COL_NAME, item_name)

        # Status (delegate progress bar OR colored text)
        item_status = SortableTableItem("")
        item_status.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        self.table.setItem(row, COL_STATUS, item_status)
        self._update_task_status_item(item_status, task)

        # Size
        size_txt = self._format_task_size(task)
        item_size = SortableTableItem(size_txt)
        item_size.setTextAlignment(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight)
        item_size.setData(ROLE_SORT_KEY, int(task.total_bytes or task.downloaded_bytes or 0))
        self.table.setItem(row, COL_SIZE, item_size)

        # Time / ETA
        time_txt = (
            format_duration(task.eta_seconds)
            if task.status == "Downloading" and task.eta_seconds > 0
            else format_timestamp(task.created_at)
        )
        item_time = SortableTableItem(time_txt)
        item_time.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        item_time.setData(ROLE_SORT_KEY, float(task.created_at))
        self.table.setItem(row, COL_TIME, item_time)

        self._set_row_draggable([item_name, item_status, item_size, item_time], draggable)

    def _update_task_status_item(self, item_status: QTableWidgetItem, task: DownloadTask):
        use_pbar = task.status in (
            "Downloading",
            "Paused",
            "Queued",
            "Fetching Info",
        ) or "Resuming" in task.status

        pct = (
            min(100, max(0, int((task.downloaded_bytes / task.total_bytes) * 100)))
            if task.total_bytes > 0
            else 0
        )

        if use_pbar:
            chunk_color = "#0277bd"
            if task.is_paused or task.status == "Paused":
                chunk_color = "#d85a00"
            elif "Resuming" in task.status:
                chunk_color = "#ef6c00"

            text = self._format_task_progress_text(task, pct)
            item_status.setText("")
            item_status.setData(
                ROLE_PROGRESS,
                {"pct": pct, "text": text, "color": chunk_color},
            )
        else:
            item_status.setData(ROLE_PROGRESS, None)
            item_status.setText(task.status)
            if task.status == "Completed":
                item_status.setForeground(QColor("#4caf50"))
            elif task.status in ("Failed", "Expired", "Cancelled"):
                item_status.setForeground(QColor("#f44336"))
            else:
                item_status.setForeground(QColor("#ff9800"))

        item_status.setData(ROLE_SORT_KEY, self._task_status_sort_key(task, pct))
        item_status.setToolTip(task.status_detail or task.status)

    def _format_task_progress_text(self, task: DownloadTask, pct: int) -> str:
        if task.status == "Fetching Info":
            return "Fetching..."
        if task.status == "Queued":
            return "Queued"
        if task.is_paused or task.status == "Paused":
            return f"Paused {pct}%" if task.total_bytes > 0 else "Paused"
        if "Resuming" in task.status:
            return f"Resume {pct}%"
        if task.speed_bps > 0:
            return f"{pct}% {format_bytes(int(task.speed_bps))}/s"
        return f"{pct}%" if task.total_bytes > 0 else format_bytes(task.downloaded_bytes)

    def _format_task_size(self, task: DownloadTask) -> str:
        if task.total_bytes > 0:
            return format_bytes(task.total_bytes)
        if task.downloaded_bytes > 0:
            return format_bytes(task.downloaded_bytes)
        return "--"

    def _insert_disk_row(self, entry: DiskDownloadEntry):
        row = self.table.rowCount()
        self.table.insertRow(row)
        row_key = f"disk:{entry.file_name.lower()}"
        draggable = not entry.is_unfinished_native and entry.archive_path.is_file()

        item_name = SortableTableItem(entry.display_name)
        item_name.setData(ROLE_ROW_KEY, row_key)
        item_name.setData(ROLE_KIND, "disk")
        item_name.setData(ROLE_SORT_KEY, entry.display_name.lower())
        item_name.setData(ROLE_ARCHIVE_PATH, str(entry.archive_path) if draggable else "")
        item_name.setToolTip(self._build_disk_tooltip(entry))
        if entry.status == "Downloaded":
            f = item_name.font()
            f.setBold(True)
            item_name.setFont(f)
        self.table.setItem(row, COL_NAME, item_name)

        # Status
        status_txt = entry.status + (" (Hidden)" if entry.removed else "")
        item_status = SortableTableItem(status_txt)
        item_status.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        item_status.setData(ROLE_PROGRESS, None)
        item_status.setData(ROLE_SORT_KEY, self._disk_status_sort_key(entry))
        if entry.status == "Downloaded":
            item_status.setForeground(QColor("#4caf50"))
            sf = item_status.font()
            sf.setBold(True)
            item_status.setFont(sf)
        elif entry.status == "Installed":
            item_status.setForeground(QColor("#b0b0b0"))
        elif entry.status == "Uninstalled":
            item_status.setForeground(QColor("#ffb74d"))
        elif "Paused" in entry.status or "Incomplete" in entry.status:
            item_status.setForeground(QColor("#ff9800"))
        self.table.setItem(row, COL_STATUS, item_status)

        # Size
        item_size = SortableTableItem(format_bytes(entry.size_bytes))
        item_size.setTextAlignment(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight)
        item_size.setData(ROLE_SORT_KEY, int(entry.size_bytes))
        self.table.setItem(row, COL_SIZE, item_size)

        # Modified timestamp
        item_time = SortableTableItem(format_timestamp(entry.mtime))
        item_time.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        item_time.setData(ROLE_SORT_KEY, float(entry.mtime))
        self.table.setItem(row, COL_TIME, item_time)

        self._set_row_draggable([item_name, item_status, item_size, item_time], draggable)

    # --------------------------------------------------------------------------
    # Tooltips & Filtering
    # --------------------------------------------------------------------------

    def _build_task_tooltip(self, task: DownloadTask) -> str:
        desc = clean_html_for_tooltip(task.description)
        parts = [
            f"<b>{html.escape(task.display_title(self.name_mode))}</b>",
        ]
        if task.mod_name and task.file_name and task.mod_name.lower() != task.file_name.lower():
            parts.append(f"Mod: {html.escape(task.mod_name)} | File: {html.escape(task.file_name)}")
        parts.extend([
            f"Archive: {html.escape(task.disk_file_name or task.file_name or 'Pending')}",
            f"Progress: {format_bytes(task.downloaded_bytes)} / {format_bytes(task.total_bytes) if task.total_bytes > 0 else '?'}",
        ])
        if task.mod_id > 0:
            parts.append(f"Nexus Mod ID: {task.mod_id} (File ID: {task.file_id})")
        if task.status_detail:
            parts.append(f"Info: {html.escape(task.status_detail)}")
        if desc:
            parts.append(f"<hr>{desc}")
        return "<br>".join(parts)

    def _build_disk_tooltip(self, entry: DiskDownloadEntry) -> str:
        desc = clean_html_for_tooltip(entry.description)
        parts = [
            f"<b>{html.escape(entry.display_name)}</b>",
        ]
        if entry.mod_name and entry.nexus_file_name and entry.mod_name.lower() != entry.nexus_file_name.lower():
            parts.append(f"Mod: {html.escape(entry.mod_name)} | File: {html.escape(entry.nexus_file_name)}")
        parts.extend([
            f"Archive: {html.escape(entry.file_name)}",
            f"Status: {html.escape(entry.status)} | Size: {format_bytes(entry.size_bytes)}",
        ])
        if entry.mod_id > 0:
            parts.append(f"Nexus Mod ID: {entry.mod_id} (File ID: {entry.file_id})")
        parts.append("<i>Double-click to install, or drag onto Mod List / Separator</i>")
        if desc:
            parts.append(f"<hr>{desc}")
        return "<br>".join(parts)

    @pyqtSlot()
    def _apply_filters(self):
        query = self.filter_edit.text().strip().lower()
        mode = self.status_filter.currentText()

        disk_by_key = {f"disk:{e.file_name.lower()}": e for e in self.disk_entries}

        for r in range(self.table.rowCount()):
            item_name = self.table.item(r, COL_NAME)
            if not item_name:
                continue
            row_key = str(item_name.data(ROLE_ROW_KEY) or "")
            kind = str(item_name.data(ROLE_KIND) or "")

            show = True
            if kind == "task":
                tid = row_key.split(":", 1)[1]
                task = self.tasks.get(tid)
                st = task.status if task else ""
                if mode == "Downloaded" and st != "Completed":
                    show = False
                elif mode == "Installed":
                    show = False
                elif mode == "Active / Paused" and st == "Completed":
                    show = False

                if show and query:
                    haystack = " ".join([
                        task.mod_name if task else "",
                        task.file_name if task else "",
                        task.disk_file_name if task else "",
                        task.display_title(self.name_mode) if task else "",
                        str(task.mod_id) if task else "",
                        st,
                    ]).lower()
                    show = query in haystack
            else:
                entry = disk_by_key.get(row_key)
                if not entry:
                    continue
                if mode == "Active / Paused" and not (
                    "Paused" in entry.status or "Incomplete" in entry.status
                ):
                    show = False
                elif mode == "Downloaded" and entry.status not in ("Downloaded", "Uninstalled"):
                    show = False
                elif mode == "Installed" and entry.status != "Installed":
                    show = False

                if show and query:
                    haystack = " ".join([
                        entry.display_name,
                        entry.mod_name,
                        entry.nexus_file_name,
                        entry.file_name,
                        str(entry.mod_id) if entry.mod_id else "",
                        entry.status,
                    ]).lower()
                    show = query in haystack

            self.table.setRowHidden(r, not show)

    # --------------------------------------------------------------------------
    # Thread-Safe Slots from DownloadTask
    # --------------------------------------------------------------------------

    def _find_row_by_key(self, row_key: str) -> int:
        for r in range(self.table.rowCount()):
            item = self.table.item(r, COL_NAME)
            if item and item.data(ROLE_ROW_KEY) == row_key:
                return r
        return -1

    def _selected_row_key(self) -> str:
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return ""
        item = self.table.item(rows[0].row(), COL_NAME)
        return str(item.data(ROLE_ROW_KEY) or "") if item else ""

    @pyqtSlot(str, int, int, float, str)
    def _on_progress(self, task_id: str, downloaded: int, total: int, speed: float, eta_str: str):
        task = self.tasks.get(task_id)
        if not task:
            return
        row = self._find_row_by_key(f"task:{task_id}")
        if row < 0:
            return

        item_name = self.table.item(row, COL_NAME)
        if item_name:
            title = task.display_title(self.name_mode)
            if item_name.text() != title:
                item_name.setText(title)
                item_name.setData(ROLE_SORT_KEY, title.lower())
            item_name.setToolTip(self._build_task_tooltip(task))

        item_status = self.table.item(row, COL_STATUS)
        if item_status:
            self._update_task_status_item(item_status, task)

        item_size = self.table.item(row, COL_SIZE)
        if item_size:
            if total > 0 and downloaded < total:
                item_size.setText(f"{format_bytes(downloaded)}/{format_bytes(total)}")
            else:
                item_size.setText(format_bytes(total or downloaded))
            item_size.setData(ROLE_SORT_KEY, int(total or downloaded or 0))

        item_time = self.table.item(row, COL_TIME)
        if item_time and eta_str:
            item_time.setText(eta_str if eta_str != "--" else format_timestamp(task.created_at))

    @pyqtSlot(str, str, str)
    def _on_status(self, task_id: str, status: str, message: str):
        task = self.tasks.get(task_id)
        if not task:
            return
        row = self._find_row_by_key(f"task:{task_id}")
        if row < 0:
            return

        item_name = self.table.item(row, COL_NAME)
        draggable = (
            task.status == "Completed"
            and bool(task.disk_file_name)
            and (self.downloads_dir / task.disk_file_name).is_file()
        )
        if item_name:
            title = task.display_title(self.name_mode)
            item_name.setText(title)
            item_name.setData(ROLE_SORT_KEY, title.lower())
            item_name.setToolTip(self._build_task_tooltip(task))
            item_name.setData(
                ROLE_ARCHIVE_PATH,
                str(self.downloads_dir / task.disk_file_name) if draggable else "",
            )

        item_status = self.table.item(row, COL_STATUS)
        if item_status:
            self._update_task_status_item(item_status, task)

        row_items = [
            it
            for c in (COL_NAME, COL_STATUS, COL_SIZE, COL_TIME)
            if (it := self.table.item(row, c)) is not None
        ]
        self._set_row_draggable(row_items, draggable)

    @pyqtSlot(str, bool, str)
    def _on_finished(self, task_id: str, ok: bool, message: str):
        task = self.tasks.get(task_id)
        if task:
            row = self._find_row_by_key(f"task:{task_id}")
            if row >= 0:
                item_name = self.table.item(row, COL_NAME)
                if item_name:
                    item_name.setToolTip(self._build_task_tooltip(task))
                item_status = self.table.item(row, COL_STATUS)
                if item_status:
                    self._update_task_status_item(item_status, task)
        if ok:
            self.task_completed_signal.emit(task_id)
            QTimer.singleShot(250, self.refresh_from_disk)

    @pyqtSlot(str, object)
    def _on_duplicate_prompt(self, filename: str, reply_holder: dict):
        """Displays modal prompt on the main Qt GUI thread asking to download duplicate file."""
        try:
            parent = self.window() if self.window() else self
            msg_box = QMessageBox(parent)
            msg_box.setObjectName("downloader_plus_duplicate_prompt")
            msg_box.setWindowTitle("Downloader+ : Duplicate File")
            msg_box.setIcon(QMessageBox.Icon.Question)
            msg_box.setText(
                f"A file with the name:\n\n<b>{html.escape(filename)}</b>\n\n"
                f"already exists in your downloads folder.<br><br>"
                f"Do you want to download another copy?"
            )
            btn_yes = msg_box.addButton("Download Copy", QMessageBox.ButtonRole.YesRole)
            btn_no = msg_box.addButton("Cancel", QMessageBox.ButtonRole.NoRole)
            msg_box.setDefaultButton(btn_no)
            msg_box.setWindowModality(Qt.WindowModality.ApplicationModal)
            msg_box.raise_()
            msg_box.activateWindow()
            msg_box.exec()
            reply_holder["download"] = bool(msg_box.clickedButton() == btn_yes)
        except Exception as e:
            logger.error(f"Error in duplicate prompt dialog: {e}")
            reply_holder["download"] = True
        finally:
            ev = reply_holder.get("event")
            if ev:
                ev.set()

    # --------------------------------------------------------------------------
    # User Actions, Double-Click, Keyboard Shortcuts, Context Menu
    # --------------------------------------------------------------------------

    def eventFilter(self, watched, event: QEvent) -> bool:
        if watched is self.table and event.type() == QEvent.Type.KeyPress:
            row = self.table.currentRow()
            if row >= 0:
                key = event.key()
                if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                    self._on_row_double_clicked(row, 0)
                    return True
                elif key == Qt.Key.Key_Space:
                    item = self.table.item(row, COL_NAME)
                    if item and item.data(ROLE_KIND) == "task":
                        tid = str(item.data(ROLE_ROW_KEY) or "").split(":", 1)[1]
                        self._action_pause_resume(tid)
                        return True
                elif key == Qt.Key.Key_Delete:
                    item = self.table.item(row, COL_NAME)
                    if item:
                        row_key = str(item.data(ROLE_ROW_KEY) or "")
                        if item.data(ROLE_KIND) == "task":
                            tid = row_key.split(":", 1)[1]
                            self._confirm_cancel_task(tid)
                        else:
                            fname = row_key.split(":", 1)[1]
                            entry = next(
                                (e for e in self.disk_entries if e.file_name.lower() == fname),
                                None,
                            )
                            if entry:
                                self._delete_disk_entry(entry)
                        return True
        return super().eventFilter(watched, event)

    def _trigger_install(self, archive_path: str, suggested_name: str = ""):
        self.install_requested_signal.emit(archive_path, suggested_name)
        if self._install_callback:
            try:
                self._install_callback(archive_path, suggested_name)
            except Exception as e:
                logger.error(f"Install failed for {archive_path}: {e}")
            finally:
                QTimer.singleShot(200, self.refresh_from_disk)

    def _action_pause_resume(self, task_id: str):
        task = self.tasks.get(task_id)
        if not task:
            return
        if task.status in ("Paused", "Failed", "Expired"):
            task.resume()
        elif task.status in ("Downloading", "Fetching Info", "Queued") or "Resuming" in task.status:
            task.pause()
        self._on_status(task_id, task.status, task.status_detail)

    def _remove_task_row(self, task_id: str):
        task = self.tasks.pop(task_id, None)
        if task:
            task.cancel(remove_partial_files=True)
        self._rebuild_table()

    @pyqtSlot(int, int)
    def _on_row_double_clicked(self, row: int, _col: int):
        item = self.table.item(row, COL_NAME)
        if not item:
            return
        row_key = str(item.data(ROLE_ROW_KEY) or "")
        kind = str(item.data(ROLE_KIND) or "")
        if kind == "task":
            tid = row_key.split(":", 1)[1]
            task = self.tasks.get(tid)
            if not task:
                return
            if task.status == "Completed":
                self._trigger_install(str(self.downloads_dir / task.disk_file_name), task.mod_name)
            elif task.status in ("Paused", "Failed", "Expired"):
                task.resume()
        else:
            fname = row_key.split(":", 1)[1]
            for entry in self.disk_entries:
                if entry.file_name.lower() == fname:
                    if not entry.is_unfinished_native:
                        self._trigger_install(str(entry.archive_path), entry.mod_name)
                    else:
                        self._reveal_file(str(entry.archive_path))
                    break

    @pyqtSlot(QPoint)
    def _on_context_menu(self, pos: QPoint):
        menu = QMenu(self)
        idx = self.table.indexAt(pos)
        if idx.isValid():
            row = idx.row()
            item = self.table.item(row, COL_NAME)
            if item:
                row_key = str(item.data(ROLE_ROW_KEY) or "")
                kind = str(item.data(ROLE_KIND) or "")

                if kind == "task":
                    tid = row_key.split(":", 1)[1]
                    task = self.tasks.get(tid)
                    if task:
                        if task.status in ("Downloading", "Fetching Info", "Queued") or "Resuming" in task.status:
                            act_pause = QAction("Pause Download", menu)
                            act_pause.triggered.connect(lambda: self._action_pause_resume(tid))
                            menu.addAction(act_pause)
                        elif task.status in ("Paused", "Failed", "Expired"):
                            act_res = QAction("Resume Download", menu)
                            act_res.triggered.connect(lambda: self._action_pause_resume(tid))
                            menu.addAction(act_res)

                        if task.status != "Completed":
                            act_cancel = QAction("Cancel & Delete Partial File", menu)
                            act_cancel.triggered.connect(lambda: self._confirm_cancel_task(tid))
                            menu.addAction(act_cancel)

                        if task.mod_id > 0:
                            menu.addSeparator()
                            act_nexus = QAction("Visit Mod Page on Nexus", menu)
                            act_nexus.triggered.connect(
                                lambda: self._open_nexus_page(task.game, task.mod_id)
                            )
                            menu.addAction(act_nexus)
                        elif getattr(task, "custom_url", ""):
                            menu.addSeparator()
                            c_url = task.custom_url
                            lbl = "Visit Mod Page on DwemerMods" if "dwemermods.com" in c_url.lower() else "Visit Mod Webpage"
                            act_web = QAction(lbl, menu)
                            act_web.triggered.connect(lambda u=c_url: webbrowser.open(u))
                            menu.addAction(act_web)

                        ppath = task.part_path()
                        if ppath and ppath.exists():
                            act_rev = QAction("Reveal Partial File in Explorer", menu)
                            act_rev.triggered.connect(lambda: self._reveal_file(str(ppath)))
                            menu.addAction(act_rev)

                else:
                    fname = row_key.split(":", 1)[1]
                    entry = next((e for e in self.disk_entries if e.file_name.lower() == fname), None)
                    if entry:
                        if not entry.is_unfinished_native:
                            inst_label = "Reinstall Mod..." if entry.status == "Installed" else "Install Mod..."
                            act_inst = QAction(inst_label, menu)
                            act_inst.triggered.connect(
                                lambda: self._trigger_install(str(entry.archive_path), entry.mod_name)
                            )
                            menu.addAction(act_inst)

                        if entry.mod_id > 0:
                            act_nexus = QAction("Visit Mod Page on Nexus", menu)
                            act_nexus.triggered.connect(
                                lambda: self._open_nexus_page(entry.game_name or "skyrimspecialedition", entry.mod_id)
                            )
                            menu.addAction(act_nexus)
                        else:
                            c_url = entry.url.strip('"') if entry.url else ""
                            is_dwemer = "dwemermods.com" in c_url.lower() or entry.repository.lower() == "dwemermods"
                            if c_url and not c_url.startswith("https://supporter-files.nexus-cdn.com"):
                                lbl = "Visit Mod Page on DwemerMods" if is_dwemer else "Visit Mod Webpage"
                                act_web = QAction(lbl, menu)
                                act_web.triggered.connect(lambda u=c_url: webbrowser.open(u))
                                menu.addAction(act_web)

                            act_dwemer_query = (
                                QAction("Re-query / Link on DwemerMods", menu)
                                if is_dwemer
                                else QAction("Find & Link on DwemerMods...", menu)
                            )
                            act_dwemer_query.triggered.connect(lambda _, e=entry: self._query_and_link_dwemermods(e))
                            menu.addAction(act_dwemer_query)

                        menu.addSeparator()
                        act_open = QAction("Open Archive", menu)
                        act_open.triggered.connect(lambda: self._open_file(str(entry.archive_path)))
                        menu.addAction(act_open)

                        if entry.meta_path.exists():
                            act_meta = QAction("Open .meta File", menu)
                            act_meta.triggered.connect(lambda: self._open_file(str(entry.meta_path)))
                            menu.addAction(act_meta)

                        act_rev = QAction("Reveal in Explorer", menu)
                        act_rev.triggered.connect(lambda: self._reveal_file(str(entry.archive_path)))
                        menu.addAction(act_rev)

                        menu.addSeparator()
                        hide_label = "Unhide in List" if entry.removed else "Hide from List"
                        act_hide = QAction(hide_label, menu)
                        act_hide.triggered.connect(lambda: self._toggle_hidden_entry(entry))
                        menu.addAction(act_hide)

                        act_del = QAction("Delete Archive from Disk...", menu)
                        act_del.triggered.connect(lambda: self._delete_disk_entry(entry))
                        menu.addAction(act_del)

        has_active = any(
            t.status in ("Downloading", "Fetching Info", "Queued") or "Resuming" in t.status
            for t in self.tasks.values()
        )
        has_paused = any(
            t.is_paused or t.status in ("Paused", "Failed", "Expired")
            for t in self.tasks.values()
        )
        if has_active or has_paused:
            if not menu.isEmpty():
                menu.addSeparator()
            if has_active:
                act_pa = QAction("Pause All Active", menu)
                act_pa.triggered.connect(self._pause_all)
                menu.addAction(act_pa)
            if has_paused:
                act_ra = QAction("Resume All Paused", menu)
                act_ra.triggered.connect(self._resume_all)
                menu.addAction(act_ra)

        if not menu.isEmpty():
            menu.exec(self.table.viewport().mapToGlobal(pos))

    def _confirm_cancel_task(self, task_id: str):
        task = self.tasks.get(task_id)
        if not task:
            return
        reply = QMessageBox.question(
            self,
            "Cancel Download",
            f"Cancel download and delete partial data for:\n{task.display_title()}?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply == QMessageBox.StandardButton.Yes:
            self._remove_task_row(task_id)

    def _toggle_hidden_entry(self, entry: DiskDownloadEntry):
        new_val = "false" if entry.removed else "true"
        set_mo2_meta_flag(entry.meta_path, "removed", new_val)
        self.refresh_from_disk()

    def _delete_disk_entry(self, entry: DiskDownloadEntry):
        reply = QMessageBox.question(
            self,
            "Delete Download",
            f"Permanently delete downloaded archive and .meta file?\n\n{entry.archive_path.name}",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        try:
            if entry.archive_path.exists():
                entry.archive_path.unlink()
            if entry.meta_path.exists():
                entry.meta_path.unlink()
        except Exception as e:
            QMessageBox.warning(self, "Delete Error", f"Failed to delete file: {e}")
        self.refresh_from_disk()

    def _open_nexus_page(self, game: str, mod_id: int):
        ngame = get_game_nexus_name(game or "skyrimspecialedition")
        webbrowser.open(f"https://www.nexusmods.com/{ngame}/mods/{mod_id}")

    def _query_and_link_dwemermods(self, entry: DiskDownloadEntry):
        def _worker():
            try:
                title, page_url, mid = CustomDownloadManagerPlugin._resolve_dwemermods_metadata(
                    entry.mod_name or entry.file_name
                )
                if not page_url:
                    return
                # Update .meta file
                set_mo2_meta_flag(entry.meta_path, "url", f'"{page_url}"')
                set_mo2_meta_flag(entry.meta_path, "repository", "DwemerMods")
                set_mo2_meta_flag(entry.meta_path, "category", "0")
                set_mo2_meta_flag(entry.meta_path, "fileCategory", "0")
                if title and title != entry.file_name:
                    set_mo2_meta_flag(entry.meta_path, "modName", title)

                # Check if installed mod exists and update meta.ini
                mods_dir = self.downloads_dir.parent / "mods"
                if mods_dir.is_dir():
                    for mdir in mods_dir.iterdir():
                        if mdir.is_dir():
                            m_ini = mdir / "meta.ini"
                            if m_ini.is_file():
                                txt = m_ini.read_text(encoding="utf-8", errors="ignore")
                                if (
                                    f"installationFile={entry.file_name}" in txt
                                    or mdir.name.lower() == entry.mod_name.lower()
                                    or mdir.name.lower() == (title or "").lower()
                                ):
                                    lines = txt.splitlines()
                                    nlines = []
                                    has_u = False
                                    has_c = False
                                    for ln in lines:
                                        sln = ln.strip()
                                        if sln.startswith("modid="):
                                            nlines.append("modid=0")
                                        elif sln.startswith("url="):
                                            has_u = True
                                            nlines.append(f"url={page_url}")
                                        elif sln.startswith("hasCustomURL="):
                                            has_c = True
                                            nlines.append("hasCustomURL=true")
                                        elif sln.startswith("repository="):
                                            nlines.append("repository=DwemerMods")
                                        else:
                                            nlines.append(ln)
                                    if not has_u:
                                        nlines.append(f"url={page_url}")
                                    if not has_c:
                                        nlines.append("hasCustomURL=true")
                                    m_ini.write_text("\n".join(nlines) + "\n", encoding="utf-8")
                                    logger.info(f"Updated meta.ini for {mdir.name} with DwemerMods link: {page_url}")

                logger.info(f"DwemerMods link resolved for {entry.file_name}: {page_url} ({title})")
                QMetaObject.invokeMethod(
                    self,
                    "refresh_from_disk",
                    Qt.ConnectionType.QueuedConnection,
                )
            except Exception as e:
                logger.error(f"Error querying DwemerMods metadata for {entry.file_name}: {e}")

        threading.Thread(target=_worker, daemon=True).start()

    def _open_file(self, path_str: str):
        try:
            os.startfile(path_str)
        except Exception as e:
            logger.debug(f"Could not open file {path_str}: {e}")

    def _reveal_file(self, path_str: str):
        try:
            import subprocess

            subprocess.Popen(["explorer", "/select,", os.path.normpath(path_str)])
        except Exception:
            self._open_downloads_folder()

    def _open_downloads_folder(self):
        if self.downloads_dir.exists():
            os.startfile(str(self.downloads_dir))

    def _open_settings_dialog(self):
        dlg = DownloaderSettingsDialog(self, modl_callback=self._modl_callback)
        dlg.exec()

    def dragEnterEvent(self, event: QDragEnterEvent):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dragMoveEvent(self, event: QDragMoveEvent):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragMoveEvent(event)

    def dropEvent(self, event: QDropEvent):
        if event.mimeData().hasUrls():
            urls = event.mimeData().urls()
            paths = [Path(u.toLocalFile()) for u in urls if u.isLocalFile()]
            file_paths = [str(p) for p in paths if p.is_file()]
            if file_paths:
                self._handle_dropped_files(file_paths)
            event.acceptProposedAction()
        else:
            super().dropEvent(event)

    def _handle_dropped_files(self, file_paths: List[str]):
        if not file_paths:
            return

        try:
            downloads_dir_resolved = self.downloads_dir.resolve()
        except Exception:
            downloads_dir_resolved = self.downloads_dir

        external_files: List[Path] = []
        for fp in file_paths:
            p = Path(fp)
            try:
                if p.resolve().parent == downloads_dir_resolved:
                    continue
            except Exception:
                pass
            external_files.append(p)

        if not external_files:
            return

        warn_dup = get_setting_bool("warn_duplicate_download", False)
        to_import: List[Tuple[Path, Path]] = []

        for src_path in external_files:
            target_path = self.downloads_dir / src_path.name
            if target_path.exists():
                if warn_dup:
                    msg = QMessageBox(self)
                    msg.setObjectName("downloader_plus_duplicate_prompt")
                    msg.setWindowTitle("Downloader+ : Duplicate File")
                    msg.setIcon(QMessageBox.Icon.Question)
                    msg.setText(
                        f"A file with the name:\n\n<b>{html.escape(src_path.name)}</b>\n\n"
                        f"already exists in your downloads folder.<br><br>"
                        f"Do you want to import another copy?"
                    )
                    btn_copy = msg.addButton("Import Copy", QMessageBox.ButtonRole.YesRole)
                    btn_cancel = msg.addButton("Cancel", QMessageBox.ButtonRole.NoRole)
                    msg.setDefaultButton(btn_cancel)
                    msg.exec()
                    if msg.clickedButton() != btn_copy:
                        continue

                # Auto-rename duplicate (1), (2), etc.
                base_stem = src_path.stem
                ext = src_path.suffix
                counter = 1
                while (
                    (self.downloads_dir / f"{base_stem} ({counter}){ext}").exists()
                    or (self.downloads_dir / f"{base_stem} ({counter}){ext}.part").exists()
                ):
                    counter += 1
                target_path = self.downloads_dir / f"{base_stem} ({counter}){ext}"

            to_import.append((src_path, target_path))

        if not to_import:
            return

        def _copy_worker():
            imported_count = 0
            for src, dst in to_import:
                try:
                    shutil.copy2(str(src), str(dst))
                    src_meta = src.with_name(src.name + ".meta")
                    dst_meta = dst.with_name(dst.name + ".meta")
                    if src_meta.is_file():
                        try:
                            shutil.copy2(str(src_meta), str(dst_meta))
                        except Exception:
                            pass
                    else:
                        write_mo2_meta_file(
                            meta_path=dst_meta,
                            game_name=self._mo2_game_short_name or "SkyrimSE",
                            mod_id=0,
                            file_id=0,
                            url="",
                            file_display_name=dst.name,
                            file_desc="",
                            mod_name=dst.stem,
                            version="1.0",
                            category_id=0,
                            file_category=0,
                            repository="Direct",
                        )
                    imported_count += 1
                except Exception as e:
                    logger.error(f"Failed to copy dropped file {src} -> {dst}: {e}")

            self.files_imported_signal.emit(imported_count)

        threading.Thread(target=_copy_worker, daemon=True).start()

    def _on_files_imported(self, count: int):
        if count > 0:
            self.refresh_from_disk()
            logger.info(f"Successfully imported {count} dropped archive(s) into downloads directory.")
            if self.window():
                sb = self.window().statusBar()
                if sb:
                    sb.showMessage(f"[Downloader+] Imported {count} mod archive(s) into downloads.", 5000)

    def _pause_all(self):
        for t in list(self.tasks.values()):
            if t.status in ("Downloading", "Fetching Info", "Queued") or "Resuming" in t.status:
                t.pause()
        self._rebuild_table()

    def _resume_all(self):
        for t in list(self.tasks.values()):
            if t.is_paused or t.status in ("Paused", "Failed", "Expired"):
                t.resume()
        self._rebuild_table()

    def _update_name_toggle_button(self):
        self.btn_toggle_name.setIcon(_make_name_mode_icon(self.name_mode))
        if self.name_mode == "file":
            self.btn_toggle_name.setToolTip(
                "Display Mode: File Name (Specific)\nClick to toggle to Mod Name"
            )
        else:
            self.btn_toggle_name.setToolTip(
                "Display Mode: Mod Name (Nexus Title)\nClick to toggle to File Name"
            )

    def _toggle_name_display_mode(self):
        self.name_mode = "file" if self.name_mode == "mod" else "mod"
        set_setting_str("name_display_mode", self.name_mode)
        self._update_name_toggle_button()
        self._refresh_all_display_names()

    def _refresh_all_display_names(self):
        for task in self.tasks.values():
            row = self._find_row_by_key(f"task:{task.task_id}")
            if row >= 0:
                item_name = self.table.item(row, COL_NAME)
                if item_name:
                    title = task.display_title(self.name_mode)
                    item_name.setText(title)
                    item_name.setData(ROLE_SORT_KEY, title.lower())
                    item_name.setToolTip(self._build_task_tooltip(task))

        for entry in self.disk_entries:
            entry.display_name = format_display_title(
                mod_name=entry.mod_name,
                nexus_file_name=entry.nexus_file_name,
                disk_file_name=entry.file_name,
                version=entry.version,
                mode=self.name_mode,
            )
            row = self._find_row_by_key(f"disk:{entry.file_name.lower()}")
            if row >= 0:
                item_name = self.table.item(row, COL_NAME)
                if item_name:
                    item_name.setText(entry.display_name)
                    item_name.setData(ROLE_SORT_KEY, entry.display_name.lower())
                    item_name.setToolTip(self._build_disk_tooltip(entry))

        self._apply_filters()
        hdr = self.table.horizontalHeader()
        if hdr.sortIndicatorSection() == COL_NAME:
            self.table.sortItems(COL_NAME, hdr.sortIndicatorOrder())


# ==============================================================================
# 6. MO2 Plugin Integration
# ==============================================================================

class CustomDownloadManagerPlugin(mobase.IPlugin):
    def __init__(self):
        super().__init__()
        self._organizer: Optional[mobase.IOrganizer] = None
        self._window: Optional[QMainWindow] = None

        local_app_data = os.environ.get("LOCALAPPDATA") or QStandardPaths.writableLocation(
            QStandardPaths.StandardLocation.GenericDataLocation
        )
        mo_data_dir = Path(local_app_data) / "ModOrganizer" if local_app_data else None
        self._nxm_handler_ini: Optional[Path] = (
            mo_data_dir / "nxmhandler.ini" if mo_data_dir else None
        )
        self._nxm_log_path: Optional[Path] = (
            mo_data_dir / "nxmhandler.log" if mo_data_dir else None
        )
        self._nxm_log_pos: int = 0
        if self._nxm_log_path and self._nxm_log_path.exists():
            try:
                self._nxm_log_pos = self._nxm_log_path.stat().st_size
            except Exception:
                self._nxm_log_pos = 0

        self._relay_exe: Path = _PLUGIN_DIR / "nxm_relay.exe"
        self._ipc_file: Path = _PLUGIN_DIR / ".nxm_ipc.txt"
        self._ipc_server: Optional[QTcpServer] = None
        self._ipc_token: str = ""
        self._ipc_sockets: List[QTcpSocket] = []
        self._relay_active: bool = False
        self._plugin_enabled: bool = True
        self._shutting_down: bool = False
        self._pending_log_urls: Dict[str, float] = {}

        self._api_client: Optional[NexusApiClient] = None
        self._ui_widget: Optional[CustomDownloaderWidget] = None
        self._download_view: Optional[QAbstractItemView] = None
        self._tab_widget: Optional[QTabWidget] = None
        self._watchdog_timer: Optional[QTimer] = None
        self._seen_urls: Set[str] = set()
        self._intercepted_mod_files: Dict[Tuple[int, int], float] = {}
        self._recent_intercept_until: float = 0.0
        self._last_cancel_attempt_time: float = 0.0
        self._canceled_native_sigs: Dict[Tuple[int, str], float] = {}

    def tr(self, text: str) -> str:
        return QCoreApplication.translate("CustomDownloadManagerPlugin", text)

    def name(self) -> str:
        return "Custom Resilient Downloader"

    def author(self) -> str:
        return "GATMEON"

    def description(self) -> str:
        return self.tr(
            "Ultra-resilient HTTP/1.1 download manager for Nexus Mods with pre-MO2 NXM interception, auto-resume, full metadata indexing, and history sync."
        )

    def version(self) -> mobase.VersionInfo:
        return mobase.VersionInfo(2, 2, 0)

    def settings(self) -> list[mobase.PluginSetting]:
        return [
            mobase.PluginSetting("enabled", self.tr("Enable custom resilient downloader"), True),
            mobase.PluginSetting("auto_intercept", self.tr("Auto-intercept incoming Nexus downloads"), True),
        ]

    def _setting(self, key: str, default=None):
        if not self._organizer:
            return default
        try:
            val = self._organizer.pluginSetting(self.name(), key)
            if val is not None:
                return val
        except Exception:
            pass
        return default

    def _is_interception_active(self) -> bool:
        if self._shutting_down or not self._plugin_enabled:
            return False
        if self._organizer and hasattr(self._organizer, "isPluginEnabled"):
            try:
                if not self._organizer.isPluginEnabled(self.name()):
                    return False
            except Exception:
                pass
        return bool(self._setting("enabled", True)) and bool(self._setting("auto_intercept", True))

    def init(self, organizer: mobase.IOrganizer) -> bool:
        self._organizer = organizer
        logger.info("init() called on CustomDownloadManagerPlugin (v2.2).")

        if self._nxm_log_path and self._nxm_log_path.exists():
            try:
                self._nxm_log_pos = self._nxm_log_path.stat().st_size
            except Exception:
                self._nxm_log_pos = 0

        auth_type, token = get_nexus_credentials()
        self._api_client = NexusApiClient(auth_type, token)

        organizer.onUserInterfaceInitialized(self._on_ui_initialized)
        try:
            organizer.modList().onModInstalled(self._on_mod_installed)
        except Exception as e:
            logger.debug(f"Could not connect modList.onModInstalled: {e}")

        try:
            organizer.onPluginSettingChanged(self._on_plugin_setting_changed)
        except Exception as e:
            logger.debug(f"Could not connect onPluginSettingChanged: {e}")

        try:
            organizer.onPluginDisabled(self.name(), self._on_plugin_disabled)
            organizer.onPluginEnabled(self.name(), self._on_plugin_enabled)
        except Exception as e:
            logger.debug(f"Could not connect onPluginDisabled/Enabled: {e}")

        app = QCoreApplication.instance()
        if app:
            try:
                app.aboutToQuit.connect(self._on_app_about_to_quit)
            except Exception:
                pass
        return True

    def _on_plugin_setting_changed(self, plugin_name: str, _key: str, _old_val, _new_val):
        if plugin_name == self.name():
            self._sync_interception_state()

    def _on_plugin_disabled(self, *args):
        if args and hasattr(args[0], "name") and args[0].name() != self.name():
            return
        self._plugin_enabled = False
        self._sync_interception_state()

    def _on_plugin_enabled(self, *args):
        if args and hasattr(args[0], "name") and args[0].name() != self.name():
            return
        self._plugin_enabled = True
        self._sync_interception_state()

    def _on_app_about_to_quit(self):
        self._shutting_down = True
        self._relay_active = False
        self._stop_ipc_server()
        self._ensure_nxm_relay_handler(False)
        self._sync_modl_interception(False)

    def _on_mod_installed(self, _mod):
        """Syncs Downloader+ status (Downloaded -> Installed) and fixes DwemerMods custom metadata."""
        if self._ui_widget:
            QMetaObject.invokeMethod(
                self._ui_widget,
                "_schedule_disk_refresh",
                Qt.ConnectionType.QueuedConnection,
            )
        try:
            self._fix_installed_mod_metadata(_mod)
        except Exception as e:
            logger.debug(f"Error checking/fixing installed mod metadata: {e}")

    def _fix_installed_mod_metadata(self, mod):
        if not mod:
            return
        mod_name = str(mod.name() if hasattr(mod, "name") else mod)
        inst_file = ""
        if hasattr(mod, "installationFile"):
            try:
                inst_file = str(mod.installationFile() or "")
            except Exception:
                inst_file = ""

        downloads_dir = (
            Path(self._organizer.downloadsPath())
            if self._organizer
            else Path("downloads")
        )
        meta_file = None
        if inst_file:
            cand = downloads_dir / f"{Path(inst_file).name}.meta"
            if cand.is_file():
                meta_file = cand

        if not meta_file and self._ui_widget:
            for entry in getattr(self._ui_widget, "disk_entries", []):
                if entry.mod_name.lower() == mod_name.lower() or entry.file_name.lower().startswith(mod_name.lower()):
                    if entry.meta_path and entry.meta_path.is_file():
                        meta_file = entry.meta_path
                        break

        if not meta_file or not meta_file.is_file():
            return

        meta_data = parse_mo2_meta_file(meta_file)
        repo = str(meta_data.get("repository", "")).strip()
        custom_url = str(meta_data.get("url", "")).strip().strip('"')

        if repo.lower() == "dwemermods" or "dwemermods.com" in custom_url.lower():
            mod_dir = None
            if hasattr(mod, "absolutePath"):
                try:
                    mod_dir = Path(str(mod.absolutePath()))
                except Exception:
                    mod_dir = None
            if not mod_dir or not mod_dir.is_dir():
                mods_dir = (
                    Path(self._organizer.modsPath())
                    if self._organizer
                    else Path("mods")
                )
                mod_dir = mods_dir / mod_name

            meta_ini_path = mod_dir / "meta.ini"
            if meta_ini_path.is_file():
                content = meta_ini_path.read_text(encoding="utf-8", errors="ignore")
                lines = content.splitlines()
                new_lines = []
                has_url_line = False
                has_custom_url_flag = False

                for line in lines:
                    stripped = line.strip()
                    if stripped.startswith("modid="):
                        new_lines.append("modid=0")
                    elif stripped.startswith("url="):
                        has_url_line = True
                        new_lines.append(f"url={custom_url}")
                    elif stripped.startswith("hasCustomURL="):
                        has_custom_url_flag = True
                        new_lines.append("hasCustomURL=true")
                    elif stripped.startswith("repository="):
                        new_lines.append("repository=DwemerMods")
                    else:
                        new_lines.append(line)

                if not has_url_line:
                    new_lines.append(f"url={custom_url}")
                if not has_custom_url_flag:
                    new_lines.append("hasCustomURL=true")

                meta_ini_path.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
                logger.info(
                    f"Updated meta.ini for installed DwemerMod '{mod_name}': url={custom_url}, modid=0, hasCustomURL=true"
                )

    def _managed_game_short_name(self) -> str:
        try:
            if self._organizer and self._organizer.managedGame():
                return str(self._organizer.managedGame().gameShortName() or "")
        except Exception:
            pass
        return ""

    def _on_ui_initialized(self, window: QMainWindow):
        logger.info(f"_on_ui_initialized called with window: {window}")
        self._window = window

        try:
            self._download_view = window.findChild(QAbstractItemView, "downloadView")
            if self._download_view and self._download_view.model():
                model = self._download_view.model()
                try:
                    model.rowsInserted.connect(self._on_native_model_changed)
                    model.modelReset.connect(self._on_native_model_changed)
                    logger.info("Connected native downloadView rowsInserted & modelReset signals.")
                except Exception as e:
                    logger.debug(f"Could not connect downloadView model signals: {e}")
        except Exception as e:
            logger.debug(f"Could not find downloadView: {e}")

        downloads_dir = (
            Path(self._organizer.downloadsPath()) if self._organizer else Path("downloads")
        )
        self._ui_widget = CustomDownloaderWidget(
            parent=window,
            downloads_dir=downloads_dir,
            api_client=self._api_client,
            install_callback=self._install_mod_archive,
            mo2_game_short_name=self._managed_game_short_name(),
            modl_callback=self._sync_modl_interception,
        )
        self._ui_widget.task_completed_signal.connect(self._on_custom_download_completed)

        try:
            self._tab_widget = window.findChild(QTabWidget, "tabWidget")
            if self._tab_widget:
                self._tab_widget.addTab(self._ui_widget, "Downloader+")
                self._tab_widget.currentChanged.connect(self._on_tab_changed)
                logger.info("Successfully added 'Downloader+' tab to MO2 main interface!")
        except Exception as e:
            logger.error(f"Failed to add UI tab to tabWidget: {e}")

        self._watchdog_timer = QTimer(window)
        self._watchdog_timer.setInterval(300)
        self._watchdog_timer.timeout.connect(self._watchdog_tick)
        self._watchdog_timer.start()
        logger.info("Watchdog timer started (300ms interval).")

        self._sync_interception_state()
        QTimer.singleShot(2500, self._sync_interception_state)

    # --------------------------------------------------------------------------
    # Pre-MO2 NXM Relay IPC & Handler Registration (v2.2)
    # --------------------------------------------------------------------------

    def _resolve_mo2_exe(self) -> str:
        try:
            app_exe = QCoreApplication.applicationFilePath()
            if app_exe:
                p = Path(app_exe)
                if p.is_file() and p.name.lower().startswith("modorganizer"):
                    return str(p)
        except Exception:
            pass
        candidate = _PLUGIN_DIR.parent.parent / "ModOrganizer.exe"
        if candidate.is_file():
            return str(candidate)
        return ""

    def _sync_interception_state(self):
        if self._is_interception_active():
            srv_ok = self._start_ipc_server()
            if srv_ok:
                ini_ok = self._ensure_nxm_relay_handler(True)
                self._relay_active = bool(srv_ok and ini_ok)
                if get_setting_bool("intercept_modl_downloads", False):
                    self._sync_modl_interception(True)
                else:
                    self._sync_modl_interception(False)
            else:
                self._relay_active = False
                self._ensure_nxm_relay_handler(False)
                self._sync_modl_interception(False)
        else:
            self._relay_active = False
            self._stop_ipc_server()
            self._ensure_nxm_relay_handler(False)
            self._sync_modl_interception(False)

    def _sync_modl_interception(self, enable: bool) -> bool:
        """Configures or restores HKCU\Software\Classes\modl for DwemerMods/MODL interception."""
        reg_path = r"Software\Classes\modl\shell\open\command"
        proto_path = r"Software\Classes\modl"

        try:
            if enable:
                if not self._relay_exe.is_file():
                    logger.warn(f"Cannot enable MODL interception: relay executable not found: {self._relay_exe}")
                    return False

                # 1. Read existing handler to backup if it's not our relay
                try:
                    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, reg_path, 0, winreg.KEY_READ) as k:
                        val, _ = winreg.QueryValueEx(k, "")
                        if val and "nxm_relay.exe" not in val.lower():
                            set_setting_str("original_modl_handler", val)
                            logger.info(f"Saved original MODL handler command: {val}")
                except Exception:
                    pass

                # If no original handler saved, check for modlhandler.exe in MO2 root
                if not get_setting_str("original_modl_handler", ""):
                    modl_cand = _PLUGIN_DIR.parent.parent / "modlhandler.exe"
                    if modl_cand.is_file():
                        set_setting_str("original_modl_handler", f'"{modl_cand}" "%1"')

                # 2. Ensure URL Protocol header exists
                try:
                    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, proto_path) as k:
                        winreg.SetValueEx(k, "", 0, winreg.REG_SZ, "URL:MODL Protocol")
                        winreg.SetValueEx(k, "URL Protocol", 0, winreg.REG_SZ, "")
                except Exception as e:
                    logger.warn(f"Could not write modl protocol header: {e}")

                # 3. Set command to nxm_relay.exe
                relay_cmd = f'"{self._relay_exe}" "%1"'
                with winreg.CreateKey(winreg.HKEY_CURRENT_USER, reg_path) as k:
                    winreg.SetValueEx(k, "", 0, winreg.REG_SZ, relay_cmd)

                logger.info(f"MODL protocol interception enabled -> {relay_cmd}")
                return True
            else:
                # Restore original handler or modlhandler.exe
                orig = get_setting_str("original_modl_handler", "").strip()
                if not orig:
                    modl_cand = _PLUGIN_DIR.parent.parent / "modlhandler.exe"
                    if modl_cand.is_file():
                        orig = f'"{modl_cand}" "%1"'

                if orig:
                    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, reg_path) as k:
                        winreg.SetValueEx(k, "", 0, winreg.REG_SZ, orig)
                    logger.info(f"MODL protocol interception disabled -> restored to: {orig}")
                else:
                    try:
                        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, reg_path, 0, winreg.KEY_READ | winreg.KEY_WRITE) as k:
                            val, _ = winreg.QueryValueEx(k, "")
                            if "nxm_relay.exe" in val.lower():
                                winreg.DeleteValue(k, "")
                                logger.info("MODL protocol interception disabled (cleared command).")
                    except Exception:
                        pass
                return True
        except Exception as e:
            logger.error(f"Failed to synchronize MODL registry setting (enable={enable}): {e}")
            return False

    def _write_ipc_file(self, port: int):
        mo2_exe = self._resolve_mo2_exe()
        lines = [
            f"port={port}",
            f"pid={os.getpid()}",
            f"token={self._ipc_token}",
        ]
        if mo2_exe:
            lines.append(f"mo2={mo2_exe}")
        tmp_path = self._ipc_file.with_suffix(".txt.tmp")
        tmp_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        os.replace(str(tmp_path), str(self._ipc_file))

    def _start_ipc_server(self) -> bool:
        if self._ipc_server and self._ipc_server.isListening():
            return True
        if not self._relay_exe.is_file():
            logger.warn(f"Pre-MO2 relay executable not found: {self._relay_exe}")
            return False

        parent_obj = self._window if self._window else QCoreApplication.instance()
        server = QTcpServer(parent_obj)
        self._ipc_token = secrets.token_hex(16)
        if not server.listen(QHostAddress(QHostAddress.SpecialAddress.LocalHost), 0):
            logger.error(f"Failed to start Pre-MO2 NXM IPC server: {server.errorString()}")
            server.deleteLater()
            return False

        # CustomDownloadManagerPlugin is NOT a QObject, so slot must remain undecorated
        server.newConnection.connect(self._on_ipc_new_connection)
        self._ipc_server = server
        port = server.serverPort()
        try:
            self._write_ipc_file(port)
        except Exception as e:
            logger.error(f"Failed writing IPC descriptor {self._ipc_file}: {e}")
            self._stop_ipc_server()
            return False

        logger.info(f"Pre-MO2 NXM IPC server listening on 127.0.0.1:{port}.")
        return True

    def _stop_ipc_server(self):
        for sock in list(self._ipc_sockets):
            try:
                sock.close()
                sock.deleteLater()
            except Exception:
                pass
        self._ipc_sockets.clear()

        if self._ipc_server:
            try:
                self._ipc_server.close()
                self._ipc_server.deleteLater()
            except Exception:
                pass
            self._ipc_server = None

        self._ipc_token = ""
        for p in (self._ipc_file, self._ipc_file.with_suffix(".txt.tmp")):
            if p.exists():
                try:
                    p.unlink()
                except Exception:
                    pass

    def _on_ipc_new_connection(self):
        if not self._ipc_server:
            return
        while self._ipc_server.hasPendingConnections():
            sock = self._ipc_server.nextPendingConnection()
            if not sock:
                continue
            sock.setProperty("rx_buf", b"")
            self._ipc_sockets.append(sock)
            sock.readyRead.connect(lambda s=sock: self._on_ipc_ready_read(s))
            sock.disconnected.connect(lambda s=sock: self._on_ipc_disconnected(s))
            if sock.bytesAvailable() > 0:
                self._on_ipc_ready_read(sock)

    def _on_ipc_disconnected(self, sock: QTcpSocket):
        if sock in self._ipc_sockets:
            self._ipc_sockets.remove(sock)
        try:
            sock.deleteLater()
        except Exception:
            pass

    def _send_ipc_reply(self, sock: QTcpSocket, msg: str):
        try:
            sock.write((msg + "\n").encode("utf-8"))
            sock.flush()
            sock.disconnectFromHost()
        except Exception:
            pass

    def _on_ipc_ready_read(self, sock: QTcpSocket):
        if sock not in self._ipc_sockets:
            return
        buf = bytes(sock.property("rx_buf") or b"") + bytes(sock.readAll())
        if len(buf) > 16384:
            logger.warn("Oversized IPC NXM payload rejected.")
            self._send_ipc_reply(sock, "ERR")
            return
        if b"\n" not in buf:
            sock.setProperty("rx_buf", buf)
            return

        line_bytes, _ = buf.split(b"\n", 1)
        sock.setProperty("rx_buf", b"")
        line = line_bytes.decode("utf-8", errors="ignore").strip()
        if " " not in line:
            self._send_ipc_reply(sock, "ERR")
            return

        token, raw_url = line.split(" ", 1)
        raw_url = raw_url.strip()
        if not self._ipc_token or not hmac.compare_digest(token.strip(), self._ipc_token):
            logger.warn("Rejected Pre-MO2 IPC connection with invalid token.")
            self._send_ipc_reply(sock, "ERR")
            return

        # Check for MODL (DwemerMods / ModPub) link
        if raw_url.lower().startswith("modl://"):
            if not get_setting_bool("intercept_modl_downloads", False):
                logger.info(f"MODL interception disabled in settings; rejecting IPC link to invoke fallback: {raw_url}")
                self._send_ipc_reply(sock, "ERR")
                return
            if not self._is_interception_active():
                self._send_ipc_reply(sock, "ERR")
                return
            ok = self._process_modl_url(raw_url, source="ipc")
            self._send_ipc_reply(sock, "OK" if ok else "ERR")
            return

        if not _MOD_NXM_RE.match(raw_url):
            logger.warn(f"Rejected non-mod NXM IPC URL: {raw_url}")
            self._send_ipc_reply(sock, "ERR")
            return

        if not self._is_interception_active():
            self._send_ipc_reply(sock, "ERR")
            return

        ok = self._process_nxm_url(raw_url, source="ipc")
        self._send_ipc_reply(sock, "OK" if ok else "ERR")

    def _ensure_nxm_relay_handler(self, enable: bool) -> bool:
        ini = self._nxm_handler_ini
        if not ini or not ini.exists():
            return False
        if enable and not self._relay_exe.is_file():
            return False

        try:
            relay_str = str(self._relay_exe)
            relay_norm = os.path.normcase(relay_str)

            settings = QSettings(str(ini), QSettings.Format.IniFormat)
            count = settings.beginReadArray("handlers")
            rows: List[Tuple[str, str, str]] = []
            games_pool: List[str] = []
            for i in range(count):
                settings.setArrayIndex(i)
                raw_games = settings.value("games", "")
                if isinstance(raw_games, (list, tuple)):
                    g_str = ",".join(str(x).strip() for x in raw_games if str(x).strip())
                else:
                    g_str = str(raw_games or "").strip()
                exe = str(settings.value("executable", "") or "").strip()
                args = str(settings.value("arguments", "") or "").strip()
                if exe:
                    rows.append((g_str, exe, args))
                    for g in g_str.split(","):
                        g_clean = g.strip()
                        if g_clean and g_clean not in games_pool:
                            games_pool.append(g_clean)
            settings.endArray()

            relay_games = ",".join(games_pool) if games_pool else "skyrimse,skyrim"
            non_relay = [r for r in rows if os.path.normcase(r[1]) != relay_norm]

            if enable:
                already_top = (
                    bool(rows)
                    and os.path.normcase(rows[0][1]) == relay_norm
                    and rows[0][0] == relay_games
                    and rows[0][2] == ""
                    and len(non_relay) == len(rows) - 1
                )
                if already_top:
                    return True
                new_rows = [(relay_games, relay_str, "")] + non_relay
            else:
                if len(non_relay) == len(rows):
                    return True
                new_rows = non_relay

            settings.remove("handlers")
            settings.beginWriteArray("handlers", len(new_rows))
            for idx, (g_str, exe, args) in enumerate(new_rows):
                settings.setArrayIndex(idx)
                settings.setValue("games", g_str)
                settings.setValue("executable", exe)
                settings.setValue("arguments", args)
            settings.endArray()
            settings.sync()
            ok = settings.status() == QSettings.Status.NoError
            if ok:
                logger.info(
                    f"{'Registered' if enable else 'Removed'} nxm_relay.exe handler in nxmhandler.ini"
                )
            return ok
        except Exception as e:
            logger.error(f"Failed updating nxmhandler.ini: {e}")
            return False

    def _on_tab_changed(self, index: int):
        if self._tab_widget and self._ui_widget:
            if self._tab_widget.widget(index) is self._ui_widget:
                self._ui_widget.refresh_from_disk()

    def _find_installed_mod_for_archive(self, archive_path: str, mod_id: int = 0) -> str:
        """Finds the name of an already-installed mod matching the archive or Nexus mod_id (syncs rename)."""
        if not self._organizer:
            return ""

        archive_name = Path(archive_path).name
        mods_dir = Path(self._organizer.modsPath()) if hasattr(self._organizer, "modsPath") else Path("mods")
        if not mods_dir.is_dir():
            return ""

        candidate_by_id = ""

        try:
            mod_list = self._organizer.modList()
            all_mods = mod_list.allMods() if mod_list else [d.name for d in mods_dir.iterdir() if d.is_dir()]

            for m in all_mods:
                if m.endswith("_separator") or m.endswith(".bak"):
                    continue
                meta_ini = mods_dir / m / "meta.ini"
                if not meta_ini.is_file():
                    continue

                m_mod_id = 0
                m_inst_file = ""
                with open(meta_ini, "r", encoding="utf-8", errors="ignore") as f:
                    for line in f:
                        if line.startswith("installationFile="):
                            m_inst_file = line.strip().split("=", 1)[1]
                        elif line.startswith("modid="):
                            try:
                                m_mod_id = int(line.strip().split("=", 1)[1])
                            except ValueError:
                                pass

                # Priority 1: Exact installationFile match (user is reinstalling/updating same archive)
                if m_inst_file and m_inst_file.lower() == archive_name.lower():
                    return m

                # Priority 2: Mod ID match (user downloaded an update or different file for the same mod)
                if mod_id > 0 and m_mod_id == mod_id and not candidate_by_id:
                    candidate_by_id = m
        except Exception as e:
            logger.debug(f"Error resolving installed mod for archive: {e}")

        return candidate_by_id

    def _install_mod_archive(self, archive_path: str, suggested_name: str = "") -> bool:
        if not self._organizer:
            return False

        # 1. Read metadata from archive.meta if available
        meta_file = Path(str(archive_path) + ".meta")
        mod_id = 0
        if meta_file.is_file():
            meta_data = parse_mo2_meta_file(meta_file)
            mod_id = int(meta_data.get("modID", 0) or 0)
            if not suggested_name:
                suggested_name = meta_data.get("modName") or meta_data.get("name") or ""

        # 2. Check if a matching mod is already installed in MO2 (syncs user's custom rename!)
        installed_mod_name = self._find_installed_mod_for_archive(archive_path, mod_id)
        target_name = installed_mod_name or suggested_name or ""

        logger.info(f"Installing archive via MO2: {archive_path} (target name suggestion: '{target_name}')")
        try:
            if target_name:
                mod = self._organizer.installMod(archive_path, target_name)
            else:
                mod = self._organizer.installMod(archive_path)
            if mod is not None:
                self._notify(f"Installed mod from {Path(archive_path).name}")
                return True
        except Exception as e:
            logger.error(f"Error calling organizer.installMod: {e}")
        return False

    def _on_custom_download_completed(self, task_id: str):
        self._notify("Download completed and indexed.")
        self._trigger_native_downloads_refresh()

    def _trigger_native_downloads_refresh(self):
        if self._window:
            try:
                btn = self._window.findChild(QPushButton, "btnRefreshDownloads")
                if btn:
                    QTimer.singleShot(250, btn.click)
                    return
            except Exception:
                pass
        if self._download_view and self._download_view.model():
            try:
                self._download_view.model().layoutChanged.emit()
            except Exception:
                pass

    def _on_native_model_changed(self, *args):
        if not self._is_interception_active():
            return
        self._read_new_nxm_links()
        if self._intercepted_mod_files:
            QTimer.singleShot(0, self._cancel_intercepted_native_downloads)

    def _notify(self, message: str):
        logger.info(message)
        if self._window:
            status_bar = self._window.statusBar()
            if status_bar:
                status_bar.showMessage(f"[Downloader+] {message}", 6000)

    def _watchdog_tick(self):
        if not self._is_interception_active():
            return

        self._read_new_nxm_links()
        self._flush_pending_log_urls()
        if self._intercepted_mod_files:
            self._cancel_intercepted_native_downloads()
        if self._intercepted_mod_files or time.time() < self._recent_intercept_until:
            self._dismiss_native_mo_error_dialogs()

    def _dismiss_native_mo_error_dialogs(self):
        """Suppresses MO2 native modal/toast errors caused by bypassed Nexus downloads."""
        now = time.time()
        in_intercept_window = bool(
            self._intercepted_mod_files
            or now < self._recent_intercept_until
            or (now - self._last_cancel_attempt_time) < 15.0
        )

        try:
            for widget in QApplication.topLevelWidgets():
                if not widget.isVisible():
                    continue
                if (widget.objectName() or "").startswith("downloader_plus"):
                    continue
                if isinstance(widget, QMessageBox):
                    text = f"{widget.text() or ''} {widget.informativeText() or ''}".lower()
                    if "download again?" in text and in_intercept_window:
                        logger.info("Answering 'No' to duplicate native 'Download again?' prompt.")
                        btn_no = widget.button(QMessageBox.StandardButton.No)
                        if btn_no:
                            btn_no.click()
                        else:
                            widget.done(int(QMessageBox.StandardButton.No))
                    elif (
                        "already queued" in text
                        or "already a download queued" in text
                        or "already started" in text
                        or "already a download started" in text
                        or "failed to request file info from nexus" in text
                        or (
                            "request to nexus failed" in text
                            and any(k in text for k in ("connection closed", "timeout", "socket", "ssl", "host"))
                        )
                        or (
                            in_intercept_window
                            and (
                                "cancel: invalid download" in text
                                or "remove: invalid download" in text
                                or "pause: invalid download" in text
                                or "query: invalid download" in text
                            )
                        )
                    ):
                        logger.info(f"Auto-dismissing native MO2 dialog: '{text.strip()}'")
                        widget.done(int(QMessageBox.StandardButton.Ok))
                elif isinstance(widget, QDialog) and in_intercept_window:
                    lbls = widget.findChildren(QLabel)
                    if lbls:
                        text = " ".join(str(lbl.text() or "") for lbl in lbls).lower()
                        if (
                            "failed to request file info from nexus" in text
                            or ("connection closed" in text and "nexus" in text)
                            or "cancel: invalid download" in text
                        ):
                            logger.info(f"Hiding native MO2 toast: '{text.strip()}'")
                            widget.hide()
        except Exception:
            pass

    def _find_native_columns(self, model) -> Tuple[int, int]:
        """Resolves native DownloadList COL_STATUS (default 5) and COL_ID (default 3) dynamically."""
        col_status = 5 if model.columnCount() > 5 else 1
        col_id = 3 if model.columnCount() > 3 else -1
        for c in range(model.columnCount()):
            hdr = str(model.headerData(c, Qt.Orientation.Horizontal, Qt.ItemDataRole.DisplayRole) or "").strip().lower()
            if hdr == "status":
                col_status = c
            elif hdr == "nexus id":
                col_id = c
        return col_status, col_id

    def _cancel_intercepted_native_downloads(self):
        """Safely cancels active MO2 native downloads matching recently intercepted NXM items."""
        now = time.time()
        expired = [k for k, ts in self._intercepted_mod_files.items() if now - ts > 90.0]
        for k in expired:
            self._intercepted_mod_files.pop(k, None)

        stale_sigs = [k for k, ts in self._canceled_native_sigs.items() if now - ts > 6.0]
        for k in stale_sigs:
            self._canceled_native_sigs.pop(k, None)

        if not self._intercepted_mod_files or not self._download_view:
            return

        try:
            model = self._download_view.model()
            if not model:
                return

            has_proxy = hasattr(model, "mapToSource")
            source_model = model.sourceModel() if has_proxy and hasattr(model, "sourceModel") else model
            col_status, col_id = self._find_native_columns(source_model)

            owned_filenames = set()
            for t in (self._ui_widget.tasks.values() if self._ui_widget else ()):
                if t.disk_file_name and t.status not in ("Completed", "Cancelled"):
                    owned_filenames.add(t.disk_file_name.lower())

            for r in range(model.rowCount()):
                idx_name = model.index(r, 0)
                source_row = model.mapToSource(idx_name).row() if has_proxy else r
                if source_row < 0 or source_row >= source_model.rowCount():
                    continue

                src_name_idx = source_model.index(source_row, 0)
                src_status_idx = source_model.index(source_row, col_status)
                status = str(source_model.data(src_status_idx, Qt.ItemDataRole.DisplayRole) or "").strip()

                # In MO2's DownloadList, COL_STATUS is empty ONLY for STATE_DOWNLOADING,
                # or "Started" for STATE_STARTED. Never touch Pending/Downloaded/Error/Paused.
                if status not in ("", "Started"):
                    continue

                name = str(source_model.data(src_name_idx, Qt.ItemDataRole.DisplayRole) or "").strip()
                tooltip = str(source_model.data(src_name_idx, Qt.ItemDataRole.ToolTipRole) or "").strip()
                mod_id_cell = (
                    str(source_model.data(source_model.index(source_row, col_id), Qt.ItemDataRole.DisplayRole) or "").strip()
                    if col_id >= 0
                    else ""
                )

                hay = f"{name} {tooltip}".lower()
                matched = any(
                    mod_id_cell == str(mid)
                    or str(mid) in hay
                    or str(fid) in hay
                    for (mid, fid) in self._intercepted_mod_files
                )
                if not matched and owned_filenames:
                    matched = any(fn in hay for fn in owned_filenames)

                if not matched:
                    continue

                sig = (int(source_row), name)
                if sig in self._canceled_native_sigs:
                    continue
                self._canceled_native_sigs[sig] = now

                # Re-verify source_row still exists and is still downloading before DirectConnection
                cur_status = str(
                    source_model.data(
                        source_model.index(source_row, col_status),
                        Qt.ItemDataRole.DisplayRole,
                    )
                    or ""
                ).strip()
                cur_name = str(
                    source_model.data(
                        source_model.index(source_row, 0),
                        Qt.ItemDataRole.DisplayRole,
                    )
                    or ""
                ).strip()
                if (
                    0 <= source_row < source_model.rowCount()
                    and cur_name == name
                    and cur_status in ("", "Started")
                ):
                    logger.info(
                        f"Canceling duplicate active native MO2 download at source row {source_row} ({name})"
                    )
                    self._last_cancel_attempt_time = now
                    QMetaObject.invokeMethod(
                        self._download_view,
                        "issueCancel",
                        Qt.ConnectionType.DirectConnection,
                        Q_ARG(int, int(source_row)),
                    )
        except Exception as e:
            logger.debug(f"Error canceling duplicate native download: {e}")

    def _process_nxm_url(self, full_url: str, source: str = "log") -> bool:
        self._pending_log_urls.pop(full_url, None)
        match = _MOD_NXM_RE.match(full_url)
        if not match:
            return False

        if full_url in self._seen_urls:
            return True
        self._seen_urls.add(full_url)

        game = match.group(1)
        mod_id = int(match.group(2))
        file_id = int(match.group(3))

        parsed_url = urllib.parse.urlparse(full_url)
        query_params = urllib.parse.parse_qs(parsed_url.query)
        key = query_params.get("key", [""])[0]
        expires = query_params.get("expires", [""])[0]
        user_id = query_params.get("user_id", [""])[0]

        now = time.time()
        if source == "ipc":
            logger.info(
                f"Intercepted NXM pre-MO2 via IPC (bypassed native MO2): Game={game}, Mod={mod_id}, File={file_id}"
            )
        else:
            logger.info(
                f"Intercepted NXM download (fallback log): Game={game}, Mod={mod_id}, File={file_id}"
            )
            self._intercepted_mod_files[(mod_id, file_id)] = now
            self._recent_intercept_until = now + 45.0

        self._notify(f"Downloading Mod {mod_id} via Downloader+...")

        task_id = f"{mod_id}_{file_id}_{int(now * 1000)}"
        downloads_dir = (
            Path(self._organizer.downloadsPath())
            if self._organizer
            else Path("downloads")
        )

        task = DownloadTask(
            task_id=task_id,
            game=game,
            mod_id=mod_id,
            file_id=file_id,
            key=key,
            expires=expires,
            user_id=user_id,
            downloads_dir=downloads_dir,
            api_client=self._api_client,
            mo2_game_short_name=self._managed_game_short_name(),
        )

        if self._ui_widget:
            self._ui_widget.add_task(task)
        return True

    @staticmethod
    def _resolve_dwemermods_metadata(mod_name: str, direct_url: str = "") -> Tuple[str, str, str]:
        """Queries DwemerMods search to discover authentic mod page URL, clean title, and mod ID."""
        clean = re.sub(r"[-_]", " ", mod_name)
        clean = re.sub(
            r"\b(rar|zip|7z|tar|gz|smp|3ba|cbbe|bhunp|se|ae|le)\b",
            "",
            clean,
            flags=re.IGNORECASE,
        )
        clean = " ".join(clean.split())

        queries: List[str] = []
        if clean:
            queries.append(clean)
            words = clean.split()
            if len(words) > 2:
                queries.append(" ".join(words[:2]))
                queries.append(words[0])

        for q in queries:
            if not q or len(q) < 3:
                continue
            search_url = f"https://dwemermods.com/mods?search={urllib.parse.quote(q)}"
            req = urllib.request.Request(
                search_url,
                headers={
                    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) DownloaderPlus/2.2"
                },
            )
            try:
                with urllib.request.urlopen(req, timeout=4) as resp:
                    html_text = resp.read().decode("utf-8", errors="ignore")
                    matches = re.findall(
                        r'href=["\'](/mods/(\d+))["\'][^>]*>(.*?)</a>',
                        html_text,
                        re.DOTALL,
                    )
                    seen_ids: Set[str] = set()
                    candidates: List[Tuple[str, str, str]] = []
                    for href, mid, text in matches:
                        title = html.unescape(re.sub(r"<[^>]+>", "", text).strip())
                        if title and mid not in seen_ids:
                            seen_ids.add(mid)
                            candidates.append((mid, f"https://dwemermods.com{href}", title))

                    words_clean = [w.lower() for w in clean.split() if len(w) > 2]
                    for mid, page_url, title in candidates:
                        title_lower = title.lower()
                        if words_clean and any(w in title_lower for w in words_clean):
                            return title, page_url, mid
                    if candidates:
                        return candidates[0][2], candidates[0][1], candidates[0][0]
            except Exception:
                continue

        fallback_query = clean or mod_name
        return (
            mod_name,
            f"https://dwemermods.com/mods?search={urllib.parse.quote(fallback_query)}",
            "",
        )

    def _process_modl_url(self, raw_url: str, source: str = "ipc") -> bool:
        """Parses a modl:// URL from DwemerMods/ModPub and schedules a direct DownloadTask."""
        try:
            # modl://<game>/?url=<encoded_direct_url>[&name=<mod_name>]
            p = urllib.parse.urlsplit(raw_url)
            game_netloc = p.netloc.strip("/") if p.netloc else ""
            qs = urllib.parse.parse_qs(p.query)
            direct_url = qs.get("url", [""])[0].strip()
            mod_name = qs.get("name", [""])[0].strip()

            if not direct_url:
                idx = raw_url.find("url=")
                if idx != -1:
                    part = raw_url[idx + 4:]
                    amp = part.find("&")
                    if amp != -1:
                        part = part[:amp]
                    direct_url = urllib.parse.unquote(part).strip()

            if not direct_url or not direct_url.lower().startswith(("http://", "https://")):
                logger.error(f"Invalid direct download URL in MODL request: {raw_url}")
                return False

            now = time.time()
            game = game_netloc or self._managed_game_short_name() or "skyrimspecialedition"

            url_path = urllib.parse.urlsplit(direct_url).path
            url_basename = Path(url_path).name.strip()
            disk_file_name = ""
            if url_basename and any(url_basename.lower().endswith(ext) for ext in (".zip", ".7z", ".rar", ".tar", ".gz")):
                disk_file_name = sanitize_filename(url_basename)
            elif mod_name:
                disk_file_name = f"{sanitize_filename(mod_name)}.zip"

            if not mod_name:
                if disk_file_name:
                    mod_name = Path(disk_file_name).stem
                else:
                    mod_name = "DwemerMods Download"

            logger.info(
                f"Intercepted MODL download pre-MO2 via {source}: Mod='{mod_name}', URL={direct_url}"
            )
            self._notify(f"Downloading '{mod_name}' via Downloader+...")

            task_id = f"modl_{int(now * 1000)}"
            downloads_dir = (
                Path(self._organizer.downloadsPath())
                if self._organizer
                else Path("downloads")
            )

            task = DownloadTask(
                task_id=task_id,
                game=game,
                mod_id=0,
                file_id=0,
                key="",
                expires="",
                user_id="",
                downloads_dir=downloads_dir,
                api_client=self._api_client,
                mo2_game_short_name=self._managed_game_short_name(),
            )
            task.mod_name = mod_name
            task.file_name = disk_file_name or mod_name
            if disk_file_name:
                task.disk_file_name = disk_file_name
            task.cdn_urls = [direct_url]
            task.repository = "DwemerMods"
            task.category_id = 0
            task.file_category = 0
            task.custom_url = f"https://dwemermods.com/mods?search={urllib.parse.quote(mod_name)}"

            def _bg_resolve_dwemer():
                try:
                    title, page_url, mid = self._resolve_dwemermods_metadata(mod_name, direct_url)
                    if page_url:
                        task.custom_url = page_url
                    if title and title != mod_name:
                        task.mod_name = title
                    if self._ui_widget:
                        QMetaObject.invokeMethod(
                            self._ui_widget,
                            "_rebuild_table",
                            Qt.ConnectionType.QueuedConnection,
                        )
                    logger.info(
                        f"Resolved DwemerMods metadata: '{task.mod_name}' -> {page_url} (id={mid})"
                    )
                except Exception as ex:
                    logger.debug(f"DwemerMods metadata resolution error: {ex}")

            threading.Thread(target=_bg_resolve_dwemer, daemon=True).start()

            if self._ui_widget:
                self._ui_widget.add_task(task)
            return True
        except Exception as e:
            logger.error(f"Error processing MODL URL '{raw_url}': {e}", exc_info=True)
            return False

    def _flush_pending_log_urls(self):
        if not self._pending_log_urls:
            return
        now = time.time()
        expired_urls = [
            url for url, ts in list(self._pending_log_urls.items())
            if (now - ts) >= 0.8
        ]
        for url in expired_urls:
            self._pending_log_urls.pop(url, None)
            if url not in self._seen_urls:
                self._process_nxm_url(url, source="log")

    def _read_new_nxm_links(self):
        """Reads ONLY new NXM lines appended to nxmhandler.log since plugin startup."""
        if not self._organizer:
            return
        if not self._nxm_log_path or not self._nxm_log_path.exists():
            return

        try:
            curr_size = self._nxm_log_path.stat().st_size
            if curr_size < self._nxm_log_pos:
                self._nxm_log_pos = 0
            if curr_size == self._nxm_log_pos:
                return

            with open(self._nxm_log_path, "r", encoding="utf-8", errors="ignore") as f:
                f.seek(self._nxm_log_pos)
                new_lines = f.readlines()
                self._nxm_log_pos = f.tell()

            url_pattern = re.compile(r'(nxm://[^\s"]+)')

            for line in new_lines:
                url_match = url_pattern.search(line)
                if not url_match:
                    continue
                full_url = url_match.group(1)
                if not _MOD_NXM_RE.match(full_url):
                    continue
                if full_url in self._seen_urls:
                    continue

                if self._relay_active:
                    self._pending_log_urls.setdefault(full_url, time.time())
                else:
                    self._process_nxm_url(full_url, source="log")

        except Exception as e:
            logger.error(f"Error reading nxmhandler.log: {e}")


def createPlugin() -> mobase.IPlugin:
    logger.info("createPlugin() called for CustomDownloadManagerPlugin (v2.2).")
    return CustomDownloadManagerPlugin()
