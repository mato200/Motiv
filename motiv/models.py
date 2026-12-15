"""Data models, paths and JSON persistence."""

from __future__ import annotations

import json
import os
import re
import sys
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Optional

# ============================================================================
# Paths
# ============================================================================

if getattr(sys, "frozen", False):
    APP_DIR = Path(sys.executable).parent.absolute()
else:
    APP_DIR = Path(__file__).resolve().parent.parent

TRAILERS_DIR = APP_DIR / "trailers"
THUMBNAILS_DIR = APP_DIR / "thumbnails"
LOG_DIR = APP_DIR / "logs"
GAMES_JSON = APP_DIR / "games.json"
SETTINGS_JSON = APP_DIR / "settings.json"

VIDEO_EXTS = (".mp4", ".webm", ".mkv")


def ensure_dirs() -> None:
    TRAILERS_DIR.mkdir(exist_ok=True)
    THUMBNAILS_DIR.mkdir(exist_ok=True)


# ============================================================================
# Models
# ============================================================================

@dataclass
class TrailerSource:
    """A single trailer source option."""
    url: str
    title: str
    downloaded: bool = False
    local_path: Optional[str] = None


@dataclass
class Game:
    """A game with its trailer sources."""
    id: str
    name: str
    shortcut_path: str
    sources: list[TrailerSource] = field(default_factory=list)
    current_source_index: int = 0
    trailer_path: Optional[str] = None
    thumbnail_path: Optional[str] = None
    subtitle: str = ""
    year: str = ""
    tag: str = ""
    accent: str = ""

    def has_trailer(self) -> bool:
        return bool(self.trailer_path) and os.path.exists(self.trailer_path)


TILT_MODES = ("shader", "parallax", "off")
TILT_MODE_LABELS = {
    "shader": "3D Tilt",
    "parallax": "Parallax",
    "off": "Off",
}
RESOLUTIONS = ("720p", "1080p", "4k")


@dataclass
class AppSettings:
    """Global application settings."""
    resolution: str = "720p"
    theme: str = "midnight"        # palette for the Classic design
    design: str = "obsidian"       # GUI design
    tilt_mode: str = "shader"      # shader | parallax | off
    ambient: bool = True           # animated backgrounds
    show_topbar: bool = True


# ============================================================================
# File helpers
# ============================================================================

def _atomic_write_json(path: Path, data) -> None:
    """Write JSON via a temp file so a crash never leaves a truncated file."""
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    os.replace(tmp, path)


def trailer_stem(game_id: str, source_index: int) -> str:
    return f"{game_id}_src{source_index}"


def trailer_path_for(game_id: str, source_index: int) -> str:
    """Default (mp4) trailer path per game+source; actual ext may differ."""
    return str(TRAILERS_DIR / f"{trailer_stem(game_id, source_index)}.mp4")


def find_trailer_file(game_id: str, source_index: int) -> Optional[str]:
    """Return the downloaded file for game+source, whatever its container."""
    stem = trailer_stem(game_id, source_index)
    for ext in VIDEO_EXTS:
        cand = TRAILERS_DIR / f"{stem}{ext}"
        if cand.exists():
            return str(cand)
    return None


def trailer_files(game_id: str, source_index: Optional[int] = None) -> list[Path]:
    """All files (incl. partial downloads) that belong to a game (or one source).

    Uses exact stem matching, so cleaning ``halo`` never touches ``halo_2``.
    """
    if not TRAILERS_DIR.exists():
        return []
    idx = r"\d+" if source_index is None else str(int(source_index))
    pattern = re.compile(rf"^{re.escape(game_id)}_src{idx}\.")
    return [p for p in TRAILERS_DIR.iterdir() if pattern.match(p.name)]


# ============================================================================
# Settings
# ============================================================================

def load_settings() -> AppSettings:
    if not SETTINGS_JSON.exists():
        return AppSettings()
    try:
        with open(SETTINGS_JSON, "r", encoding="utf-8") as f:
            data = json.load(f)
        known = {f.name for f in fields(AppSettings)}
        settings = AppSettings(**{k: v for k, v in data.items() if k in known})
        if settings.resolution not in RESOLUTIONS:
            settings.resolution = "720p"
        if settings.tilt_mode not in TILT_MODES:
            settings.tilt_mode = "shader"
        return settings
    except Exception as e:
        print(f"Error loading settings.json: {e}")
        return AppSettings()


def save_settings(settings: AppSettings) -> None:
    try:
        _atomic_write_json(SETTINGS_JSON, asdict(settings))
    except Exception as e:
        print(f"Error saving settings.json: {e}")


# ============================================================================
# Games
# ============================================================================

def _fix_sources(game_id: str, sources: list[TrailerSource]) -> None:
    """Best-effort repair of cached trailer paths (files moved / ext changed)."""
    for idx, src in enumerate(sources):
        if src.local_path and os.path.exists(src.local_path):
            continue
        found = find_trailer_file(game_id, idx)
        if found:
            src.local_path = found
            src.downloaded = True
        elif src.downloaded:
            src.downloaded = False
            src.local_path = None


def load_games() -> dict[str, Game]:
    if not GAMES_JSON.exists():
        return {}
    try:
        with open(GAMES_JSON, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception as e:
        print(f"Error loading games.json: {e}")
        return {}

    src_fields = {f.name for f in fields(TrailerSource)}
    games: dict[str, Game] = {}
    for key, gd in data.items():
        try:
            game_id = gd.get("id", key)
            sources = [TrailerSource(**{k: v for k, v in s.items() if k in src_fields})
                       for s in gd.get("sources", [])]
            _fix_sources(game_id, sources)
            game = Game(
                id=game_id,
                name=gd["name"],
                shortcut_path=gd.get("shortcut_path", ""),
                sources=sources,
                current_source_index=int(gd.get("current_source_index", 0)),
                trailer_path=gd.get("trailer_path"),
                thumbnail_path=gd.get("thumbnail_path"),
                subtitle=str(gd.get("subtitle") or ""),
                year=str(gd.get("year") or ""),
                tag=str(gd.get("tag") or ""),
                accent=str(gd.get("accent") or ""),
            )
            if not game.has_trailer():
                idx = game.current_source_index
                if 0 <= idx < len(sources) and sources[idx].local_path:
                    game.trailer_path = sources[idx].local_path
                else:
                    found = find_trailer_file(game_id, idx)
                    if found:
                        game.trailer_path = found
            games[game_id] = game
        except Exception as e:
            print(f"Skipping broken game entry {key!r}: {e}")
    return games


def save_games(games: dict[str, Game]) -> None:
    try:
        _atomic_write_json(GAMES_JSON, {gid: asdict(g) for gid, g in games.items()})
    except Exception as e:
        print(f"Error saving games.json: {e}")
