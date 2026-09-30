# Motiv

Run `run.bat` for the Python app, or `dist/Motiv.exe` for the packaged app.

The source entry point is `a1.py`. Install Python and MPV and make them available
on PATH, or place MPV beside `a1.py`. Downloaded media and personal game settings
are stored locally and are not included in this repository.

## Dependencies and YouTube downloads

Install Python dependencies with:

```powershell
python -m pip install --upgrade -r requirements.txt
```

When running from Python, install Node.js 22+ or Deno 2.3+ and make it available
on PATH. Restart Motiv after installing or updating dependencies.
YouTube downloads use yt-dlp's EJS challenge solver; the `[default]` dependency
group installs the matching solver scripts. Update this group together when
YouTube changes cause HTTP 403 errors:

```powershell
python -m pip install --upgrade "yt-dlp[default]"
```

See the [official yt-dlp setup guide](https://github.com/yt-dlp/yt-dlp/wiki/EJS).

## Build the Windows app

With Node.js 22+ on PATH and the dependencies installed:

Place `mpv.exe`, `mpv.com`, and `vulkan-1.dll` in the project folder before
building. These third-party binaries are not included in the repository.

```powershell
python -m pip install pyinstaller
python -m PyInstaller --noconfirm Motiv.spec
```

The executable bundles Node.js and the EJS scripts. Rebuild it after updating
yt-dlp; updating the Python installation alone does not update an existing EXE.
