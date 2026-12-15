use crate::designs::Design;
use std::path::Path;
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::mpsc::{self, Receiver, Sender};
use std::sync::{Arc, Mutex};
use std::thread::{self, JoinHandle};

#[cfg(windows)]
use std::os::windows::process::CommandExt;

#[cfg(windows)]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

static IPC_SEQ: AtomicU64 = AtomicU64::new(1);

#[derive(Debug, Clone, Copy)]
pub struct ScreenRect {
    pub left: i32,
    pub top: i32,
    pub right: i32,
    pub bottom: i32,
}

impl ScreenRect {
    pub fn contains_with_margin(self, x: i32, y: i32, margin: i32) -> bool {
        x >= self.left - margin
            && x <= self.right + margin
            && y >= self.top - margin
            && y <= self.bottom + margin
    }

    pub fn width(self) -> i32 {
        (self.right - self.left).max(1)
    }

    pub fn height(self) -> i32 {
        (self.bottom - self.top).max(1)
    }
}

pub struct VideoPreview {
    game_id: String,
    preview_rect: ScreenRect,
    source_rect: ScreenRect,
    close_flag: Arc<AtomicBool>,
    is_scrubbing: Arc<AtomicBool>,
    is_visible: Arc<AtomicBool>,
    worker: Option<JoinHandle<()>>,
}

impl VideoPreview {
    pub fn game_id(&self) -> &str {
        &self.game_id
    }

    pub fn is_loading(&self) -> bool {
        !self.is_visible.load(Ordering::Relaxed)
    }

    /// Launch a borderless floating MPV gameplay video preview centered over `source_rect`
    /// with a pure-black startup and interactive bottom timeline scrubber.
    #[allow(clippy::too_many_arguments)]
    pub fn open(
        game_id: String,
        game_name: String,
        video_source: String,
        mpv_path: &Path,
        ytdlp_path: Option<&Path>,
        source_rect: ScreenRect,
        design: &Design,
        muted: bool,
        start_percent: f32,
        proxy_url: Option<String>,
        dpi_scale: f32,
    ) -> Option<Self> {
        let scrubber_h = (34.0 * dpi_scale).round() as i32;
        let desired_w = (760.0 * dpi_scale).round() as i32;
        let preview_rect = compute_preview_rect(source_rect, desired_w, scrubber_h);

        let close_flag = Arc::new(AtomicBool::new(false));
        let is_scrubbing = Arc::new(AtomicBool::new(false));
        let is_visible = Arc::new(AtomicBool::new(false));

        let flag_clone = Arc::clone(&close_flag);
        let scrub_clone = Arc::clone(&is_scrubbing);
        let vis_clone = Arc::clone(&is_visible);
        let mpv_exe = mpv_path.to_path_buf();
        let ytdlp_exe = ytdlp_path.map(Path::to_path_buf);
        let accent_rgb = (design.accent.r(), design.accent.g(), design.accent.b());

        let worker = thread::Builder::new()
            .name("motiv-video-preview".into())
            .spawn(move || {
                #[cfg(windows)]
                run_win32_preview_window(
                    preview_rect,
                    scrubber_h,
                    dpi_scale,
                    &mpv_exe,
                    ytdlp_exe.as_deref(),
                    &video_source,
                    &game_name,
                    accent_rgb,
                    muted,
                    start_percent,
                    proxy_url.as_deref(),
                    flag_clone,
                    scrub_clone,
                    vis_clone,
                );
                #[cfg(not(windows))]
                {
                    let _ = (
                        preview_rect,
                        scrubber_h,
                        dpi_scale,
                        mpv_exe,
                        ytdlp_exe,
                        video_source,
                        game_name,
                        accent_rgb,
                        muted,
                        start_percent,
                        proxy_url,
                        flag_clone,
                        scrub_clone,
                        vis_clone,
                    );
                }
            })
            .ok()?;

        Some(Self {
            game_id,
            preview_rect,
            source_rect,
            close_flag,
            is_scrubbing,
            is_visible,
            worker: Some(worker),
        })
    }

    /// Returns `true` if the mouse cursor is still inside the preview window, original card,
    /// or currently dragging the timeline scrubber.
    pub fn is_cursor_inside(&self) -> bool {
        if self.close_flag.load(Ordering::Relaxed) {
            return false;
        }
        if self.is_scrubbing.load(Ordering::Relaxed) {
            return true;
        }
        let Some((cx, cy)) = cursor_screen_pos() else {
            return true;
        };
        self.preview_rect.contains_with_margin(cx, cy, 14)
            || self.source_rect.contains_with_margin(cx, cy, 8)
    }

    pub fn close(mut self) {
        self.shutdown();
    }

    fn shutdown(&mut self) {
        self.close_flag.store(true, Ordering::SeqCst);
        if let Some(handle) = self.worker.take() {
            let _ = handle.join();
        }
    }
}

impl Drop for VideoPreview {
    fn drop(&mut self) {
        self.shutdown();
    }
}

/// Current mouse position in physical screen coordinates.
pub fn cursor_screen_pos() -> Option<(i32, i32)> {
    #[cfg(windows)]
    unsafe {
        use windows_sys::Win32::Foundation::POINT;
        use windows_sys::Win32::UI::WindowsAndMessaging::GetCursorPos;
        let mut pt = POINT { x: 0, y: 0 };
        if GetCursorPos(&mut pt) != 0 {
            return Some((pt.x, pt.y));
        }
        None
    }
    #[cfg(not(windows))]
    {
        None
    }
}

