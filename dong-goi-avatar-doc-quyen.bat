@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo === DONG GOI AVATAR DOC QUYEN - LiveMate ===
".venv\Scripts\python.exe" dong_goi_avatar.py %*
pause
