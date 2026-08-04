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
import time
import random
import threading
import subprocess
import ctypes
from ctypes import wintypes
from pathlib import Path
from typing import Optional
from dataclasses import dataclass, field, asdict

import yt_dlp
import pylnk3

from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QGridLayout, QVBoxLayout, QHBoxLayout,
    QLabel, QProgressBar, QMenu, QInputDialog, QMessageBox, QFrame, QFileDialog, QSlider,
    QWidgetAction, QStyle, QStyleOptionSlider, QPushButton
)
from PySide6.QtWidgets import QSizePolicy
from PySide6.QtCore import Qt, Signal, QObject, QTimer, QUrl, QMimeData, QRectF, QPoint
from PySide6.QtGui import (
    QDragEnterEvent, QDropEvent, QKeyEvent, QPixmap, QImage, QPainterPath, QRegion,
    QDesktopServices
)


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
                gdi32.CombineRgn(wintypes.HRGN(hrgn), wintypes.HRGN(hrgn), wintypes.HRGN(hrgn_rect), RGN_OR)
                gdi32.DeleteObject(wintypes.HGDIOBJ(hrgn_rect))

        ok = user32.SetWindowRgn(wintypes.HWND(hwnd), wintypes.HRGN(hrgn), True)
        if not ok:
            # If SetWindowRgn fails, we own the region and must free it.
            gdi32.DeleteObject(wintypes.HGDIOBJ(hrgn))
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
    cookies_file: str = ""  # Path to a Netscape-format cookies.txt (for age-restricted videos)

# Dark themes collection
THEMES = {
    "midnight": {
        "name": "Midnight",
        "background": "#0f0f23",
        "tile_bg": "#1a1a2e",
        "tile_border": "#16213e",
        "accent": "#e94560",
        "text": "#ffffff",
        "text_secondary": "#888888",
        "border_radius": "8px",
        "tile_margin": "3px",
    },
    "carbon": {
        "name": "Carbon",
        "background": "#121212",
        "tile_bg": "#1e1e1e",
        "tile_border": "#333333",
        "accent": "#bb86fc",
        "text": "#e1e1e1",
        "text_secondary": "#808080",
        "border_radius": "8px",
        "tile_margin": "3px",
    },
    "ocean": {
        "name": "Ocean Deep",
        "background": "#0a1628",
        "tile_bg": "#112240",
        "tile_border": "#1d3557",
        "accent": "#64ffda",
        "text": "#ccd6f6",
        "text_secondary": "#8892b0",
        "border_radius": "8px",
        "tile_margin": "3px",
    },
    "forest": {
        "name": "Forest Night",
        "background": "#0d1f0d",
        "tile_bg": "#1a2f1a",
        "tile_border": "#2d4a2d",
        "accent": "#98c379",
        "text": "#d4e4d4",
        "text_secondary": "#7a9f7a",
        "border_radius": "8px",
        "tile_margin": "3px",
    },
    "ember": {
        "name": "Ember Glow",
        "background": "#1a0a0a",
        "tile_bg": "#2d1515",
        "tile_border": "#4a2020",
        "accent": "#ff6b35",
        "text": "#f5e6e0",
        "text_secondary": "#a08080",
        "border_radius": "8px",
        "tile_margin": "3px",
    },
    "nord": {
        "name": "Nord",
        "background": "#2e3440",
        "tile_bg": "#3b4252",
        "tile_border": "#434c5e",
        "accent": "#88c0d0",
        "text": "#eceff4",
        "text_secondary": "#d8dee9",
        "border_radius": "8px",
        "tile_margin": "3px",
    },
    # OLED-optimized themes (true black backgrounds)
    "oled_pure": {
        "name": "OLED Pure Black",
        "background": "#000000",
        "tile_bg": "#0a0a0a",
        "tile_border": "#1a1a1a",
        "accent": "#00ff88",
        "text": "#ffffff",
        "text_secondary": "#666666",
        "border_radius": "12px",
        "tile_margin": "6px",
    },
    "oled_neon": {
        "name": "OLED Neon",
        "background": "#000000",
        "tile_bg": "#050510",
        "tile_border": "#ff00ff",
        "accent": "#00ffff",
        "text": "#ffffff",
        "text_secondary": "#888888",
        "border_radius": "16px",
        "tile_margin": "8px",
    },
    "oled_crimson": {
        "name": "OLED Crimson",
        "background": "#000000",
        "tile_bg": "#0d0000",
        "tile_border": "#330000",
        "accent": "#ff2244",
        "text": "#ffcccc",
        "text_secondary": "#663333",
        "border_radius": "4px",
        "tile_margin": "2px",
    },
    "oled_minimal": {
        "name": "OLED Minimal",
        "background": "#000000",
        "tile_bg": "#000000",
        "tile_border": "#222222",
        "accent": "#ffffff",
        "text": "#ffffff",
        "text_secondary": "#444444",
        "border_radius": "0px",
        "tile_margin": "1px",
    },
    "oled_aurora": {
        "name": "OLED Aurora",
        "background": "#000000",
        "tile_bg": "#000805",
        "tile_border": "#004433",
        "accent": "#00ff99",
        "text": "#ccffee",
        "text_secondary": "#336655",
        "border_radius": "20px",
        "tile_margin": "10px",
    },

    # Windows 11-inspired dark acrylic (pseudo-acrylic via translucency + subtle borders)
    "win11_acrylic_smoke": {
        "name": "Win11 Acrylic (Smoke)",
        "background": "rgba(0, 0, 0, 0)",
        "tile_bg": "rgba(24, 26, 30, 0.62)",
        "tile_border": "rgba(255, 255, 255, 0.10)",
        "accent": "#60cdff",
        "text": "#ffffff",
        "text_secondary": "rgba(255, 255, 255, 0.70)",
        "border_radius": "12px",
        "tile_margin": "6px",
        "acrylic": True,
        "acrylic_tint": "#0c0f14",
        "acrylic_opacity": 0.72,
    },
    "win11_acrylic_slate": {
        "name": "Win11 Acrylic (Slate)",
        "background": "rgba(0, 0, 0, 0)",
        "tile_bg": "rgba(18, 22, 28, 0.70)",
        "tile_border": "rgba(255, 255, 255, 0.09)",
        "accent": "#8aa0ff",
        "text": "#ffffff",
        "text_secondary": "rgba(255, 255, 255, 0.68)",
        "border_radius": "12px",
        "tile_margin": "6px",
        "acrylic": True,
        "acrylic_tint": "#101521",
        "acrylic_opacity": 0.70,
    },
    "win11_acrylic_ice": {
        "name": "Win11 Acrylic (Ice)",
        "background": "rgba(0, 0, 0, 0)",
        "tile_bg": "rgba(30, 34, 40, 0.55)",
        "tile_border": "rgba(255, 255, 255, 0.12)",
        "accent": "#a7f3ff",
        "text": "#ffffff",
        "text_secondary": "rgba(255, 255, 255, 0.72)",
        "border_radius": "14px",
        "tile_margin": "6px",
        "acrylic": True,
        "acrylic_tint": "#0f1317",
        "acrylic_opacity": 0.62,
    },
    "win11_acrylic_teal": {
        "name": "Win11 Acrylic (Teal)",
        "background": "rgba(0, 0, 0, 0)",
        "tile_bg": "rgba(16, 24, 24, 0.70)",
        "tile_border": "rgba(255, 255, 255, 0.10)",
        "accent": "#5eead4",
        "text": "#ffffff",
        "text_secondary": "rgba(255, 255, 255, 0.68)",
        "border_radius": "12px",
        "tile_margin": "6px",
        "acrylic": True,
        "acrylic_tint": "#081514",
        "acrylic_opacity": 0.70,
    },
    "win11_acrylic_rose": {
        "name": "Win11 Acrylic (Rose)",
        "background": "rgba(0, 0, 0, 0)",
        "tile_bg": "rgba(26, 16, 20, 0.70)",
        "tile_border": "rgba(255, 255, 255, 0.10)",
        "accent": "#fb7185",
        "text": "#ffffff",
        "text_secondary": "rgba(255, 255, 255, 0.68)",
        "border_radius": "12px",
        "tile_margin": "6px",
        "acrylic": True,
        "acrylic_tint": "#1a0b10",
        "acrylic_opacity": 0.70,
    },

    # ----------------------------------------------------------------------
    # Modern redesign themes. Each has a "design" key that changes the actual
    # layout/styling of tiles, not just the colors:
    #   classic  - flat tiles, overlay label (original look)
    #   framed   - tile frame + accent top bar, video inset, left accent label
    #   neon     - near-black tiles with glowing accent border + accent label
    #   glass    - translucent frosted tiles on a gradient background
    #   minimal  - no tile chrome, full-bleed video, centered hover label
    # ----------------------------------------------------------------------

    "carbon_framed": {
        "name": "Carbon Framed",
        "background": "#16181d",
        "tile_bg": "#1f232b",
        "tile_border": "#3a3f4a",
        "accent": "#ff7a59",
        "text": "#f2f4f8",
        "text_secondary": "#8b92a0",
        "border_radius": "0px",
        "tile_margin": "8px",
        "design": "framed",
    },
    "cobalt_framed": {
        "name": "Cobalt Framed",
        "background": "#10131c",
        "tile_bg": "#1a2030",
        "tile_border": "#2e3a55",
        "accent": "#4d8dff",
        "text": "#eef3ff",
        "text_secondary": "#8293b5",
        "border_radius": "0px",
        "tile_margin": "8px",
        "design": "framed",
    },
    "aurora_neon": {
        "name": "Aurora Neon",
        "background_gradient": ["#050510", "#0b1230"],
        "background": "#0b1230",
        "tile_bg": "#0d1022",
        "tile_border": "#00e5ff",
        "accent": "#00e5ff",
        "text": "#eafcff",
        "text_secondary": "#6f8f9f",
        "border_radius": "0px",
        "tile_margin": "8px",
        "design": "neon",
    },
    "crimson_neon": {
        "name": "Crimson Neon",
        "background_gradient": ["#120006", "#200018"],
        "background": "#180014",
        "tile_bg": "#11000f",
        "tile_border": "#ff2d55",
        "accent": "#ff2d55",
        "text": "#fff0f2",
        "text_secondary": "#b06a78",
        "border_radius": "0px",
        "tile_margin": "8px",
        "design": "neon",
    },
    "emerald_neon": {
        "name": "Emerald Neon",
        "background_gradient": ["#001209", "#00301d"],
        "background": "#00241a",
        "tile_bg": "#001a12",
        "tile_border": "#00ffa3",
        "accent": "#00ffa3",
        "text": "#eafff5",
        "text_secondary": "#6fb59a",
        "border_radius": "0px",
        "tile_margin": "8px",
        "design": "neon",
    },
    "glass_aurora": {
        "name": "Glass Aurora",
        "background_gradient": ["#070b18", "#123047"],
        "background": "#0d1a28",
        "tile_bg": "rgba(255, 255, 255, 0.05)",
        "tile_border": "rgba(255, 255, 255, 0.14)",
        "accent": "#7ef0d0",
        "text": "#f0fffb",
        "text_secondary": "rgba(255, 255, 255, 0.65)",
        "border_radius": "0px",
        "tile_margin": "10px",
        "design": "glass",
    },
    "glass_violet": {
        "name": "Glass Violet",
        "background_gradient": ["#120722", "#2a1145"],
        "background": "#1a0b2e",
        "tile_bg": "rgba(255, 255, 255, 0.05)",
        "tile_border": "rgba(255, 255, 255, 0.14)",
        "accent": "#c7a5ff",
        "text": "#f6efff",
        "text_secondary": "rgba(255, 255, 255, 0.65)",
        "border_radius": "0px",
        "tile_margin": "10px",
        "design": "glass",
    },
    "glass_ember": {
        "name": "Glass Ember",
        "background_gradient": ["#1c0803", "#3b1608"],
        "background": "#231005",
        "tile_bg": "rgba(255, 255, 255, 0.05)",
        "tile_border": "rgba(255, 255, 255, 0.13)",
        "accent": "#ffb066",
        "text": "#fff4e8",
        "text_secondary": "rgba(255, 255, 255, 0.60)",
        "border_radius": "0px",
        "tile_margin": "10px",
        "design": "glass",
    },
    "minimal_pure": {
        "name": "Minimal Pure",
        "background": "#0d0d0d",
        "tile_bg": "transparent",
        "tile_border": "#262626",
        "accent": "#ffffff",
        "text": "#ffffff",
        "text_secondary": "#6a6a6a",
        "border_radius": "0px",
        "tile_margin": "4px",
        "design": "minimal",
    },
    "minimal_graphite": {
        "name": "Minimal Graphite",
        "background": "#17191c",
        "tile_bg": "transparent",
        "tile_border": "#2c2f34",
        "accent": "#e6b45a",
        "text": "#f0f1f3",
        "text_secondary": "#7c818a",
        "border_radius": "0px",
        "tile_margin": "4px",
        "design": "minimal",
    },
}