fn compute_preview_rect(source: ScreenRect, desired_w: i32, scrubber_h: i32) -> ScreenRect {
    let cx = (source.left + source.right) / 2;
    let cy = (source.top + source.bottom) / 2;

    let work = monitor_work_area(cx, cy).unwrap_or(ScreenRect {
        left: 0,
        top: 0,
        right: 1920,
        bottom: 1080,
    });

    let max_w = ((work.width() as f32) * 0.68) as i32;
    let max_h = ((work.height() as f32) * 0.68) as i32;
    let mut w = desired_w.min(max_w).max(480);
    let mut video_h = ((w as f32) * 9.0 / 16.0).round() as i32;
    if video_h + scrubber_h > max_h {
        video_h = (max_h - scrubber_h).max(270);
        w = ((video_h as f32) * 16.0 / 9.0).round() as i32;
    }
    let h = video_h + scrubber_h;

    let margin = 20;
    let mut left = cx - w / 2;
    let mut top = cy - h / 2;

    if left < work.left + margin {
        left = work.left + margin;
    }
    if left + w > work.right - margin {
        left = (work.right - margin - w).max(work.left + margin);
    }
    if top < work.top + margin {
        top = work.top + margin;
    }
    if top + h > work.bottom - margin {
        top = (work.bottom - margin - h).max(work.top + margin);
    }

    ScreenRect {
        left,
        top,
        right: left + w,
        bottom: top + h,
    }
}

#[cfg(windows)]
fn monitor_work_area(x: i32, y: i32) -> Option<ScreenRect> {
    unsafe {
        use windows_sys::Win32::Foundation::{POINT, RECT};
        use windows_sys::Win32::Graphics::Gdi::{
            GetMonitorInfoW, MonitorFromPoint, MONITORINFO, MONITOR_DEFAULTTONEAREST,
        };
        let hmon = MonitorFromPoint(POINT { x, y }, MONITOR_DEFAULTTONEAREST);
        if hmon.is_null() {
            return None;
        }
        let mut info = MONITORINFO {
            cbSize: std::mem::size_of::<MONITORINFO>() as u32,
            rcMonitor: RECT {
                left: 0,
                top: 0,
                right: 0,
                bottom: 0,
            },
            rcWork: RECT {
                left: 0,
                top: 0,
                right: 0,
                bottom: 0,
            },
            dwFlags: 0,
        };
        if GetMonitorInfoW(hmon, &mut info) != 0 {
            let r = info.rcWork;
            return Some(ScreenRect {
                left: r.left,
                top: r.top,
                right: r.right,
                bottom: r.bottom,
            });
        }
        None
    }
}

#[cfg(not(windows))]
fn monitor_work_area(_x: i32, _y: i32) -> Option<ScreenRect> {
    None
}

// ============================================================================
// Playback State + Non-blocking MPV Named-Pipe IPC (Windows)
// ============================================================================

#[derive(Default)]
struct PlaybackState {
    time_pos: f64,
    duration: f64,
    paused: bool,
    vo_ready: bool,
    has_frame: bool,
    scrub_preview_frac: Option<f64>,
}

fn format_mm_ss(secs: f64) -> String {
    if !secs.is_finite() || secs < 0.0 {
        return "0:00".to_string();
    }
    let total = secs.floor() as u64;
    let m = total / 60;
    let s = total % 60;
    format!("{m}:{s:02}")
}

#[cfg(windows)]
fn spawn_ipc_thread(
    pipe_name: String,
    cmd_rx: Receiver<String>,
    state: Arc<Mutex<PlaybackState>>,
    close_flag: Arc<AtomicBool>,
    repaint_flag: Arc<AtomicBool>,
) -> JoinHandle<()> {
    use std::fs::OpenOptions;
    use std::io::{Read, Write};
    use std::os::windows::io::AsRawHandle;
    use std::ptr::null_mut;
    use std::time::Duration;
    use windows_sys::Win32::System::Pipes::PeekNamedPipe;

    thread::spawn(move || {
        // Wait for MPV to create its named pipe
        let mut pipe_file = None;
        while !close_flag.load(Ordering::Relaxed) {
            if let Ok(f) = OpenOptions::new().read(true).write(true).open(&pipe_name) {
                pipe_file = Some(f);
                break;
            }
            thread::sleep(Duration::from_millis(20));
        }
        let Some(mut file) = pipe_file else {
            return;
        };

        // Subscribe to timeline & readiness properties
        let init_cmds = concat!(
            "{\"command\":[\"observe_property\",1,\"time-pos\"]}\n",
            "{\"command\":[\"observe_property\",2,\"duration\"]}\n",
            "{\"command\":[\"observe_property\",3,\"pause\"]}\n",
            "{\"command\":[\"observe_property\",4,\"vo-configured\"]}\n",
            "{\"command\":[\"observe_property\",5,\"estimated-frame-number\"]}\n"
        );
        let _ = file.write_all(init_cmds.as_bytes());
        let _ = file.flush();

        let mut line_buf = String::new();
        let mut chunk = [0u8; 4096];

        while !close_flag.load(Ordering::Relaxed) {
            // 1. Flush any pending seek / pause commands
            let mut wrote = false;
            while let Ok(cmd) = cmd_rx.try_recv() {
                if file.write_all(cmd.as_bytes()).is_err() {
                    return;
                }
                if !cmd.ends_with('\n') && file.write_all(b"\n").is_err() {
                    return;
                }
                wrote = true;
            }
            if wrote {
                let _ = file.flush();
            }

            // 2. Non-blocking peek on named pipe so ReadFile never blocks outgoing commands
            let mut avail: u32 = 0;
            let peek_ok = unsafe {
                PeekNamedPipe(
                    file.as_raw_handle() as _,
                    null_mut(),
                    0,
                    null_mut(),
                    &mut avail,
                    null_mut(),
                )
            };
            if peek_ok == 0 {
                break;
            }
            if avail > 0 {
                let to_read = (avail as usize).min(chunk.len());
                match file.read(&mut chunk[..to_read]) {
                    Ok(n) if n > 0 => {
                        if let Ok(s) = std::str::from_utf8(&chunk[..n]) {
                            line_buf.push_str(s);
                        } else {
                            line_buf.push_str(&String::from_utf8_lossy(&chunk[..n]));
                        }
                        let mut updated = false;
                        while let Some(nl) = line_buf.find('\n') {
                            let line = line_buf[..nl].trim().to_string();
                            line_buf.drain(..=nl);
                            if parse_mpv_ipc_line(&line, &state) {
                                updated = true;
                            }
                        }
                        if updated {
                            repaint_flag.store(true, Ordering::Relaxed);
                        }
                    }
                    _ => break,
                }
            } else {
                thread::sleep(Duration::from_millis(16));
            }
        }
    })
}

