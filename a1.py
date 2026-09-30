"""
Game Trailer Grid Desktop App
- Drag game shortcuts/folders onto the app
- Downloads trailers from YouTube (top 3 results + manual URL option)
- Displays trailers in auto-resizing fullscreen grid
- Hover-to-play with MPV for performance
- Esc to exit
"""

import os
import sys
import json
import math
import random
import threading
import subprocess
import shutil
import ctypes
from ctypes import wintypes
from pathlib import Path
from typing import Optional
from dataclasses import dataclass, field, asdict

import yt_dlp
import pylnk3

from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QGridLayout, QVBoxLayout,
    QLabel, QProgressBar, QMenu, QInputDialog, QMessageBox, QFrame
)
from PySide6.QtWidgets import QSizePolicy
from PySide6.QtCore import Qt, Signal, QObject, QTimer, QUrl, QMimeData, QRectF, QSize
from PySide6.QtGui import QDragEnterEvent, QDropEvent, QKeyEvent, QPixmap, QImage, QPainterPath, QRegion


def _win_apply_rounded_region(hwnd: int, width: int, height: int, radius_px: int, *, top_only: bool = False) -> bool:
    """Apply a rounded region to a HWND (Windows only).

    If top_only=True, only the top corners are rounded (bottom corners remain square).
    """
    if sys.platform != "win32":
        return False
    if not hwnd or width <= 0 or height <= 0:
        return False

    try:
        user32 = ctypes.windll.user32
        gdi32 = ctypes.windll.gdi32

        user32.SetWindowRgn.restype = ctypes.c_int
        user32.SetWindowRgn.argtypes = [wintypes.HWND, wintypes.HRGN, wintypes.BOOL]

        gdi32.CreateRoundRectRgn.restype = wintypes.HRGN
        gdi32.CreateRoundRectRgn.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int]

        gdi32.CreateRectRgn.restype = wintypes.HRGN
        gdi32.CreateRectRgn.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int]

        gdi32.CombineRgn.restype = ctypes.c_int
        gdi32.CombineRgn.argtypes = [wintypes.HRGN, wintypes.HRGN, wintypes.HRGN, ctypes.c_int]

        gdi32.DeleteObject.restype = wintypes.BOOL
        gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]

        # If radius is 0, remove any window region.
        r = max(0, int(radius_px))
        if r <= 0:
            user32.SetWindowRgn(wintypes.HWND(hwnd), None, True)
            return True

        w = int(width)
        h = int(height)
        # CreateRoundRectRgn uses right/bottom as exclusive.
        hrgn = gdi32.CreateRoundRectRgn(0, 0, w + 1, h + 1, int(r) * 2, int(r) * 2)
        if not hrgn:
            return False

        if top_only:
            # Square the bottom corners by OR-ing in a rectangle from y=r to bottom.
            # This keeps the rounded top, but fills the lower area to remove rounding at bottom.
            rect_y = min(int(r), h)
            hrgn_rect = gdi32.CreateRectRgn(0, rect_y, w + 1, h + 1)
            if hrgn_rect:
                RGN_OR = 2
                gdi32.CombineRgn(hrgn, hrgn, hrgn_rect, RGN_OR)
                gdi32.DeleteObject(hrgn_rect)

        ok = bool(user32.SetWindowRgn(wintypes.HWND(hwnd), hrgn, True))
        if not ok:
            # If SetWindowRgn fails, we own the region and must free it.
            gdi32.DeleteObject(hrgn)
            return False
        # On success, Windows owns hrgn (do not delete).
        return True
    except Exception:
        return False

# ============================================================================
# Data Models
# ============================================================================

@dataclass
class TrailerSource:
    """Represents a single trailer source option."""
    url: str
    title: str
    downloaded: bool = False
    local_path: Optional[str] = None

@dataclass
class Game:
    """Represents a game with its trailer sources."""
    id: str
    name: str
    shortcut_path: str
    sources: list[TrailerSource] = field(default_factory=list)
    current_source_index: int = 0
    trailer_path: Optional[str] = None
    thumbnail_path: Optional[str] = None

@dataclass
class AppSettings:
    """Global application settings."""
    resolution: str = "720p"  # 720p, 1080p, 4k
    theme: str = "midnight"  # Theme name

# Dark themes collection
THEMES = {
    "midnight": {
        "name": "Midnight",
        "background": "#0f0f23",
        "tile_bg": "#0f0f23",
        "tile_border": "transparent",
        "accent": "#e94560",
        "text": "#ffffff",
        "text_secondary": "#888888",
        "border_radius": "0px",
        "tile_margin": "0px",
    },
    "carbon": {
        "name": "Carbon",
        "background": "#121212",
        "tile_bg": "#121212",
        "tile_border": "transparent",
        "accent": "#bb86fc",
        "text": "#e1e1e1",
        "text_secondary": "#808080",
        "border_radius": "0px",
        "tile_margin": "0px",
    },
    "ocean": {
        "name": "Ocean Deep",
        "background": "#0a1628",
        "tile_bg": "#0a1628",
        "tile_border": "transparent",
        "accent": "#64ffda",
        "text": "#ccd6f6",
        "text_secondary": "#8892b0",
        "border_radius": "0px",
        "tile_margin": "0px",
    },
    "forest": {
        "name": "Forest Night",
        "background": "#0d1f0d",
        "tile_bg": "#0d1f0d",
        "tile_border": "transparent",
        "accent": "#98c379",
        "text": "#d4e4d4",
        "text_secondary": "#7a9f7a",
        "border_radius": "0px",
        "tile_margin": "0px",
    },
    "ember": {
        "name": "Ember Glow",
        "background": "#1a0a0a",
        "tile_bg": "#1a0a0a",
        "tile_border": "transparent",
        "accent": "#ff6b35",
        "text": "#f5e6e0",
        "text_secondary": "#a08080",
        "border_radius": "0px",
        "tile_margin": "0px",
    },
    "nord": {
        "name": "Nord",
        "background": "#2e3440",
        "tile_bg": "#2e3440",
        "tile_border": "transparent",
        "accent": "#88c0d0",
        "text": "#eceff4",
        "text_secondary": "#d8dee9",
        "border_radius": "0px",
        "tile_margin": "0px",
    },
    # OLED-optimized themes (true black backgrounds)
    "oled_pure": {
        "name": "OLED Pure Black",
        "background": "#000000",
        "tile_bg": "#000000",
        "tile_border": "transparent",
        "accent": "#00ff88",
        "text": "#ffffff",
        "text_secondary": "#666666",
        "border_radius": "0px",
        "tile_margin": "0px",
    },
    "oled_neon": {
        "name": "OLED Neon",
        "background": "#000000",
        "tile_bg": "#000000",
        "tile_border": "transparent",
        "accent": "#00ffff",
        "text": "#ffffff",
        "text_secondary": "#888888",
        "border_radius": "0px",
        "tile_margin": "0px",
    },
    "oled_crimson": {
        "name": "OLED Crimson",
        "background": "#000000",
        "tile_bg": "#000000",
        "tile_border": "transparent",
        "accent": "#ff2244",
        "text": "#ffcccc",
        "text_secondary": "#663333",
        "border_radius": "0px",
        "tile_margin": "0px",
    },
    "oled_minimal": {
        "name": "OLED Minimal",
        "background": "#000000",
        "tile_bg": "#000000",
        "tile_border": "transparent",
        "accent": "#ffffff",
        "text": "#ffffff",
        "text_secondary": "#444444",
        "border_radius": "0px",
        "tile_margin": "0px",
    },
    "oled_aurora": {
        "name": "OLED Aurora",
        "background": "#000000",
        "tile_bg": "#000000",
        "tile_border": "transparent",
        "accent": "#00ff99",
        "text": "#ccffee",
        "text_secondary": "#336655",
        "border_radius": "0px",
        "tile_margin": "0px",
    },
    "win11_acrylic_smoke": {
        "name": "Win11 Acrylic (Smoke)",
        "background": "rgba(0, 0, 0, 0)",
        "tile_bg": "rgba(24, 26, 30, 0.62)",
        "tile_border": "transparent",
        "accent": "#60cdff",
        "text": "#ffffff",
        "text_secondary": "rgba(255, 255, 255, 0.70)",
        "border_radius": "0px",
        "tile_margin": "0px",
        "acrylic": True,
        "acrylic_tint": "#0c0f14",
        "acrylic_opacity": 0.72,
    },
    "win11_acrylic_slate": {
        "name": "Win11 Acrylic (Slate)",
        "background": "rgba(0, 0, 0, 0)",
        "tile_bg": "rgba(18, 22, 28, 0.70)",
        "tile_border": "transparent",
        "accent": "#8aa0ff",
        "text": "#ffffff",
        "text_secondary": "rgba(255, 255, 255, 0.68)",
        "border_radius": "0px",
        "tile_margin": "0px",
        "acrylic": True,
        "acrylic_tint": "#101521",
        "acrylic_opacity": 0.70,
    },
    "win11_acrylic_ice": {
        "name": "Win11 Acrylic (Ice)",
        "background": "rgba(0, 0, 0, 0)",
        "tile_bg": "rgba(30, 34, 40, 0.55)",
        "tile_border": "transparent",
        "accent": "#a7f3ff",
        "text": "#ffffff",
        "text_secondary": "rgba(255, 255, 255, 0.72)",
        "border_radius": "0px",
        "tile_margin": "0px",
        "acrylic": True,
        "acrylic_tint": "#0f1317",
        "acrylic_opacity": 0.62,
    },
    "win11_acrylic_teal": {
        "name": "Win11 Acrylic (Teal)",
        "background": "rgba(0, 0, 0, 0)",
        "tile_bg": "rgba(16, 24, 24, 0.70)",
        "tile_border": "transparent",
        "accent": "#5eead4",
        "text": "#ffffff",
        "text_secondary": "rgba(255, 255, 255, 0.68)",
        "border_radius": "0px",
        "tile_margin": "0px",
        "acrylic": True,
        "acrylic_tint": "#081514",
        "acrylic_opacity": 0.70,
    },
    "win11_acrylic_rose": {
        "name": "Win11 Acrylic (Rose)",
        "background": "rgba(0, 0, 0, 0)",
        "tile_bg": "rgba(26, 16, 20, 0.70)",
        "tile_border": "transparent",
        "accent": "#fb7185",
        "text": "#ffffff",
        "text_secondary": "rgba(255, 255, 255, 0.68)",
        "border_radius": "0px",
        "tile_margin": "0px",
        "acrylic": True,
        "acrylic_tint": "#1a0b10",
        "acrylic_opacity": 0.70,
    },
}


