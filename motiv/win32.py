"""Thin Win32 helpers (no-ops on other platforms).

Used for: rounded clipping of embedded MPV windows, routing mouse input from the
foreign MPV child window back to Qt, and the Windows acrylic backdrop.
"""

from __future__ import annotations

import ctypes
import sys

IS_WINDOWS = sys.platform == "win32"

if IS_WINDOWS:
    from ctypes import wintypes

    _user32 = ctypes.windll.user32
    _gdi32 = ctypes.windll.gdi32
    _kernel32 = ctypes.windll.kernel32

    _kernel32.PeekNamedPipe.restype = wintypes.BOOL
    _kernel32.PeekNamedPipe.argtypes = [
        wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(wintypes.DWORD),
    ]
    _kernel32.ReadFile.restype = wintypes.BOOL
    _kernel32.ReadFile.argtypes = [
        wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p,
    ]

    _user32.SetWindowRgn.restype = ctypes.c_int
    _user32.SetWindowRgn.argtypes = [wintypes.HWND, wintypes.HRGN, wintypes.BOOL]
    _user32.GetClientRect.restype = wintypes.BOOL
    _user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    _user32.GetWindow.restype = wintypes.HWND
    _user32.GetWindow.argtypes = [wintypes.HWND, ctypes.c_uint]
    _user32.EnableWindow.restype = wintypes.BOOL
    _user32.EnableWindow.argtypes = [wintypes.HWND, wintypes.BOOL]
    _user32.IsWindow.restype = wintypes.BOOL
    _user32.IsWindow.argtypes = [wintypes.HWND]
    _user32.ShowWindow.restype = wintypes.BOOL
    _user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    _user32.SetForegroundWindow.restype = wintypes.BOOL
    _user32.SetForegroundWindow.argtypes = [wintypes.HWND]

    _gdi32.CreateRoundRectRgn.restype = wintypes.HRGN
    _gdi32.CreateRoundRectRgn.argtypes = [ctypes.c_int] * 6
    _gdi32.DeleteObject.restype = wintypes.BOOL
    _gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]

    class _ACCENTPOLICY(ctypes.Structure):
        _fields_ = [
            ("AccentState", ctypes.c_int),
            ("AccentFlags", ctypes.c_int),
            ("GradientColor", ctypes.c_int),
            ("AnimationId", ctypes.c_int),
        ]

    class _WINCOMPATTRDATA(ctypes.Structure):
        _fields_ = [
            ("Attribute", ctypes.c_int),
            ("Data", ctypes.c_void_p),
            ("SizeOfData", ctypes.c_size_t),
        ]

    try:
        _set_comp_attr = _user32.SetWindowCompositionAttribute
        _set_comp_attr.argtypes = [wintypes.HWND, ctypes.POINTER(_WINCOMPATTRDATA)]
        _set_comp_attr.restype = wintypes.BOOL
    except AttributeError:  # very old Windows
        _set_comp_attr = None


def client_size(hwnd: int) -> tuple[int, int]:
    """Physical client size of a window (0, 0 on failure)."""
    if not IS_WINDOWS or not hwnd:
        return 0, 0
    rect = wintypes.RECT()
    if _user32.GetClientRect(wintypes.HWND(hwnd), ctypes.byref(rect)):
        return int(rect.right - rect.left), int(rect.bottom - rect.top)
    return 0, 0


def set_round_region(hwnd: int, width: int, height: int, radius_px: int) -> bool:
    """Clip a window to a rounded rectangle; radius 0 removes the clip."""
    if not IS_WINDOWS or not hwnd or width <= 0 or height <= 0:
        return False
    try:
        if radius_px <= 0:
            _user32.SetWindowRgn(wintypes.HWND(hwnd), None, True)
            return True
        d = int(radius_px) * 2
        hrgn = _gdi32.CreateRoundRectRgn(0, 0, int(width) + 1, int(height) + 1, d, d)
        if not hrgn:
            return False
        if not _user32.SetWindowRgn(wintypes.HWND(hwnd), hrgn, True):
            _gdi32.DeleteObject(hrgn)  # still ours on failure
            return False
        return True  # Windows owns the region now
    except Exception:
        return False