fn parse_mpv_ipc_line(line: &str, state: &Arc<Mutex<PlaybackState>>) -> bool {
    let Ok(v) = serde_json::from_str::<serde_json::Value>(line) else {
        return false;
    };
    if v.get("event").and_then(|e| e.as_str()) != Some("property-change") {
        return false;
    }
    let Some(id) = v.get("id").and_then(|x| x.as_u64()) else {
        return false;
    };
    let data = &v["data"];
    let Ok(mut st) = state.lock() else {
        return false;
    };
    match id {
        1 => {
            if let Some(t) = data.as_f64() {
                st.time_pos = t;
                if t > 0.02 {
                    st.has_frame = true;
                }
                return true;
            }
        }
        2 => {
            if let Some(d) = data.as_f64() {
                st.duration = d;
                return true;
            }
        }
        3 => {
            if let Some(p) = data.as_bool() {
                st.paused = p;
                return true;
            }
        }
        4 => {
            if let Some(cfg) = data.as_bool() {
                st.vo_ready = cfg;
                return true;
            }
        }
        5 => {
            if let Some(f) = data.as_i64() {
                if f >= 1 {
                    st.has_frame = true;
                    return true;
                }
            }
        }
        _ => {}
    }
    false
}

// ============================================================================
// Native Win32 Preview Popup + Interactive Bottom Timeline Scrubber
// ============================================================================

#[cfg(windows)]
fn to_wide(s: &str) -> Vec<u16> {
    s.encode_utf16().chain(std::iter::once(0)).collect()
}

#[cfg(windows)]
fn rgb_colorref(r: u8, g: u8, b: u8) -> u32 {
    (r as u32) | ((g as u32) << 8) | ((b as u32) << 16)
}

#[cfg(windows)]
struct ScrubberLayout {
    bar_top: i32,
    bar_bottom: i32,
    play_right: i32,
    track_left: i32,
    track_right: i32,
    track_cy: i32,
    time_left: i32,
    width: i32,
}

#[cfg(windows)]
impl ScrubberLayout {
    fn compute(client_w: i32, client_h: i32, scrubber_h: i32, dpi: f32) -> Self {
        let bar_top = (client_h - scrubber_h).max(0);
        let play_right = (36.0 * dpi).round() as i32;
        let time_w = (96.0 * dpi).round() as i32;
        let pad = (10.0 * dpi).round() as i32;
        let track_left = play_right + pad;
        let time_left = (client_w - time_w - pad).max(track_left + 40);
        let track_right = (time_left - pad).max(track_left + 20);
        let track_cy = bar_top + scrubber_h / 2;
        Self {
            bar_top,
            bar_bottom: client_h,
            play_right,
            track_left,
            track_right,
            track_cy,
            time_left,
            width: client_w,
        }
    }

    fn frac_for_x(&self, x: i32) -> f64 {
        let span = (self.track_right - self.track_left).max(1) as f64;
        ((x - self.track_left) as f64 / span).clamp(0.0, 1.0)
    }
}

#[cfg(windows)]
struct WndUserData {
    scrubber_h: i32,
    dpi: f32,
    accent_rgb: (u8, u8, u8),
    playback: Arc<Mutex<PlaybackState>>,
    cmd_tx: Sender<String>,
    is_scrubbing: Arc<AtomicBool>,
    last_seek_ms: std::time::Instant,
}

#[cfg(windows)]
fn loword_signed(lparam: isize) -> i32 {
    (lparam & 0xFFFF) as i16 as i32
}

#[cfg(windows)]
fn hiword_signed(lparam: isize) -> i32 {
    ((lparam >> 16) & 0xFFFF) as i16 as i32
}

