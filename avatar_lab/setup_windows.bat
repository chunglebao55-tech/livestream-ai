@echo off
rem Cai "goi Avatar nguoi that" (MuseTalk 1.5) tren Windows + card NVIDIA. Can ~12GB dia trong, mang on dinh.
rem Moi thu nam trong %USERPROFILE%\LiveMate-Avatar (Python rieng, MuseTalk, trong so, avatar da chuan bi).
rem Khong can cai san Python/Git/CUDA: tu tai uv (quan ly Python) va ffmpeg bang winget, ma nguon bang curl + tar.
setlocal
set "LAB=%~dp0"
set "ROOT=%USERPROFILE%\LiveMate-Avatar"
rem may da cai ban cu (ten LivestreamAI) thi cai tiep vao do; app tu doi ten khi mo
if not exist "%ROOT%" if exist "%USERPROFILE%\LivestreamAI-Avatar" set "ROOT=%USERPROFILE%\LivestreamAI-Avatar"
set "COMMIT=c7513c27150a86d8c11222a5058940269fd06196"
echo === Cai goi Avatar nguoi that vao %ROOT% ===

where nvidia-smi >nul 2>nul || (echo Khong thay card NVIDIA / driver. Avatar nguoi that can card NVIDIA 6GB tro len. & goto :err)
where uv >nul 2>nul || winget install --id astral-sh.uv -e --silent --accept-source-agreements --accept-package-agreements
rem ffmpeg ban LGPL (khong GPL) - app uu tien ban nay ke ca khi may da co ffmpeg khac
winget list --id BtbN.FFmpeg.LGPL.Shared.9.0 -e >nul 2>nul || winget install --id BtbN.FFmpeg.LGPL.Shared.9.0 -e --silent --accept-source-agreements --accept-package-agreements
for /d %%D in ("%LOCALAPPDATA%\Microsoft\WinGet\Packages\astral-sh.uv*") do set "PATH=%%D;%PATH%"
where uv >nul 2>nul || (echo Khong cai duoc uv. & goto :err)

if not exist "%ROOT%" mkdir "%ROOT%"
cd /d "%ROOT%"
if not exist MuseTalk (
  echo [1/6] Tai ma nguon MuseTalk...
  curl -L -s -o musetalk.zip https://github.com/TMElyralab/MuseTalk/archive/%COMMIT%.zip || goto :err
  tar -xf musetalk.zip || goto :err
  ren "MuseTalk-%COMMIT%" MuseTalk || goto :err
  del musetalk.zip
)
echo [2/6] Python 3.10 rieng cho avatar...
uv python install 3.10 || goto :err
if not exist env uv venv env --python 3.10 || goto :err
set "PY=%ROOT%\env\Scripts\python.exe"
echo [3/6] PyTorch CUDA 11.8 (~2.5GB)...
uv pip install --python "%PY%" torch==2.0.1 torchvision==0.15.2 torchaudio==2.0.2 --index-url https://download.pytorch.org/whl/cu118 || goto :err
echo [4/6] Thu vien...
uv pip install --python "%PY%" -r "%LAB%requirements-musetalk.txt" || goto :err
uv pip install --python "%PY%" pip wheel "setuptools<70" openmim mmengine==0.10.4 || goto :err
uv pip install --python "%PY%" mmcv==2.0.1 -f https://download.openmmlab.com/mmcv/dist/cu118/torch2.0/index.html || goto :err
uv pip install --python "%PY%" --no-build-isolation chumpy || goto :err
uv pip install --python "%PY%" mmdet==3.1.0 mmpose==1.1.0 || goto :err
uv pip uninstall --python "%PY%" opencv-python
uv pip install --python "%PY%" --reinstall --no-deps opencv-contrib-python==4.11.0.86 || goto :err
uv pip install --python "%PY%" --no-deps bitsandbytes==0.43.3 || goto :err
rem ep lai lan cuoi: numpy 1.x (mmcv/mediapipe) va setuptools co pkg_resources (mmengine)
uv pip install --python "%PY%" numpy==1.23.5 "setuptools<70" || goto :err
echo [5/6] Trong so mo hinh (~5.5GB)...
cd /d "%LAB%"
"%PY%" -m lab.download_weights --musetalk "%ROOT%\MuseTalk" || goto :err
echo [6/6] Kiem tra card do hoa...
"%PY%" -c "import torch, pkg_resources, mmpose; assert torch.cuda.is_available(); print('GPU:', torch.cuda.get_device_name(0))" || goto :err
echo.
echo XONG. Quay lai app LiveMate - Cai dat - Avatar nguoi that - Khoi dong avatar.
pause
exit /b 0
:err
echo.
echo LOI khi cai dat - xem thong bao phia tren (chup man hinh gui ho tro).
pause
exit /b 1
