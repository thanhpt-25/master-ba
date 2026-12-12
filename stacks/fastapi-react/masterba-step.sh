#!/bin/sh
# Runs one sandbox step: link the baked-in dependencies into the workspace, then run the command.
set -u
# The root file system is read-only: tools that write to HOME use /tmp.
export HOME=/tmp RUFF_CACHE_DIR=/tmp/.ruff_cache
mkdir -p /tmp/vite-temp
if [ -d /workspace/frontend ] && [ ! -e /workspace/frontend/node_modules ]; then
  ln -s /opt/deps/frontend/node_modules /workspace/frontend/node_modules
fi
exec sh -c "$1"
