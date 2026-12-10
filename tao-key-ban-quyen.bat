@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo === TAO KEY BAN QUYEN - Livestream AI ===
".venv\Scripts\python.exe" license_tool.py
pause
