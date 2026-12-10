@echo off
rem Tao bo cai Windows: installer_output\LivestreamAI-Setup-1.0.0.exe
setlocal
cd /d "%~dp0"

set "ISCC=%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe"
if not exist "%ISCC%" set "ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
if not exist "%ISCC%" (
  echo [1/3] Cai Inno Setup...
  winget install --id JRSoftware.InnoSetup -e --silent --accept-package-agreements --accept-source-agreements --scope user
  set "ISCC=%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe"
)
if not exist "%ISCC%" (
  echo Khong tim thay Inno Setup. Tai tai https://jrsoftware.org/isdl.php roi chay lai.
  pause
  exit /b 1
)

echo [2/3] Build app...
".venv\Scripts\python.exe" build.py || (echo Build loi. & pause & exit /b 1)

echo [3/3] Tao bo cai...
"%ISCC%" installer.iss || (echo Tao bo cai loi. & pause & exit /b 1)

echo.
echo Xong! Bo cai: %~dp0installer_output\LivestreamAI-Setup-1.0.0.exe
start "" "%~dp0installer_output"
pause
