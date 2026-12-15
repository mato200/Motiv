"""MPV process management with persistent IPC channels.

Each trailer runs in its own ``mpv`` process embedded via ``--wid``. Commands
go over one long-lived named-pipe connection per player (instead of opening
the pipe for every command), which makes 60 Hz tilt updates cheap.
"""

from __future__ import annotations

import json
import os
import random
import shutil
import subprocess
import sys
import time
from typing import Optional

from . import win32
from .designs import qcolor
from .models import APP_DIR, LOG_DIR


def _ass_bgr(color) -> str:
    c = qcolor(color)
    return f"&H{c.blue():02X}{c.green():02X}{c.red():02X}&"


def _ass_escape(text: str) -> str:
    return text.replace("\\", r"\\").replace("{", r"\{").replace("}", r"\}")


def _find_mpv() -> str:
    candidates = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates += [os.path.join(meipass, "mpv.exe"), os.path.join(meipass, "mpv.com")]
    candidates += [str(APP_DIR / "mpv.exe"), str(APP_DIR / "mpv.com")]
    for cand in candidates:
        if os.path.isfile(cand):
            return cand
    for name in ("mpv.exe", "mpv.com", "mpv"):
        found = shutil.which(name)
        if found:
            return found
    return "mpv"


def _mpv_path_arg(path: str) -> str:
    """Quote a path for an MPV text command (forward slashes avoid escape issues)."""
    return '"' + path.replace("\\", "/").replace('"', "") + '"'


class MpvChannel:
    """A persistent write-only connection to one MPV IPC pipe."""

    def __init__(self, pipe_name: str):
        self.pipe_name = pipe_name
        self._pipe = None
        self._retry_at = 0.0
        self._pending: list[str] = []

    def _connect(self) -> bool:
        now = time.monotonic()
        if now < self._retry_at:
            return False
        try:
            self._pipe = open(self.pipe_name, "r+b", buffering=0)
            # We never read the pipe, so stop MPV from pushing events into it
            # (a full pipe buffer would eventually stall the IPC client).
            self._pipe.write(b'{"command":["disable_event","all"]}\n')
        except OSError:
            self._pipe = None
            self._retry_at = now + 0.08
            return False
        if self._pending:
            pending, self._pending = self._pending, []
            self._write(pending)
        return True

    def _write(self, commands: list[str]) -> bool:
        try:
            win32.drain_pipe_fd(self._pipe.fileno())
            self._pipe.write("".join(c + "\n" for c in commands).encode("utf-8"))
            return True
        except (OSError, ValueError, AttributeError):
            self.close()
            return False

    def send(self, *commands: str, queue: bool = False) -> bool:
        """Send text commands. With ``queue`` they survive until the pipe is up."""
        if self._pipe is None and not self._connect():
            if queue:
                self._pending.extend(commands)
                del self._pending[:-32]
            return False
        return self._write(list(commands))

    def close(self) -> None:
        if self._pipe is not None:
            try:
                self._pipe.close()
            except OSError:
                pass
        self._pipe = None


class MpvInstance:
    def __init__(self, process: subprocess.Popen, channel: MpvChannel):
        self.process = process
        self.channel = channel
        self.paused = False

    def alive(self) -> bool:
        return self.process.poll() is None


