@echo off
setlocal
cd /d "%~dp0"
set "EXE=%~dp0target\release\motiv.exe"
if exist "%EXE%" goto :launch

echo Building Motiv Rust release binary...
set "PATH=%USERPROFILE%\.cargo\bin;%PATH%"
cargo build --release --manifest-path "%~dp0Cargo.toml"
if errorlevel 1 (
    echo Build failed.
    pause
    exit /b 1
)

:launch
start "" /D "%~dp0" "%EXE%"