# ============================================================================
# Configuration & Paths
# ============================================================================

if getattr(sys, 'frozen', False):
    APP_DIR = Path(sys.executable).parent.absolute()
else:
    APP_DIR = Path(__file__).parent.absolute()

TRAILERS_DIR = APP_DIR / "trailers"
THUMBNAILS_DIR = APP_DIR / "thumbnails"
GAMES_JSON = APP_DIR / "games.json"
SETTINGS_JSON = APP_DIR / "settings.json"

# Create directories if they don't exist
TRAILERS_DIR.mkdir(exist_ok=True)
THUMBNAILS_DIR.mkdir(exist_ok=True)


def _hex_to_abgr(hex_color: str, alpha01: float) -> int:
    """Convert #RRGGBB into ABGR int used by Windows accent policy."""
    s = hex_color.strip().lstrip('#')
    if len(s) != 6:
        s = '000000'
    r = int(s[0:2], 16)
    g = int(s[2:4], 16)
    b = int(s[4:6], 16)
    a = max(0, min(255, int(alpha01 * 255)))
    # ABGR format
    return (a << 24) | (b << 16) | (g << 8) | r


def set_win11_acrylic(hwnd: int, *, enabled: bool, tint_hex: str = "#101418", opacity: float = 0.65) -> bool:
    """Enable/disable Windows acrylic blur behind for a window.

    Note: This is a best-effort Windows-only effect. It requires DWM composition.
    """
    if sys.platform != "win32":
        return False
    if not hwnd:
        return False

    try:
        user32 = ctypes.windll.user32

        # Structures for SetWindowCompositionAttribute
        class ACCENTPOLICY(ctypes.Structure):
            _fields_ = [
                ("AccentState", ctypes.c_int),
                ("AccentFlags", ctypes.c_int),
                ("GradientColor", ctypes.c_int),
                ("AnimationId", ctypes.c_int),
            ]

        class WINDOWCOMPOSITIONATTRIBDATA(ctypes.Structure):
            _fields_ = [
                ("Attribute", ctypes.c_int),
                ("Data", ctypes.c_void_p),
                ("SizeOfData", ctypes.c_size_t),
            ]

        WCA_ACCENT_POLICY = 19
        ACCENT_DISABLED = 0
        ACCENT_ENABLE_BLURBEHIND = 3
        ACCENT_ENABLE_ACRYLICBLURBEHIND = 4

        state = ACCENT_ENABLE_ACRYLICBLURBEHIND if enabled else ACCENT_DISABLED
        color = _hex_to_abgr(tint_hex, opacity)

        accent = ACCENTPOLICY()
        accent.AccentState = state
        accent.AccentFlags = 2  # draw all borders
        accent.GradientColor = color
        accent.AnimationId = 0

        data = WINDOWCOMPOSITIONATTRIBDATA()
        data.Attribute = WCA_ACCENT_POLICY
        data.SizeOfData = ctypes.sizeof(accent)
        data.Data = ctypes.addressof(accent)

        set_attr = user32.SetWindowCompositionAttribute
        set_attr.argtypes = [wintypes.HWND, ctypes.POINTER(WINDOWCOMPOSITIONATTRIBDATA)]
        set_attr.restype = wintypes.BOOL

        ok = bool(set_attr(wintypes.HWND(hwnd), ctypes.byref(data)))

        # Fallback to blur-behind if acrylic fails
        if enabled and not ok:
            accent.AccentState = ACCENT_ENABLE_BLURBEHIND
            accent.GradientColor = color
            ok = bool(set_attr(wintypes.HWND(hwnd), ctypes.byref(data)))

        return ok
    except Exception as e:
        print(f"Acrylic effect error: {e}")
        return False


def trailer_path_for(game_id: str, source_index: int) -> str:
    """Return a unique trailer file path per game+source to avoid overwrites."""
    return str(TRAILERS_DIR / f"{game_id}_src{source_index}.mp4")


def load_settings() -> AppSettings:
    """Load app settings from JSON file."""
    if not SETTINGS_JSON.exists():
        return AppSettings()

    try:
        with open(SETTINGS_JSON, "r", encoding="utf-8") as f:
            data = json.load(f)
        return AppSettings(
            resolution=data.get("resolution", "720p"),
            theme=data.get("theme", "midnight")
        )
    except Exception as e:
        print(f"Error loading settings.json: {e}")
        return AppSettings()


def save_settings(settings: AppSettings):
    """Save app settings to JSON file."""
    with open(SETTINGS_JSON, "w", encoding="utf-8") as f:
        json.dump(asdict(settings), f, indent=2)


def load_games() -> dict[str, Game]:
    """Load games from JSON file."""
    if not GAMES_JSON.exists():
        return {}

    try:
        with open(GAMES_JSON, "r", encoding="utf-8") as f:
            data = json.load(f)

        games = {}
        for game_id, game_data in data.items():
            sources = [TrailerSource(**s) for s in game_data.get("sources", [])]

            # Best-effort migration/fixups for cached trailer sources
            for idx, src in enumerate(sources):
                expected = trailer_path_for(game_data.get("id", game_id), idx)
                # If local_path missing but expected file exists, use it
                if (not src.local_path) and os.path.exists(expected):
                    src.local_path = expected
                    src.downloaded = True
                # If marked downloaded but local_path missing, try expected
                if src.downloaded and (not src.local_path) and os.path.exists(expected):
                    src.local_path = expected
                # If local_path points to a missing file but expected exists, switch
                if src.local_path and (not os.path.exists(src.local_path)) and os.path.exists(expected):
                    src.local_path = expected
                    src.downloaded = True

            games[game_id] = Game(
                id=game_data["id"],
                name=game_data["name"],
                shortcut_path=game_data["shortcut_path"],
                sources=sources,
                current_source_index=game_data.get("current_source_index", 0),
                trailer_path=game_data.get("trailer_path"),
                thumbnail_path=game_data.get("thumbnail_path")
            )

            # If trailer_path isn't set but current source has a cached file, use it
            game_obj = games[game_id]
            if (not game_obj.trailer_path) and 0 <= game_obj.current_source_index < len(game_obj.sources):
                lp = game_obj.sources[game_obj.current_source_index].local_path
                if lp and os.path.exists(lp):
                    game_obj.trailer_path = lp
        return games
    except Exception as e:
        print(f"Error loading games.json: {e}")
        return {}