#[cfg(windows)]
unsafe extern "system" fn black_child_wnd_proc(
    hwnd: windows_sys::Win32::Foundation::HWND,
    msg: u32,
    wparam: windows_sys::Win32::Foundation::WPARAM,
    lparam: windows_sys::Win32::Foundation::LPARAM,
) -> windows_sys::Win32::Foundation::LRESULT {
    use windows_sys::Win32::Foundation::RECT;
    use windows_sys::Win32::Graphics::Gdi::{CreateSolidBrush, DeleteObject, FillRect};
    use windows_sys::Win32::UI::WindowsAndMessaging::{DefWindowProcW, GetClientRect, WM_ERASEBKGND};
    if msg == WM_ERASEBKGND {
        let hdc = wparam as *mut core::ffi::c_void;
        let mut rc: RECT = std::mem::zeroed();
        GetClientRect(hwnd, &mut rc);
        let black = CreateSolidBrush(0);
        FillRect(hdc, &rc, black);
        DeleteObject(black as _);
        return 1;
    }
    DefWindowProcW(hwnd, msg, wparam, lparam)
}

#[cfg(windows)]
unsafe extern "system" fn preview_wnd_proc(
    hwnd: windows_sys::Win32::Foundation::HWND,
    msg: u32,
    wparam: windows_sys::Win32::Foundation::WPARAM,
    lparam: windows_sys::Win32::Foundation::LPARAM,
) -> windows_sys::Win32::Foundation::LRESULT {
    use windows_sys::Win32::Foundation::RECT;
    use windows_sys::Win32::Graphics::Gdi::{
        BeginPaint, CreateFontW, CreatePen, CreateSolidBrush, DeleteObject, DrawTextW, Ellipse,
        EndPaint, FillRect, InvalidateRect, RoundRect, SelectObject, SetBkMode, SetTextColor,
        DT_CENTER, DT_RIGHT, DT_SINGLELINE, DT_VCENTER, PAINTSTRUCT, PS_SOLID, TRANSPARENT,
    };
    use windows_sys::Win32::UI::Input::KeyboardAndMouse::{ReleaseCapture, SetCapture};
    use windows_sys::Win32::UI::WindowsAndMessaging::{
        DefWindowProcW, GetClientRect, GetWindowLongPtrW, GWLP_USERDATA, MA_NOACTIVATE,
        WM_CAPTURECHANGED, WM_ERASEBKGND, WM_LBUTTONDOWN, WM_LBUTTONUP, WM_MOUSEACTIVATE,
        WM_MOUSEMOVE, WM_PAINT,
    };

    if msg == WM_MOUSEACTIVATE {
        return MA_NOACTIVATE as isize;
    }

    if msg == WM_ERASEBKGND {
        let hdc = wparam as *mut core::ffi::c_void;
        let mut rc: RECT = std::mem::zeroed();
        GetClientRect(hwnd, &mut rc);
        let black = CreateSolidBrush(0); // Pure black #000000
        FillRect(hdc, &rc, black);
        DeleteObject(black as _);
        return 1;
    }

    let ptr = GetWindowLongPtrW(hwnd, GWLP_USERDATA) as *mut WndUserData;
    if ptr.is_null() {
        return DefWindowProcW(hwnd, msg, wparam, lparam);
    }
    let ud = &mut *ptr;

    match msg {
        WM_LBUTTONDOWN => {
            let x = loword_signed(lparam);
            let y = hiword_signed(lparam);
            let mut rc: RECT = std::mem::zeroed();
            GetClientRect(hwnd, &mut rc);
            let lay = ScrubberLayout::compute(rc.right, rc.bottom, ud.scrubber_h, ud.dpi);

            if y >= lay.bar_top {
                if x <= lay.play_right {
                    // Toggle play/pause
                    let _ = ud.cmd_tx.send("{\"command\":[\"cycle\",\"pause\"]}".into());
                } else if x >= lay.track_left - 8 && x <= lay.track_right + 8 {
                    let frac = lay.frac_for_x(x);
                    ud.is_scrubbing.store(true, Ordering::Relaxed);
                    SetCapture(hwnd);
                    if let Ok(mut st) = ud.playback.lock() {
                        st.scrub_preview_frac = Some(frac);
                    }
                    let pct = frac * 100.0;
                    let _ = ud.cmd_tx.send(format!(
                        "{{\"command\":[\"seek\",{pct:.3},\"absolute-percent+exact\"]}}"
                    ));
                    ud.last_seek_ms = std::time::Instant::now();
                    let bar_rc = RECT {
                        left: 0,
                        top: lay.bar_top,
                        right: rc.right,
                        bottom: rc.bottom,
                    };
                    InvalidateRect(hwnd, &bar_rc, 0);
                }
            } else {
                // Click on video area toggles pause/resume
                let _ = ud.cmd_tx.send("{\"command\":[\"cycle\",\"pause\"]}".into());
            }
            return 0;
        }
        WM_MOUSEMOVE => {
            if ud.is_scrubbing.load(Ordering::Relaxed) {
                let x = loword_signed(lparam);
                let mut rc: RECT = std::mem::zeroed();
                GetClientRect(hwnd, &mut rc);
                let lay = ScrubberLayout::compute(rc.right, rc.bottom, ud.scrubber_h, ud.dpi);
                let frac = lay.frac_for_x(x);
                if let Ok(mut st) = ud.playback.lock() {
                    st.scrub_preview_frac = Some(frac);
                }
                if ud.last_seek_ms.elapsed().as_millis() >= 40 {
                    let pct = frac * 100.0;
                    let _ = ud.cmd_tx.send(format!(
                        "{{\"command\":[\"seek\",{pct:.3},\"absolute-percent+exact\"]}}"
                    ));
                    ud.last_seek_ms = std::time::Instant::now();
                }
                let bar_rc = RECT {
                    left: 0,
                    top: lay.bar_top,
                    right: rc.right,
                    bottom: rc.bottom,
                };
                InvalidateRect(hwnd, &bar_rc, 0);
                return 0;
            }
        }
        WM_LBUTTONUP | WM_CAPTURECHANGED => {
            if ud.is_scrubbing.swap(false, Ordering::Relaxed) {
                if msg == WM_LBUTTONUP {
                    let x = loword_signed(lparam);
                    let mut rc: RECT = std::mem::zeroed();
                    GetClientRect(hwnd, &mut rc);
                    let lay = ScrubberLayout::compute(rc.right, rc.bottom, ud.scrubber_h, ud.dpi);
                    let frac = lay.frac_for_x(x);
                    let pct = frac * 100.0;
                    let _ = ud.cmd_tx.send(format!(
                        "{{\"command\":[\"seek\",{pct:.3},\"absolute-percent+exact\"]}}"
                    ));
                    ReleaseCapture();
                }
                if let Ok(mut st) = ud.playback.lock() {
                    st.scrub_preview_frac = None;
                }
                InvalidateRect(hwnd, std::ptr::null(), 0);
                return 0;
            }
        }
        WM_PAINT => {
            let mut ps: PAINTSTRUCT = std::mem::zeroed();
            let hdc = BeginPaint(hwnd, &mut ps);
            let mut rc: RECT = std::mem::zeroed();
            GetClientRect(hwnd, &mut rc);
            let lay = ScrubberLayout::compute(rc.right, rc.bottom, ud.scrubber_h, ud.dpi);

            // 1. Pure black background behind video area
            let video_rc = RECT {
                left: 0,
                top: 0,
                right: rc.right,
                bottom: lay.bar_top,
            };
            let black_br = CreateSolidBrush(0);
            FillRect(hdc, &video_rc, black_br);
            DeleteObject(black_br as _);

            // 2. Dark sleek scrubber bar background
            let bar_rc = RECT {
                left: 0,
                top: lay.bar_top,
                right: rc.right,
                bottom: lay.bar_bottom,
            };
            let bar_br = CreateSolidBrush(rgb_colorref(12, 14, 20));
            FillRect(hdc, &bar_rc, bar_br);
            DeleteObject(bar_br as _);

            // Subtle top divider line
            let div_rc = RECT {
                left: 0,
                top: lay.bar_top,
                right: rc.right,
                bottom: lay.bar_top + 1,
            };
            let div_br = CreateSolidBrush(rgb_colorref(38, 44, 58));
            FillRect(hdc, &div_rc, div_br);
            DeleteObject(div_br as _);

            // Snapshot playback state
            let (time_pos, duration, paused, scrub_frac) = if let Ok(st) = ud.playback.lock() {
                (st.time_pos, st.duration, st.paused, st.scrub_preview_frac)
            } else {
                (0.0, 0.0, false, None)
            };

            let frac = scrub_frac.unwrap_or_else(|| {
                if duration > 0.1 {
                    (time_pos / duration).clamp(0.0, 1.0)
                } else {
                    0.0
                }
            });
            let display_time = if let Some(sf) = scrub_frac {
                sf * duration
            } else {
                time_pos
            };

            // 3. Track background
            let track_h = (5.0 * ud.dpi).round().max(4.0) as i32;
            let track_top = lay.track_cy - track_h / 2;
            let track_bot = track_top + track_h;
            let track_bg_br = CreateSolidBrush(rgb_colorref(42, 48, 62));
            let track_bg_pen = CreatePen(PS_SOLID as i32, 1, rgb_colorref(42, 48, 62));
            let old_br = SelectObject(hdc, track_bg_br as _);
            let old_pen = SelectObject(hdc, track_bg_pen as _);
            RoundRect(
                hdc,
                lay.track_left,
                track_top,
                lay.track_right,
                track_bot,
                track_h,
                track_h,
            );
            SelectObject(hdc, old_br);
            SelectObject(hdc, old_pen);
            DeleteObject(track_bg_br as _);
            DeleteObject(track_bg_pen as _);

            // 4. Filled progress portion in theme accent color
            let accent_col = rgb_colorref(ud.accent_rgb.0, ud.accent_rgb.1, ud.accent_rgb.2);
            let fill_x = lay.track_left
                + (((lay.track_right - lay.track_left) as f64) * frac).round() as i32;
            if fill_x > lay.track_left {
                let acc_br = CreateSolidBrush(accent_col);
                let acc_pen = CreatePen(PS_SOLID as i32, 1, accent_col);
                let ob = SelectObject(hdc, acc_br as _);
                let op = SelectObject(hdc, acc_pen as _);
                RoundRect(
                    hdc,
                    lay.track_left,
                    track_top,
                    fill_x.max(lay.track_left + track_h),
                    track_bot,
                    track_h,
                    track_h,
                );
                SelectObject(hdc, ob);
                SelectObject(hdc, op);
                DeleteObject(acc_br as _);
                DeleteObject(acc_pen as _);
            }

            // 5. Draggable thumb knob
            let knob_r = (5.5 * ud.dpi).round().max(4.0) as i32;
            let knob_br = CreateSolidBrush(rgb_colorref(245, 248, 255));
            let knob_pen = CreatePen(PS_SOLID as i32, 1, accent_col);
            let ob = SelectObject(hdc, knob_br as _);
            let op = SelectObject(hdc, knob_pen as _);
            Ellipse(
                hdc,
                fill_x - knob_r,
                lay.track_cy - knob_r,
                fill_x + knob_r,
                lay.track_cy + knob_r,
            );
            SelectObject(hdc, ob);
            SelectObject(hdc, op);
            DeleteObject(knob_br as _);
            DeleteObject(knob_pen as _);

            // 6. Play/Pause icon & timestamp text
            let font_h = -((12.0 * ud.dpi).round() as i32);
            let face = to_wide("Segoe UI");
            let font = CreateFontW(
                font_h,
                0,
                0,
                0,
                600,
                0,
                0,
                0,
                0,
                0,
                0,
                5, // CLEARTYPE_QUALITY
                0,
                face.as_ptr(),
            );
            let old_font = SelectObject(hdc, font as _);
            SetBkMode(hdc, TRANSPARENT as i32);

            // Play / Pause symbol on left
            SetTextColor(hdc, rgb_colorref(235, 240, 250));
            let mut play_rc = RECT {
                left: (6.0 * ud.dpi).round() as i32,
                top: lay.bar_top + 1,
                right: lay.play_right,
                bottom: lay.bar_bottom,
            };
            let play_w = to_wide(if paused { "▶" } else { "❚❚" });
            DrawTextW(
                hdc,
                play_w.as_ptr(),
                -1,
                &mut play_rc,
                DT_CENTER | DT_VCENTER | DT_SINGLELINE,
            );

            // Time text on right
            SetTextColor(hdc, rgb_colorref(170, 180, 198));
            let mut time_rc = RECT {
                left: lay.time_left,
                top: lay.bar_top + 1,
                right: lay.width - (10.0 * ud.dpi).round() as i32,
                bottom: lay.bar_bottom,
            };
            let time_str = if duration > 0.1 {
                format!("{} / {}", format_mm_ss(display_time), format_mm_ss(duration))
            } else {
                format_mm_ss(display_time)
            };
            let time_w = to_wide(&time_str);
            DrawTextW(
                hdc,
                time_w.as_ptr(),
                -1,
                &mut time_rc,
                DT_RIGHT | DT_VCENTER | DT_SINGLELINE,
            );

            SelectObject(hdc, old_font);
            DeleteObject(font as _);

            EndPaint(hwnd, &ps);
            return 0;
        }
        _ => {}
    }

    DefWindowProcW(hwnd, msg, wparam, lparam)
}

