"""Main window, proximity spring tilt engine and entry point."""

from __future__ import annotations

import math
import os
import sys
import time
import traceback
from dataclasses import dataclass
from functools import partial
from typing import Optional

from . import shader, win32
from .designs import DESIGN_ORDER, DESIGNS, menu_stylesheet, resolve_design
from .downloader import TrailerDownloader
from .library import extract_game_name, generate_game_id
from .models import (RESOLUTIONS, TILT_MODE_LABELS, TILT_MODES, Game, TrailerSource, ensure_dirs,
                     load_games, load_settings, save_games, save_settings, trailer_files, trailer_path_for)
from .mpv import MPVPlayerManager
from .qt import QtCore, QtGui, QtWidgets
from .widgets import Backdrop, EmptyState, GameTile, TopBar

QEvent = QtCore.QEvent
QObject = QtCore.QObject
QPoint = QtCore.QPoint
Qt = QtCore.Qt
QTimer = QtCore.QTimer

QAction = QtGui.QAction
QActionGroup = QtGui.QActionGroup
QColor = QtGui.QColor
QCursor = QtGui.QCursor
QDragEnterEvent = QtGui.QDragEnterEvent
QDropEvent = QtGui.QDropEvent
QFont = QtGui.QFont
QGuiApplication = QtGui.QGuiApplication
QKeyEvent = QtGui.QKeyEvent
QPalette = QtGui.QPalette

QApplication = QtWidgets.QApplication
QGridLayout = QtWidgets.QGridLayout
QInputDialog = QtWidgets.QInputDialog
QMainWindow = QtWidgets.QMainWindow
QMenu = QtWidgets.QMenu
QStackedLayout = QtWidgets.QStackedLayout
QVBoxLayout = QtWidgets.QVBoxLayout
QWidget = QtWidgets.QWidget


def _clamp(v: float, lo: float, hi: float) -> float:
    return lo if v < lo else hi if v > hi else v


