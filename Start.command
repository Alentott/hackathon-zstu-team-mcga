#!/bin/bash
set -eu
cd "$(dirname "$0")"
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
if ! command -v python3.11 >/dev/null; then
  echo "需要 Python 3.11，请先安装后再打开。"
  exit 1
fi
exec python3.11 start.py "$@"
