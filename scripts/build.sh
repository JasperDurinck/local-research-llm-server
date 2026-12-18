#!/usr/bin/env bash
# build.sh cpu|gpu: build llama.cpp's server from source at the pinned commit into bin/.
#   cpu -> bin/llama-server      for this machine's processor
#   gpu -> bin/llama-server-gpu  NVIDIA; needs the CUDA toolkit (nvcc). Both can exist side by side.
# Needs git and a C++ compiler; cmake comes from .venv. JOBS=n limits the cores used (default: half).
set -euo pipefail
. "$(dirname "$0")/common.sh"
commit=a4b2f3b; src="$ROOT/src/llama.cpp"; kind="${1:?usage: build.sh cpu|gpu}"
case "$kind" in
  cpu) flags="-DGGML_NATIVE=ON"; out=llama-server;;
  gpu) command -v nvcc >/dev/null || { echo "nvcc not found: install the CUDA toolkit first"; exit 1; }
       flags="-DGGML_NATIVE=ON -DGGML_CUDA=ON"; out=llama-server-gpu;;
  *) echo "usage: build.sh cpu|gpu"; exit 1;;
esac
cmake=$(command -v "$ROOT/.venv/bin/cmake" cmake | head -1)
[ -d "$src/.git" ] || { git clone https://github.com/ggml-org/llama.cpp "$src"; git -C "$src" checkout -q "$commit"; }
# shellcheck disable=SC2086
"$cmake" -S "$src" -B "$src/build-$kind" -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=OFF -DLLAMA_CURL=OFF $flags
"$cmake" --build "$src/build-$kind" --target llama-server -j "${JOBS:-$(( ($(nproc) + 1) / 2 ))}"
mkdir -p "$BIN"; cp "$src/build-$kind/bin/llama-server" "$BIN/$out.new"; mv "$BIN/$out.new" "$BIN/$out"
"$BIN/$out" --version
