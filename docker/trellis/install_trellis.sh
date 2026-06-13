#!/usr/bin/env bash
set -euo pipefail

TRELLIS_SRC=/opt/trellis-src

rm -rf "${TRELLIS_SRC}"
git clone --depth 1 --recurse-submodules https://github.com/microsoft/TRELLIS.git "${TRELLIS_SRC}"

cd "${TRELLIS_SRC}"

echo "[TRELLIS] Installing official core dependencies"
bash ./setup.sh --basic
