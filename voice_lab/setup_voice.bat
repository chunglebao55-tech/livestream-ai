@echo off
rem Cai "goi giong offline" (VieNeu-TTS v3 Turbo, Apache-2.0): giong co san + nhan ban giong. Khong can card do hoa.
rem Moi thu nam trong %USERPROFILE%\LiveMate-Voice (Python rieng + mo hinh ~1.5GB).
setlocal
set "LAB=%~dp0"
set "ROOT=%USERPROFILE%\LiveMate-Voice"
rem may da cai ban cu (ten LivestreamAI) thi cai tiep vao do; app tu doi ten khi mo
if not exist "%ROOT%" if exist "%USERPROFILE%\LivestreamAI-Voice" set "ROOT=%USERPROFILE%\LivestreamAI-Voice"
echo === Cai goi giong offline vao %ROOT% ===

where uv >nul 2>nul || winget install --id astral-sh.uv -e --silent --accept-source-agreements --accept-package-agreements
rem ffmpeg ban LGPL (khong GPL) - app uu tien ban nay ke ca khi may da co ffmpeg khac
winget list --id BtbN.FFmpeg.LGPL.Shared.9.0 -e >nul 2>nul || winget install --id BtbN.FFmpeg.LGPL.Shared.9.0 -e --silent --accept-source-agreements --accept-package-agreements
for /d %%D in ("%LOCALAPPDATA%\Microsoft\WinGet\Packages\astral-sh.uv*") do set "PATH=%%D;%PATH%"
where uv >nul 2>nul || (echo Khong cai duoc uv. & goto :err)

if not exist "%ROOT%" mkdir "%ROOT%"
cd /d "%ROOT%"
echo [1/3] Python 3.11 rieng cho giong doc...
uv python install 3.11 || goto :err
if not exist env uv venv env --python 3.11 || goto :err
set "PY=%ROOT%\env\Scripts\python.exe"
echo [2/3] Thu vien VieNeu-TTS...
uv pip install --python "%PY%" -r "%LAB%requirements-voice.txt" || goto :err
echo [3/3] Tai mo hinh giong (~1.5GB) va doc thu...
set "HF_HOME=%ROOT%\hf"
set "HF_HUB_DISABLE_SYMLINKS_WARNING=1"
set "PYTHONIOENCODING=utf-8"
"%PY%" -c "from vieneu import Vieneu; t=Vieneu(); a=t.infer('Xin chào, giọng đọc offline đã sẵn sàng.'); print('OK', len(a)/48000, 'giay')" || goto :err
echo.
echo XONG. Mo lai app LiveMate - Cai dat - Giong doc: chon giong offline hoac tao giong nhan ban.
pause
exit /b 0
:err
echo.
echo LOI khi cai dat - xem thong bao phia tren (chup man hinh gui ho tro).
pause
exit /b 1
