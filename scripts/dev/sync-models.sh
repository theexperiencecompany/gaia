#!/usr/bin/env bash
# The environment the local models' processes run in (app/embeddings/local.py), beside the app's.
# onnxruntime and py-rust-stemmers have no build for the app's Python yet; when they do, move the
# local-models group into the backend's and delete this script.
# Usage: sync-models.sh [target], by default .venv-models at the repo root.
set -euo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$root"
# The images' models stage names the same version: MODELS_PYTHON_VERSION in apps/api/Dockerfile.
UV_PROJECT_ENVIRONMENT="${1:-$root/.venv-models}" \
  uv sync --quiet --frozen --python 3.14 --package gaia --only-group local-models