def _smoothstep(t: float) -> float:
    t = _clamp(t, 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def _shape_tilt(u: float) -> float:
    """Gentle cubic response: calm near card centre, crisp toward edges."""
    u = _clamp(u, -1.0, 1.0)
    return 0.78 * u + 0.22 * (u * u * u)


@dataclass
class _SpringState:
    tx: float = 0.0
    vtx: float = 0.0
    ty: float = 0.0
    vty: float = 0.0
    hover: float = 0.0
    vhover: float = 0.0
    prox: float = 0.0
    vprox: float = 0.0
    mx: float = 0.5
    my: float = 0.5
    last_sent: Optional[tuple[float, float, float, float, float, float]] = None
    last_overlay: Optional[tuple[int, float, float]] = None


def _step_spring(x: float, v: float, target: float, omega: float, dt: float) -> tuple[float, float]:
    """Exact analytic step of a critically damped spring (zero overshoot, zero jitter)."""
    e = math.exp(-omega * dt)
    dx = x - target
    c2 = v + omega * dx
    nx = target + (dx + c2 * dt) * e
    nv = (v - omega * c2 * dt) * e
    return nx, nv


# ============================================================================
# Proximity spring tilt engine
# ============================================================================

class TiltEngine(QObject):
    """Tracks the cursor and drives smooth 3D rotation, parallax, and hover titles.

    - Direct hover over a card gives responsive 3D rotation, recessed video
      parallax, subtle elevation lift, and fades in the bottom title overlay.
    - Moving the cursor *nearby* a card induces a subtle magnetic 3D lean
      toward the cursor and illuminates its sculpted border without showing
      its title (titles only appear on direct hover).
    """

    ACTIVE_MS = 16
    IDLE_MS = 40
    OMEGA_IN = 12.5
    OMEGA_OUT = 7.4
    NEARBY_TILT = 0.46
    WINDOW_HALO = 220

    def __init__(self, window: "TrailerGridWindow"):
        super().__init__(window)
        self.w = window
        self._last = time.monotonic()
        self._springs: dict[str, _SpringState] = {}
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.setInterval(self.IDLE_MS)
        self.timer.timeout.connect(self.tick)

    def start(self) -> None:
        self._last = time.monotonic()
        self.timer.start()

    def stop(self) -> None:
        self.timer.stop()

    def reset_tile(self, game_id: str) -> None:
        self._springs.pop(game_id, None)

    def invalidate_overlays(self) -> None:
        for st in self._springs.values():
            st.last_overlay = None

    def apply_pointer(self, pos: QPoint, dt: float = 0.016, snap: bool = False) -> bool:
        """Advance spring states for one cursor position. Returns True if still animating."""
        mode = self.w.settings.tilt_mode
        win_geo = self.w.frameGeometry().adjusted(
            -self.WINDOW_HALO, -self.WINDOW_HALO, self.WINDOW_HALO, self.WINDOW_HALO
        )
        in_halo = win_geo.contains(pos)
        busy = False

        for gid in [g for g in self._springs if g not in self.w.tiles]:
            self._springs.pop(gid, None)

        inset = float(self.w.design["shader"].get("inset", 15))

        for gid, tile in self.w.tiles.items():
            if not tile.isVisible():
                continue
            st = self._springs.setdefault(gid, _SpringState())
            tw, th = max(1.0, float(tile.width())), max(1.0, float(tile.height()))
            # Active card area inside inset
            cx, cy = 0.5 * tw, 0.5 * th
            hw = max(8.0, 0.5 * tw - inset)
            hh = max(8.0, 0.5 * th - inset)

            if in_halo:
                local = tile.mapFromGlobal(pos)
                lx, ly = float(local.x()), float(local.y())
                dx = (lx - cx) / hw
                dy = (ly - cy) / hh

                out_x = max(0.0, abs(lx - cx) - hw)
                out_y = max(0.0, abs(ly - cy) - hh)
                edge_dist = math.hypot(out_x, out_y)
                influence_r = max(260.0, 0.95 * math.hypot(tw, th))

                if edge_dist <= 0.0:
                    # Direct hover on this trailer card
                    smx = _clamp((lx - (cx - hw)) / (2.0 * hw), 0.0, 1.0)
                    smy = _clamp((ly - (cy - hh)) / (2.0 * hh), 0.0, 1.0)
                    t_hover = 1.0
                    if mode != "off":
                        t_tx = _shape_tilt(smx * 2.0 - 1.0)
                        t_ty = _shape_tilt(smy * 2.0 - 1.0)
                        t_prox = 1.0
                        t_mx, t_my = smx, smy
                    else:
                        t_tx = t_ty = t_prox = 0.0
                        t_mx, t_my = 0.5, 0.5
                    omega = self.OMEGA_IN
                elif mode != "off" and edge_dist < influence_r:
                    # Nearby mouse: subtle magnetic rotation & rim light, NO title hover
                    prox = _smoothstep(1.0 - edge_dist / influence_r)
                    mag = max(1.0, math.hypot(dx, dy))
                    t_tx = (dx / mag) * self.NEARBY_TILT * prox
                    t_ty = (dy / mag) * self.NEARBY_TILT * prox
                    t_hover = 0.0
                    t_prox = prox
                    t_mx = _clamp(0.5 + 0.5 * dx, -0.35, 1.35)
                    t_my = _clamp(0.5 + 0.5 * dy, -0.35, 1.35)
                    omega = self.OMEGA_IN if prox >= st.prox else self.OMEGA_OUT
                else:
                    t_tx = t_ty = t_hover = t_prox = 0.0
                    t_mx, t_my = st.mx, st.my
                    omega = self.OMEGA_OUT
            else:
                t_tx = t_ty = t_hover = t_prox = 0.0
                t_mx, t_my = 0.5, 0.5
                omega = self.OMEGA_OUT

            if snap:
                st.tx, st.vtx = t_tx, 0.0
                st.ty, st.vty = t_ty, 0.0
                st.hover, st.vhover = t_hover, 0.0
                st.prox, st.vprox = t_prox, 0.0
                st.mx, st.my = t_mx, t_my
            else:
                st.tx, st.vtx = _step_spring(st.tx, st.vtx, t_tx, omega, dt)
                st.ty, st.vty = _step_spring(st.ty, st.vty, t_ty, omega, dt)
                st.hover, st.vhover = _step_spring(st.hover, st.vhover, t_hover, omega, dt)
                st.prox, st.vprox = _step_spring(st.prox, st.vprox, t_prox, omega, dt)
                mk = 1.0 - math.exp(-dt * 16.0)
                st.mx += (t_mx - st.mx) * mk
                st.my += (t_my - st.my) * mk

            settled = True
            for attr, vattr, tgt in (("tx", "vtx", t_tx), ("ty", "vty", t_ty),
                                     ("hover", "vhover", t_hover), ("prox", "vprox", t_prox)):
                val, vel = getattr(st, attr), getattr(st, vattr)
                if abs(val - tgt) < 0.0008 and abs(vel) < 0.005:
                    setattr(st, attr, tgt)
                    setattr(st, vattr, 0.0)
                else:
                    settled = False

            if not settled or (in_halo and (t_hover > 0.0 or t_prox > 0.0)):
                busy = True

            sig = (
                round(st.tx, 3), round(st.ty, 3), round(st.hover, 3), round(st.prox, 3),
                round(st.mx, 3), round(st.my, 3),
            )
            if sig != st.last_sent or snap:
                st.last_sent = sig
                tile.set_tilt(st.tx, st.ty, st.hover, st.prox, st.mx, st.my)
                self.w.push_tilt(tile)

            # Hover-only in-video title overlay (deduplicated at ~24 alpha levels)
            ov_sig = (int(round(st.hover * 32)), round(st.tx, 2), round(st.ty, 2)) if st.hover > 0.02 else (0, 0.0, 0.0)
            if ov_sig != st.last_overlay or snap:
                st.last_overlay = ov_sig
                self.w.push_title_overlay(tile)

        return busy

    def tick(self) -> None:
        now = time.monotonic()
        dt = _clamp(now - self._last, 0.001, 0.05)
        self._last = now
        if self.w.isMinimized() or not self.w.isVisible():
            return
        busy = self.apply_pointer(QCursor.pos(), dt)
        interval = self.ACTIVE_MS if busy else self.IDLE_MS
        if self.timer.interval() != interval:
            self.timer.setInterval(interval)


# ============================================================================
# Main window
# ============================================================================

class TrailerGridWindow(QMainWindow):
    """Window displaying the trailer grid."""

    def __init__(self, *, autoplay: bool = True):
        super().__init__()
        ensure_dirs()
        self._autoplay = autoplay
        self.settings = load_settings()
        self.games: dict[str, Game] = load_games()
        self.mpv = MPVPlayerManager()
        self.downloader = TrailerDownloader(resolution=self.settings.resolution)
        self.tiles: dict[str, GameTile] = {}
        self.design = resolve_design(self.settings.design, self.settings.theme)
        self._cols = 0
        self._downloading: set[str] = set()

        sig = self.downloader.signals
        sig.progress.connect(self.on_download_progress, Qt.ConnectionType.QueuedConnection)
        sig.finished.connect(self.on_download_finished, Qt.ConnectionType.QueuedConnection)
        sig.status.connect(self.on_download_status, Qt.ConnectionType.QueuedConnection)
        sig.sources_found.connect(self.on_sources_found, Qt.ConnectionType.QueuedConnection)

        self._relayout_timer = QTimer(self)
        self._relayout_timer.setSingleShot(True)
        self._relayout_timer.setInterval(80)
        self._relayout_timer.timeout.connect(self._on_resized)

        self._build_ui()
        self.tilt = TiltEngine(self)

        self.setWindowTitle("Motiv")
        self.resize(1380, 820)
        self.setAcceptDrops(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        self.apply_design()
        self.rebuild_grid()
        if autoplay:
            self.show()
            win32.force_show_window(int(self.winId()))
            self.tilt.start()

    # ------------------------------------------------------------------ UI

    def _build_ui(self) -> None:
        self.backdrop = Backdrop()
        self.setCentralWidget(self.backdrop)
        root = QVBoxLayout(self.backdrop)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.topbar = TopBar()
        self.topbar.design_selected.connect(self.set_design)
        self.topbar.tilt_clicked.connect(self.cycle_tilt_mode)
        self.topbar.pause_clicked.connect(self.pause_all_videos)
        self.topbar.menu_requested.connect(self._show_global_menu)
        root.addWidget(self.topbar)

        content = QWidget()
        self.stack = QStackedLayout(content)
        self.empty = EmptyState()
        self.stack.addWidget(self.empty)
        self.grid_container = QWidget()
        self.grid_layout = QGridLayout(self.grid_container)
        self.grid_layout.setSpacing(0)
        self.grid_layout.setContentsMargins(6, 4, 6, 6)
        self.stack.addWidget(self.grid_container)
        root.addWidget(content, stretch=1)

        self.topbar.setVisible(self.settings.show_topbar)

    def _update_info(self) -> None:
        n = len(self.games)
        parts = [f"{n} Game{'s' if n != 1 else ''}"]
        if self._downloading:
            parts.append(f"{len(self._downloading)} Downloading")
        if self.mpv.global_paused:
            parts.append("Paused")
        self.topbar.set_info("  ·  ".join(parts))
        self.topbar.set_paused(self.mpv.global_paused)
        self.topbar.set_tilt_mode(TILT_MODE_LABELS[self.settings.tilt_mode])

    # ------------------------------------------------------------------ tile UV sync

    def _sync_tile_uvs(self, push: bool = True) -> None:
        """Compute each tile's normalized window rect so shader backdrop is seamless."""
        bw = max(1.0, float(self.backdrop.width()))
        bh = max(1.0, float(self.backdrop.height()))
        for tile in self.tiles.values():
            if not tile.isVisible():
                continue
            tl = tile.mapTo(self.backdrop, QPoint(0, 0))
            uv = (
                tl.x() / bw,
                tl.y() / bh,
                (tl.x() + tile.width()) / bw,
                (tl.y() + tile.height()) / bh,
            )
            tile.set_tile_uv(uv)
            if push:
                self.push_tilt(tile, queue=True)

    # ------------------------------------------------------------------ design

    def apply_design(self) -> None:
        d = self.design = resolve_design(self.settings.design, self.settings.theme)
        self.backdrop.set_design(d)
        self.topbar.apply_design(d)
        self.empty.set_design(d)
        self.tilt.invalidate_overlays()

        for tile in self.tiles.values():
            tile.set_design(d)
            tile.surface.set_radius(tile.surface_radius(self.settings.tilt_mode))
        self._sync_tile_uvs(push=True)
        for tile in self.tiles.values():
            self.push_title_overlay(tile)
        self._update_info()

    def set_design(self, design_id: str) -> None:
        if design_id not in DESIGNS:
            return
        self.settings.design = design_id
        save_settings(self.settings)
        self.apply_design()

    def cycle_design(self, step: int = 1) -> None:
        cur = self.design["id"]
        i = DESIGN_ORDER.index(cur) if cur in DESIGN_ORDER else 0
        self.set_design(DESIGN_ORDER[(i + step) % len(DESIGN_ORDER)])

    def set_tilt_mode(self, mode: str) -> None:
        if mode not in TILT_MODES or mode == self.settings.tilt_mode:
            return
        self.settings.tilt_mode = mode
        save_settings(self.settings)
        for i, tile in enumerate(self.tiles.values()):
            tile.tx = tile.ty = tile.hover = tile.prox = 0.0
            self.tilt.reset_tile(tile.game.id)
            if self._autoplay:
                self._restart_tile(tile, delay=150 + i * 60)
        self._update_info()

    def cycle_tilt_mode(self) -> None:
        i = TILT_MODES.index(self.settings.tilt_mode)
        self.set_tilt_mode(TILT_MODES[(i + 1) % len(TILT_MODES)])

    def toggle_topbar(self) -> None:
        self.settings.show_topbar = not self.settings.show_topbar
        self.topbar.setVisible(self.settings.show_topbar)
        save_settings(self.settings)
        QTimer.singleShot(40, lambda: self._sync_tile_uvs(push=True))

    def toggle_fullscreen(self) -> None:
        if self.isFullScreen():
            self.showNormal()
        else:
            self.showFullScreen()

    # ------------------------------------------------------------------ tilt -> MPV

    def _shader_opts(self, tile: GameTile) -> str:
        dpr = round(tile.surface.devicePixelRatioF(), 3)
        return (
            shader.static_opts(self.design, dpr, tile.tile_uv) + ","
            + shader.live_opts(tile.tx, tile.ty, tile.hover, tile.prox, tile.mx, tile.my)
        )

    def push_tilt(self, tile: GameTile, *, queue: bool = False) -> None:
        if not tile.is_playing:
            return
        mode = self.settings.tilt_mode
        gid = tile.game.id
        if mode == "shader":
            self.mpv.set_shader_opts(gid, self._shader_opts(tile), queue=queue)
        elif mode == "parallax":
            self.mpv.set_parallax(gid, tile.tx, tile.ty, tile.hover, tile.prox)

    def push_title_overlay(self, tile: GameTile) -> None:
        if not tile.is_playing:
            return
        self.mpv.set_title_overlay(tile.game.id, tile.game.name, self.design,
                                   tile.hover, tile.tx, tile.ty)

    def _on_tile_status_changed(self, game_id: str, text: str) -> None:
        tile = self.tiles.get(game_id)
        if tile and tile.is_playing:
            self.mpv.set_status_overlay(game_id, text, self.design)

    # ------------------------------------------------------------------ grid

    def _new_tile(self, game: Game, index: int) -> GameTile:
        tile = GameTile(game, self.design, index)
        tile.request_menu.connect(self._show_tile_menu)
        tile.request_toggle_pause.connect(self.toggle_tile_pause)
        tile.status_changed.connect(self._on_tile_status_changed)
        return tile

    def rebuild_grid(self) -> None:
        """Sync tiles with games. Existing tiles (and their players) are kept."""
        for gid in [g for g in self.tiles if g not in self.games]:
            tile = self.tiles.pop(gid)
            self.tilt.reset_tile(gid)
            self.mpv.stop(gid)
            self.grid_layout.removeWidget(tile)
            tile.hide()
            tile.deleteLater()

        new_ids = []
        for idx, (gid, game) in enumerate(self.games.items()):
            tile = self.tiles.get(gid)
            if tile is None:
                tile = self._new_tile(game, idx)
                self.tiles[gid] = tile
                new_ids.append(gid)
            else:
                tile.game = game
                if tile.index != idx:
                    tile.index = idx
                    tile.invalidate()

        self.stack.setCurrentWidget(self.grid_container if self.games else self.empty)
        self._layout_tiles(force=True)
        QTimer.singleShot(50, lambda: self._sync_tile_uvs(push=True))
        if self._autoplay:
            for i, gid in enumerate(new_ids):
                QTimer.singleShot(280 + i * 70, partial(self._start_by_id, gid))
        self._update_info()

    def _best_cols(self, n: int) -> int:
        area = self.grid_container.size()
        W, H = max(1, area.width()), max(1, area.height())
        best, best_score = 1, -1.0
        for cols in range(1, n + 1):
            rows = math.ceil(n / cols)
            cw, ch = W / cols, H / rows
            vw = min(cw, ch * 16 / 9)
            score = vw * vw * 9 / 16 * n
            if score > best_score + 1e-6:
                best, best_score = cols, score
        return best

    def _layout_tiles(self, force: bool = False) -> None:
        n = len(self.tiles)
        if n == 0:
            self._cols = 0
            return
        cols = self._best_cols(n)
        if cols == self._cols and not force:
            return
        self._cols = cols
        gl = self.grid_layout
        for tile in self.tiles.values():
            gl.removeWidget(tile)
        for r in range(gl.rowCount()):
            gl.setRowStretch(r, 0)
        for c in range(gl.columnCount()):
            gl.setColumnStretch(c, 0)
        rows = math.ceil(n / cols)
        for idx, tile in enumerate(self.tiles.values()):
            gl.addWidget(tile, idx // cols, idx % cols)
            tile.show()
        for r in range(rows):
            gl.setRowStretch(r, 1)
        for c in range(cols):
            gl.setColumnStretch(c, 1)

    def _on_resized(self) -> None:
        self._layout_tiles()
        self._sync_tile_uvs(push=True)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._relayout_timer.start()

    # ------------------------------------------------------------------ playback

    def _start_by_id(self, game_id: str) -> None:
        tile = self.tiles.get(game_id)
        if tile is not None:
            self._start_tile(tile)

    def _start_tile(self, tile: GameTile) -> None:
        if tile.is_playing or not tile.game.has_trailer():
            return
        self._sync_tile_uvs(push=False)
        shader_arg = None
        if self.settings.tilt_mode == "shader":
            shader_arg = (shader.shader_path(), self._shader_opts(tile))
        if self.mpv.play(tile.game.id, tile.game.trailer_path, int(tile.surface.winId()), shader=shader_arg):
            tile.is_playing = True
            tile.surface.set_radius(tile.surface_radius(self.settings.tilt_mode))
            tile.surface.begin_attach()
            tile.set_paused(self.mpv.global_paused)

    def _stop_tile(self, tile: GameTile) -> None:
        self.mpv.stop(tile.game.id)
        tile.is_playing = False

    def _restart_tile(self, tile: GameTile, delay: int = 200) -> None:
        self._stop_tile(tile)
        tile.recreate_surface()
        QTimer.singleShot(delay, partial(self._start_by_id, tile.game.id))

    def start_all_videos(self) -> None:
        for i, gid in enumerate(self.tiles):
            QTimer.singleShot(i * 70, partial(self._start_by_id, gid))

    def toggle_tile_pause(self, game_id: str) -> None:
        tile = self.tiles.get(game_id)
        if tile and tile.is_playing:
            tile.set_paused(self.mpv.toggle_pause(game_id))

    def pause_all_videos(self) -> None:
        paused = self.mpv.toggle_pause_all()
        for tile in self.tiles.values():
            if tile.is_playing:
                tile.set_paused(paused)
        self._update_info()

    # ------------------------------------------------------------------ drag & drop

    def dragEnterEvent(self, event: QDragEnterEvent):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
            self.empty.set_drag_active(True)
            self.topbar.set_info("Drop to add games")

    def dragLeaveEvent(self, event):
        self.empty.set_drag_active(False)
        self._update_info()

    def dropEvent(self, event: QDropEvent):
        self.empty.set_drag_active(False)
        added = False
        for url in event.mimeData().urls():
            added |= self.process_dropped_item(url.toLocalFile(), rebuild=False)
        if added:
            save_games(self.games)
            self.rebuild_grid()
        self._update_info()

    def process_dropped_item(self, file_path: str, rebuild: bool = True) -> bool:
        game_name = extract_game_name(file_path)
        if not game_name:
            return False
        game_id = generate_game_id(game_name)
        if not game_id or game_id in self.games:
            return False
        game = Game(id=game_id, name=game_name, shortcut_path=file_path,
                    trailer_path=trailer_path_for(game_id, 0))
        self.games[game_id] = game
        self._downloading.add(game_id)
        self.downloader.search_and_download(game_id, game_name, 0)
        if rebuild:
            save_games(self.games)
            self.rebuild_grid()
        return True

    # ------------------------------------------------------------------ download handlers

    def on_download_status(self, game_id: str, status: str):
        tile = self.tiles.get(game_id)
        if tile:
            busy = status.startswith(("Searching", "Downloading"))
            tile.set_status(status, "busy" if busy else "info", auto_hide=not busy)

    def on_download_progress(self, game_id: str, percentage: float):
        tile = self.tiles.get(game_id)
        if tile:
            tile.set_progress(percentage)

    def on_download_finished(self, game_id: str, success: bool, message: str, source_index: int):
        self._downloading.discard(game_id)
        self._update_info()
        game = self.games.get(game_id)
        if game is None:
            return
        tile = self.tiles.get(game_id)
        if not success:
            print(f"Download failed for {game.name}: {message}")
            if tile:
                tile.set_progress(-1)
                tile.set_status(f"Error: {message[:60]}", "error")
            return

        game.trailer_path = message
        if 0 <= source_index < len(game.sources):
            game.current_source_index = source_index
            game.sources[source_index].downloaded = True
            game.sources[source_index].local_path = message
        save_games(self.games)
        if tile is None:
            return
        tile.game = game
        tile.set_status("Ready", "ok", auto_hide=True)
        if tile.is_playing and self.mpv.is_running(game_id) and self.mpv.loadfile(game_id, message):
            return
        self._restart_tile(tile, delay=300)

    def on_sources_found(self, game_id: str, sources_data: list):
        game = self.games.get(game_id)
        if game is None:
            return
        known = {s.url: s for s in game.sources}
        new_sources = []
        for s in sources_data:
            src = TrailerSource(**s)
            old = known.get(src.url)
            if old and old.local_path and os.path.exists(old.local_path):
                src.downloaded, src.local_path = True, old.local_path
            new_sources.append(src)
        game.sources = new_sources
        save_games(self.games)
        tile = self.tiles.get(game_id)
        if tile:
            tile.game = game

    # ------------------------------------------------------------------ trailer source management

    def _begin_download(self, game: Game, url: Optional[str], source_index: int) -> None:
        tile = self.tiles.get(game.id)
        if tile:
            self._stop_tile(tile)
        game.current_source_index = source_index
        game.trailer_path = trailer_path_for(game.id, source_index)
        save_games(self.games)
        self._downloading.add(game.id)
        self._update_info()
        if url:
            self.downloader.download_from_url(game.id, url, source_index)
        else:
            self.downloader.search_and_download(game.id, game.name, source_index)

    def change_trailer_source(self, game_id: str, source_index: int):
        game = self.games.get(game_id)
        if game is None or source_index >= len(game.sources):
            return
        source = game.sources[source_index]
        if source.downloaded and source.local_path and os.path.exists(source.local_path):
            game.current_source_index = source_index
            game.trailer_path = source.local_path
            save_games(self.games)
            tile = self.tiles.get(game_id)
            if tile:
                tile.game = game
                tile.set_status("Ready", "ok", auto_hide=True)
                if not (tile.is_playing and self.mpv.loadfile(game_id, game.trailer_path)):
                    self._restart_tile(tile, delay=200)
            return
        self._begin_download(game, source.url, source_index)

    def redownload_single_trailer(self, game_id: str):
        game = self.games.get(game_id)
        if game is None:
            return
        idx = game.current_source_index
        if game.sources and idx < len(game.sources):
            self._begin_download(game, game.sources[idx].url, idx)
        else:
            self._begin_download(game, None, 0)

    def redownload_all_trailers(self):
        for gid in list(self.games):
            self.redownload_single_trailer(gid)

    def add_custom_url(self, game_id: str):
        game = self.games.get(game_id)
        if game is None:
            return
        url, ok = QInputDialog.getText(self, "Custom Trailer URL", "Enter YouTube URL:",
                                       text="https://www.youtube.com/watch?v=")
        url = (url or "").strip()
        if not ok or not url or url.endswith("watch?v="):
            return
        game.sources.append(TrailerSource(url=url, title="Custom URL"))
        self._begin_download(game, url, len(game.sources) - 1)

    def remove_game(self, game_id: str, delete_files: bool):
        game = self.games.pop(game_id, None)
        if game is None:
            return
        tile = self.tiles.get(game_id)
        if tile:
            self._stop_tile(tile)
        if delete_files:
            for path in trailer_files(game_id):
                try:
                    path.unlink(missing_ok=True)
                except OSError as e:
                    print(f"Error deleting {path.name}: {e}")
        save_games(self.games)
        self.rebuild_grid()

    def set_resolution(self, resolution: str):
        self.settings.resolution = resolution
        self.downloader.resolution = resolution
        save_settings(self.settings)

    def set_resolution_and_redownload(self, game_id: str, resolution: str):
        self.set_resolution(resolution)
        self.redownload_single_trailer(game_id)

    # ------------------------------------------------------------------ menus

    def _menu(self) -> QMenu:
        menu = QMenu(self)
        menu.setStyleSheet(menu_stylesheet(self.design))
        return menu

    def _add_choice(self, menu: QMenu, items, current, callback) -> None:
        group = QActionGroup(menu)
        group.setExclusive(True)
        for key, label in items:
            act = QAction(label, menu, checkable=True)
            act.setChecked(key == current)
            act.triggered.connect(lambda _=False, k=key: callback(k))
            group.addAction(act)
            menu.addAction(act)

    def _add_common_menus(self, menu: QMenu, game_id: Optional[str] = None) -> None:
        design_menu = menu.addMenu("Design")
        self._add_choice(design_menu,
                         [(did, f"{DESIGNS[did]['name']}\t{i + 1}") for i, did in enumerate(DESIGN_ORDER)],
                         self.design["id"], self.set_design)

        tilt_menu = menu.addMenu(f"Tilt effect [{TILT_MODE_LABELS[self.settings.tilt_mode]}]")
        self._add_choice(tilt_menu, [(m, TILT_MODE_LABELS[m]) for m in TILT_MODES],
                         self.settings.tilt_mode, self.set_tilt_mode)

        res_menu = menu.addMenu(f"Resolution [{self.settings.resolution}]")
        if game_id:
            self._add_choice(res_menu, [(r, r) for r in RESOLUTIONS], self.settings.resolution,
                             lambda r: self.set_resolution_and_redownload(game_id, r))
        else:
            self._add_choice(res_menu, [(r, r) for r in RESOLUTIONS], self.settings.resolution, self.set_resolution)
        res_menu.addSeparator()
        res_menu.addAction(f"Re-download all trailers at {self.settings.resolution}", self.redownload_all_trailers)

        view = menu.addMenu("View")
        for label, checked, fn in (("Top bar\tH", self.settings.show_topbar, self.toggle_topbar),
                                   ("Fullscreen\tF11", self.isFullScreen(), self.toggle_fullscreen)):
            act = QAction(label, view, checkable=True)
            act.setChecked(checked)
            act.triggered.connect(fn)
            view.addAction(act)

    def _show_tile_menu(self, tile: GameTile, pos: QPoint) -> None:
        game = self.games.get(tile.game.id)
        if game is None:
            return
        menu = self._menu()
        src_menu = menu.addMenu("Trailer source")
        ordinals = ["1st", "2nd", "3rd"]
        group = QActionGroup(src_menu)
        for i in range(max(3, len(game.sources))):
            label = ordinals[i] if i < 3 else f"#{i + 1}"
            if i < len(game.sources):
                src = game.sources[i]
                title = src.title if len(src.title) <= 50 else src.title[:50] + "..."
                act = QAction(f"{label}: {title}" + ("  ●" if src.downloaded else ""), src_menu, checkable=True)
                act.setChecked(i == game.current_source_index)
                act.triggered.connect(lambda _=False, idx=i: self.change_trailer_source(game.id, idx))
                group.addAction(act)
            else:
                act = QAction(f"{label}: (searching...)", src_menu)
                act.setEnabled(False)
            src_menu.addAction(act)
        src_menu.addSeparator()
        src_menu.addAction("Paste custom URL...", lambda: self.add_custom_url(game.id))

        menu.addAction("Re-download this trailer", lambda: self.redownload_single_trailer(game.id))
        paused = self.mpv.is_paused(game.id)
        menu.addAction("Resume" if paused else "Pause", lambda: self.toggle_tile_pause(game.id))
        menu.addSeparator()
        self._add_common_menus(menu, game.id)
        menu.addSeparator()
        rm = menu.addMenu("Remove game")
        rm.addAction("Remove from grid (keep files)", lambda: self.remove_game(game.id, False))
        rm.addAction("Remove and delete trailer files", lambda: self.remove_game(game.id, True))
        menu.exec(pos)

    def _show_global_menu(self, pos: QPoint) -> None:
        menu = self._menu()
        self._add_common_menus(menu)
        menu.addSeparator()
        menu.addAction("Pause / resume all\tSpace", self.pause_all_videos)
        menu.addAction("Exit\tEsc", self.close)
        menu.exec(pos)

    def contextMenuEvent(self, event):
        self._show_global_menu(event.globalPos())

    # ------------------------------------------------------------------ keyboard

    def keyPressEvent(self, event: QKeyEvent):
        key = int(event.key())
        K = Qt.Key
        k1 = int(K.Key_1)
        if key == int(K.Key_Escape):
            if self.isFullScreen():
                self.showNormal()
            else:
                self.close()
        elif key == int(K.Key_Space):
            self.pause_all_videos()
        elif k1 <= key < k1 + len(DESIGN_ORDER):
            self.set_design(DESIGN_ORDER[key - k1])
        elif key == int(K.Key_D):
            shift = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
            self.cycle_design(-1 if shift else 1)
        elif key == int(K.Key_T):
            self.cycle_tilt_mode()
        elif key == int(K.Key_H):
            self.toggle_topbar()
        elif key in (int(K.Key_F11), int(K.Key_F)):
            self.toggle_fullscreen()
        else:
            super().keyPressEvent(event)

    # ------------------------------------------------------------------ window events

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange:
            self.backdrop.set_suspended(self.isMinimized())

    def closeEvent(self, event):
        self.tilt.stop()
        self.backdrop.set_suspended(True)
        self.mpv.cleanup()
        self.downloader.shutdown()
        save_games(self.games)
        event.accept()


# ============================================================================
# Entry point
# ============================================================================

def exception_hook(exctype, value, tb):
    print("=" * 50)
    print("CRASH DETECTED:")
    traceback.print_exception(exctype, value, tb)
    print("=" * 50)
    sys.__excepthook__(exctype, value, tb)


def main():
    sys.excepthook = exception_hook
    try:
        QGuiApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    except Exception:
        pass

    app = QApplication(sys.argv)
    app.setApplicationName("Motiv")
    app.setStyle("Fusion")
    font = QFont()
    font.setFamilies(["Segoe UI Variable Text", "Segoe UI"])
    font.setPointSizeF(9.5)
    app.setFont(font)

    palette = QPalette()
    for role, color in (
        (QPalette.ColorRole.Window, (8, 10, 16)), (QPalette.ColorRole.WindowText, (240, 243, 250)),
        (QPalette.ColorRole.Base, (12, 15, 24)), (QPalette.ColorRole.AlternateBase, (18, 22, 34)),
        (QPalette.ColorRole.ToolTipBase, (16, 20, 30)), (QPalette.ColorRole.ToolTipText, (240, 243, 250)),
        (QPalette.ColorRole.Text, (240, 243, 250)), (QPalette.ColorRole.Button, (16, 20, 30)),
        (QPalette.ColorRole.ButtonText, (240, 243, 250)), (QPalette.ColorRole.BrightText, (118, 169, 255)),
        (QPalette.ColorRole.Highlight, (118, 169, 255)), (QPalette.ColorRole.HighlightedText, (8, 10, 16)),
    ):
        palette.setColor(role, QColor(*color))
    app.setPalette(palette)

    window = TrailerGridWindow()
    window.raise_()
    sys.exit(app.exec())
