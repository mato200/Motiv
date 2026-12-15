//! Fixes `winit 0.30.x` Windows 11 multi-monitor mixed-DPI dragging (`winit#4041`).
//!
//! When dragging a window across monitors with different DPI scaling factors,
//! Windows sends `WM_DPICHANGED` with an OS-calculated `suggested_rect` in `lParam`.
//! `winit 0.30.13` overrides that rectangle with its own re-scaled calculation and
//! calls `SetWindowPos`, which triggers a DPI ping-pong / runaway resize / stuck drag.
//!
//! This lightweight subclass lets `winit` process `WM_DPICHANGED` normally (updating
//! its internal `scale_factor` and notifying `egui` via `ScaleFactorChanged`), while
//! snapping `winit`'s synchronous `SetWindowPos` call (`WM_WINDOWPOSCHANGING`) back
//! to Microsoft's exact `suggested_rect`.

#[cfg(windows)]
mod win {
    use std::cell::Cell;
    use std::sync::atomic::{AtomicIsize, Ordering};
    use windows_sys::Win32::Foundation::{HWND, LPARAM, LRESULT, POINT, RECT, WPARAM};
    use windows_sys::Win32::Graphics::Gdi::ClientToScreen;
    use windows_sys::Win32::UI::WindowsAndMessaging::{
        CallWindowProcW, DefWindowProcW, SetWindowLongPtrW, GWLP_WNDPROC, SWP_NOMOVE, SWP_NOSIZE,
        WINDOWPOS, WM_DPICHANGED, WM_WINDOWPOSCHANGING, WNDPROC,
    };

    static ORIG_WNDPROC: AtomicIsize = AtomicIsize::new(0);

    thread_local! {
        static SUGGESTED_DPI_RECT: Cell<Option<RECT>> = const { Cell::new(None) };
    }

    struct ClearSuggestedGuard;
    impl Drop for ClearSuggestedGuard {
        fn drop(&mut self) {
            SUGGESTED_DPI_RECT.with(|c| c.set(None));
        }
    }

    unsafe extern "system" fn dpi_fix_wnd_proc(
        hwnd: HWND,
        msg: u32,
        wparam: WPARAM,
        lparam: LPARAM,
    ) -> LRESULT {
        let orig_raw = ORIG_WNDPROC.load(Ordering::Relaxed);
        let call_orig = |m: u32, wp: WPARAM, lp: LPARAM| -> LRESULT {
            if orig_raw != 0 {
                let proc: WNDPROC = std::mem::transmute(orig_raw);
                CallWindowProcW(proc, hwnd, m, wp, lp)
            } else {
                DefWindowProcW(hwnd, m, wp, lp)
            }
        };

        if msg == WM_DPICHANGED && lparam != 0 {
            let suggested = *(lparam as *const RECT);
            if suggested.right > suggested.left && suggested.bottom > suggested.top {
                SUGGESTED_DPI_RECT.with(|c| c.set(Some(suggested)));
                let _guard = ClearSuggestedGuard;
                return call_orig(msg, wparam, lparam);
            }
        }

        if msg == WM_WINDOWPOSCHANGING && lparam != 0 {
            if let Some(suggested) = SUGGESTED_DPI_RECT.with(|c| c.take()) {
                let wp = &mut *(lparam as *mut WINDOWPOS);
                wp.x = suggested.left;
                wp.y = suggested.top;
                wp.cx = suggested.right - suggested.left;
                wp.cy = suggested.bottom - suggested.top;
                wp.flags &= !(SWP_NOMOVE | SWP_NOSIZE);
            }
        }

        call_orig(msg, wparam, lparam)
    }

    pub fn install(hwnd_raw: isize) {
        if hwnd_raw == 0 {
            return;
        }
        unsafe {
            let hwnd = hwnd_raw as HWND;
            let hook_ptr = dpi_fix_wnd_proc as *const () as usize as isize;
            let prev = SetWindowLongPtrW(hwnd, GWLP_WNDPROC, hook_ptr);
            if prev != 0 && prev != hook_ptr {
                ORIG_WNDPROC.store(prev, Ordering::SeqCst);
            }
        }
    }

    pub fn client_origin_screen(hwnd_raw: isize) -> Option<(i32, i32)> {
        if hwnd_raw == 0 {
            return None;
        }
        unsafe {
            let mut pt = POINT { x: 0, y: 0 };
            if ClientToScreen(hwnd_raw as HWND, &mut pt) != 0 {
                return Some((pt.x, pt.y));
            }
        }
        None
    }
}

#[cfg(not(windows))]
mod win {
    pub fn install(_hwnd_raw: isize) {}
    pub fn client_origin_screen(_hwnd_raw: isize) -> Option<(i32, i32)> {
        None
    }
}

pub fn install_dpi_drag_fix(hwnd_raw: isize) {
    win::install(hwnd_raw);
}

pub fn client_origin_screen(hwnd_raw: isize) -> Option<(i32, i32)> {
    win::client_origin_screen(hwnd_raw)
}
