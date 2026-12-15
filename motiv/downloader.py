"""YouTube trailer search + download (yt-dlp) on a small worker pool."""

from __future__ import annotations

import shutil
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path

try:
    import yt_dlp
except ImportError:
    yt_dlp = None

from .qt import QtCore, Signal

QObject = QtCore.QObject

from .models import TRAILERS_DIR, find_trailer_file, trailer_files, trailer_stem

SEARCH_RESULTS = 3


class DownloadSignals(QObject):
    progress = Signal(str, float)            # game_id, percentage
    finished = Signal(str, bool, str, int)   # game_id, success, path-or-error, source_index
    status = Signal(str, str)                # game_id, status message
    sources_found = Signal(str, list)        # game_id, list[dict]


@lru_cache(maxsize=1)
def _has_ffmpeg() -> bool:
    return bool(shutil.which("ffmpeg"))


@lru_cache(maxsize=1)
def _js_runtimes() -> dict:
    """Locate Node/Deno for yt-dlp's YouTube challenge solver (cached)."""
    folders = [Path(sys.executable).parent, Path(__file__).resolve().parent.parent]
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        folders.insert(0, Path(meipass))
    runtimes = {}
    for runtime in ("deno", "node"):
        exe = shutil.which(runtime)
        if not exe:
            exe = next((str(f / f"{runtime}.exe") for f in folders if (f / f"{runtime}.exe").is_file()), None)
        if exe:
            runtimes[runtime] = {"path": exe}
    return runtimes


def _remove_with_retry(path: Path, attempts: int = 12, delay: float = 0.15) -> bool:
    """Delete a file, retrying while a just-stopped MPV still holds a lock."""
    for _ in range(attempts):
        try:
            path.unlink(missing_ok=True)
            return True
        except PermissionError:
            time.sleep(delay)
        except OSError as e:
            print(f"Failed to delete {path.name}: {e}")
            return False
    print(f"Gave up deleting locked file {path.name}")
    return False


class TrailerDownloader:
    """Searches and downloads trailers. All public methods are non-blocking."""

    def __init__(self, resolution: str = "720p", max_parallel: int = 3):
        self.signals = DownloadSignals()
        self.resolution = resolution
        # A bounded pool: "re-download all" no longer spawns N parallel yt-dlp runs.
        self._pool = ThreadPoolExecutor(max_workers=max_parallel, thread_name_prefix="motiv-dl")

    def shutdown(self) -> None:
        self._pool.shutdown(wait=False, cancel_futures=True)

    # ------------------------------------------------------------------ options

    def get_format_string(self) -> str:
        max_h = {"4k": 2160, "1080p": 1080}.get(self.resolution, 720)
        if _has_ffmpeg():
            return (f"bestvideo[height<={max_h}]+bestaudio/bestvideo[height<={max_h}]"
                    f"/best[height<={max_h}]/best")
        # Without ffmpeg grab a single video-only stream; MPV plays mp4/webm/mkv.
        return (f"bestvideo[height<={max_h}][ext=mp4]/bestvideo[height<={max_h}]"
                f"/best[height<={max_h}][ext=mp4]/best[height<={max_h}]/best")

    def _download_options(self, output_template: str, progress_hook) -> dict:
        runtimes = _js_runtimes()
        if not runtimes:
            raise RuntimeError("YouTube downloads require Node.js 22+ or Deno 2.3+. "
                               "Install a runtime and restart Motiv.")
        return {
            "format": self.get_format_string(),
            "outtmpl": output_template + ".%(ext)s",
            "quiet": True,
            "no_warnings": True,
            "progress_hooks": [progress_hook],
            "noplaylist": True,
            "ignoreerrors": False,
            "js_runtimes": runtimes,
        }

    def _progress_hook(self, game_id: str):
        """yt-dlp calls hooks many times per second; only emit on whole-% changes."""
        last = [-1]

        def hook(d):
            status = d.get("status")
            if status == "downloading":
                total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
                if total > 0:
                    pct = int(d.get("downloaded_bytes", 0) * 100 / total)
                    if pct != last[0]:
                        last[0] = pct
                        self.signals.progress.emit(game_id, float(min(pct, 99)))
            elif status == "finished":
                self.signals.progress.emit(game_id, 99.0)
        return hook

    # ------------------------------------------------------------------ workers

    @staticmethod
    def _search(game_name: str) -> list[dict]:
        if yt_dlp is None:
            raise RuntimeError("yt-dlp is not installed. Run: pip install -r requirements.txt")
        opts = {"quiet": True, "no_warnings": True, "extract_flat": True, "noplaylist": True}
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(f"ytsearch{SEARCH_RESULTS}:{game_name} game trailer", download=False)
        sources = []
        for entry in (info or {}).get("entries") or []:
            if not entry:
                continue
            url = entry.get("url") or f"https://www.youtube.com/watch?v={entry.get('id', '')}"
            sources.append({"url": url, "title": entry.get("title") or "Unknown", "downloaded": False})
            if len(sources) >= SEARCH_RESULTS:
                break
        return sources

    def _download(self, game_id: str, url: str, source_index: int) -> str:
        """Download one source; returns the final path or raises."""
        if yt_dlp is None:
            raise RuntimeError("yt-dlp is not installed. Run: pip install -r requirements.txt")
        for old in trailer_files(game_id, source_index):
            _remove_with_retry(old)
        template = str(TRAILERS_DIR / trailer_stem(game_id, source_index))
        with yt_dlp.YoutubeDL(self._download_options(template, self._progress_hook(game_id))) as ydl:
            ydl.download([url])
        path = find_trailer_file(game_id, source_index)
        if not path:
            raise RuntimeError("File not found after download")
        return path

    # ------------------------------------------------------------------ public API

    def search_and_download(self, game_id: str, game_name: str, source_index: int = 0) -> None:
        """Search YouTube, publish the sources, then download (with fallbacks)."""
        def job():
            try:
                self.signals.status.emit(game_id, "Searching trailers...")
                sources = self._search(game_name)
                if not sources:
                    self.signals.finished.emit(game_id, False, "No trailers found", -1)
                    return
                self.signals.sources_found.emit(game_id, sources)

                order = [source_index] + [i for i in range(len(sources)) if i != source_index]
                last_error = "Download failed (all sources restricted/unavailable)"
                for idx in order:
                    if idx >= len(sources):
                        continue
                    self.signals.status.emit(game_id, f"Downloading source {idx + 1}...")
                    try:
                        path = self._download(game_id, sources[idx]["url"], idx)
                    except Exception as e:
                        last_error = str(e)
                        print(f"Source {idx + 1} failed for {game_name}: {e}")
                        continue
                    self.signals.progress.emit(game_id, 100.0)
                    self.signals.finished.emit(game_id, True, path, idx)
                    return
                self.signals.finished.emit(game_id, False, last_error, -1)
            except Exception as e:
                print(f"Search/download error for {game_name}: {e}")
                self.signals.finished.emit(game_id, False, str(e), -1)

        self._pool.submit(job)

    def download_from_url(self, game_id: str, url: str, source_index: int) -> None:
        """Download a specific URL into the slot of ``source_index``."""
        def job():
            try:
                self.signals.status.emit(game_id, "Downloading trailer...")
                path = self._download(game_id, url, source_index)
                self.signals.progress.emit(game_id, 100.0)
                self.signals.finished.emit(game_id, True, path, source_index)
            except Exception as e:
                print(f"Download error ({game_id}): {e}")
                self.signals.finished.emit(game_id, False, str(e), source_index)

        self._pool.submit(job)