#[cfg(windows)]
#[allow(clippy::too_many_arguments)]
fn run_win32_preview_window(
    rect: ScreenRect,
    scrubber_h: i32,
    dpi_scale: f32,
    mpv_exe: &Path,
    ytdlp_exe: Option<&Path>,
    video_source: &str,
    game_name: &str,
    accent_rgb: (u8, u8, u8),
    muted: bool,
    start_percent: f32,
    proxy_url: Option<&str>,
    close_flag: Arc<AtomicBool>,
    is_scrubbing: Arc<AtomicBool>,
    is_visible: Arc<AtomicBool>,
) {
    use std::ptr::{null, null_mut};
    use std::time::{Duration, Instant};
    use windows_sys::Win32::Foundation::RECT;
    use windows_sys::Win32::Graphics::Dwm::{
        DwmSetWindowAttribute, DWMWA_BORDER_COLOR, DWMWA_USE_IMMERSIVE_DARK_MODE,
        DWMWA_WINDOW_CORNER_PREFERENCE, DWMWCP_ROUND,
    };
    use windows_sys::Win32::Graphics::Gdi::{CreateSolidBrush, DeleteObject, InvalidateRect};
    use windows_sys::Win32::System::LibraryLoader::GetModuleHandleW;
    use windows_sys::Win32::UI::Input::KeyboardAndMouse::EnableWindow;
    use windows_sys::Win32::UI::WindowsAndMessaging::{
        CreateWindowExW, DestroyWindow, DispatchMessageW, GetWindow, LoadCursorW, PeekMessageW,
        RegisterClassExW, SetWindowLongPtrW, ShowWindow, TranslateMessage, GWLP_USERDATA,
        GW_CHILD, IDC_ARROW, MSG, PM_REMOVE, SW_SHOWNOACTIVATE, WNDCLASSEXW, WS_CHILD,
        WS_CLIPCHILDREN, WS_CLIPSIBLINGS, WS_EX_NOACTIVATE, WS_EX_TOOLWINDOW, WS_EX_TOPMOST,
        WS_POPUP, WS_VISIBLE,
    };

    unsafe {
        let hinstance = GetModuleHandleW(null());
        let class_name = to_wide("MotivPreviewPopupBlackV2");
        let black_brush = CreateSolidBrush(0); // Pure black #000000

        let wc = WNDCLASSEXW {
            cbSize: std::mem::size_of::<WNDCLASSEXW>() as u32,
            style: 0,
            lpfnWndProc: Some(preview_wnd_proc),
            cbClsExtra: 0,
            cbWndExtra: 0,
            hInstance: hinstance,
            hIcon: null_mut(),
            hCursor: LoadCursorW(null_mut(), IDC_ARROW),
            hbrBackground: black_brush,
            lpszMenuName: null(),
            lpszClassName: class_name.as_ptr(),
            hIconSm: null_mut(),
        };
        RegisterClassExW(&wc);

        // Start hidden so MPV initializes GPU + first frame behind the scenes -> ZERO white flash!
        let title_w = to_wide(&format!("Motiv Preview - {game_name}"));
        let hwnd = CreateWindowExW(
            WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE,
            class_name.as_ptr(),
            title_w.as_ptr(),
            WS_POPUP | WS_CLIPCHILDREN | WS_CLIPSIBLINGS,
            rect.left,
            rect.top,
            rect.width(),
            rect.height(),
            null_mut(),
            null_mut(),
            hinstance,
            null(),
        );
        if hwnd.is_null() {
            DeleteObject(black_brush as _);
            return;
        }

        // Pure-black child container specifically for the top video region (leaving bottom scrubber_h for timeline)
        let video_cls = to_wide("MotivBlackVideoChildV1");
        let vwc = WNDCLASSEXW {
            cbSize: std::mem::size_of::<WNDCLASSEXW>() as u32,
            style: 0,
            lpfnWndProc: Some(black_child_wnd_proc),
            cbClsExtra: 0,
            cbWndExtra: 0,
            hInstance: hinstance,
            hIcon: null_mut(),
            hCursor: LoadCursorW(null_mut(), IDC_ARROW),
            hbrBackground: black_brush,
            lpszMenuName: null(),
            lpszClassName: video_cls.as_ptr(),
            hIconSm: null_mut(),
        };
        RegisterClassExW(&vwc);

        let video_h = (rect.height() - scrubber_h).max(100);
        let video_hwnd = CreateWindowExW(
            0,
            video_cls.as_ptr(),
            null(),
            WS_CHILD | WS_VISIBLE | WS_CLIPCHILDREN,
            0,
            0,
            rect.width(),
            video_h,
            hwnd,
            null_mut(),
            hinstance,
            null(),
        );
        if !video_hwnd.is_null() {
            // Disable input on video container so clicks toggle pause cleanly on parent hwnd
            EnableWindow(video_hwnd, 0);
        }

        // Native Windows 11 dark mode, rounded corners & themed accent border
        let dark_val: i32 = 1;
        let _ = DwmSetWindowAttribute(
            hwnd,
            DWMWA_USE_IMMERSIVE_DARK_MODE as u32,
            (&dark_val as *const i32).cast(),
            std::mem::size_of::<i32>() as u32,
        );
        let pref: i32 = DWMWCP_ROUND;
        let _ = DwmSetWindowAttribute(
            hwnd,
            DWMWA_WINDOW_CORNER_PREFERENCE as u32,
            (&pref as *const i32).cast(),
            std::mem::size_of::<i32>() as u32,
        );
        let border_colorref = rgb_colorref(accent_rgb.0, accent_rgb.1, accent_rgb.2);
        let _ = DwmSetWindowAttribute(
            hwnd,
            DWMWA_BORDER_COLOR as u32,
            (&border_colorref as *const u32).cast(),
            std::mem::size_of::<u32>() as u32,
        );

        let playback = Arc::new(Mutex::new(PlaybackState::default()));
        let repaint_flag = Arc::new(AtomicBool::new(false));
        let (cmd_tx, cmd_rx) = mpsc::channel::<String>();

        let mut user_data = Box::new(WndUserData {
            scrubber_h,
            dpi: dpi_scale,
            accent_rgb,
            playback: Arc::clone(&playback),
            cmd_tx,
            is_scrubbing: Arc::clone(&is_scrubbing),
            last_seek_ms: Instant::now(),
        });
        let ud_ptr: *mut WndUserData = &mut *user_data;
        SetWindowLongPtrW(hwnd, GWLP_USERDATA, ud_ptr as isize);

        let seq = IPC_SEQ.fetch_add(1, Ordering::Relaxed);
        let pipe_name = format!(r"\\.\pipe\motiv_prev_{}_{}", std::process::id(), seq);

        let target_wid = if !video_hwnd.is_null() {
            video_hwnd as isize
        } else {
            hwnd as isize
        };
        let mut child = spawn_mpv(
            mpv_exe,
            ytdlp_exe,
            target_wid,
            &pipe_name,
            video_source,
            game_name,
            muted,
            start_percent,
            proxy_url,
        );

        let ipc_handle = spawn_ipc_thread(
            pipe_name,
            cmd_rx,
            Arc::clone(&playback),
            Arc::clone(&close_flag),
            Arc::clone(&repaint_flag),
        );

        let started_at = Instant::now();
        let mut shown = false;
        let mut mpv_child_disabled = false;
        let mut msg: MSG = std::mem::zeroed();

        while !close_flag.load(Ordering::Relaxed) {
            while PeekMessageW(&mut msg, hwnd, 0, 0, PM_REMOVE) != 0 {
                TranslateMessage(&msg);
                DispatchMessageW(&msg);
            }

            if !mpv_child_disabled && !video_hwnd.is_null() {
                let mpv_child = GetWindow(video_hwnd, GW_CHILD);
                if !mpv_child.is_null() {
                    EnableWindow(mpv_child, 0);
                    mpv_child_disabled = true;
                }
            }

            // Reveal the pure-black preview popup the instant MPV has rendered its first frame
            // (or after a short 650ms cap so slow streams still show sleek pure-black loading)
            if !shown {
                let ready = playback
                    .lock()
                    .map(|st| (st.vo_ready && st.has_frame) || st.time_pos > 0.01)
                    .unwrap_or(false);
                if ready || started_at.elapsed() >= Duration::from_millis(700) {
                    ShowWindow(hwnd, SW_SHOWNOACTIVATE);
                    InvalidateRect(hwnd, null(), 1);
                    shown = true;
                    is_visible.store(true, Ordering::Relaxed);
                }
            }

            if shown && repaint_flag.swap(false, Ordering::Relaxed) {
                let bar_rc = RECT {
                    left: 0,
                    top: (rect.height() - scrubber_h).max(0),
                    right: rect.width(),
                    bottom: rect.height(),
                };
                InvalidateRect(hwnd, &bar_rc, 0);
            }

            if let Some(ref mut proc) = child {
                if let Ok(Some(_)) = proc.try_wait() {
                    close_flag.store(true, Ordering::Relaxed);
                    break;
                }
            }

            thread::sleep(Duration::from_millis(12));
        }

        // Clean shutdown: detach userdata before DestroyWindow so WndProc never sees freed ptr
        SetWindowLongPtrW(hwnd, GWLP_USERDATA, 0);
        if let Some(ref mut proc) = child {
            let _ = proc.kill();
            let _ = proc.wait();
        }
        let _ = ipc_handle.join();
        DestroyWindow(hwnd);
        DeleteObject(black_brush as _);
        drop(user_data);
    }
}

