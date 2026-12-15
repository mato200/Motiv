"""Game name extraction from dropped shortcuts, executables and folders."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

try:
    import pylnk3
except ImportError:  # pragma: no cover - optional on non-Windows dev boxes
    pylnk3 = None

# Folder names that never describe the game itself.
_BINARY_DIRS = {"bin", "bin64", "bin32", "x64", "x86", "win64", "win32", "binaries",
                "release", "retail", "game", "shipping"}


def _name_from_target(target: Path) -> str:
    parent = target.parent
    # Walk up past generic binary folders (e.g. Game/Binaries/Win64/game.exe).
    for _ in range(3):
        if parent.name and parent.name.lower() in _BINARY_DIRS:
            parent = parent.parent
        else:
            break
    if parent.name and len(parent.name) > 2:
        return parent.name
    return target.stem


def extract_game_name_from_lnk(lnk_path: str) -> Optional[str]:
    """Extract a game name from a Windows shortcut (.lnk)."""
    if pylnk3 is None:
        return Path(lnk_path).stem
    try:
        lnk = pylnk3.Lnk(lnk_path)
        if lnk.description and len(lnk.description.strip()) > 2:
            return lnk.description.strip()
        if lnk.path:
            return _name_from_target(Path(lnk.path))
    except Exception as e:
        print(f"Error parsing .lnk file: {e}")
    return Path(lnk_path).stem


def extract_game_name_from_exe(exe_path: str) -> str:
    return _name_from_target(Path(exe_path))


def extract_game_name_from_folder(folder_path: str) -> str:
    return Path(folder_path).name


def extract_game_name(path_str: str) -> Optional[str]:
    """Return a game name for a dropped item, or None if unsupported."""
    path = Path(path_str)
    suffix = path.suffix.lower()
    if suffix == ".lnk":
        return extract_game_name_from_lnk(path_str)
    if suffix == ".exe":
        return extract_game_name_from_exe(path_str)
    if path.is_dir():
        return extract_game_name_from_folder(path_str)
    return None


def generate_game_id(name: str) -> str:
    """Generate a filesystem-safe ID from a game name."""
    safe = "".join(c if c.isalnum() else "_" for c in name.lower())
    return safe[:50]