def save_games(games: dict[str, Game]):
    """Save games to JSON file."""
    data = {}
    for game_id, game in games.items():
        game_dict = asdict(game)
        data[game_id] = game_dict

    with open(GAMES_JSON, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


# ============================================================================
# Game Name Extraction
# ============================================================================

def extract_game_name_from_lnk(lnk_path: str) -> Optional[str]:
    """Extract game name from a Windows shortcut (.lnk) file."""
    try:
        lnk = pylnk3.Lnk(lnk_path)

        # Try description first (often contains the actual game name)
        if lnk.description and len(lnk.description.strip()) > 2:
            return lnk.description.strip()

        # Try to get name from target path
        if lnk.path:
            target_path = Path(lnk.path)
            # Use parent folder name (often the game folder)
            parent_name = target_path.parent.name
            if parent_name and len(parent_name) > 2:
                # Clean up common suffixes
                for suffix in ["bin", "x64", "x86", "win64", "win32", "binaries"]:
                    if parent_name.lower() == suffix:
                        parent_name = target_path.parent.parent.name
                        break
                return parent_name
            # Fall back to executable name without extension
            return target_path.stem

        # Last resort: use the shortcut filename
        return Path(lnk_path).stem
    except Exception as e:
        print(f"Error parsing .lnk file: {e}")
        return Path(lnk_path).stem


def extract_game_name_from_exe(exe_path: str) -> str:
    """Extract game name from an executable path."""
    path = Path(exe_path)
    parent_name = path.parent.name

    # Skip common binary folder names
    for suffix in ["bin", "x64", "x86", "win64", "win32", "binaries"]:
        if parent_name.lower() == suffix:
            return path.parent.parent.name

    return parent_name if parent_name else path.stem


def extract_game_name_from_folder(folder_path: str) -> str:
    """Extract game name from a folder path."""
    return Path(folder_path).name


def generate_game_id(name: str) -> str:
    """Generate a safe ID from game name."""
    safe_name = "".join(c if c.isalnum() else "_" for c in name.lower())
    return safe_name[:50]


# ============================================================================
# Trailer Download Manager
# ============================================================================

class DownloadSignals(QObject):
    """Signals for download progress."""
    progress = Signal(str, float)  # game_id, percentage
    finished = Signal(str, bool, str)  # game_id, success, message/path
    status = Signal(str, str)  # game_id, status message
    sources_found = Signal(str, list)  # game_id, list of TrailerSource dicts


class TrailerDownloader:
    """Handles searching and downloading trailers from YouTube."""

    def __init__(self, resolution: str = "720p"):
        self.signals = DownloadSignals()
        self.resolution = resolution
        self.pending_source_index: dict[str, Optional[int]] = {}

    def get_download_options(self, output_template: str, progress_hook) -> dict:
        """Enable YouTube's JS challenge solver for source and packaged runs."""
        runtime_dirs = [Path(sys.executable).parent, Path(__file__).resolve().parent]
        runtimes = {}
        for runtime in ("deno", "node"):
            executable = shutil.which(runtime)
            if not executable:
                executable = next((str(folder / f"{runtime}.exe")
                                   for folder in runtime_dirs
                                   if (folder / f"{runtime}.exe").is_file()), None)
            if executable:
                runtimes[runtime] = {"path": executable}
        if not runtimes:
            raise RuntimeError("YouTube downloads require Node.js 22+ or Deno 2.3+. "
                               "Install a runtime and restart Motiv.")
        return {
            "format": self.get_format_string(),
            "outtmpl": output_template + ".%(ext)s",
            "quiet": True,
            "no_warnings": False,
            "progress_hooks": [progress_hook],
            "noplaylist": True,
            "ignoreerrors": False,
            "js_runtimes": runtimes,
        }

    def get_format_string(self) -> str:
        """Get yt-dlp format string based on resolution setting."""
        has_ffmpeg = bool(shutil.which("ffmpeg"))
        if self.resolution == "4k":
            max_h = 2160
        elif self.resolution == "1080p":
            max_h = 1080
        else:  # 720p default
            max_h = 720

        if has_ffmpeg:
            return f"bestvideo[height<={max_h}]+bestaudio/bestvideo[height<={max_h}]/best[height<={max_h}]/best"
        else:
            # When ffmpeg is not available, download the standalone high-res video stream directly (mp4/webm/mkv)
            # MPV natively plays all of these without issue.
            return f"bestvideo[height<={max_h}][ext=mp4]/bestvideo[height<={max_h}]/best[height<={max_h}][ext=mp4]/best[height<={max_h}]/best"

    def search_trailers(self, game_name: str) -> list[TrailerSource]:
        """Search YouTube for top 3 trailer results. Returns list of TrailerSource."""
        try:
            search_query = f"ytsearch3:{game_name} game trailer"

            ydl_opts = {
                "quiet": True,
                "no_warnings": True,
                "extract_flat": True,
                "noplaylist": True,
            }

            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(search_query, download=False)

                sources = []
                if "entries" in info and info["entries"]:
                    for entry in info["entries"][:3]:
                        url = entry.get("url") or f"https://www.youtube.com/watch?v={entry.get('id', '')}"
                        title = entry.get("title", "Unknown")
                        sources.append(TrailerSource(url=url, title=title, downloaded=False))

                return sources
        except Exception as e:
            print(f"Search error for {game_name}: {e}")
            return []

    def search_and_download(self, game_id: str, game_name: str, output_path: str, source_index: int = 0):
        """Search YouTube for trailer and download specified result (runs in thread)."""
        def _search_and_download():
            try:
                # Track source index for downstream cache update
                self.pending_source_index[game_id] = source_index
                self.signals.status.emit(game_id, f"Searching: {game_name} trailer...")

                # First, search for top 3 results to store as sources
                search_query = f"ytsearch3:{game_name} game trailer"

                search_opts = {
                    "quiet": True,
                    "no_warnings": True,
                    "extract_flat": True,
                    "noplaylist": True,
                }

                sources_data = []
                with yt_dlp.YoutubeDL(search_opts) as ydl:
                    info = ydl.extract_info(search_query, download=False)
                    if "entries" in info and info["entries"]:
                        for entry in info["entries"][:3]:
                            url = entry.get("url") or f"https://www.youtube.com/watch?v={entry.get('id', '')}"
                            title = entry.get("title", "Unknown")
                            sources_data.append({"url": url, "title": title, "downloaded": False})

                # Emit sources so main window can store them
                print(f"DEBUG: Found {len(sources_data)} sources for {game_name}")
                for idx, src in enumerate(sources_data):
                    print(f"  {idx+1}. {src['title']}")
                if sources_data:
                    print(f"DEBUG: Emitting sources_found signal for game_id={game_id}")
                    self.signals.sources_found.emit(game_id, sources_data)
                else:
                    print(f"DEBUG: No sources found for {game_name}")

                if not sources_data:
                    self.signals.finished.emit(game_id, False, "No trailers found")
                    return

                trailers_dir = os.path.dirname(output_path)

                def progress_hook(d):
                    if d["status"] == "downloading":
                        total = d.get("total_bytes") or d.get("total_bytes_estimate", 0)
                        downloaded = d.get("downloaded_bytes", 0)
                        if total > 0:
                            percentage = (downloaded / total) * 100
                            self.signals.progress.emit(game_id, percentage)
                    elif d["status"] == "finished":
                        self.signals.progress.emit(game_id, 95)

                # Try candidate sources starting with requested source_index, fallback to remaining sources
                candidates = [source_index] + [i for i in range(len(sources_data)) if i != source_index]
                downloaded_file = None
                successful_idx = None
                last_error = None

                for idx in candidates:
                    if idx >= len(sources_data):
                        continue
                    download_url = sources_data[idx]["url"]
                    self.pending_source_index[game_id] = idx
                    target_tmpl = os.path.join(trailers_dir, f"{game_id}_src{idx}")

                    self.signals.status.emit(game_id, f"Downloading source {idx+1}...")

                    ydl_opts = self.get_download_options(target_tmpl, progress_hook)

                    try:
                        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                            ydl.download([download_url])
                    except Exception as e:
                        last_error = str(e)
                        print(f"Error downloading candidate {idx+1} for {game_name}: {e}")
                        continue

                    for ext in [".mp4", ".webm", ".mkv"]:
                        cand = target_tmpl + ext
                        if os.path.exists(cand):
                            downloaded_file = cand
                            successful_idx = idx
                            break

                    if downloaded_file:
                        break

                if downloaded_file and os.path.exists(downloaded_file):
                    self.pending_source_index[game_id] = successful_idx
                    self.signals.progress.emit(game_id, 100)
                    self.signals.finished.emit(game_id, True, downloaded_file)
                else:
                    self.signals.finished.emit(game_id, False, last_error or "Download failed (all sources restricted/unavailable)")

            except Exception as e:
                print(f"Download error for {game_name}: {e}")
                self.signals.status.emit(game_id, f"Error: {str(e)[:30]}")
                self.signals.finished.emit(game_id, False, str(e))

        thread = threading.Thread(target=_search_and_download, daemon=True)
        thread.start()

    def download_from_url(self, game_id: str, url: str, output_path: str, source_index: Optional[int] = None):
        """Download a trailer from specific URL (runs in thread)."""
        # Track which source is being downloaded so the caller can update cache flags
        self.pending_source_index[game_id] = source_index

        def _download():
            try:
                # Wait a bit for MPV to release the file lock
                import time
                time.sleep(1.5)

                output_template = os.path.splitext(output_path)[0]
                trailers_dir = os.path.dirname(output_path)

                # Aggressively clean up ANY existing files for this game
                # This ensures we don't have old files lying around causing confusion
                print(f"Cleaning up old files for {game_id} in {trailers_dir}")
                prefix = f"{game_id}_src{source_index}" if source_index is not None else game_id
                for f in os.listdir(trailers_dir):
                    if f.startswith(prefix) and f.endswith((".mp4", ".webm", ".mkv")):
                        full_path = os.path.join(trailers_dir, f)
                        try:
                            if os.path.exists(full_path):
                                os.remove(full_path)
                                print(f"Deleted old file: {f}")
                        except Exception as e:
                            print(f"Failed to delete {f}: {e}")

                def progress_hook(d):
                    if d["status"] == "downloading":
                        total = d.get("total_bytes") or d.get("total_bytes_estimate", 0)
                        downloaded = d.get("downloaded_bytes", 0)
                        if total > 0:
                            percentage = (downloaded / total) * 100
                            self.signals.progress.emit(game_id, percentage)
                    elif d["status"] == "finished":
                        self.signals.progress.emit(game_id, 95)

                ydl_opts = self.get_download_options(output_template, progress_hook)

                self.signals.status.emit(game_id, "Downloading trailer...")

                with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                    ydl.download([url])

                # Find the downloaded file (yt-dlp may have named it with different ext)
                final_path = None
                for ext in [".mp4", ".webm", ".mkv"]:
                    cand = output_template + ext
                    if os.path.exists(cand):
                        final_path = cand
                        break

                if not final_path or not os.path.exists(final_path):
                    # Look for matching file in trailers folder
                    for f in os.listdir(trailers_dir):
                        if f.startswith(prefix) and f.endswith((".mp4", ".webm", ".mkv")):
                            final_path = os.path.join(trailers_dir, f)
                            break

                if final_path and os.path.exists(final_path):
                    print(f"Download successful: {final_path}")
                    self.signals.progress.emit(game_id, 100)
                    self.signals.finished.emit(game_id, True, final_path)
                else:
                    self.signals.finished.emit(game_id, False, "File not found after download")
            except Exception as e:
                print(f"Download error: {e}")
                self.signals.finished.emit(game_id, False, str(e))

        thread = threading.Thread(target=_download, daemon=True)
        thread.start()

import subprocess

# ============================================================================
# MPV Player Manager (simple and reliable)
# ============================================================================

class MPVPlayerManager:
    """Manages MPV player processes for video playback."""

    def __init__(self):
        self.active_processes: dict[str, subprocess.Popen] = {}
        self.paused_states: dict[str, bool] = {}
        self.pipe_names: dict[str, str] = {}
        self.global_paused = False  # Track global pause state for Space key
        # Resolve mpv executable: check _MEIPASS (bundled), APP_DIR, then system PATH
        meipass = getattr(sys, "_MEIPASS", None)
        candidates = []
        if meipass:
            candidates.extend([os.path.join(meipass, "mpv.exe"), os.path.join(meipass, "mpv.com")])
        candidates.extend([
            os.path.join(APP_DIR, "mpv.exe"),
            os.path.join(APP_DIR, "mpv.com"),
        ])

        self.mpv_executable = None
        for cand in candidates:
            if os.path.isfile(cand):
                self.mpv_executable = cand
                break

        if not self.mpv_executable:
            if shutil.which("mpv.exe"):
                self.mpv_executable = shutil.which("mpv.exe")
            elif shutil.which("mpv.com"):
                self.mpv_executable = shutil.which("mpv.com")
            elif shutil.which("mpv"):
                self.mpv_executable = shutil.which("mpv")
            else:
                self.mpv_executable = "mpv"

    def play(self, game_id: str, video_path: str, window_id: int):
        """Start playing a video in the specified window."""
        # Stop any existing playback for this game
        self.stop(game_id)

        try:
            # Create unique pipe name for this game
            pipe_name = f"\\\\.\\pipe\\mpv_{game_id}_{os.getpid()}"

            # Random start position between 0% and 50%
            start_percent = random.randint(0, 50)

            # MPV command with window embedding and IPC
            cmd = [
                self.mpv_executable,
                "--wid=" + str(window_id),  # Embed in Qt widget
                "--loop=inf",  # Loop forever
                "--mute=yes",  # Muted
                "--no-osc",  # No on-screen controller
                "--no-input-default-bindings",  # Disable keyboard shortcuts
                "--auto-window-resize=no",  # Do NOT allow MPV to resize the Qt widget window
                "--keepaspect-window=no",  # Do NOT allow MPV to alter window aspect ratio
                "--keepaspect=yes",  # Keep video aspect ratio inside the widget
                "--panscan=0.0",  # Fit video inside widget without aggressive crop
                "--video-unscaled=no",  # allow scaling to fit the widget
                "--video-align-x=0",  # Center video horizontally
                "--video-align-y=0",  # Center video vertically
                "--hidpi-window-scale=no",  # Align directly to physical client rect on high DPI
                "--cache=no",  # Force reload file contents
                "--cache-secs=0",  # Disable read-ahead caching
                "--demuxer-readahead-secs=0",  # No demuxer cache
                "--really-quiet",  # Suppress output
                f"--start={start_percent}%",  # Start at random position
                f"--input-ipc-server={pipe_name}",  # Enable IPC for pause control
                video_path
            ]

            # Start MPV process
            process = subprocess.Popen(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
            )

            self.active_processes[game_id] = process
            self.paused_states[game_id] = False
            self.pipe_names[game_id] = pipe_name

            # If global pause is active, pause this new video too after a short delay
            if self.global_paused:
                def pause_after_start():
                    import time
                    time.sleep(0.3)  # Wait for MPV to initialize
                    try:
                        with open(pipe_name, 'w') as pipe:
                            pipe.write('cycle pause\n')
                            pipe.flush()
                        self.paused_states[game_id] = True
                    except:
                        pass
                threading.Thread(target=pause_after_start, daemon=True).start()

            return True
        except Exception as e:
            print(f"MPV playback error: {e}")
            return False

    def _send_mpv_command(self, game_id: str, command: str) -> bool:
        """Send a raw input command to MPV via its named pipe."""
        pipe_name = self.pipe_names.get(game_id)
        process = self.active_processes.get(game_id)
        if not pipe_name or not process or process.poll() is not None:
            return False
        try:
            with open(pipe_name, 'w') as pipe:
                pipe.write(command)
                if not command.endswith('\n'):
                    pipe.write('\n')
                pipe.flush()
            return True
        except Exception as e:
            print(f"MPV command error for {game_id}: {e}")
            return False

    def loadfile(self, game_id: str, video_path: str) -> bool:
        """Switch currently playing MPV instance to a new file instantly."""
        # Use replace so it swaps the currently playing file
        ok = self._send_mpv_command(game_id, f'loadfile "{video_path}" replace')
        if not ok:
            return False

        # Randomize start position similarly to initial play
        start_percent = random.randint(0, 50)
        self._send_mpv_command(game_id, f'seek {start_percent} absolute-percent')

        # Respect global pause
        if self.global_paused:
            self._send_mpv_command(game_id, 'set pause yes')
            self.paused_states[game_id] = True
        else:
            # Ensure playing
            self._send_mpv_command(game_id, 'set pause no')
            self.paused_states[game_id] = False

        return True

    def toggle_pause(self, game_id: str) -> bool:
        """Toggle pause state for a game. Returns new paused state."""
        if game_id not in self.active_processes:
            return False

        try:
            process = self.active_processes[game_id]
            if process.poll() is None:  # Process still running
                pipe_name = self.pipe_names.get(game_id)
                if pipe_name:
                    # Send cycle pause command to MPV via named pipe
                    import time
                    # Give MPV a moment to create the pipe on first play
                    try:
                        with open(pipe_name, 'w') as pipe:
                            pipe.write('cycle pause\n')
                            pipe.flush()

                        # Toggle state
                        self.paused_states[game_id] = not self.paused_states.get(game_id, False)
                        return self.paused_states[game_id]
                    except FileNotFoundError:
                        print(f"MPV pipe not ready yet for {game_id}")
                    except Exception as e:
                        print(f"Pipe write error: {e}")
        except Exception as e:
            print(f"Toggle pause error: {e}")
        return self.paused_states.get(game_id, False)

    def is_paused(self, game_id: str) -> bool:
        """Check if a game is paused."""
        return self.paused_states.get(game_id, False)

    def toggle_pause_all(self) -> bool:
        """Toggle pause state for ALL active videos. Returns new global paused state."""
        self.global_paused = not self.global_paused

        for game_id in list(self.active_processes.keys()):
            try:
                process = self.active_processes.get(game_id)
                if process and process.poll() is None:  # Process still running
                    pipe_name = self.pipe_names.get(game_id)
                    if pipe_name:
                        try:
                            # Set pause state to match global state
                            current_paused = self.paused_states.get(game_id, False)
                            if current_paused != self.global_paused:
                                with open(pipe_name, 'w') as pipe:
                                    pipe.write('cycle pause\n')
                                    pipe.flush()
                                self.paused_states[game_id] = self.global_paused
                        except Exception as e:
                            print(f"Pause all error for {game_id}: {e}")
            except Exception as e:
                print(f"Toggle pause all error: {e}")

        return self.global_paused

    def stop(self, game_id: str):
        """Stop playback for a game."""
        if game_id in self.active_processes:
            try:
                process = self.active_processes.pop(game_id)
                self.paused_states.pop(game_id, None)
                self.pipe_names.pop(game_id, None)

                process.terminate()
                try:
                    process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    print(f"MPV process for {game_id} timed out, forcing kill...")
                    process.kill()
                    process.wait()
            except Exception as e:
                print(f"Error stopping MPV: {e}")
                # Try to kill if terminate failed
                try:
                    if 'process' in locals():
                        process.kill()
                except:
                    pass

    def stop_all(self):
        """Stop all playback."""
        for game_id in list(self.active_processes.keys()):
            self.stop(game_id)

    def cleanup(self):
        """Clean up all resources."""
        self.stop_all()


class RoundedEmbedWidget(QWidget):
    """Native widget for embedding MPV, clipped to rounded corners with High-DPI support."""

    def __init__(self, radius_px: int = 0, round_top_only: bool = False, parent=None):
        super().__init__(parent)
        self._radius_px = max(0, int(radius_px))
        self._round_top_only = bool(round_top_only)
        self.setAttribute(Qt.WA_NativeWindow, True)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setMinimumSize(0, 0)
        self._clip_retry_count = 0
        self._last_native_clip = None  # (w, h, r, top_only)

    def sizeHint(self) -> QSize:
        return QSize(400, 225)

    def minimumSizeHint(self) -> QSize:
        return QSize(50, 50)

    def set_radius(self, radius_px: int):
        self._radius_px = max(0, int(radius_px))
        self._apply_native_rounding(force=True)

    def set_round_top_only(self, enabled: bool):
        self._round_top_only = bool(enabled)
        self._apply_native_rounding(force=True)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._apply_native_rounding()

    def showEvent(self, event):
        super().showEvent(event)
        self._apply_native_rounding()

    def _apply_native_rounding(self, force: bool = False):
        if sys.platform != "win32":
            return

        hwnd_parent = int(self.winId())
        if not hwnd_parent:
            return

        # Query physical client dimensions from Windows to guarantee exact High-DPI alignment
        user32 = ctypes.windll.user32
        rect = wintypes.RECT()
        if user32.GetClientRect(wintypes.HWND(hwnd_parent), ctypes.byref(rect)):
            phys_w = int(rect.right - rect.left)
            phys_h = int(rect.bottom - rect.top)
        else:
            dpr = self.devicePixelRatioF() if hasattr(self, "devicePixelRatioF") else self.devicePixelRatio()
            phys_w = int(round(self.width() * dpr))
            phys_h = int(round(self.height() * dpr))

        if phys_w <= 0 or phys_h <= 0:
            return

        dpr = self.devicePixelRatioF() if hasattr(self, "devicePixelRatioF") else self.devicePixelRatio()
        phys_r = int(round(self._radius_px * dpr))

        key = (phys_w, phys_h, phys_r, bool(self._round_top_only))
        if not force and self._last_native_clip == key and self._clip_retry_count == 0:
            return
        self._last_native_clip = key

        _win_apply_rounded_region(hwnd_parent, phys_w, phys_h, phys_r, top_only=self._round_top_only)

        # Best-effort: find a child HWND that matches our client size and clip it too (MPV render surface)
        try:
            user32.GetWindow.restype = wintypes.HWND
            user32.GetWindow.argtypes = [wintypes.HWND, ctypes.c_uint]
            user32.GetClientRect.restype = wintypes.BOOL
            user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
            GW_CHILD = 5
            GW_HWNDNEXT = 2

            child = user32.GetWindow(wintypes.HWND(hwnd_parent), GW_CHILD)
            applied_child = False
            while child:
                c_rect = wintypes.RECT()
                if user32.GetClientRect(child, ctypes.byref(c_rect)):
                    cw = int(c_rect.right - c_rect.left)
                    ch = int(c_rect.bottom - c_rect.top)
                    if abs(cw - phys_w) <= 4 and abs(ch - phys_h) <= 4 and cw > 0 and ch > 0:
                        if _win_apply_rounded_region(int(child), cw, ch, phys_r, top_only=self._round_top_only):
                            applied_child = True
                            break
                child = user32.GetWindow(wintypes.HWND(child), GW_HWNDNEXT)

            if applied_child:
                self._clip_retry_count = 0
                return

            # Child may not exist yet (MPV spawns it shortly after start). Retry a few times.
            if self._clip_retry_count < 6:
                self._clip_retry_count += 1
                QTimer.singleShot(60, self._apply_native_rounding)
            else:
                self._clip_retry_count = 0
        except Exception:
            self._clip_retry_count = 0


# ============================================================================
# Game Tile Widget
# ============================================================================

class GameTile(QFrame):
    """Widget representing a single game in the grid."""

    request_source_change = Signal(str, int)  # game_id, source_index
    request_custom_url = Signal(str)  # game_id
    request_remove_game = Signal(str, bool)  # game_id, delete_files
    request_redownload = Signal(str)  # game_id
    request_resolution_change = Signal(str, str)  # game_id, resolution

    def __init__(self, game: Game, mpv_manager: MPVPlayerManager, parent=None):
        super().__init__(parent)
        self.game = game
        self.mpv_manager = mpv_manager
        self.is_playing = False
        self._tile_radius_px = 0

        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setMinimumSize(0, 0)
        self.setFrameStyle(QFrame.NoFrame)
        self.setStyleSheet("""
            GameTile {
                background-color: #0f0f23;
                border: none;
                margin: 0px;
                padding: 0px;
            }
        """)

        self.setup_ui()
        self.setMouseTracking(True)
        self.is_paused = False

    def sizeHint(self) -> QSize:
        return QSize(400, 250)

    def minimumSizeHint(self) -> QSize:
        return QSize(50, 50)

    def set_tile_radius(self, radius_px: int):
        self._tile_radius_px = max(0, int(radius_px))

    def setup_ui(self):
        """Set up the tile UI."""
        layout = QVBoxLayout(self)
        self._layout = layout
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        # Video container
        self.video_container = QWidget()
        video_layout = QVBoxLayout(self.video_container)
        video_layout.setContentsMargins(0, 0, 0, 0)
        video_layout.setSpacing(0)
        self.video_container.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.video_container.setMinimumSize(0, 0)

        self.video_embed = RoundedEmbedWidget(radius_px=0, round_top_only=False)
        self.video_embed.setMinimumSize(0, 0)
        self.video_embed.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.video_embed.setStyleSheet("background-color: #000000; border: none; margin: 0px;")
        video_layout.addWidget(self.video_embed, stretch=1)

        layout.addWidget(self.video_container, stretch=1)

        # Game name label - flush, compact bottom bar
        self.name_label = QLabel(self.game.name)
        self.name_label.setAlignment(Qt.AlignCenter)
        self.name_label.setStyleSheet("""
            color: #ffffff;
            font-size: 13px;
            font-weight: 600;
            padding: 3px 6px;
            background-color: #0f0f23;
            border: none;
            margin: 0px;
        """)
        self.name_label.setWordWrap(True)
        layout.addWidget(self.name_label)

        # Status label (shows download status) - hidden by default
        self.status_label = QLabel("")
        self.status_label.setAlignment(Qt.AlignCenter)
        self.status_label.setStyleSheet("""
            color: #888;
            font-size: 11px;
            padding: 2px;
        """)
        self.status_label.hide()
        layout.addWidget(self.status_label)

        # Progress bar (hidden by default)
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setTextVisible(True)
        self.progress_bar.setFormat("%p%")
        self.progress_bar.setStyleSheet("""
            QProgressBar {
                border: 1px solid #16213e;
                border-radius: 3px;
                background-color: #0f0f23;
                text-align: center;
                color: white;
                max-height: 14px;
            }
            QProgressBar::chunk {
                background-color: #e94560;
                border-radius: 2px;
            }
        """)
        self.progress_bar.hide()
        layout.addWidget(self.progress_bar)

    def update_progress(self, percentage: float):
        """Update download progress."""
        self.progress_bar.show()
        self.progress_bar.setValue(int(percentage))
        if percentage >= 100:
            QTimer.singleShot(1500, self.progress_bar.hide)

    def update_status(self, status: str):
        """Update status text."""
        self.status_label.setText(status)
        self.status_label.show()
        if "Error" in status:
            self.status_label.setStyleSheet("color: #ef4444; font-size: 11px; padding: 2px;")
        elif "Searching" in status or "Downloading" in status:
            self.status_label.setStyleSheet("color: #fbbf24; font-size: 11px; padding: 2px;")
            self.progress_bar.show()
        else:
            # Hide status after a delay for non-error statuses
            QTimer.singleShot(2000, self.status_label.hide)

    def enterEvent(self, event):
        """Mouse entered tile."""
        super().enterEvent(event)

    def leaveEvent(self, event):
        """Mouse left tile."""
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        """Toggle pause on click."""
        if event.button() == Qt.LeftButton and self.is_playing:
            self.is_paused = self.mpv_manager.toggle_pause(self.game.id)
            if self.is_paused:
                self.status_label.setText("⏸ Paused")
                self.status_label.setStyleSheet("color: #fbbf24; font-size: 11px; padding: 2px;")
                self.status_label.show()
            else:
                self.status_label.hide()
        else:
            super().mousePressEvent(event)

    def start_playback(self):
        """Start playing the trailer using MPV."""
        if self.is_playing:
            return

        try:
            if self.game.trailer_path and os.path.exists(self.game.trailer_path):
                # Get the native window ID for MPV embedding
                target = getattr(self, "video_embed", None) or self.video_container
                window_id = int(target.winId())
                if self.mpv_manager.play(self.game.id, self.game.trailer_path, window_id):
                    self.is_playing = True
        except Exception as e:
            print(f"Playback error: {e}")
            self.is_playing = False

    def stop_playback(self):
        """Stop playing the trailer."""
        if not self.is_playing:
            return

        try:
            self.mpv_manager.stop(self.game.id)
        except Exception as e:
            print(f"Stop playback error: {e}")
        finally:
            self.is_playing = False

    def recreate_video_container(self):
        """Recreate the native window used for MPV embedding.

        On Windows, MPV sometimes doesn't reliably re-embed into the same HWND after a stop/start.
        Creating a fresh native window handle ensures the next MPV process renders immediately.
        """
        try:
            # Preserve current styling
            old_host = getattr(self, "video_container", None)
            old_embed = getattr(self, "video_embed", None)
            old_style = old_embed.styleSheet() if old_embed else ""
            old_min = old_embed.minimumSize() if old_embed else None

            # Remove old widget from layout and delete it
            layout = getattr(self, "_layout", None) or self.layout()
            if old_host is not None and layout is not None:
                layout.removeWidget(old_host)
                old_host.setParent(None)
                old_host.deleteLater()
            if old_embed is not None:
                old_embed.setParent(None)
                old_embed.deleteLater()
            # Create a new container without bottom padding
            self.video_container = QWidget()
            video_layout = QVBoxLayout(self.video_container)
            video_layout.setContentsMargins(0, 0, 0, 0)
            video_layout.setSpacing(0)
            self.video_container.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
            self.video_container.setMinimumSize(0, 0)

            self.video_embed = RoundedEmbedWidget(radius_px=0, round_top_only=False)
            self.video_embed.setMinimumSize(0, 0)
            self.video_embed.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
            self.video_embed.setStyleSheet(old_style or "background-color: #000000; border: none; margin: 0px;")
            video_layout.addWidget(self.video_embed, stretch=1)
            # radius is set by theme application

            # Insert at the top (video is always first item)
            if layout is not None:
                layout.insertWidget(0, self.video_container, stretch=1)
        except Exception as e:
            print(f"recreate_video_container error: {e}")

    def contextMenuEvent(self, event):
        """Show context menu with trailer source and resolution options."""
        try:
            # Use current app theme if available
            main_win = self.window()
            theme = getattr(main_win, "current_theme", THEMES.get("midnight"))
            menu = QMenu(self)
            menu.setStyleSheet(f"""
                QMenu {{
                    background-color: {theme['tile_bg']};
                    color: {theme['text']};
                    border: 1px solid {theme['tile_border']};
                    padding: 6px;
                    border-radius: {theme.get('border_radius', '8px')};
                }}
                QMenu::item {{
                    padding: 6px 20px;
                    border-radius: {theme.get('border_radius', '8px')};
                }}
                QMenu::item:selected {{
                    background-color: {theme['accent']};
                    color: {theme['text']};
                }}
                QMenu::separator {{
                    height: 1px;
                    background: {theme['tile_border']};
                    margin: 6px 8px;
                }}
            """)

            # Trailer source submenu with 1st, 2nd, 3rd options
            source_menu = menu.addMenu("Trailer Source")

            ordinals = ["1st", "2nd", "3rd"]
            for i in range(3):
                if i < len(self.game.sources):
                    source = self.game.sources[i]
                    prefix = "✓ " if i == self.game.current_source_index else "  "
                    # Truncate title to fit in menu
                    title = source.title[:50] + "..." if len(source.title) > 50 else source.title
                    action = source_menu.addAction(f"{prefix}{ordinals[i]}: {title}")
                    action.triggered.connect(lambda checked, idx=i: self.request_source_change.emit(self.game.id, idx))
                else:
                    # Source not yet found
                    action = source_menu.addAction(f"  {ordinals[i]}: (searching...)")
                    action.setEnabled(False)

            # Add custom URL option
            source_menu.addSeparator()
            custom_action = source_menu.addAction("  Paste Custom URL...")
            custom_action.triggered.connect(lambda: self.request_custom_url.emit(self.game.id))

            # Resolution submenu
            current_res = getattr(getattr(main_win, "settings", None), "resolution", "720p")
            resolution_menu = menu.addMenu(f"Resolution [{current_res}]")
            for res in ["720p", "1080p", "4k"]:
                prefix = "✓ " if current_res == res else "  "
                action = resolution_menu.addAction(f"{prefix}{res}")
                action.triggered.connect(lambda checked, r=res: self.request_resolution_change.emit(self.game.id, r))

            resolution_menu.addSeparator()
            redownload_all_action = resolution_menu.addAction(f"Re-download all trailers at {current_res}")
            if hasattr(main_win, "redownload_all_trailers"):
                redownload_all_action.triggered.connect(main_win.redownload_all_trailers)

            # Theme submenu
            theme_menu = menu.addMenu("Looks / Themes")
            current_theme_id = getattr(getattr(main_win, "settings", None), "theme", "midnight")
            for theme_id, theme_data in THEMES.items():
                prefix = "✓ " if current_theme_id == theme_id else "  "
                action = theme_menu.addAction(f"{prefix}{theme_data['name']}")
                if hasattr(main_win, "set_theme"):
                    action.triggered.connect(lambda checked, t=theme_id: main_win.set_theme(t))

            menu.addSeparator()

            # Re-download option (useful for populating sources or changing resolution)
            redownload_action = menu.addAction("Re-download this trailer")
            redownload_action.triggered.connect(lambda: self.request_redownload.emit(self.game.id))

            menu.addSeparator()

            # Remove options
            remove_menu = menu.addMenu("Remove Game")
            remove_tile_action = remove_menu.addAction("Remove from grid (keep files)")
            remove_tile_action.triggered.connect(lambda: self.request_remove_game.emit(self.game.id, False))
            remove_all_action = remove_menu.addAction("Remove and delete trailer file")
            remove_all_action.triggered.connect(lambda: self.request_remove_game.emit(self.game.id, True))

            menu.exec(event.globalPos())
        except Exception as e:
            print(f"contextMenuEvent error: {e}")


# ============================================================================
# Main Window
# ============================================================================

class TrailerGridWindow(QMainWindow):
    """Main fullscreen window displaying the trailer grid."""

    def __init__(self):
        super().__init__()

        # Load settings
        self.settings = load_settings()

        # Initialize components
        self.games: dict[str, Game] = load_games()
        self.mpv_manager = MPVPlayerManager()
        self.downloader = TrailerDownloader(resolution=self.settings.resolution)
        self.tiles: dict[str, GameTile] = {}

        # Connect downloader signals (use QueuedConnection for thread safety)
        self.downloader.signals.progress.connect(self.on_download_progress, Qt.QueuedConnection)
        self.downloader.signals.finished.connect(self.on_download_finished, Qt.QueuedConnection)
        self.downloader.signals.status.connect(self.on_download_status, Qt.QueuedConnection)
        self.downloader.signals.sources_found.connect(self.on_sources_found, Qt.QueuedConnection)

        self.setup_ui()
        self.setup_window()
        self.apply_theme()
        self.rebuild_grid()

    def setup_window(self):
        """Configure the main window."""
        self.setWindowTitle("Game Trailer Grid")
        self.resize(1280, 720)  # Default windowed size
        self.setWindowFlags(Qt.Window)  # Standard window with title bar
        self.show()

    def apply_theme(self):
        """Apply the current theme to the window."""
        theme = THEMES.get(self.settings.theme, THEMES["midnight"])
        self.current_theme = theme

        # If theme requests acrylic, enable per-pixel transparency and Windows acrylic blur.
        wants_acrylic = bool(theme.get("acrylic"))
        if wants_acrylic:
            # Qt needs translucency enabled to let DWM acrylic show through
            self.setAttribute(Qt.WA_TranslucentBackground, True)
            if self.centralWidget() is not None:
                self.centralWidget().setAttribute(Qt.WA_TranslucentBackground, True)
                self.centralWidget().setStyleSheet("background: transparent;")
            self.setStyleSheet("background: transparent;")

            try:
                hwnd = int(self.winId())
                set_win11_acrylic(
                    hwnd,
                    enabled=True,
                    tint_hex=str(theme.get("acrylic_tint", "#101418")),
                    opacity=float(theme.get("acrylic_opacity", 0.65)),
                )
            except Exception as e:
                print(f"Failed to enable acrylic: {e}")
        else:
            # Disable translucency and acrylic
            self.setAttribute(Qt.WA_TranslucentBackground, False)
            if self.centralWidget() is not None:
                self.centralWidget().setAttribute(Qt.WA_TranslucentBackground, False)
            try:
                hwnd = int(self.winId())
                set_win11_acrylic(hwnd, enabled=False)
            except Exception:
                pass
            self.setStyleSheet(f"background-color: {theme['background']};")

        # Update instructions label if it exists
        if hasattr(self, 'instructions_label'):
            self.instructions_label.setStyleSheet(f"""
                color: {theme['text_secondary']};
                font-size: 18px;
                padding: 30px;
                border: 3px dashed {theme['tile_border']};
                border-radius: 20px;
                background-color: {theme['tile_bg']};
            """)

    def setup_ui(self):
        """Set up the main UI."""
        central_widget = QWidget()
        self.setCentralWidget(central_widget)

        main_layout = QVBoxLayout(central_widget)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        # Instructions label (shows when no games added)
        self.instructions_label = QLabel(
            "GAME TRAILER GRID\n\n"
            "Drag and drop game folders, shortcuts (.lnk), or executables (.exe) here\n\n"
            "Hover over a game to play trailer | Right-click for options | Esc to exit"
        )
        self.instructions_label.setAlignment(Qt.AlignCenter)
        self.instructions_label.setStyleSheet("""
            color: #aaa;
            font-size: 18px;
            padding: 30px;
            border: 2px dashed #333;
            border-radius: 8px;
            background-color: #111;
        """)
        main_layout.addWidget(self.instructions_label, stretch=1)

        # Grid container
        self.grid_container = QWidget()
        self.grid_layout = QGridLayout(self.grid_container)
        self.grid_layout.setContentsMargins(0, 0, 0, 0)
        self.grid_layout.setSpacing(0)
        main_layout.addWidget(self.grid_container, stretch=1)

        # Enable drag and drop
        self.setAcceptDrops(True)

    def rebuild_grid(self):
        """Rebuild the grid layout based on current games."""
        # Clear existing tiles
        for tile in self.tiles.values():
            tile.stop_playback()
            tile.deleteLater()
        self.tiles.clear()

        # Clear grid layout
        while self.grid_layout.count():
            item = self.grid_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        if not self.games:
            self.instructions_label.show()
            return

        self.instructions_label.hide()

        # Reset old row and column stretch constraints
        for r in range(self.grid_layout.rowCount()):
            self.grid_layout.setRowStretch(r, 0)
        for c in range(self.grid_layout.columnCount()):
            self.grid_layout.setColumnStretch(c, 0)

        # Calculate grid dimensions
        n = len(self.games)
        cols = math.ceil(math.sqrt(n))
        rows = math.ceil(n / cols)

        # Create tiles
        for idx, (game_id, game) in enumerate(self.games.items()):
            row = idx // cols
            col = idx % cols

            tile = GameTile(game, self.mpv_manager)
            tile.request_source_change.connect(self.change_trailer_source)
            tile.request_custom_url.connect(self.add_custom_url)
            tile.request_remove_game.connect(self.remove_game)
            tile.request_redownload.connect(self.redownload_single_trailer)
            tile.request_resolution_change.connect(self.set_resolution_and_redownload)

            # Apply theme to tile
            self.apply_theme_to_tile(tile)

            self.tiles[game_id] = tile
            self.grid_layout.addWidget(tile, row, col)

        # Enforce equal stretch for all rows and columns
        for r in range(rows):
            self.grid_layout.setRowStretch(r, 1)
        for c in range(cols):
            self.grid_layout.setColumnStretch(c, 1)

        # Auto-start all videos after a short delay to let widgets initialize
        QTimer.singleShot(500, self.start_all_videos)

    def start_all_videos(self):
        """Start playback for all tiles that have trailers."""
        for tile in self.tiles.values():
            if tile.game.trailer_path and os.path.exists(tile.game.trailer_path):
                tile.start_playback()

    # ========================================================================
    # Drag and Drop
    # ========================================================================

    def dragEnterEvent(self, event: QDragEnterEvent):
        """Accept drag events with file URLs."""
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent):
        """Handle dropped files."""
        for url in event.mimeData().urls():
            file_path = url.toLocalFile()
            self.process_dropped_item(file_path)

    def process_dropped_item(self, file_path: str):
        """Process a dropped file or folder."""
        path = Path(file_path)

        if path.suffix.lower() == ".lnk":
            game_name = extract_game_name_from_lnk(file_path)
        elif path.suffix.lower() == ".exe":
            game_name = extract_game_name_from_exe(file_path)
        elif path.is_dir():
            game_name = extract_game_name_from_folder(file_path)
        else:
            return  # Unsupported file type

        if not game_name:
            return

        game_id = generate_game_id(game_name)

        # Check if game already exists
        if game_id in self.games:
            return

        # Create new game entry
        game = Game(
            id=game_id,
            name=game_name,
            shortcut_path=file_path,
            sources=[],
            current_source_index=0,
            trailer_path=trailer_path_for(game_id, 0)
        )

        self.games[game_id] = game
        save_games(self.games)

        # Rebuild grid and start downloading trailer
        self.rebuild_grid()
        self.downloader.search_and_download(game_id, game_name, game.trailer_path)

    # ========================================================================
    # Download Handlers
    # ========================================================================

    def on_download_status(self, game_id: str, status: str):
        """Handle download status update."""
        if game_id in self.tiles:
            self.tiles[game_id].update_status(status)

    def on_download_progress(self, game_id: str, percentage: float):
        """Handle download progress update."""
        if game_id in self.tiles:
            self.tiles[game_id].update_progress(percentage)

    def on_download_finished(self, game_id: str, success: bool, message: str):
        """Handle download completion."""
        if game_id not in self.games:
            return

        game = self.games[game_id]
        # Determine which source was requested (if any)
        source_index = None
        if hasattr(self.downloader, "pending_source_index"):
            source_index = self.downloader.pending_source_index.pop(game_id, None)

        if success:
            game.trailer_path = message  # message contains the path on success
            # Update source cache info if we know which source
            if source_index is not None and 0 <= source_index < len(game.sources):
                game.current_source_index = source_index
                game.sources[source_index].downloaded = True
                game.sources[source_index].local_path = message
            save_games(self.games)
            if game_id in self.tiles:
                tile = self.tiles[game_id]
                tile.game = game  # Update tile's game reference with new path
                tile.update_status("Ready")

                # Fast-path: if MPV is already running in this tile, swap the file instantly
                if tile.is_playing and self.mpv_manager.loadfile(game_id, game.trailer_path):
                    return

                # Force stop any existing playback (even if tile thinks it's stopped)
                self.mpv_manager.stop(game_id)
                tile.is_playing = False

                # Recreate embed window to ensure immediate render
                tile.recreate_video_container()

                QTimer.singleShot(1000, tile.start_playback)
        else:
            print(f"Download failed for {game.name}: {message}")
            if game_id in self.tiles:
                self.tiles[game_id].update_status(f"Error: {message[:30]}")

    def on_sources_found(self, game_id: str, sources_data: list):
        """Handle when YouTube sources are found."""
        if game_id not in self.games:
            return

        game = self.games[game_id]

        # Store the sources
        game.sources = [TrailerSource(**s) for s in sources_data]
        save_games(self.games)

        print(f"Sources found for {game.name}: {len(sources_data)} sources")

        # Update the tile's game reference so context menu shows sources
        if game_id in self.tiles:
            self.tiles[game_id].game = game

    # ========================================================================
    # Trailer Source Management
    # ========================================================================

    def change_trailer_source(self, game_id: str, source_index: int):
        """Change to a different trailer source."""
        if game_id not in self.games:
            return

        game = self.games[game_id]

        if source_index >= len(game.sources):
            return

        # Stop current playback
        if game_id in self.tiles:
            self.tiles[game_id].stop_playback()
            # Also force stop mpv process and reset flag to avoid stale state
            self.mpv_manager.stop(game_id)
            self.tiles[game_id].is_playing = False

        source = game.sources[source_index]

        # If already downloaded locally, switch immediately without re-download
        if source.downloaded and source.local_path and os.path.exists(source.local_path):
            game.current_source_index = source_index
            game.trailer_path = source.local_path
            save_games(self.games)
            if game_id in self.tiles:
                tile = self.tiles[game_id]
                tile.game = game
                tile.update_status("Ready")
                # Fast-path: tell existing MPV to load the new file
                if tile.is_playing and self.mpv_manager.loadfile(game_id, game.trailer_path):
                    return

                # Fallback: restart mpv rendering
                self.mpv_manager.stop(game_id)
                tile.is_playing = False
                tile.recreate_video_container()
                QTimer.singleShot(200, tile.start_playback)
            return

        # Not cached: stop playback and download
        if game_id in self.tiles:
            self.tiles[game_id].stop_playback()
            self.mpv_manager.stop(game_id)
            self.tiles[game_id].is_playing = False
        game.current_source_index = source_index
        # Set target path for this source before download to keep files distinct
        target_path = trailer_path_for(game_id, source_index)
        game.trailer_path = target_path
        save_games(self.games)
        self.downloader.download_from_url(
            game_id,
            source.url,
            target_path,
            source_index=source_index
        )

    def redownload_single_trailer(self, game_id: str):
        """Re-download a single game's trailer."""
        if game_id not in self.games:
            return

        game = self.games[game_id]

        # Stop current playback
        if game_id in self.tiles:
            self.tiles[game_id].stop_playback()
            self.mpv_manager.stop(game_id)
            self.tiles[game_id].is_playing = False

        # Delete existing trailer file
        if game.trailer_path and os.path.exists(game.trailer_path):
            try:
                os.remove(game.trailer_path)
            except Exception as e:
                print(f"Error deleting trailer: {e}")

        source_idx = game.current_source_index
        if game.sources and source_idx < len(game.sources):
            target_path = trailer_path_for(game_id, source_idx)
            game.trailer_path = target_path
            self.downloader.download_from_url(
                game_id,
                game.sources[source_idx].url,
                target_path,
                source_index=source_idx
            )
        else:
            # No sources yet or reset: search and download
            target_path = trailer_path_for(game_id, 0)
            game.trailer_path = target_path
            self.downloader.search_and_download(
                game_id,
                game.name,
                target_path,
                source_index=0
            )

    def add_custom_url(self, game_id: str):
        """Add a custom YouTube URL for a game."""
        if game_id not in self.games:
            return

        url, ok = QInputDialog.getText(
            self,
            "Custom Trailer URL",
            "Enter YouTube URL:",
            text="https://www.youtube.com/watch?v="
        )

        if ok and url:
            game = self.games[game_id]

            # Add as new source
            new_source = TrailerSource(url=url, title="Custom URL", downloaded=False)
            game.sources.append(new_source)
            game.current_source_index = len(game.sources) - 1
            # Set unique target path for this custom source
            game.trailer_path = trailer_path_for(game_id, game.current_source_index)
            save_games(self.games)

            # Stop current playback and download
            if game_id in self.tiles:
                self.tiles[game_id].stop_playback()

            self.downloader.download_from_url(
                game_id,
                url,
                game.trailer_path,
                source_index=game.current_source_index
            )

    def remove_game(self, game_id: str, delete_files: bool):
        """Remove a game from the grid."""
        if game_id not in self.games:
            return

        game = self.games[game_id]

        # Stop playback
        if game_id in self.tiles:
            self.tiles[game_id].stop_playback()

        # Delete trailer file if requested
        if delete_files and game.trailer_path and os.path.exists(game.trailer_path):
            try:
                os.remove(game.trailer_path)
            except Exception as e:
                print(f"Error deleting trailer file: {e}")

        # Remove from games dict
        del self.games[game_id]
        save_games(self.games)

        # Rebuild grid
        self.rebuild_grid()

    def apply_theme_to_tile(self, tile: GameTile):
        """Apply current theme to a tile."""
        theme = self.current_theme

        tile.setStyleSheet(f"""
            GameTile {{
                background-color: {theme['tile_bg']};
                border: none;
                margin: 0px;
                padding: 0px;
            }}
        """)

        layout = tile.layout()
        if layout is not None:
            layout.setContentsMargins(0, 0, 0, 0)
            layout.setSpacing(0)

        if hasattr(tile, 'video_container') and tile.video_container is not None:
            tile.video_container.setStyleSheet(f"""
                background-color: {theme['tile_bg']};
                border: none;
                margin: 0px;
                padding: 0px;
            """)

        embed = getattr(tile, 'video_embed', None)
        if embed is not None:
            embed.setStyleSheet(f"""
                background-color: {theme['background']};
                border: none;
                margin: 0px;
                padding: 0px;
            """)
            if hasattr(embed, 'set_radius'):
                embed.set_radius(0)

        tile.name_label.setStyleSheet(f"""
            color: {theme['text']};
            font-size: 13px;
            font-weight: 600;
            padding: 3px 6px;
            background-color: {theme['tile_bg']};
            border: none;
            margin: 0px;
        """)

    # ========================================================================
    # Global Context Menu (right-click on empty space)
    # ========================================================================

    def contextMenuEvent(self, event):
        """Show global context menu with settings."""
        # Check if click is on a tile - if so, let the tile handle it
        widget = self.childAt(event.pos())
        if widget:
            parent = widget
            while parent:
                if isinstance(parent, GameTile):
                    return  # Let tile handle its own context menu
                parent = parent.parent()

        theme = self.current_theme
        menu = QMenu(self)
        menu.setStyleSheet(f"""
            QMenu {{
                background-color: {theme['tile_bg']};
                color: {theme['text']};
                border: 1px solid {theme['tile_border']};
            }}
            QMenu::item:selected {{
                background-color: {theme['accent']};
            }}
        """)

        # Resolution submenu
        resolution_menu = menu.addMenu(f"Download Resolution [{self.settings.resolution}]")
        for res in ["720p", "1080p", "4k"]:
            prefix = "✓ " if self.settings.resolution == res else "  "
            action = resolution_menu.addAction(f"{prefix}{res}")
            action.triggered.connect(lambda checked, r=res: self.set_resolution(r))

        resolution_menu.addSeparator()
        redownload_action = resolution_menu.addAction(f"Re-download all at {self.settings.resolution}")
        redownload_action.triggered.connect(self.redownload_all_trailers)

        # Theme submenu
        theme_menu = menu.addMenu("Looks / Themes")
        for theme_id, theme_data in THEMES.items():
            prefix = "✓ " if self.settings.theme == theme_id else ""
            action = theme_menu.addAction(f"{prefix}{theme_data['name']}")
            action.triggered.connect(lambda checked, t=theme_id: self.set_theme(t))

        menu.addSeparator()

        # Exit option
        exit_action = menu.addAction("Exit (Esc)")
        exit_action.triggered.connect(self.close)

        menu.exec(event.globalPos())

    def set_resolution(self, resolution: str):
        """Set download resolution."""
        self.settings.resolution = resolution
        self.downloader.resolution = resolution
        save_settings(self.settings)

    def set_resolution_and_redownload(self, game_id: str, resolution: str):
        """Set resolution and immediately re-download this trailer."""
        self.set_resolution(resolution)
        self.redownload_single_trailer(game_id)

    def redownload_all_trailers(self):
        """Re-download all trailers at the current resolution setting."""
        for game_id, game in self.games.items():
            if game_id in self.tiles:
                self.tiles[game_id].stop_playback()
                self.mpv_manager.stop(game_id)
                self.tiles[game_id].is_playing = False

            # Delete existing trailer file
            if game.trailer_path and os.path.exists(game.trailer_path):
                try:
                    os.remove(game.trailer_path)
                except Exception as e:
                    print(f"Error deleting trailer: {e}")

            # Re-download from current source
            source_idx = game.current_source_index
            if game.sources and source_idx < len(game.sources):
                target_path = trailer_path_for(game_id, source_idx)
                game.trailer_path = target_path
                self.downloader.download_from_url(
                    game_id,
                    game.sources[source_idx].url,
                    target_path,
                    source_index=source_idx
                )
            else:
                target_path = trailer_path_for(game_id, 0)
                game.trailer_path = target_path
                self.downloader.search_and_download(
                    game_id,
                    game.name,
                    target_path,
                    source_index=0
                )

    def set_theme(self, theme_id: str):
        """Set UI theme."""
        self.settings.theme = theme_id
        save_settings(self.settings)
        self.apply_theme()
        self.rebuild_grid()

    # ========================================================================
    # Keyboard Controls
    # ========================================================================

    def keyPressEvent(self, event: QKeyEvent):
        """Handle keyboard input."""
        if event.key() == Qt.Key_Escape:
            self.close()
        elif event.key() == Qt.Key_Space:
            self.pause_all_videos()
        else:
            super().keyPressEvent(event)

    def pause_all_videos(self):
        """Toggle pause state for all videos."""
        is_paused = self.mpv_manager.toggle_pause_all()

        # Update UI for all tiles that are currently playing
        for tile in self.tiles.values():
            if tile.is_playing:
                tile.is_paused = is_paused
                if is_paused:
                    tile.status_label.setText("⏸ Paused")
                    tile.status_label.setStyleSheet("color: #fbbf24; font-size: 11px; padding: 2px;")
                    tile.status_label.show()
                else:
                    tile.status_label.hide()

    def closeEvent(self, event):
        """Clean up resources on close."""
        self.mpv_manager.cleanup()
        save_games(self.games)
        event.accept()


