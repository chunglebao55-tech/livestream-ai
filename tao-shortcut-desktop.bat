@echo off
rem Tao shortcut "Livestream AI" ngoai Desktop, tro toi ban build trong dist\
setlocal
set "EXE=%~dp0dist\LivestreamAI\LivestreamAI.exe"
if not exist "%EXE%" (
  echo Chua co ban build. Chay "python build.py" truoc.
  pause
  exit /b 1
)
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$d=[Environment]::GetFolderPath('Desktop');" ^
  "$s=(New-Object -ComObject WScript.Shell).CreateShortcut(\"$d\Livestream AI.lnk\");" ^
  "$s.TargetPath='%EXE%'; $s.WorkingDirectory='%~dp0dist\LivestreamAI'; $s.IconLocation='%EXE%,0';" ^
  "$s.Description='Livestream AI'; $s.Save()"
echo Da tao shortcut "Livestream AI" ngoai Desktop.
pause
