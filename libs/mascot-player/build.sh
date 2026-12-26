#!/usr/bin/env bash
# Builds player.min.js and player.wasm from Rive's own source.
#
# @rive-app/webgl2 is 1.2 MB to download, half of it for text, sound and page layout. GAIA's
# animation uses none of them on the web, so this build leaves them out. What it cannot do is
# write: a calendar GAIA holds comes out blank. The desktop app shows one, and keeps the full player.
# It also knows only the kinds of object GAIA's animation is made of (used-kinds.txt), 75 of
# Rive's 304. An animation that needs another kind fails mascot-player.test.ts: add it there, run
# this script, and compare GAIA in both players.
# player.min.js and player.wasm are byte for byte what this script writes.
#
#   bash libs/mascot-player/build.sh [work dir]
#
# Linux, about 10 minutes and 3 GB of disk. To move to a newer Rive, set RIVE_VERSION to the
# version of @rive-app/webgl2 in pnpm-lock.yaml, then compare GAIA in both players before shipping.
set -euo pipefail

RIVE_VERSION="2.61.0"
RIVE_COMMIT="8a501f1043cc9e97bf18a50334ced024e6624f76"
PREMAKE_URL="https://github.com/premake/premake-core/releases/download/v5.0.0-beta7/premake-5.0.0-beta7-linux.tar.gz"
PREMAKE_SHA256="805114ae7002fe90b643630aa0947476565071bfcefa237d97f95df836e0f2f1"

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK="${1:-$(mktemp -d)}"

git clone --quiet --depth 1 --branch "$RIVE_VERSION" https://github.com/rive-app/rive-wasm.git "$WORK/rive-wasm"
cd "$WORK/rive-wasm"
[[ "$(git rev-parse HEAD)" == "$RIVE_COMMIT" ]]
# The submodule is declared over ssh, which needs a GitHub key.
git config submodule.wasm/submodules/rive-runtime.url https://github.com/rive-app/rive-runtime.git
git submodule --quiet update --init --depth 1 wasm/submodules/rive-runtime

cd wasm
REGISTRY=submodules/rive-runtime/include/rive/generated/core_registry.hpp
python3 "$HERE/keep-used-kinds.py" < "$REGISTRY" > "$WORK/registry.hpp"
mv -f "$WORK/registry.hpp" "$REGISTRY"
# Rive's own scripts install the compiler version this source is built with.
source ./get_emcc.sh
mkdir -p bin
curl --proto '=https' -fsSL "$PREMAKE_URL" -o "$WORK/premake.tar.gz"
echo "$PREMAKE_SHA256  $WORK/premake.tar.gz" | sha256sum --check --quiet
tar -xzf "$WORK/premake.tar.gz" -C bin
export OUT_DIR=build/mascot
export EMCC_CLOSURE_ARGS="--externs $PWD/js/externs.js"
bin/premake5 gmake2 --config=release --arch=wasm --no-lto --out="$OUT_DIR" \
  --scripts=./submodules/rive-runtime/build \
  --renderer=webgl2 --no-rive-decoders --with_rive_scripting
make -C "$OUT_DIR" -j"$(nproc)"

cd ../js
npm ci --ignore-scripts
npm install --ignore-scripts --no-save esbuild@0.25.12
cp -f ../wasm/build/mascot/webgl2_advanced.mjs npm/webgl2_advanced/
node_modules/.bin/webpack --env targets=webgl2
node_modules/.bin/esbuild npm/webgl2/rive.js --minify --outfile="$HERE/player.min.js"
cp -f ../wasm/build/mascot/webgl2_advanced.wasm "$HERE/player.wasm"
chmod 644 "$HERE/player.wasm"