class MPVPlayerManager:
    """Starts/stops MPV players and talks to them."""

    def __init__(self):
        self.players: dict[str, MpvInstance] = {}
        self.global_paused = False
        self.mpv_executable = _find_mpv()
        self.log_enabled = bool(os.environ.get("MOTIV_MPV_LOG"))
        self._seq = 0

    # ------------------------------------------------------------------ lifecycle

    def play(self, game_id: str, video_path: str, window_id: int, *,
             shader: Optional[tuple[str, str]] = None) -> bool:
        """Start a player inside ``window_id``.

        ``shader`` = (shader_file, initial_opts) enables the 3D tilt card; the
        video is then stretched to the window and the shader handles aspect.
        """
        self.stop(game_id)
        self._seq += 1
        pipe_name = rf"\\.\pipe\motiv_{game_id}_{os.getpid()}_{self._seq}"

        cmd = [
            self.mpv_executable,
            f"--wid={window_id}",
            "--loop=inf",
            "--mute=yes",
            "--aid=no",                      # no audio decoding at all
            "--hwdec=auto-safe",             # GPU decoding: big win with many tiles
            "--osc=no",
            "--osd-level=0",
            "--no-input-default-bindings",
            "--input-cursor=no",
            "--cursor-autohide=no",
            "--auto-window-resize=no",
            "--keepaspect-window=no",
            "--hidpi-window-scale=no",
            "--video-align-x=0",
            "--video-align-y=0",
            "--really-quiet",
            f"--start={random.randint(0, 50)}%",
            f"--input-ipc-server={pipe_name}",
        ]
        if shader:
            shader_file, opts = shader
            cmd += [
                "--vo=gpu-next",
                "--keepaspect=no",
                f"--glsl-shaders={shader_file}",
                f"--glsl-shader-opts={opts}",
            ]
        else:
            cmd += ["--keepaspect=yes", "--panscan=0.0"]
        if self.global_paused:
            cmd.append("--pause=yes")
        if self.log_enabled:
            LOG_DIR.mkdir(exist_ok=True)
            cmd.append(f"--log-file={LOG_DIR / f'mpv_{game_id}.log'}")
        cmd.append(video_path)

        try:
            process = subprocess.Popen(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                stdin=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
            )
        except Exception as e:
            print(f"MPV playback error: {e}")
            return False

        inst = MpvInstance(process, MpvChannel(pipe_name))
        inst.paused = self.global_paused
        self.players[game_id] = inst
        return True

    def stop(self, game_id: str) -> None:
        inst = self.players.pop(game_id, None)
        if inst:
            self._terminate([inst])

    def stop_all(self) -> None:
        insts = list(self.players.values())
        self.players.clear()
        self._terminate(insts)

    @staticmethod
    def _terminate(insts: list[MpvInstance]) -> None:
        # Terminate everything first, then wait: N players stop in ~1 wait, not N.
        for inst in insts:
            inst.channel.close()
            try:
                inst.process.terminate()
            except Exception:
                pass
        for inst in insts:
            try:
                inst.process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                inst.process.kill()
            except Exception:
                pass

    cleanup = stop_all

    # ------------------------------------------------------------------ commands

    def send(self, game_id: str, *commands: str, queue: bool = False) -> bool:
        inst = self.players.get(game_id)
        if not inst or not inst.alive():
            return False
        return inst.channel.send(*commands, queue=queue)

    def is_running(self, game_id: str) -> bool:
        inst = self.players.get(game_id)
        return bool(inst and inst.alive())

    def loadfile(self, game_id: str, video_path: str) -> bool:
        """Swap the file of a running player (no process restart)."""
        inst = self.players.get(game_id)
        if not inst or not inst.alive():
            return False
        pause = "yes" if self.global_paused else "no"
        ok = inst.channel.send(
            f"set start {random.randint(0, 50)}%",
            f"loadfile {_mpv_path_arg(video_path)} replace",
            f"set pause {pause}",
        )
        if ok:
            inst.paused = self.global_paused
        return ok

    def set_paused(self, game_id: str, paused: bool) -> None:
        inst = self.players.get(game_id)
        if inst and inst.alive():
            inst.channel.send(f"set pause {'yes' if paused else 'no'}", queue=True)
            inst.paused = paused

    def toggle_pause(self, game_id: str) -> bool:
        inst = self.players.get(game_id)
        if not inst:
            return False
        self.set_paused(game_id, not inst.paused)
        return inst.paused

    def is_paused(self, game_id: str) -> bool:
        inst = self.players.get(game_id)
        return bool(inst and inst.paused)

    def toggle_pause_all(self) -> bool:
        self.global_paused = not self.global_paused
        for gid in list(self.players):
            self.set_paused(gid, self.global_paused)
        return self.global_paused

    def set_shader_opts(self, game_id: str, opts: str, *, queue: bool = False) -> bool:
        payload = json.dumps({"command": ["set_property", "glsl-shader-opts", opts]})
        return self.send(game_id, payload, queue=queue)

    def set_parallax(self, game_id: str, tx: float, ty: float, hover: float, prox: float = 0.0) -> bool:
        energy = max(hover, 0.45 * prox)
        return self.send(
            game_id,
            f"set video-zoom {0.065 * hover + 0.025 * prox:.4f}",
            f"set video-pan-x {-0.030 * tx * max(0.35, energy):.4f}",
            f"set video-pan-y {-0.030 * ty * max(0.35, energy):.4f}",
        )

    def set_title_overlay(self, game_id: str, title: str, design: dict,
                          hover: float, tx: float, ty: float) -> bool:
        """Render the hover-only title inside the bottom of the trailer via MPV libass."""
        if hover <= 0.02:
            payload = json.dumps({"command": {"name": "osd-overlay", "id": 1, "format": "none", "data": ""}})
            return self.send(game_id, payload)

        tcfg = design.get("title", {})
        text = title.upper() if tcfg.get("upper") else title
        font = tcfg.get("font", "Segoe UI Semibold")
        size = int(round(float(tcfg.get("size", 15.0)) * 2.75))
        bold = 1 if int(tcfg.get("weight", 600)) >= 700 else 0
        spacing = float(tcfg.get("spacing", 0.4)) * 1.4
        align_left = tcfg.get("align") == "left"

        # Smooth ease-out alpha and gentle upward slide inside the bottom edge
        alpha = max(0, min(255, int(round((1.0 - hover) * 255))))
        shad_alpha = max(0, min(255, int(round(255 - hover * 185))))
        slide_y = (1.0 - hover) * 18.0
        pos_x = (96.0 if align_left else 640.0) + tx * 10.0
        pos_y = 656.0 + slide_y + ty * 6.0
        an = 1 if align_left else 2

        c_txt = _ass_bgr(tcfg.get("color", "#ffffff"))
        c_acc = _ass_bgr(design.get("accent", "#ffffff"))
        prefix = f"{{\\1c{c_acc}}}▌ {{\\1c{c_txt}}}" if tcfg.get("accent_bar") else ""
        ass = (
            f"{{\\an{an}\\pos({pos_x:.1f},{pos_y:.1f})"
            f"\\fn{font}\\fs{size}\\b{bold}\\fsp{spacing:.1f}"
            f"\\bord1.2\\shad2.5\\blur1.2"
            f"\\1c{c_txt}\\3c&H000000&\\4c&H000000&"
            f"\\1a&H{alpha:02X}&\\3a&H{min(255, alpha + 95):02X}&\\4a&H{shad_alpha:02X}&}}"
            f"{prefix}{_ass_escape(text)}"
        )
        payload = json.dumps({
            "command": {
                "name": "osd-overlay",
                "id": 1,
                "format": "ass-events",
                "data": ass,
                "res_x": 1280,
                "res_y": 720,
            }
        })
        return self.send(game_id, payload)

    def set_status_overlay(self, game_id: str, status_text: str, design: dict) -> bool:
        """Subtle top-right status label inside the trailer (paused / downloading)."""
        if not status_text:
            payload = json.dumps({"command": {"name": "osd-overlay", "id": 2, "format": "none", "data": ""}})
            return self.send(game_id, payload)
        c_acc = _ass_bgr(design.get("accent", "#ffffff"))
        ass = (
            f"{{\\an9\\pos(1208,52)\\fnCascadia Mono\\fs24\\b1\\fsp1.2"
            f"\\bord1.5\\shad1.5\\1c{c_acc}\\3c&H000000&\\4c&H000000&\\3a&H60&}}"
            f"{_ass_escape(status_text.upper())}"
        )
        payload = json.dumps({
            "command": {
                "name": "osd-overlay",
                "id": 2,
                "format": "ass-events",
                "data": ass,
                "res_x": 1280,
                "res_y": 720,
            }
        })
        return self.send(game_id, payload, queue=True)
