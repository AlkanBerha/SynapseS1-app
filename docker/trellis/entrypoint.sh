#!/usr/bin/env bash
set -euo pipefail

export HF_HOME="${HF_HOME:-/cache/huggingface}"
export TRANSFORMERS_CACHE="${TRANSFORMERS_CACHE:-$HF_HOME}"
export HUGGINGFACE_HUB_CACHE="${HUGGINGFACE_HUB_CACHE:-$HF_HOME/hub}"
export SYNAPSES1_TRELLIS_RUNTIME="${SYNAPSES1_TRELLIS_RUNTIME:-trellis_docker}"
export SYNAPSES1_TRELLIS_TRANSPORT="${SYNAPSES1_TRELLIS_TRANSPORT:-docker}"
export SYNAPSES1_TRELLIS_CONTAINER_WORKSPACE="${SYNAPSES1_TRELLIS_CONTAINER_WORKSPACE:-/workspace}"
export SYNAPSES1_TRELLIS_HOST="${SYNAPSES1_TRELLIS_HOST:-0.0.0.0}"
export SYNAPSES1_TRELLIS_PORT="${SYNAPSES1_TRELLIS_PORT:-8567}"

mkdir -p "$HF_HOME"
mkdir -p /workspace/data/outputs
mkdir -p /workspace/data/logs

RUNTIME_INSTALL_PATH="/opt/synapses1/docker/trellis/install_gpu_extensions.sh"
if [[ -f "/workspace/docker/trellis/install_gpu_extensions.sh" ]]; then
  RUNTIME_INSTALL_PATH="/workspace/docker/trellis/install_gpu_extensions.sh"
fi

if [[ "${SYNAPSES1_TRELLIS_INSTALL_RUNTIME_DEPS:-1}" == "1" && -f "$RUNTIME_INSTALL_PATH" ]]; then
  bash "$RUNTIME_INSTALL_PATH"
fi

# Hizli indirme: hf_transfer paketi yoksa bayragi kapat, yoksa
# huggingface_hub indirme sirasinda hata firlatir.
if [[ "${HF_HUB_ENABLE_HF_TRANSFER:-0}" == "1" ]]; then
  if ! python3 -c "import hf_transfer" >/dev/null 2>&1; then
    echo "[TRELLIS] hf_transfer not installed; falling back to standard downloader" >&2
    export HF_HUB_ENABLE_HF_TRANSFER=0
  fi
fi

SERVICE_PATH="/workspace/trellis_sidecar_service.py"
if [[ ! -f "$SERVICE_PATH" ]]; then
  SERVICE_PATH="/opt/synapses1/trellis_sidecar_service.py"
fi

if [[ "${SYNAPSES1_TRELLIS_PREWARM:-0}" == "1" ]]; then
  PREWARM_PATH="/opt/synapses1/docker/trellis/prewarm_model.py"
  if [[ -f "/workspace/docker/trellis/prewarm_model.py" ]]; then
    PREWARM_PATH="/workspace/docker/trellis/prewarm_model.py"
  fi
  python3 "$PREWARM_PATH"
fi

# Modeller prewarm sirasinda indirildi; servis calisirken HuggingFace
# CDN'e TLS baglantisi kurulmamali. ISP mudahalesi bu baglantilari
# keserek SSL el-sikismasi hatasi uretir. Offline mod, cache'deki
# dosyalari dogrudan kullanir; eksik dosya varsa acik hata verir.
export HF_HUB_OFFLINE=1
export TRANSFORMERS_OFFLINE=1

if [[ "$#" -gt 0 ]]; then
  exec "$@"
fi

exec python3 "$SERVICE_PATH"
