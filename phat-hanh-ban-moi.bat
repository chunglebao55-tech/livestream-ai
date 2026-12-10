@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo === PHAT HANH BAN MOI - Livestream AI ===
set /p VER=So phien ban moi (vd 1.0.1):
set /p NOTES=Ghi chu thay doi (hien cho khach):
".venv\Scripts\python.exe" release.py %VER% "%NOTES%"
start "" "%~dp0release_output"
pause
