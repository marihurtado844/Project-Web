#!/usr/bin/env bash
# Render's build command: bash scripts/render-build.sh
# Render's Python runtime has no Node (checked in #91), so this downloads a pinned Node,
# checks its SHA-256, builds the React bundle into static/build/ and installs Python.
set -euo pipefail

NODE_VERSION="24.13.0"
NODE_DIST="node-v${NODE_VERSION}-linux-x64"
# From https://nodejs.org/dist/v24.13.0/SHASUMS256.txt
NODE_SHA256="e798599612f4bb71333a3397ab0d095fd62214e115aea45aa858a145fc72d67e"

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
NODE_HOME="${ROOT}/.node/${NODE_DIST}"

if [ ! -x "${NODE_HOME}/bin/node" ]; then
  echo "==> Downloading Node ${NODE_VERSION}"
  mkdir -p "${ROOT}/.node"
  archive="${ROOT}/.node/${NODE_DIST}.tar.xz"
  curl -fsSL "https://nodejs.org/dist/v${NODE_VERSION}/${NODE_DIST}.tar.xz" -o "${archive}"
  echo "${NODE_SHA256}  ${archive}" | sha256sum -c -
  tar -xJf "${archive}" -C "${ROOT}/.node"
  rm "${archive}"
fi
export PATH="${NODE_HOME}/bin:${PATH}"
echo "==> node $(node -v), npm $(npm -v)"

echo "==> Building the frontend"
(cd "${ROOT}/frontend" && npm ci --no-audit --no-fund && npm run build)

echo "==> Installing Python packages"
pip install -r "${ROOT}/requirements.txt"
