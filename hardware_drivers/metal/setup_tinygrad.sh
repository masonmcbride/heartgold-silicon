#!/bin/sh
# Optional runtime dependency installation; production outputs remain build/game.
set -eu
root=$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)
python="$root/build/game/bootstrap/python/cpython-3.12.12-macos-aarch64-none/bin/python3.12"
if [ ! -x "$python" ]; then echo 'Run ./build.sh first to prepare the pinned Python installation.' >&2; exit 1; fi
export UV_CACHE_DIR="$root/build/game/bootstrap/cache"
if [ ! -x "$root/build/game/tinygrad-env/bin/python" ]; then
    uv venv --python "$python" "$root/build/game/tinygrad-env"
fi
uv pip install --python "$root/build/game/tinygrad-env/bin/python" 'tinygrad==0.11.0'
