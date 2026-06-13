#!/usr/bin/env bash
set -euo pipefail

export CUDA_HOME="${CUDA_HOME:-/usr/local/cuda}"
export PATH="${CUDA_HOME}/bin:${PATH}"

EXT_ROOT=/tmp/extensions
STATE_ROOT="${SYNAPSES1_TRELLIS_STATE_DIR:-/workspace/data/runtime/trellis-sidecar}"
FLASH_ATTN_FAILURE_MARKER="${STATE_ROOT}/flash_attn_install.failed"
mkdir -p "${EXT_ROOT}"
mkdir -p "${STATE_ROOT}"

has_module() {
  local module_name="$1"
  python3 - "$module_name" <<'PY'
import importlib.util
import sys

module_name = sys.argv[1]
sys.exit(0 if importlib.util.find_spec(module_name) is not None else 1)
PY
}

install_git_package() {
  local repo_url="$1"
  local target_dir="$2"
  local install_path="$3"

  rm -rf "${target_dir}"
  git clone --depth 1 --recurse-submodules "${repo_url}" "${target_dir}"
  python3 -m pip install --no-build-isolation "${install_path}"
}

echo "[TRELLIS] Checking runtime GPU extensions"
python3 - <<'PY'
import os
import torch

print(f"[TRELLIS] torch={torch.__version__} cuda={torch.version.cuda} available={torch.cuda.is_available()} devices={torch.cuda.device_count()}")
print(f"[TRELLIS] CUDA_HOME={os.environ.get('CUDA_HOME')}")
PY

# Kucuk rust wheel'i; eski (yeniden derlenmemis) imajlarda hizli HF indirme saglar.
if ! has_module hf_transfer; then
  echo "[TRELLIS] Installing hf_transfer (fast HuggingFace downloads)"
  python3 -m pip install hf_transfer || echo "[TRELLIS] hf_transfer install failed; standard downloader will be used" >&2
fi

if ! has_module xformers; then
  echo "[TRELLIS] Installing xformers"
  python3 -m pip install xformers==0.0.27.post2 --index-url https://download.pytorch.org/whl/cu121
fi

if ! has_module spconv; then
  echo "[TRELLIS] Installing spconv"
  python3 -m pip install spconv-cu120
fi

if ! has_module kaolin; then
  echo "[TRELLIS] Installing kaolin"
  python3 -m pip install kaolin -f https://nvidia-kaolin.s3.us-east-2.amazonaws.com/torch-2.4.0_cu121.html
fi

if ! has_module nvdiffrast; then
  echo "[TRELLIS] Installing nvdiffrast"
  install_git_package "https://github.com/NVlabs/nvdiffrast.git" "${EXT_ROOT}/nvdiffrast" "${EXT_ROOT}/nvdiffrast"
fi

if ! has_module diffoctreerast; then
  echo "[TRELLIS] Installing diffoctreerast"
  install_git_package "https://github.com/JeffreyXiang/diffoctreerast.git" "${EXT_ROOT}/diffoctreerast" "${EXT_ROOT}/diffoctreerast"
fi

if ! has_module diff_gaussian_rasterization; then
  echo "[TRELLIS] Installing mip-splatting rasterizer"
  install_git_package "https://github.com/autonomousvision/mip-splatting.git" "${EXT_ROOT}/mip-splatting" "${EXT_ROOT}/mip-splatting/submodules/diff-gaussian-rasterization"
fi

# flash-attn kaynaktan derlenir (ilk acilista 30-60 dk surebilir).
# xformers zaten kurulu ve servis otomatik ona duser; bu yuzden flash-attn
# yalnizca SYNAPSES1_TRELLIS_TRY_FLASH_ATTN=1 ile acikca istenirse denenir.
if ! has_module flash_attn; then
  if [[ "${SYNAPSES1_TRELLIS_TRY_FLASH_ATTN:-0}" != "1" ]]; then
    echo "[TRELLIS] Skipping flash-attn source build (xformers backend active). Set SYNAPSES1_TRELLIS_TRY_FLASH_ATTN=1 to enable."
  elif [[ -f "${FLASH_ATTN_FAILURE_MARKER}" ]]; then
    echo "[TRELLIS] Skipping flash-attn retry; previous install failed. Delete ${FLASH_ATTN_FAILURE_MARKER} to retry."
  else
    echo "[TRELLIS] Attempting flash-attn"
    if python3 -m pip install --no-build-isolation flash-attn; then
      rm -f "${FLASH_ATTN_FAILURE_MARKER}"
    else
      date -u +"%Y-%m-%dT%H:%M:%SZ" > "${FLASH_ATTN_FAILURE_MARKER}"
      echo "[TRELLIS] flash-attn install failed; xformers fallback remains active" >&2
    fi
  fi
fi