# ============================================================================
# Configuration & Paths
# ============================================================================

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
            theme=data.get("theme", "midnight"),
            cookies_file=data.get("cookies_file", "")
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


class _YdlLogCapture:
    """Collect yt-dlp error lines so we can show helpful hints (e.g. age gate)."""
    def __init__(self):
        self.errors: list[str] = []
    def debug(self, msg):
        pass
    def info(self, msg):
        pass
    def warning(self, msg):
        pass
    def error(self, msg):
        self.errors.append(str(msg))


class TrailerDownloader:
    """Handles searching and downloading trailers from YouTube."""
    
    def __init__(self, resolution: str = "720p", cookies_file: str = ""):
        self.signals = DownloadSignals()
        self.resolution = resolution
        self.cookies_file = cookies_file
        self.pending_source_index: dict[str, Optional[int]] = {}
    
    def get_format_string(self) -> str:
        """Get yt-dlp format string based on resolution setting."""
        if self.resolution == "4k":
            return "best[height<=2160][ext=mp4]/best[height<=2160]/best"
        elif self.resolution == "1080p":
            return "best[height<=1080][ext=mp4]/best[height<=1080]/best"
        else:  # 720p default
            return "best[height<=720][ext=mp4]/best[height<=720]/best"

    def _make_opts(self, output_template: str, progress_hook=None, logger=None, **extra) -> dict:
        """Build shared yt-dlp download options.

        Includes embedded/anonymous player clients that bypass YouTube's age gate
        for many videos, plus an optional cookies file for fully age-restricted
        content that requires sign-in.
        """
        opts = {
            "format": self.get_format_string(),
            "outtmpl": output_template + ".%(ext)s",
            "quiet": True,
            "no_warnings": True,
            "noplaylist": True,
            "ignoreerrors": True,
            # Embedded/anonymous clients often get past "Sign in to confirm your age".
            "extractor_args": {
                "youtube": {
                    "player_client": ["tv_embedded", "web_embedded", "android_vr", "android", "ios"],
                }
            },
        }
        if logger is not None:
            opts["logger"] = logger
        if progress_hook is not None:
            opts["progress_hooks"] = [progress_hook]
        cookies = getattr(self, "cookies_file", "")
        if cookies and os.path.exists(cookies):
            opts["cookiefile"] = cookies
        opts.update(extra)
        return opts

    def _download_one(self, game_id: str, url: str, target_path: str, extra_opts=None):
        """Download a single URL to target_path.

        Returns (success, final_path, error_summary). Errors (including the
        YouTube age-gate) are captured so the caller can fall back to another
        source instead of failing the whole download.
        """
        output_template = target_path.replace(".mp4", "")
        trailers_dir = os.path.dirname(target_path)
        logger = _YdlLogCapture()

        def progress_hook(d):
            if d["status"] == "downloading":
                total = d.get("total_bytes") or d.get("total_bytes_estimate", 0)
                downloaded = d.get("downloaded_bytes", 0)
                if total > 0:
                    percentage = (downloaded / total) * 100
                    self.signals.progress.emit(game_id, percentage)
            elif d["status"] == "finished":
                self.signals.progress.emit(game_id, 95)  # Merging...

        ydl_opts = self._make_opts(output_template, progress_hook=progress_hook, logger=logger)
        if extra_opts:
            ydl_opts.update(extra_opts)
        self.signals.status.emit(game_id, "Downloading trailer...")

        if os.path.exists(target_path):
            try:
                os.remove(target_path)
            except OSError:
                pass

        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                ydl.download([url])
        except Exception as e:
            return False, "", str(e)[:160]

        final_path = output_template + ".mp4"
        if not os.path.exists(final_path):
            # yt-dlp may have picked a different extension
            base = os.path.basename(output_template)
            for f in os.listdir(trailers_dir):
                if f.startswith(base) and f.endswith((".mp4", ".webm", ".mkv")):
                    final_path = os.path.join(trailers_dir, f)
                    break

        if os.path.exists(final_path):
            return True, final_path, ""
        err = logger.errors[-1] if logger.errors else "File not found after download"
        return False, "", err
    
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

                # Try the requested source first, then fall back to the others.
                # This automatically works around age-restricted/blocked videos.
                order = list(range(len(sources_data)))
                if 0 <= source_index < len(order):
                    order.remove(source_index)
                    order.insert(0, source_index)

                last_error = ""
                for idx in order:
                    target_path = trailer_path_for(game_id, idx)
                    ok, final_path, err = self._download_one(game_id, sources_data[idx]["url"], target_path)
                    if ok:
                        self.pending_source_index[game_id] = idx
                        self.signals.progress.emit(game_id, 100)
                        self.signals.finished.emit(game_id, True, final_path)
                        return
                    last_error = err
                    print(f"Source {idx + 1} failed for {game_name}: {err}")

                # All sources failed. If the cause is the age gate, re-search with
                # a "gameplay" query and grab a video that isn't age-restricted.
                low = last_error.lower()
                if "sign in" in low or "age" in low:
                    self._age_fallback_search(game_id, game_name)
                    return

                self.signals.finished.emit(game_id, False, last_error)
                
            except Exception as e:
                print(f"Download error for {game_name}: {e}")
                self.signals.status.emit(game_id, f"Error: {str(e)[:30]}")
                self.signals.finished.emit(game_id, False, str(e))
        
        thread = threading.Thread(target=_search_and_download, daemon=True)
        thread.start()

    def _age_fallback_search(self, game_id: str, game_name: str):
        """All trailer sources were age-restricted.

        Re-search with a "gameplay" (and "official") query and download the first
        video that isn't age-restricted. It doesn't have to be a trailer. Runs in
        a background thread.
        """

        def duration_filter(info, *, incomplete):
            # Skip live streams and very long videos to keep the download sane.
            if info.get("is_live") or (info.get("live_status") and info.get("live_status") != "not_live"):
                return "Live stream"
            d = info.get("duration") or 0
            if 0 < d and d > 660:  # ~11 minutes
                return "Video too long"
            return None

        def work():
            try:
                search_opts = {
                    "quiet": True,
                    "no_warnings": True,
                    "extract_flat": True,
                    "noplaylist": True,
                    "extractor_args": {
                        "youtube": {
                            "player_client": ["tv_embedded", "web_embedded", "android_vr", "android", "ios"],
                        }
                    },
                }
                queries = [
                    f"ytsearch5:{game_name} gameplay",
                    f"ytsearch5:{game_name} official",
                ]
                for q in queries:
                    self.signals.status.emit(game_id, f"Searching: {game_name} gameplay...")
                    candidates = []
                    try:
                        with yt_dlp.YoutubeDL(search_opts) as ydl:
                            info = ydl.extract_info(q, download=False)
                        if "entries" in info and info["entries"]:
                            for e in info["entries"]:
                                url = e.get("url") or f"https://www.youtube.com/watch?v={e.get('id', '')}"
                                candidates.append(url)
                    except Exception as e:
                        print(f"Age-fallback search error: {e}")
                        continue

                    last = ""
                    for idx, url in enumerate(candidates):
                        target_path = trailer_path_for(game_id, 10 + idx)
                        ok, final_path, err = self._download_one(
                            game_id, url, target_path,
                            extra_opts={"match_filter": duration_filter},
                        )
                        if ok:
                            self.pending_source_index[game_id] = None
                            self.signals.progress.emit(game_id, 100)
                            self.signals.finished.emit(game_id, True, final_path)
                            return
                        last = err
                        print(f"Age-fallback candidate {idx + 1} failed: {err}")

                self.signals.finished.emit(
                    game_id, False,
                    "Age-restricted: no downloadable video found "
                    "(right-click > 'Set cookies file...' to unlock)",
                )
            except Exception as e:
                print(f"Age-fallback error: {e}")
                self.signals.finished.emit(game_id, False, str(e))

        threading.Thread(target=work, daemon=True).start()
    
    def download_from_url(self, game_id: str, url: str, output_path: str, source_index: Optional[int] = None):
        """Download a trailer from specific URL (runs in thread)."""
        # Track which source is being downloaded so the caller can update cache flags
        self.pending_source_index[game_id] = source_index

        def _download():
            try:
                # Wait a bit for MPV to release the file lock
                import time
                time.sleep(1.5)

                trailers_dir = os.path.dirname(output_path)

                # Clean up any existing files for this game/source so old files
                # don't linger and get picked up by mistake.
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

                ok, final_path, err = self._download_one(game_id, url, output_path)
                if ok:
                    print(f"Download successful: {final_path}")
                    self.signals.progress.emit(game_id, 100)
                    self.signals.finished.emit(game_id, True, final_path)
                else:
                    self.signals.finished.emit(game_id, False, err)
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
        self.muted_states: dict[str, bool] = {}  # per-tile mute state
        self.pipe_names: dict[str, str] = {}
        self.global_paused = False  # Track global pause state for Space key
        # Live playback position/duration, fed by parsing mpv's stdout status line.
        self.position_state: dict[str, dict] = {}
        self.position_threads: dict[str, threading.Thread] = {}
        # Resolve mpv executable: prefer local mpv.exe in app dir, fall back to PATH
        local_mpv = os.path.join(APP_DIR, "mpv.exe")
        self.mpv_executable = local_mpv if os.path.isfile(local_mpv) else "mpv"
    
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
                # Preserve the trailer's real aspect ratio. Videos that don't
                # match the tile's shape are letterboxed (black bars) instead of
                # stretched/squished.
                "--keepaspect=yes",
                "--panscan=0",
                "--video-unscaled=no",  # allow scaling to fit the widget
                "--cache=no",  # Force reload file contents
                "--cache-secs=0",  # Disable read-ahead caching
                "--demuxer-readahead-secs=0",  # No demuxer cache
                # Feed our position/aspect tracker (SEEKPOS <time> <duration> <w> <h>)
                # and drop the other status/log noise.
                "--term-status-msg=SEEKPOS ${time-pos} ${duration} ${video-params/w} ${video-params/h}",
                "--msg-level=all=no,statusline=status",
                f"--start={start_percent}%",  # Start at random position
                f"--input-ipc-server={pipe_name}",  # Enable IPC for pause/seek
                video_path
            ]
            
            # Start MPV process (stdout is piped so we can track the position).
            process = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
            )
            
            self.active_processes[game_id] = process
            self.paused_states[game_id] = False
            self.muted_states[game_id] = True  # launched muted
            self.pipe_names[game_id] = pipe_name
            self.position_state[game_id] = {"time-pos": 0.0, "duration": 0.0}

            # Parse mpv's stdout for live position/duration updates.
            t = threading.Thread(
                target=self._stdout_reader,
                args=(game_id, process.stdout),
                daemon=True,
            )
            self.position_threads[game_id] = t
            t.start()

            # If global pause is active, pause this new video too after a short delay
            if self.global_paused:
                def pause_after_start():
                    import time
                    time.sleep(0.3)  # Wait for MPV to initialize
                    self._send_mpv_command(game_id, 'cycle pause')
                    self.paused_states[game_id] = True
                threading.Thread(target=pause_after_start, daemon=True).start()
            
            return True
        except Exception as e:
            print(f"MPV playback error: {e}")
            return False

    def _send_mpv_command(self, game_id: str, command: str) -> bool:
        """Send a raw input command to MPV via its named pipe (write-only)."""
        pipe_name = self.pipe_names.get(game_id)
        process = self.active_processes.get(game_id)
        if not pipe_name or not process or process.poll() is not None:
            return False
        payload = (command if command.endswith('\n') else command + '\n').encode('utf-8')
        # os.open/os.write avoids Python's text-mode pipe handling, which can
        # intermittently fail with "Invalid argument" right after a seek.
        for attempt in range(3):
            fd = None
            try:
                fd = os.open(pipe_name, os.O_WRONLY)
                os.write(fd, payload)
                os.close(fd)
                fd = None
                return True
            except Exception as e:
                if fd is not None:
                    try:
                        os.close(fd)
                    except Exception:
                        pass
                if attempt < 2:
                    import time
                    time.sleep(0.1)
                    continue
                print(f"MPV command error for {game_id}: {e}")
                return False
        return False

    # ------------------------------------------------------------------
    # Position tracking (parsed from mpv stdout) + seeking
    # ------------------------------------------------------------------

    @staticmethod
    def _parse_hms(hms: str) -> float:
        """Convert an HH:MM:SS (or M:SS) string to seconds."""
        try:
            sec = 0.0
            for part in hms.strip().split(":"):
                sec = sec * 60 + float(part)
            return sec
        except Exception:
            return 0.0

    def _stdout_reader(self, game_id: str, stdout):
        """Read mpv's stdout and parse 'SEEKPOS <time> <duration> <w> <h>' lines."""
        try:
            for raw in stdout:
                line = raw.decode("utf-8", "replace").strip()
                if line.startswith("SEEKPOS "):
                    parts = line.split()
                    if len(parts) >= 3:
                        st = self.position_state.setdefault(game_id, {})
                        st["time-pos"] = self._parse_hms(parts[1])
                        st["duration"] = self._parse_hms(parts[2])
                    if len(parts) >= 5:
                        try:
                            vw = float(parts[3])
                            vh = float(parts[4])
                            if vw > 0 and vh > 0:
                                st["aspect"] = vw / vh
                        except Exception:
                            pass
        except Exception:
            pass
        finally:
            try:
                stdout.close()
            except Exception:
                pass

    def get_position(self, game_id: str) -> tuple[float, float]:
        """Return (time_pos, duration) in seconds for a playing video (0,0 if unknown)."""
        st = self.position_state.get(game_id)
        if not st:
            return 0.0, 0.0
        return st.get("time-pos", 0.0), st.get("duration", 0.0)

    def get_aspect(self, game_id: str) -> float:
        """Return the video's display aspect ratio (0.0 if unknown yet)."""
        st = self.position_state.get(game_id)
        if not st:
            return 0.0
        return st.get("aspect", 0.0)

    def seek_percent(self, game_id: str, percent: float):
        """Seek a video to the given percent (0-100) of its duration."""
        st = self.position_state.get(game_id) or {}
        dur = st.get("duration", 0.0)
        pct = max(0.0, min(100.0, float(percent)))
        if dur and dur > 0:
            # Absolute seconds - unambiguous and reliable in every mpv build.
            self._send_mpv_command(game_id, f"seek {dur * pct / 100.0:.3f} absolute")
        else:
            # Duration not reported yet - fall back to percentage form.
            self._send_mpv_command(game_id, f"seek {pct:.2f}% absolute")

    def set_muted(self, game_id: str, muted: bool) -> bool:
        """Mute/unmute one tile's mpv instance."""
        ok = self._send_mpv_command(game_id, f"set mute {'yes' if muted else 'no'}")
        if ok:
            self.muted_states[game_id] = bool(muted)
        return ok

    def is_muted(self, game_id: str) -> bool:
        """Whether a tile's mpv instance is currently muted."""
        return self.muted_states.get(game_id, True)

    def set_volume(self, game_id: str, volume: int) -> bool:
        """Set volume (0-100) for one tile's mpv instance."""
        return self._send_mpv_command(game_id, f"set volume {int(max(0, min(100, volume)))}")

    def loadfile(self, game_id: str, video_path: str) -> bool:
        """Switch currently playing MPV instance to a new file instantly."""
        # Use replace so it swaps the currently playing file
        ok = self._send_mpv_command(game_id, f'loadfile "{video_path}" replace')
        if not ok:
            return False

        # Re-apply aspect/fill settings (loadfile replace may reset them)
        self._send_mpv_command(game_id, 'set keepaspect yes')
        self._send_mpv_command(game_id, 'set panscan 0')
        self._send_mpv_command(game_id, 'set video-unscaled no')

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
                if self._send_mpv_command(game_id, 'cycle pause'):
                    self.paused_states[game_id] = not self.paused_states.get(game_id, False)
                    return self.paused_states[game_id]
                print(f"MPV pipe not ready yet for {game_id}")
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
                    current_paused = self.paused_states.get(game_id, False)
                    if current_paused != self.global_paused:
                        if self._send_mpv_command(game_id, 'cycle pause'):
                            self.paused_states[game_id] = self.global_paused
            except Exception as e:
                print(f"Toggle pause all error: {e}")
        
        return self.global_paused
    
    def stop(self, game_id: str):
        """Stop playback for a game."""
        # Drop position state (the stdout reader thread exits on process end).
        self.position_state.pop(game_id, None)
        self.position_threads.pop(game_id, None)

        if game_id in self.active_processes:
            try:
                process = self.active_processes.pop(game_id)
                self.paused_states.pop(game_id, None)
                self.muted_states.pop(game_id, None)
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
    """Native widget for embedding MPV, clipped to rounded corners."""

    def __init__(self, radius_px: int = 0, round_top_only: bool = False, parent=None):
        super().__init__(parent)
        self._radius_px = max(0, int(radius_px))
        self._round_top_only = bool(round_top_only)
        self.setAttribute(Qt.WA_NativeWindow, True)
        self._clip_retry_count = 0
        self._last_native_clip = None  # (w, h, r, top_only)

    def set_radius(self, radius_px: int):
        self._radius_px = max(0, int(radius_px))
        self._apply_mask()

    def set_round_top_only(self, enabled: bool):
        self._round_top_only = bool(enabled)
        self._apply_mask()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._apply_mask()

    def showEvent(self, event):
        super().showEvent(event)
        self._apply_mask()

    def _apply_mask(self):
        r = self._radius_px
        if r <= 0:
            try:
                self.clearMask()
            except Exception:
                self.setMask(QRegion())
            self._apply_native_rounding(force=True)
            return

        w = float(self.width())
        h = float(self.height())
        rect = QRectF(0, 0, w, h)
        path = QPainterPath()
        path.addRoundedRect(rect, r, r)
        if self._round_top_only and r > 0:
            # Fill the lower area to make bottom corners square.
            y = min(float(r), h)
            path.addRect(QRectF(0, y, w, max(0.0, h - y)))
        region = QRegion(path.toFillPolygon().toPolygon())
        self.setMask(region)

        # On Windows, MPV often creates its own child HWND which is NOT clipped by the Qt mask.
        # Apply the same rounded region at the native window level (and to a full-size child if present).
        self._apply_native_rounding()

    def _apply_native_rounding(self, force: bool = False):
        if sys.platform != "win32":
            return

        w = int(self.width())
        h = int(self.height())
        r = int(self._radius_px)
        if w <= 0 or h <= 0:
            return

        key = (w, h, r, bool(self._round_top_only))
        if not force and self._last_native_clip == key and self._clip_retry_count == 0:
            return
        self._last_native_clip = key

        hwnd_parent = int(self.winId())
        _win_apply_rounded_region(hwnd_parent, w, h, r, top_only=self._round_top_only)

        # Best-effort: find a child HWND that matches our client size and clip it too.
        # This is typically the MPV render surface.
        try:
            user32 = ctypes.windll.user32
            GW_CHILD = 5
            GW_HWNDNEXT = 2

            child = user32.GetWindow(wintypes.HWND(hwnd_parent), GW_CHILD)
            applied_child = False
            while child:
                rect = wintypes.RECT()
                if user32.GetClientRect(wintypes.HWND(child), ctypes.byref(rect)):
                    cw = int(rect.right - rect.left)
                    ch = int(rect.bottom - rect.top)
                    # Some internal helper windows can be tiny; only clip a full-size surface.
                    if abs(cw - w) <= 2 and abs(ch - h) <= 2 and cw > 0 and ch > 0:
                        if _win_apply_rounded_region(int(child), cw, ch, r, top_only=self._round_top_only):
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
# Seek slider / container
# ============================================================================