fn is_direct_stream_url(video_source: &str) -> bool {
    let lower = video_source.to_ascii_lowercase();
    lower.contains(".m3u8")
        || lower.contains(".mp4")
        || lower.contains(".webm")
        || lower.contains(".mpd")
        || lower.contains("steamstatic.com")
}

#[allow(clippy::too_many_arguments)]
fn spawn_mpv(
    mpv_exe: &Path,
    ytdlp_exe: Option<&Path>,
    wid: isize,
    pipe_name: &str,
    video_source: &str,
    game_name: &str,
    muted: bool,
    start_percent: f32,
    proxy_url: Option<&str>,
) -> Option<Child> {
    let is_url = video_source.starts_with("http://") || video_source.starts_with("https://");
    let direct_stream = is_url && is_direct_stream_url(video_source);
    let needs_ytdl = is_url && !direct_stream;

    let mut cmd = Command::new(mpv_exe);
    cmd.arg(format!("--wid={wid}"))
        .arg(format!("--input-ipc-server={pipe_name}"))
        .arg("--no-config")
        .arg("--background-color=#000000")
        .arg("--vo=gpu")
        .arg("--hwdec=auto-safe")
        .arg("--loop=inf")
        .arg("--osc=no")
        .arg("--osd-level=1")
        .arg("--osd-duration=2200")
        .arg(format!("--osd-playing-msg={game_name}"))
        .arg("--osd-font=Segoe UI Semibold")
        .arg("--osd-font-size=26")
        .arg("--osd-align-x=left")
        .arg("--osd-align-y=bottom")
        .arg("--osd-margin-x=18")
        .arg("--osd-margin-y=14")
        .arg("--no-input-default-bindings")
        .arg("--input-cursor=no")
        .arg("--cursor-autohide=no")
        .arg("--auto-window-resize=no")
        .arg("--keepaspect-window=no")
        .arg("--keepaspect=yes")
        .arg("--panscan=1.0")
        .arg("--really-quiet");

    // Disable Lua scripts for local files & direct Steam HLS for fastest startup;
    // keep ytdl_hook enabled for Dailymotion / YouTube web video pages.
    if !needs_ytdl {
        cmd.arg("--load-scripts=no");
    }

    // Skip intro logos by starting at the configured video percentage (e.g. 15%)
    let start_pct = start_percent.clamp(0.0, 80.0).round() as u32;
    if start_pct > 0 {
        cmd.arg(format!("--start={start_pct}%"));
    }

    if muted {
        cmd.arg("--mute=yes").arg("--aid=no");
    } else {
        cmd.arg("--mute=no").arg("--volume=65");
    }

    if is_url {
        let eff_proxy = proxy_url
            .map(str::trim)
            .filter(|s| !s.is_empty())
            .map(String::from)
            .or_else(|| std::env::var("HTTPS_PROXY").ok().filter(|s| !s.is_empty()))
            .or_else(|| std::env::var("HTTP_PROXY").ok().filter(|s| !s.is_empty()));

        if direct_stream {
            cmd.arg("--ytdl=no")
                .arg("--hls-bitrate=2800000")
                .arg("--cache=yes")
                .arg("--cache-pause-initial=no")
                .arg("--demuxer-readahead-secs=3");
        } else {
            cmd.arg("--ytdl=yes")
                .arg("--ytdl-format=best[height<=720]/bestvideo[height<=720][vcodec^=avc]+bestaudio/best")
                .arg("--cache=yes")
                .arg("--cache-pause-initial=no");
            if let Some(ytdlp) = ytdlp_exe {
                let p = ytdlp.to_string_lossy().replace('\\', "/");
                cmd.arg(format!("--script-opts=ytdl_hook-ytdl_path={p}"));
            }
            let mut raw_opts = vec!["js-runtimes=node".to_string()];
            if let Some(ref p) = eff_proxy {
                raw_opts.push(format!("proxy={p}"));
            }
            cmd.arg(format!("--ytdl-raw-options={}", raw_opts.join(",")));
        }

        if let Some(p) = eff_proxy {
            cmd.arg(format!("--http-proxy={p}"));
            cmd.env("HTTP_PROXY", &p).env("HTTPS_PROXY", &p);
        }
    }

    cmd.arg(video_source)
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null());

    #[cfg(windows)]
    cmd.creation_flags(CREATE_NO_WINDOW);

    cmd.spawn().ok()
}
