@echo off
rem Trien khai may chu AI co san (Cloudflare Worker giu khoa Gemini cua ban) - chay 1 lan.
rem Khach cai app khong can dan khoa AI. Can: Node.js, tai khoan Cloudflare (mien phi), khoa Gemini.
cd /d "%~dp0"
".venv\Scripts\python.exe" cloud_ai\deploy.py
pause
