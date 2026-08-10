# 🎮 Motiv - Game Trailer Grid

A Windows python desktop app that turns games from desktop into a wall of auto-playing trailers. Drag in game shortcuts, folders, or executables - the app downloads each game's trailer from YouTube and plays every trailer in a fullscreen grid.

![Window Screenshot](https://i.imgur.com/CKqxNh2.jpeg) <!-- Replace with a real screenshot URL later -->


Built with **PySide6 (Qt 6)**, **yt-dlp**, and embedded **MPV**.

![Platform](https://img.shields.io/badge/platform-Windows-blue)
![Python](https://img.shields.io/badge/python-3.9%2B-blue)
![UI](https://img.shields.io/badge/UI-PySide6%20(Qt6)-green)


---

## ✨ Features

- **Drag & drop to add games** — drop `.lnk` shortcuts, `.exe` files, or folders onto the window
- **Auto-trailer grid** — every game's trailer plays at once (muted, looping) in a grid that reflows to your window
- **YouTube downloads via yt-dlp** — grabs the top 3 "game trailer" results per game, with manual URL support
- **Age-restriction workaround** — embedded player clients + automatic "gameplay" re-search when a video is gated ("Sign in to confirm your age")
- **Cookies support** — point the app at a `cookies.txt` to unlock fully age-restricted videos if you want
- **Clickable per-tile seek bar** — jump/scrub any trailer (Alt+click or right-click a playing tile), auto-hides after 5 s
- **Launch the game from a tile** — double-click or right-click → "▶ Launch Game"
- **Open in YouTube** — right-click any tile to open its current source in the browser
- **Sound controls** — mute/unmute per tile, plus global "Mute all / Unmute all / Volume" menu
- **26 themes mid themes** across 5 designs — flat, framed, neon, frosted glass, minimal + OLED + Windows 11 acrylic - WIP
- **Download resolution** — 720p / 1080p / 4k per-video setting, re-download all at once
- **Pause everything** with the spacebar, exit with Esc

---

## 📦 Requirements

- **Python 3.9+**
- **MPV** — the app requires MPV to be installed on PC

---

