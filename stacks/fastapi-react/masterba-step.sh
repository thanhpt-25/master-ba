#!/bin/sh
# Runs one sandbox step: link the baked-in dependencies into the workspace, then run the command.
set -u
# The root file system is read-only: tools that write to HOME use /tmp.
export HOME=/tmp RUFF_CACHE_DIR=/tmp/.ruff_cache
mkdir -p /tmp/vite-temp
for part in frontend e2e; do
  if [ -d "/workspace/$part" ] && [ ! -e "/workspace/$part/node_modules" ]; then
    ln -s "/opt/deps/$part/node_modules" "/workspace/$part/node_modules"
  fi
done
exec sh -c "$1"
