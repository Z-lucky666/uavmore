@echo off
chcp 65001 >nul 2>&1
setlocal
title uav-more dependency install

cd /d "%~dp0"

echo [uav-more] Installing Python dependencies...
python -m pip install -r requirements.txt

echo.
echo Done. You can now run start_uav1_windows.bat
pause