class SeekSlider(QSlider):
    """Horizontal slider that jumps to the clicked position and supports drag.

    Default QSlider only nudges by a page-step when you click the groove, which
    makes seeking feel broken. This one moves the thumb to wherever you click,
    supports click-and-drag, and emits sliderPressed/sliderReleased so the tile
    can seek on release.
    """

    def _set_value_from_pos(self, pos):
        opt = QStyleOptionSlider()
        self.initStyleOption(opt)
        style = self.style()
        groove = style.subControlRect(QStyle.CC_Slider, opt, QStyle.SC_SliderGroove, self)
        handle = style.subControlRect(QStyle.CC_Slider, opt, QStyle.SC_SliderHandle, self)
        groove_len = groove.width() - handle.width()
        if groove_len <= 0:
            return
        x = pos.x() - groove.x() - handle.width() / 2.0
        ratio = max(0.0, min(1.0, x / groove_len))
        vmin = self.minimum()
        self.setValue(int(vmin + ratio * (self.maximum() - vmin)))

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.setSliderDown(True)
            self.sliderPressed.emit()
            self._set_value_from_pos(event.position().toPoint())
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.isSliderDown() and event.buttons() & Qt.LeftButton:
            self._set_value_from_pos(event.position().toPoint())
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.setSliderDown(False)
            self.sliderReleased.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)