# ============================================================================
# Entry Point
# ============================================================================

def exception_hook(exctype, value, tb):
    """Global exception handler to print errors."""
    import traceback
    print("=" * 50)
    print("CRASH DETECTED:")
    traceback.print_exception(exctype, value, tb)
    print("=" * 50)
    sys.__excepthook__(exctype, value, tb)

def main():
    # Install global exception handler
    sys.excepthook = exception_hook

    from PySide6.QtGui import QGuiApplication
    try:
        QGuiApplication.setHighDpiScaleFactorRoundingPolicy(
            Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
        )
    except Exception:
        pass

    app = QApplication(sys.argv)
    app.setStyle("Fusion")

    # Set dark palette
    from PySide6.QtGui import QPalette, QColor
    palette = QPalette()
    palette.setColor(QPalette.Window, QColor(15, 15, 35))
    palette.setColor(QPalette.WindowText, QColor(234, 234, 234))
    palette.setColor(QPalette.Base, QColor(26, 26, 46))
    palette.setColor(QPalette.AlternateBase, QColor(22, 33, 62))
    palette.setColor(QPalette.ToolTipBase, QColor(234, 234, 234))
    palette.setColor(QPalette.ToolTipText, QColor(234, 234, 234))
    palette.setColor(QPalette.Text, QColor(234, 234, 234))
    palette.setColor(QPalette.Button, QColor(26, 26, 46))
    palette.setColor(QPalette.ButtonText, QColor(234, 234, 234))
    palette.setColor(QPalette.BrightText, QColor(233, 69, 96))
    palette.setColor(QPalette.Highlight, QColor(233, 69, 96))
    palette.setColor(QPalette.HighlightedText, QColor(15, 15, 35))
    app.setPalette(palette)

    try:
        window = TrailerGridWindow()
        sys.exit(app.exec())
    except Exception as e:
        import traceback
        print(f"Fatal error: {e}")
        traceback.print_exc()


if __name__ == "__main__":
    main()
