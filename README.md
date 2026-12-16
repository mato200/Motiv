# Motiv — Native Rust Game Library Showcase

A fast, GPU-accelerated desktop game library showcase rewritten in **Rust** (`eframe` / `egui` + `mpv`).
Drop game folders, executables, or shortcuts onto the window to automatically build a living wall of game covers, cycling gameplay screenshots, and instant hover gameplay video previews — with near-zero idle CPU and RAM usage.

![Motiv Gameplay Carousel](assets/screenshot.jpg)

---

## Features

- **Drag & Drop Auto-Scraping**: Drop game folders, `.exe` files, Windows shortcuts (`.lnk`), or Steam shortcuts (`.url`) anywhere onto the window (or click **+ Add** in the top bar). Motiv cleans up filenames, expands common abbreviations (`Cod MW2`, `GTA 6`, `Zelda BOTW`, `RDR2`, `SM64`, etc.), and runs a **6-platform consensus triage** across:
  - **Steam Store** (vertical `600×900` covers, 1080p screenshots, direct HLS gameplay trailers)
  - **Nintendo Official Catalog** (Switch / Wii U / 3DS / Classics box art packshots — great for Nintendo emulators)
  - **PlayStation Store** (PS4 / PS5 official covers)
  - **Xbox / Microsoft Store** (official posters, box art & screenshots)
  - **GOG Catalog** (vertical covers & screenshots)
  - **Wikipedia** (`pilicense=any` official box art for delisted, retro, and upcoming titles)
  - **Dailymotion & YouTube** fallbacks for gameplay trailers and 720p/1080p gameplay stills on non-Steam games.
- **Static Cover Titles ↔ Gameplay Carousel Wallpaper**:
  - Starts cleanly in **Static Cover Titles** mode (crisp 2:3 vertical box covers with on-card title overlays).
  - Click the corner icon (`🖼` / `🎞`) or press **`C`** to switch globally to **Gameplay Carousel Wallpaper** mode, cycling through each game's gameplay screenshots every *X* seconds (`2s–30s`, with optional organic ripple stagger).
  - **5 Carousel Fade Transitions** (cycle with **`T`**): **Crossfade**, **Zoom Fade**, **Ken Burns** (slow cinematic pan & zoom), **Slide**, and **Curtain Wipe**.
  - **Card Aspect Ratio**: `Auto` (2:3 Portrait for Covers, 16:9 Widescreen for Carousel), `Portrait (2:3)`, or `Widescreen (16:9)`.
- **Hover-Scroll Gameplay Image Browsing**:
  - Scroll the mouse wheel while hovering any card to step through its gameplay images (**1 notch = 1 image**).
  - Scrolling automatically pauses the video popup timer for a configurable duration (default **5s**) so you can browse screenshots freely. Hold `Shift` + scroll to scroll the grid.
- **Hover Gameplay Video Preview + Interactive Timeline Scrubber**:
  - Rest the mouse over any game card (default **2.0s**, configurable `0.2s–5.0s`) to pop open an enlarged, rounded borderless **MPV hardware-decoded gameplay video window** with zero white flash.
  - Starts automatically at a configurable video offset (default **15%**) to skip intro/publisher logos.
  - Includes a **bottom timeline scrubber** (click/drag to seek, click play/pause or video to pause, live `m:ss / m:ss` readout).
  - Move the mouse off the preview (or press `Esc`) to close it immediately and terminate `mpv`.
- **Clean Borderless-Feel UI**:
  - The top bar (filter, designs, settings, `+ Add`, carousel options) is **hidden by default** — press **`Alt`** or **right-click any empty space** to show/hide it.
  - **6 Built-in Themes** (`1`–`6` keys): Liquid Glass, Cyber Visor, Prism Collector, Gilded Cinema, Forged Ember, and Ceramic Gallery.
  - **Windows 11 Multi-Monitor Mixed-DPI Support**: Includes a native Win32 `WM_DPICHANGED` fix for smooth dragging across monitors with different DPI scaling factors.

---

## How to Run (Prebuilt Release)