# ============================================================================
# Game Tile Widget
# ============================================================================

class GameTile(QFrame):
    """Widget representing a single game in the grid."""
    
    request_source_change = Signal(str, int)  # game_id, source_index
    request_custom_url = Signal(str)  # game_id
    request_remove_game = Signal(str, bool)  # game_id, delete_files
    request_redownload = Signal(str)  # game_id
    request_launch_game = Signal(str)  # game_id
    
    def __init__(self, game: Game, mpv_manager: MPVPlayerManager, parent=None):
        super().__init__(parent)
        self.game = game
        self.mpv_manager = mpv_manager
        self.is_playing = False
        self._tile_radius_px = 0
        
        self.setFrameStyle(QFrame.NoFrame)
        self.setStyleSheet("""
            GameTile {
                background-color: #1a1a2e;
                border: none;
            }
        """)
        
        self.setup_ui()
        self.setMouseTracking(True)
        self.is_paused = False

    def set_tile_radius(self, radius_px: int):
        self._tile_radius_px = max(0, int(radius_px))
        self._apply_tile_mask()

    def _cancel_frame_inset(self):
        """Position the video container inside the tile frame.

        A QFrame with a stylesheet border reports a non-zero frameWidth, which
        insets its contentsRect() and pushes the video container inward. For
        borderless themes we compensate that so the video spans the full tile.
        For framed themes we keep a small gap (`_video_gap`) so the video stays
        clear of the theme's border. Called on every resize, so the layout stays
        consistent.
        """
        lay = self.layout()
        if lay is not None:
            lay.setContentsMargins(0, 0, 0, 0)
            lay.setSpacing(0)
        fw = max(0, int(self.frameWidth()))
        gap = max(0, int(getattr(self, "_video_gap", 0)))
        # Content starts at (frameWidth + layout margin) from the widget edge.
        m = max(0, gap - fw)
        cm = self.contentsMargins()
        if (cm.left(), cm.top(), cm.right(), cm.bottom()) != (m, m, m, m):
            self.setContentsMargins(m, m, m, m)
        self._sync_overlay_geometry()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._apply_tile_mask()
        self._cancel_frame_inset()

    def _sync_overlay_geometry(self):
        overlay = getattr(self, "overlay_widget", None)
        container = getattr(self, "video_container", None)
        embed = getattr(self, "video_embed", None)
        if container is not None:
            if overlay is not None:
                overlay.setGeometry(container.rect())
            if embed is not None:
                # Fit the video surface to the trailer's real aspect ratio,
                # centered, with the tile background as letterbox bars.
                self._update_video_geometry()
            if overlay is not None:
                overlay.raise_()
        # Keep the seek bar pinned to the bottom of the tile (a plain child in a
        # strip the video never covers - no native-overlay / DPI issues).
        seekw = getattr(self, "seek_widget", None)
        if seekw is not None:
            w, h = self.width(), self.height()
            seek_h = 34
            seekw.setGeometry(8, max(0, h - seek_h - 10), max(0, w - 16), seek_h)

    def _update_video_geometry(self):
        """Size the MPV surface to the trailer's real aspect ratio, centered.

        MPV in this build stretches embedded (--wid) windows regardless of
        keepaspect, so we letterbox on the Qt side: the embed keeps the video's
        native aspect and the tile background shows as bars top/bottom or
        left/right instead of the trailer being squished.
        """
        embed = getattr(self, "video_embed", None)
        if embed is None:
            return
        w, h = self.width(), self.height()
        # While the seek bar is visible, shrink the video to a bottom strip so
        # the bar never sits on top of the native MPV surface. Leave a generous
        # gap (56px total) so even a slightly-overflowing native surface can't
        # reach the bar.
        if getattr(self, "_seek_bar_visible", False):
            h = max(1, h - 56)
        aspect = 0.0
        try:
            aspect = self.mpv_manager.get_aspect(self.game.id)
        except Exception:
            aspect = 0.0
        if aspect and aspect > 0 and w > 0 and h > 0:
            if w / h > aspect:
                # tile is wider than the video -> side bars
                new_w = max(1, int(h * aspect))
                new_h = h
            else:
                # tile is narrower than the video -> top/bottom bars
                new_w = w
                new_h = max(1, int(w / aspect))
            x = (w - new_w) // 2
            y = (h - new_h) // 2
            embed.setGeometry(x, y, new_w, new_h)
        else:
            embed.setGeometry(0, 0, w, h)
        embed.lower()

    def _on_aspect_tick(self):
        """Re-fit the video surface when MPV reports the trailer's dimensions."""
        if not self.is_playing:
            self._aspect_timer.stop()
            return
        aspect = 0.0
        try:
            aspect = self.mpv_manager.get_aspect(self.game.id)
        except Exception:
            aspect = 0.0
        if aspect and abs(aspect - self._last_fit_aspect) > 1e-4:
            self._last_fit_aspect = aspect
            self._update_video_geometry()

    def _apply_tile_mask(self):
        r = int(getattr(self, "_tile_radius_px", 0))
        if r <= 0:
            try:
                self.clearMask()
            except Exception:
                self.setMask(QRegion())
            return

        rect = QRectF(0, 0, float(self.width()), float(self.height()))
        path = QPainterPath()
        path.addRoundedRect(rect, r, r)
        region = QRegion(path.toFillPolygon().toPolygon())
        self.setMask(region)
    
    def setup_ui(self):
        """Set up the tile UI."""
        layout = QVBoxLayout(self)
        self._layout = layout
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        
        # Video container for the embedded MPV surface
        self.video_container = QWidget()
        video_layout = QVBoxLayout(self.video_container)
        video_layout.setContentsMargins(0, 0, 0, 0)
        video_layout.setSpacing(0)
        self.video_container.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

        self.video_embed = RoundedEmbedWidget(radius_px=0, round_top_only=False)
        self.video_embed.setMinimumSize(0, 0)
        self.video_embed.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.video_embed.setStyleSheet("background-color: #0f0f23;")
        video_layout.addWidget(self.video_embed, stretch=1)

        self.overlay_widget = QWidget(self.video_container)
        self.overlay_widget.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.overlay_widget.setStyleSheet("background: transparent;")
        overlay_layout = QVBoxLayout(self.overlay_widget)
        overlay_layout.setContentsMargins(6, 6, 6, 6)
        overlay_layout.setSpacing(2)
        overlay_layout.addStretch(1)

        # Game name label
        self.name_label = QLabel(self.game.name, self.overlay_widget)
        self.name_label.setAlignment(Qt.AlignCenter)
        self.name_label.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.name_label.setStyleSheet("""
            color: #ffffff;
            font-size: 12px;
            font-weight: bold;
            padding: 2px 4px;
            background-color: rgba(0, 0, 0, 110);
            border-radius: 6px;
        """)
        self.name_label.setWordWrap(True)
        overlay_layout.addWidget(self.name_label)

        # Status label (shows download status) - hidden by default
        self.status_label = QLabel("", self.overlay_widget)
        self.status_label.setAlignment(Qt.AlignCenter)
        self.status_label.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.status_label.setStyleSheet("""
            color: #888;
            font-size: 11px;
            padding: 1px;
            background-color: rgba(0, 0, 0, 110);
            border-radius: 6px;
        """)
        self.status_label.hide()
        overlay_layout.addWidget(self.status_label)

        # Progress bar (hidden by default)
        self.progress_bar = QProgressBar(self.overlay_widget)
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setTextVisible(True)
        self.progress_bar.setFormat("%p%")
        self.progress_bar.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.progress_bar.setStyleSheet("""
            QProgressBar {
                border: 1px solid #16213e;
                border-radius: 3px;
                background-color: rgba(15, 15, 35, 180);
                text-align: center;
                color: white;
                max-height: 10px;
            }
            QProgressBar::chunk {
                background-color: #e94560;
                border-radius: 2px;
            }
        """)
        self.progress_bar.hide()
        overlay_layout.addWidget(self.progress_bar)

        # Seek bar - a plain child pinned to a bottom strip. While visible the
        # video is shrunk into the area above it, so the bar never overlaps the
        # native MPV surface (reliably visible + clickable on any DPI).
        self.seek_widget = QWidget(self)
        self.seek_widget.setStyleSheet("""
            background-color: rgba(10, 10, 20, 220);
            border: 1px solid rgba(255,255,255,0.12);
            border-radius: 8px;
        """)
        seek_layout = QHBoxLayout(self.seek_widget)
        seek_layout.setContentsMargins(10, 3, 10, 3)
        seek_layout.setSpacing(8)

        self.seek_time_label = QLabel("0:00 / 0:00", self.seek_widget)
        self.seek_time_label.setStyleSheet("color: #ffffff; font-size: 11px; background: transparent;")
        self.seek_time_label.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        seek_layout.addWidget(self.seek_time_label)

        self.seek_bar = SeekSlider(Qt.Horizontal)
        self.seek_bar.setRange(0, 1000)
        self.seek_bar.setValue(0)
        self.seek_bar.setStyleSheet("""
            QSlider { background: transparent; }
            QSlider::groove:horizontal { height: 6px; background: rgba(255,255,255,0.25); }
            QSlider::handle:horizontal { width: 14px; margin: -5px 0; background: #e94560; }
        """)
        self.seek_bar.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        seek_layout.addWidget(self.seek_bar, stretch=1)
        self.seek_widget.hide()

        self.seek_bar.sliderPressed.connect(self._on_seek_pressed)
        self.seek_bar.sliderReleased.connect(self._on_seek_released)
        self.seek_bar.valueChanged.connect(self._on_seek_value_changed)

        self._seek_poll = QTimer(self)
        self._seek_poll.setInterval(500)
        self._seek_poll.timeout.connect(self._poll_seek)
        self._seek_auto_hide = QTimer(self)
        self._seek_auto_hide.setSingleShot(True)
        self._seek_auto_hide.setInterval(5000)
        self._seek_auto_hide.timeout.connect(self.hide_seek_bar)
        self._seek_debounce = None
        self._seek_dragging = False
        self._seek_pending_until = 0.0
        self._seek_bar_visible = False

        # Re-fit the video surface to the trailer's real aspect ratio once MPV
        # reports the dimensions (avoids stretched/squished trailers).
        self._aspect_timer = QTimer(self)
        self._aspect_timer.setInterval(1000)
        self._aspect_timer.timeout.connect(self._on_aspect_tick)
        self._last_fit_aspect = 0.0

        layout.addWidget(self.video_container, stretch=1)

        self._sync_overlay_geometry()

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
        self.hide_seek_bar()
    
    def mousePressEvent(self, event):
        """Left click toggles pause; Alt+click opens the seek panel."""
        if event.button() == Qt.LeftButton and self.is_playing:
            if event.modifiers() & Qt.AltModifier:
                self.show_seek_bar()
                event.accept()
                return
            self.is_paused = self.mpv_manager.toggle_pause(self.game.id)
            if self.is_paused:
                self.status_label.setText("⏸ Paused")
                self.status_label.setStyleSheet("color: #fbbf24; font-size: 11px; padding: 2px;")
                self.status_label.show()
            else:
                self.status_label.hide()
        else:
            super().mousePressEvent(event)
    
    def mouseDoubleClickEvent(self, event):
        """Double-click launches the game."""
        if event.button() == Qt.LeftButton:
            if self.game.shortcut_path and os.path.exists(self.game.shortcut_path):
                self.request_launch_game.emit(self.game.id)
            event.accept()
            return
        super().mouseDoubleClickEvent(event)
    
    def start_playback(self):
        """Start playing the trailer using MPV."""
        if self.is_playing:
            return
        
        try:
            if self.game.trailer_path and os.path.exists(self.game.trailer_path):
                self.hide_seek_bar()
                if hasattr(self, "overlay_widget"):
                    self.overlay_widget.hide()
                # Get the native window ID for MPV embedding
                target = getattr(self, "video_embed", None) or self.video_container
                window_id = int(target.winId())
                if self.mpv_manager.play(self.game.id, self.game.trailer_path, window_id):
                    self.is_playing = True
                    self._last_fit_aspect = 0.0
                    self._aspect_timer.start()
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
            self._aspect_timer.stop()
            self.hide_seek_bar()
            if hasattr(self, "overlay_widget"):
                self.overlay_widget.show()

    @staticmethod
    def _fmt_time(sec: float) -> str:
        sec = max(0, int(sec))
        return f"{sec // 60}:{sec % 60:02d}"

    # ------------------------------------------------------------------
    # Seek bar (bottom strip of the tile)
    # ------------------------------------------------------------------

    def show_seek_bar(self):
        """Reveal this tile's seek bar (only while playing)."""
        if not self.is_playing:
            return
        self._seek_bar_visible = True
        self.seek_widget.show()
        self.seek_widget.raise_()
        self._sync_overlay_geometry()  # shrinks the video into the top area
        self._seek_poll.start()
        self._seek_auto_hide.start()
        self._poll_seek()

    def hide_seek_bar(self):
        """Hide the seek bar and give the full area back to the video."""
        self._seek_bar_visible = False
        if getattr(self, "_seek_poll", None) is not None:
            self._seek_poll.stop()
        if getattr(self, "_seek_auto_hide", None) is not None:
            self._seek_auto_hide.stop()
        if getattr(self, "_seek_debounce", None) is not None:
            self._seek_debounce.stop()
        if getattr(self, "seek_widget", None) is not None:
            self.seek_widget.hide()
        self._seek_dragging = False
        if hasattr(self, "_update_video_geometry"):
            self._update_video_geometry()

    def _poll_seek(self):
        if not self.is_playing:
            self.hide_seek_bar()
            return
        pos, dur = self.mpv_manager.get_position(self.game.id)
        if dur and dur > 0:
            # Don't fight an active drag, and give a freshly issued seek a brief
            # moment to land before updating the thumb from the new position.
            if not self._seek_dragging and time.time() >= self._seek_pending_until:
                self.seek_bar.setValue(max(0, min(1000, int((pos / dur) * 1000))))
            self.seek_time_label.setText(
                f"{self._fmt_time(pos)} / {self._fmt_time(dur)}")

    def _seek_now(self):
        """Seek the video to the slider's current value."""
        self.mpv_manager.seek_percent(self.game.id, self.seek_bar.value() / 10.0)
        # Keep the poll from snapping the thumb back before mpv reports the new
        # position (mpv updates its SEEKPOS line asynchronously).
        self._seek_pending_until = time.time() + 0.7
        if getattr(self, "_seek_auto_hide", None) is not None:
            self._seek_auto_hide.start()

    def _on_seek_pressed(self):
        self._seek_dragging = True
        if getattr(self, "_seek_debounce", None) is None:
            t = QTimer(self)
            t.setSingleShot(True)
            t.setInterval(120)
            t.timeout.connect(self._seek_now)
            self._seek_debounce = t

    def _on_seek_value_changed(self, value: int):
        if not self._seek_dragging:
            return
        _, dur = self.mpv_manager.get_position(self.game.id)
        if dur and dur > 0:
            self.seek_time_label.setText(
                f"{self._fmt_time(value / 1000.0 * dur)} / {self._fmt_time(dur)}")
        # Live (debounced) seeking while dragging.
        if getattr(self, "_seek_debounce", None) is not None:
            self._seek_debounce.start()

    def _on_seek_released(self):
        self._seek_dragging = False
        if getattr(self, "_seek_debounce", None) is not None:
            self._seek_debounce.stop()
        self._seek_now()  # final seek; deliberately NOT re-polling here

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
            # Create a new container for the embedded MPV surface
            self.video_container = QWidget()
            video_layout = QVBoxLayout(self.video_container)
            video_layout.setContentsMargins(0, 0, 0, 0)
            video_layout.setSpacing(0)

            self.video_embed = RoundedEmbedWidget(radius_px=0, round_top_only=False)
            if old_min is not None:
                self.video_embed.setMinimumSize(old_min)
            else:
                self.video_embed.setMinimumSize(0, 0)
            self.video_embed.setStyleSheet(old_style or "background-color: #0f0f23;")
            video_layout.addWidget(self.video_embed, stretch=1)

            self.overlay_widget = QWidget(self.video_container)
            self.overlay_widget.setAttribute(Qt.WA_TransparentForMouseEvents, True)
            self.overlay_widget.setStyleSheet("background: transparent;")
            overlay_layout = QVBoxLayout(self.overlay_widget)
            overlay_layout.setContentsMargins(6, 6, 6, 6)
            overlay_layout.setSpacing(2)
            overlay_layout.addStretch(1)

            self.name_label.setParent(self.overlay_widget)
            self.status_label.setParent(self.overlay_widget)
            self.progress_bar.setParent(self.overlay_widget)
            overlay_layout.addWidget(self.name_label)
            overlay_layout.addWidget(self.status_label)
            overlay_layout.addWidget(self.progress_bar)
            # radius is set by theme application

            # Insert at the top (video is always first item)
            if layout is not None:
                layout.insertWidget(0, self.video_container, stretch=1)
            self._sync_overlay_geometry()
        except Exception as e:
            print(f"recreate_video_container error: {e}")
    
    def contextMenuEvent(self, event):
        """Show context menu with trailer source options."""
        try:
            # Right-clicking a playing tile reveals its seek bar.
            if self.is_playing:
                self.show_seek_bar()
            # Use current app theme if available
            theme = getattr(self.window(), "current_theme", THEMES.get("midnight"))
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
            
            # Launch the actual game (shortcut/exe/folder)
            launch_action = menu.addAction("▶ Launch Game")
            launch_action.triggered.connect(lambda: self.request_launch_game.emit(self.game.id))

            menu.addSeparator()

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
            
            menu.addSeparator()
            
            # Re-download option (useful for populating sources or changing resolution)
            redownload_action = menu.addAction("Re-download this trailer")
            redownload_action.triggered.connect(lambda: self.request_redownload.emit(self.game.id))

            # Open the current source in the browser
            yt_source = None
            if self.game.sources:
                idx = self.game.current_source_index
                if 0 <= idx < len(self.game.sources):
                    yt_source = self.game.sources[idx]
                else:
                    yt_source = self.game.sources[0]
            if yt_source is not None:
                yt_url = yt_source.url
                yt_action = menu.addAction("Open in YouTube ↗")
                yt_action.triggered.connect(
                    lambda: QDesktopServices.openUrl(QUrl(yt_url)))

            # Mute / unmute this tile
            muted = self.mpv_manager.is_muted(self.game.id)
            mute_action = menu.addAction("🔇 Mute" if not muted else "🔊 Unmute")
            mute_action.triggered.connect(
                lambda: self.mpv_manager.set_muted(self.game.id, not muted))
            
            menu.addSeparator()
            
            # Remove options
            remove_menu = menu.addMenu("Remove Game")
            remove_tile_action = remove_menu.addAction("Remove from grid (keep files)")
            remove_tile_action.triggered.connect(lambda: self.request_remove_game.emit(self.game.id, False))
            remove_all_action = remove_menu.addAction("Remove and delete trailer file")
            remove_all_action.triggered.connect(lambda: self.request_remove_game.emit(self.game.id, True))
            
            menu.exec(event.globalPos())
            # The context menu is modal, so the seek bar can't be used while it
            # is open, and its 5s auto-hide timer may have fired inside the
            # menu's event loop. Re-show it now so it's ready to drag the moment
            # the menu closes (fresh 5s countdown).
            if self.is_playing:
                self.show_seek_bar()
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
        self.downloader = TrailerDownloader(
            resolution=self.settings.resolution,
            cookies_file=self.settings.cookies_file,
        )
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
        # Watch for the window moving to a screen with a different DPI so the
        # embedded MPV surfaces can be re-created at the new scale.
        QTimer.singleShot(0, self._setup_screen_watcher)

    def _setup_screen_watcher(self):
        """Connect to the window's screen-changed signal for DPI handling."""
        h = self.windowHandle()
        if h is None:
            return
        try:
            h.screenChanged.connect(self._on_screen_changed)
            self._last_dpr = h.screen().devicePixelRatio() if h.screen() else 1.0
        except Exception as e:
            print(f"Screen watcher setup error: {e}")

    def _on_screen_changed(self, screen):
        """Handle the window moving to another screen/monitor.

        When the new screen uses a different DPI scale, the embedded MPV child
        windows keep their old physical size, which shows up as padding on the
        bottom and right of the trailers. Re-creating the embed windows makes
        MPV re-embed at the new scale so the trailers fill their tiles again.
        """
        if screen is None:
            return
        new_dpr = float(screen.devicePixelRatio())
        old_dpr = getattr(self, "_last_dpr", None)
        self._last_dpr = new_dpr
        if old_dpr is None:
            return
        if abs(new_dpr - old_dpr) > 1e-6:
            # Debounce: a single drag can emit several screen changes, and the
            # window needs a moment to settle at the new DPI before we rebuild.
            if getattr(self, "_recreate_timer", None) is not None:
                self._recreate_timer.stop()
            t = QTimer(self)
            t.setSingleShot(True)
            t.timeout.connect(self._recreate_all_embeds)
            t.start(600)
            self._recreate_timer = t

    def _recreate_all_embeds(self):
        """Re-create every tile's native embed window and restart playback.

        Fresh embed windows (and fresh MPV processes) pick up the current
        screen's DPI scale, eliminating bottom/right padding after a monitor
        change.
        """
        for gid, tile in self.tiles.items():
            try:
                self.mpv_manager.stop(gid)
                tile.is_playing = False
                tile.stop_playback()
                tile.recreate_video_container()
            except Exception as e:
                print(f"Recreate embed error for {gid}: {e}")
        QTimer.singleShot(800, self.start_all_videos)
        QTimer.singleShot(900, self._force_repaint)
    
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
            # Some designs use a vertical gradient background instead of a flat color.
            grad = theme.get("background_gradient")
            if grad and len(grad) >= 2:
                self.setStyleSheet(
                    "background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1, "
                    f"stop:0 {grad[0]}, stop:1 {grad[1]});"
                )
            else:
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
        self._force_repaint()
    
    def setup_ui(self):
        """Set up the main UI."""
        central_widget = QWidget()
        self.setCentralWidget(central_widget)
        
        main_layout = QVBoxLayout(central_widget)
        main_layout.setContentsMargins(10, 10, 10, 10)
        main_layout.setSpacing(8)
        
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
            border: 3px dashed #333;
            border-radius: 20px;
            background-color: #111;
        """)
        main_layout.addWidget(self.instructions_label, stretch=1)
        
        # Grid container
        self.grid_container = QWidget()
        self.grid_layout = QGridLayout(self.grid_container)
        self.grid_layout.setSpacing(self._theme_grid_spacing())
        main_layout.addWidget(self.grid_container, stretch=1)

        # Enable drag and drop
        self.setAcceptDrops(True)
    
    def _theme_grid_spacing(self) -> int:
        """Grid gap (px) between tiles, driven by the active theme."""
        theme = getattr(self, "current_theme", None) or THEMES.get(self.settings.theme, THEMES["midnight"])
        try:
            return max(0, int(str(theme.get('tile_margin', '6px')).replace('px', '').strip()))
        except Exception:
            return 6

    def _force_repaint(self):
        """Force the whole UI to repaint, clearing 'ghost' frames that can
        linger from old native MPV windows until the window is resized."""
        try:
            cw = self.centralWidget()
            if cw is not None:
                cw.update()
        except Exception:
            pass
        try:
            if getattr(self, "grid_container", None) is not None:
                self.grid_container.update()
        except Exception:
            pass
        try:
            self.update()
            self.repaint()
        except Exception:
            pass
    
    def rebuild_grid(self):
        """Rebuild the grid layout based on current games."""
        self.grid_layout.setSpacing(self._theme_grid_spacing())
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
        # Let old native windows actually be destroyed now (avoids ghost frames).
        QApplication.processEvents()
        
        if not self.games:
            self.instructions_label.show()
            return
        
        self.instructions_label.hide()
        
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
            tile.request_launch_game.connect(self.launch_game)
            
            # Apply theme to tile
            self.apply_theme_to_tile(tile)
            
            self.tiles[game_id] = tile
            self.grid_layout.addWidget(tile, row, col)

        for col in range(cols):
            self.grid_layout.setColumnStretch(col, 1)
        for row in range(rows):
            self.grid_layout.setRowStretch(row, 1)
        
        # Auto-start all videos after a short delay to let widgets initialize
        QTimer.singleShot(500, self.start_all_videos)
        QTimer.singleShot(200, self._force_repaint)
    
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
                QTimer.singleShot(1100, self._force_repaint)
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
        """Re-download a single game's trailer to populate sources."""
        if game_id not in self.games:
            return
        
        game = self.games[game_id]
        
        # Stop current playback
        if game_id in self.tiles:
            self.tiles[game_id].stop_playback()
        
        # Delete existing trailer file
        if game.trailer_path and os.path.exists(game.trailer_path):
            try:
                os.remove(game.trailer_path)
            except Exception as e:
                print(f"Error deleting trailer: {e}")
        
        # Re-download with search (this will populate sources)
        target_path = trailer_path_for(game_id, 0)
        game.trailer_path = target_path
        self.downloader.search_and_download(
            game_id,
            game.name,
            target_path,
            source_index=0  # Download first result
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
        """Apply the current theme (colors + design variant) to a tile.

        Every design keeps the trailer video with straight rectangular corners;
        the differences are the tile frame, the video inset gap, the label
        treatment and the seek/progress accent colors.
        """
        theme = self.current_theme
        design = theme.get("design", "classic")
        accent = theme['accent']
        tile_bg = theme['tile_bg']
        tile_border = theme['tile_border']
        bg = theme['background']
        text = theme['text']

        if design == "framed":
            # Visible tile frame with an accent top bar; video inset slightly.
            tile.setStyleSheet(f"""
                GameTile {{
                    background-color: {tile_bg};
                    border: 1px solid {tile_border};
                    border-top: 3px solid {accent};
                }}
            """)
            container_style = f"background-color: {bg};"
            label_style = f"""
                color: {accent};
                font-size: 13px;
                font-weight: bold;
                padding: 3px 8px;
                background-color: rgba(0, 0, 0, 0.35);
            """
            label_align = Qt.AlignLeft | Qt.AlignBottom
            gap = 3
        elif design == "neon":
            # Near-black tile with a glowing accent border and accent label bar.
            tile.setStyleSheet(f"""
                GameTile {{
                    background-color: {tile_bg};
                    border: 2px solid {accent};
                }}
            """)
            container_style = f"background-color: {bg};"
            label_style = f"""
                color: {text};
                font-size: 13px;
                font-weight: bold;
                padding: 4px 10px;
                background-color: rgba(0, 0, 0, 0.45);
                border-left: 3px solid {accent};
            """
            label_align = Qt.AlignLeft | Qt.AlignBottom
            gap = 2
        elif design == "glass":
            # Translucent frosted tile, thin light border, frosted label pill.
            tile.setStyleSheet(f"""
                GameTile {{
                    background-color: {tile_bg};
                    border: 1px solid {tile_border};
                }}
            """)
            container_style = "background-color: transparent;"
            label_style = f"""
                color: {text};
                font-size: 13px;
                font-weight: 600;
                padding: 4px 10px;
                background-color: rgba(0, 0, 0, 0.30);
                border: 1px solid {tile_border};
            """
            label_align = Qt.AlignLeft | Qt.AlignBottom
            gap = 1
        elif design == "minimal":
            # No tile chrome - the video is the tile, label sits bottom-center.
            tile.setStyleSheet(f"""
                GameTile {{
                    background-color: transparent;
                    border: none;
                }}
            """)
            container_style = "background-color: transparent;"
            label_style = f"""
                color: {text};
                font-size: 13px;
                font-weight: bold;
                padding: 4px 12px;
                background-color: rgba(0, 0, 0, 0.45);
            """
            label_align = Qt.AlignHCenter | Qt.AlignBottom
            gap = 0
        else:  # classic
            tile.setStyleSheet(f"""
                GameTile {{
                    background-color: {tile_bg};
                    border: none;
                }}
            """)
            container_style = "background-color: transparent;"
            label_style = f"""
                color: {text};
                font-size: 12px;
                font-weight: bold;
                padding: 2px 4px;
                background-color: rgba(0, 0, 0, 0.43);
            """
            label_align = Qt.AlignCenter
            gap = 0

        # Trailers always use straight rectangular corners.
        if hasattr(tile, 'set_tile_radius'):
            tile.set_tile_radius(0)

        # Position the video container (full-bleed or inset from the frame).
        tile._video_gap = gap
        if hasattr(tile, '_cancel_frame_inset'):
            tile._cancel_frame_inset()

        container = getattr(tile, 'video_container', None)
        if container is not None:
            container.setStyleSheet(container_style)

        embed = getattr(tile, 'video_embed', None)
        if embed is not None:
            embed.setStyleSheet(f"background-color: {bg};")
            if hasattr(embed, 'set_radius'):
                embed.set_radius(0)
            if hasattr(embed, 'set_round_top_only'):
                embed.set_round_top_only(False)

        tile.name_label.setStyleSheet(label_style)
        tile.name_label.setAlignment(label_align)

        # Theme the progress bar with the accent color for cohesion.
        if hasattr(tile, 'progress_bar'):
            tile.progress_bar.setStyleSheet(f"""
                QProgressBar {{
                    border: 1px solid {tile_border};
                    background-color: rgba(0, 0, 0, 0.55);
                    text-align: center;
                    color: white;
                    max-height: 10px;
                }}
                QProgressBar::chunk {{ background-color: {accent}; }}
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

        # Cookies file (for age-restricted YouTube videos)
        cookies_menu = menu.addMenu("Cookies")
        cookies_label = f"Set cookies file..."
        if self.settings.cookies_file:
            cookies_label += f"  [{os.path.basename(self.settings.cookies_file)}]"
        set_cookies_action = cookies_menu.addAction(cookies_label)
        set_cookies_action.triggered.connect(self.set_cookies_file)
        if self.settings.cookies_file:
            clear_cookies_action = cookies_menu.addAction("Clear cookies file")
            clear_cookies_action.triggered.connect(self.clear_cookies_file)

        # Sound controls
        sound_menu = menu.addMenu("Sound")
        mute_all = sound_menu.addAction("🔇 Mute all")
        mute_all.triggered.connect(lambda: self.set_all_muted(True))
        unmute_all = sound_menu.addAction("🔊 Unmute all")
        unmute_all.triggered.connect(lambda: self.set_all_muted(False))
        sound_menu.addSeparator()
        vol_action = QWidgetAction(sound_menu)
        vol_widget = QWidget()
        vol_layout = QHBoxLayout(vol_widget)
        vol_layout.setContentsMargins(10, 2, 10, 2)
        vol_label = QLabel("Volume")
        vol_slider = QSlider(Qt.Horizontal)
        vol_slider.setRange(0, 100)
        vol_slider.setValue(60)
        vol_slider.valueChanged.connect(self.set_all_volume)
        vol_layout.addWidget(vol_label)
        vol_layout.addWidget(vol_slider, stretch=1)
        vol_action.setDefaultWidget(vol_widget)
        sound_menu.addAction(vol_action)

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

    def launch_game(self, game_id: str):
        """Launch the game via its stored shortcut/exe/folder."""
        game = self.games.get(game_id)
        if not game:
            return
        path = game.shortcut_path
        if path and os.path.exists(path):
            try:
                os.startfile(path)
            except Exception as e:
                print(f"Error launching {path}: {e}")

    def set_all_muted(self, muted: bool):
        """Mute or unmute every playing tile."""
        for gid in self.tiles:
            self.mpv_manager.set_muted(gid, muted)

    def set_all_volume(self, volume: int):
        """Set volume (0-100) on every playing tile."""
        for gid in self.tiles:
            self.mpv_manager.set_volume(gid, volume)

    def set_cookies_file(self):
        """Pick a Netscape-format cookies.txt so age-restricted videos download.

        Export one from your browser (e.g. a yt-dlp browser-cookie export) and
        point the app at it. Only needed for videos YouTube marks as
        age-restricted ("Sign in to confirm your age").
        """
        path, _ = QFileDialog.getOpenFileName(
            self, "Select cookies file (cookies.txt)", "",
            "Cookies (*.txt);;All files (*)"
        )
        if path:
            self.settings.cookies_file = path
            self.downloader.cookies_file = path
            save_settings(self.settings)

    def clear_cookies_file(self):
        """Forget the configured cookies file."""
        self.settings.cookies_file = ""
        self.downloader.cookies_file = ""
        save_settings(self.settings)
    
    def redownload_all_trailers(self):
        """Re-download all trailers at the current resolution setting."""
        for game_id, game in self.games.items():
            if game.sources and len(game.sources) > 0:
                # Stop current playback
                if game_id in self.tiles:
                    self.tiles[game_id].stop_playback()
                
                # Delete existing trailer file
                if game.trailer_path and os.path.exists(game.trailer_path):
                    try:
                        os.remove(game.trailer_path)
                    except Exception as e:
                        print(f"Error deleting trailer: {e}")
                
                # Re-download from current source
                source_idx = game.current_source_index
                if source_idx < len(game.sources):
                    target_path = trailer_path_for(game_id, source_idx)
                    game.trailer_path = target_path
                    self.downloader.download_from_url(
                        game_id,
                        game.sources[source_idx].url,
                        target_path,
                        source_index=source_idx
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
