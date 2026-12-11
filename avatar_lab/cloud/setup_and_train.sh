#!/usr/bin/env bash
# Fine-tune avatar trên máy thuê GPU Linux (RunPod / Vast.ai / Lambda / Colab Pro...).
# Cần: GPU ≥ 24GB (khuyên 48–80GB), CUDA driver ≥ 11.8, Python 3.10, ~40GB đĩa.
#   bash cloud/setup_and_train.sh ten_avatar /workspace/quay_mau1.mp4 [/workspace/quay_mau2.mp4 ...]
# Xong: tải về  $AVATAR_HOME/runs/<ten>/best_unet.pth  (+ select.json, thư mục select/ chứa video + báo cáo chấm điểm)
set -euo pipefail
NAME=${1:?Dùng: bash cloud/setup_and_train.sh ten_avatar video1.mp4 [video2.mp4 ...]}
shift
VIDEOS=()
for v in "$@"; do VIDEOS+=("$(readlink -f "$v")"); done
[ ${#VIDEOS[@]} -gt 0 ] || { echo "Thiếu video"; exit 1; }
LAB=$(cd "$(dirname "$0")/.." && pwd)
export AVATAR_HOME=${AVATAR_HOME:-$HOME/LivestreamAI-Avatar}
MUSETALK_COMMIT=c7513c27150a86d8c11222a5058940269fd06196   # bản đã kiểm tra
mkdir -p "$AVATAR_HOME" && cd "$AVATAR_HOME"

if command -v apt-get >/dev/null && [ "$(id -u)" = 0 ]; then
  apt-get update -qq && apt-get install -y -qq ffmpeg libgl1 libglib2.0-0 git python3.10-venv >/dev/null || true
fi
[ -d MuseTalk ] || git clone https://github.com/TMElyralab/MuseTalk.git
(cd MuseTalk && git fetch -q origin && git checkout -q "$MUSETALK_COMMIT")

[ -d env ] || python3.10 -m venv env
. env/bin/activate
pip install -q -U pip
pip install -q torch==2.0.1 torchvision==0.15.2 torchaudio==2.0.2 --index-url https://download.pytorch.org/whl/cu118
pip install -q -r "$LAB/requirements-musetalk.txt"
pip install -q "setuptools<70" wheel openmim mmengine==0.10.4
pip install -q mmcv==2.0.1 -f https://download.openmmlab.com/mmcv/dist/cu118/torch2.0/index.html
pip install -q --no-build-isolation chumpy
pip install -q mmdet==3.1.0 mmpose==1.1.0
pip uninstall -y -q opencv-python || true
pip install -q --force-reinstall --no-deps opencv-contrib-python==4.11.0.86
pip install -q --no-deps bitsandbytes==0.43.3
pip install -q numpy==1.23.5 "setuptools<70"   # numpy 1.x cho mmcv/mediapipe; setuptools còn pkg_resources cho mmengine
python -c "import torch; assert torch.cuda.is_available(); print('GPU:', torch.cuda.get_device_name(0), round(torch.cuda.get_device_properties(0).total_memory/2**30), 'GB')"

cd "$LAB"
python -m lab.download_weights --musetalk "$AVATAR_HOME/MuseTalk"
for v in "${VIDEOS[@]}"; do
  python -m lab.check_video --video "$v" || echo "!!! $v chưa đạt chuẩn (xem dòng SỬA ở trên) — vẫn train nhưng kết quả có thể kém."
done
python -m lab.finetune all --video "${VIDEOS[@]}" --work "$AVATAR_HOME/runs/$NAME"
echo
echo "XONG. Tải về máy: $AVATAR_HOME/runs/$NAME/best_unet.pth  và  $AVATAR_HOME/runs/$NAME/select.json"
