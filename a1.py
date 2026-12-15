"""
Motiv - Game Trailer Grid Desktop App
- Drag game shortcuts/folders onto the app
- Downloads trailers from YouTube (top 3 results + manual URL option)
- Displays trailers in an auto-fitting grid of tilting 3D "windows"
- Several switchable GUI designs (top bar chips or keys 1-5)
- MPV playback (one embedded process per trailer)

The implementation lives in the ``motiv`` package; this file stays the entry
point for run.bat and the PyInstaller spec.
"""

from motiv.app import main

if __name__ == "__main__":
    main()