def child_windows(hwnd: int) -> list[int]:
    """Direct child HWNDs of a window (MPV creates one inside --wid)."""
    if not IS_WINDOWS or not hwnd:
        return []
    GW_CHILD, GW_HWNDNEXT = 5, 2
    out: list[int] = []
    try:
        child = _user32.GetWindow(wintypes.HWND(hwnd), GW_CHILD)
        while child and len(out) < 16:
            out.append(int(child))
            child = _user32.GetWindow(child, GW_HWNDNEXT)
    except Exception:
        pass
    return out


def drain_pipe_fd(fd: int) -> None:
    """Non-blocking drain of pending bytes on a Windows named-pipe file descriptor.

    MPV writes a JSON ack for every IPC command even after ``disable_event all``;
    draining prevents the OS pipe buffer from filling up during 60 Hz tilt updates.
    """
    if not IS_WINDOWS or fd < 0:
        return
    try:
        import msvcrt
        handle = msvcrt.get_osfhandle(fd)
        avail = wintypes.DWORD(0)
        if not _kernel32.PeekNamedPipe(wintypes.HANDLE(handle), None, 0, None, ctypes.byref(avail), None):
            return
        remaining = int(avail.value)
        if remaining <= 0:
            return
        buf_size = min(remaining, 16384)
        buf = ctypes.create_string_buffer(buf_size)
        read_n = wintypes.DWORD(0)
        while remaining > 0:
            chunk = min(remaining, buf_size)
            if not _kernel32.ReadFile(wintypes.HANDLE(handle), buf, chunk, ctypes.byref(read_n), None):
                break
            got = int(read_n.value)
            if got <= 0:
                break
            remaining -= got
    except Exception:
        pass


def force_show_window(hwnd: int) -> None:
    """Ensure the top-level window is visible even if launched from a hidden host."""
    if IS_WINDOWS and hwnd:
        try:
            SW_SHOWNORMAL = 1
            _user32.ShowWindow(wintypes.HWND(hwnd), SW_SHOWNORMAL)
            _user32.SetForegroundWindow(wintypes.HWND(hwnd))
        except Exception:
            pass


def disable_input(hwnd: int) -> None:
    """Disable a (foreign) child window so mouse input falls through to its parent.

    Windows skips disabled child windows during mouse hit-testing, so clicks,
    right-clicks and hover over the MPV surface reach our Qt widget instead.
    """
    if IS_WINDOWS and hwnd:
        try:
            _user32.EnableWindow(wintypes.HWND(hwnd), False)
        except Exception:
            pass


def _hex_to_abgr(hex_color: str, alpha01: float) -> int:
    s = hex_color.strip().lstrip("#")
    if len(s) != 6:
        s = "000000"
    r, g, b = int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)
    a = max(0, min(255, int(alpha01 * 255)))
    value = (a << 24) | (b << 16) | (g << 8) | r
    # ctypes.c_int is signed; wrap into range.
    return value - (1 << 32) if value >= (1 << 31) else value


def set_acrylic(hwnd: int, *, enabled: bool, tint_hex: str = "#101418", opacity: float = 0.65) -> bool:
    """Enable/disable the Windows acrylic blur-behind effect (best effort)."""
    if not IS_WINDOWS or not hwnd or _set_comp_attr is None:
        return False
    try:
        WCA_ACCENT_POLICY = 19
        ACCENT_DISABLED, ACCENT_BLURBEHIND, ACCENT_ACRYLIC = 0, 3, 4
        accent = _ACCENTPOLICY()
        accent.AccentState = ACCENT_ACRYLIC if enabled else ACCENT_DISABLED
        accent.AccentFlags = 2
        accent.GradientColor = _hex_to_abgr(tint_hex, opacity)
        data = _WINCOMPATTRDATA()
        data.Attribute = WCA_ACCENT_POLICY
        data.SizeOfData = ctypes.sizeof(accent)
        data.Data = ctypes.addressof(accent)
        ok = bool(_set_comp_attr(wintypes.HWND(hwnd), ctypes.byref(data)))
        if enabled and not ok:
            accent.AccentState = ACCENT_BLURBEHIND
            ok = bool(_set_comp_attr(wintypes.HWND(hwnd), ctypes.byref(data)))
        return ok
    except Exception as e:
        print(f"Acrylic effect error: {e}")
        return False