1. Download **`Motiv-v2.0.0-windows-x64.zip`** from the [Releases](https://github.com/mato200/Motiv/releases) page and extract it to a folder.
2. Place **`mpv.exe`** (Windows build from [mpv.io](https://mpv.io/installation/)) in the same folder (or make sure `mpv` is on your `PATH`) for hover gameplay video previews.
   - *(Optional)* Place **`yt-dlp.exe`** ([github.com/yt-dlp/yt-dlp/releases](https://github.com/yt-dlp/yt-dlp/releases)) in the same folder to enable streaming non-Steam trailers (e.g. Dailymotion / YouTube) for console & emulator games.
3. Run **`motiv.exe`** (or **`run.bat`** / **`run_rust.bat`**).
4. Drag and drop your game folders, `.exe` files, `.lnk` shortcuts, or Steam `.url` shortcuts directly onto the window.

> **Using a local proxy?** Open Settings (**`Alt`** or right-click empty space → **⚙**) and enter your proxy URL (e.g. `http://127.0.0.1:1080`), or set `HTTP_PROXY` / `HTTPS_PROXY`.

---

## Controls & Shortcuts

| Input | Action |
| --- | --- |
| **Hover over card** | Charges gameplay video preview (default `2.0s`, configurable) |
| **Scroll on hovered card** | Cycle through that game's gameplay images & pause video timer (`5s` default) |
| **Move mouse off video** | Immediately closes the gameplay video preview |
| **Click / Drag video bar** | Seek timeline or toggle play/pause |
| **Double-click card** | Launch the game (if added via shortcut/`.exe`/folder) |
| **Right-click card** | Launch, preview now, select scraped trailer, re-scrape, custom cover/video, remove |
| **Right-click empty space** / **`Alt`** | Show or hide the top bar (filter, designs, settings) |
| **`C`** / Corner icon | Toggle Static Covers ↔ Gameplay Carousel Wallpaper |
| **`T`** | Cycle Carousel fade/transition style |
| **`1`–`6`** / **`D`** (`Shift+D`) | Switch or cycle design theme |
| **`M`** | Mute / unmute hover gameplay video audio |
| **`H`** | Show / hide top bar |
| **`F11`** / **`F`** | Toggle fullscreen |
| **`Esc`** | Close video preview / popovers / top bar |

---

## Configurable Settings (**⚙**)

- **Time to Show Video on Hover**: `0.2s – 5.0s` (presets: `0.5s`, `1.0s`, `1.5s`, `2.0s`, `3.0s`)
- **Scroll Pause Video Timer**: `0s – 30s` (default `5s`)
- **Video Start Position**: `0% – 80%` (default `15%` to skip intro logos)
- **Mute Hover Video Audio**: On/Off (`M`)
- **Margin Between Game Windows**: `0 – 48 px` (live real-time update)
- **Outer Grid Padding**: `0 – 64 px`
- **Card Size**: `50% – 200%` (live real-time pixel-by-pixel scaling)
- **Card Aspect Ratio**: `Auto`, `Portrait (2:3)`, `Widescreen (16:9)`
- **Title Overlay Position**: `Bottom Left`, `Top Center`, `Bottom Center` (or hide)
- **Carousel Options**: Fade style, switch interval (`2s–30s`), ripple stagger
- **Optional HTTP/SOCKS Proxy**: For scraping & video streaming behind proxies

---

## How to Build from Source (Windows)

### Prerequisites
1. **Rust toolchain** (MSVC): Install via [rustup.rs](https://rustup.rs/) (`x86_64-pc-windows-msvc`).
2. **Visual Studio Build Tools** with the **Desktop development with C++** workload (for `link.exe`).

### Build & Run
```powershell
git clone https://github.com/mato200/Motiv.git
cd Motiv

# Run unit tests
cargo test

# Build optimized release binary -> target\release\motiv.exe
cargo build --release

# Launch
.\target\release\motiv.exe
```

Place `mpv.exe` (and optionally `yt-dlp.exe`) in the project root or next to `motiv.exe` for hover gameplay video previews.

> **Legacy Python version**: The original PyQt6 + MPV implementation remains in `a1.py` and `motiv/` for reference. The Rust edition reads the same `games.json` and `trailers/` folder automatically.
