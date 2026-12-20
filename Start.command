#!/bin/bash
set -eu
cd "$(dirname "$0")"
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
if ! command -v python3.11 >/dev/null; then
  echo "需要 Python 3.11，请先安装后再打开。"
  exit 1
fi
# Prefer a system installation. Use the local Codex runtime only if available.
bundled="$HOME/.cache/codex-runtimes/codex-primary-runtime/dependencies/bin/override/soffice"
if [[ -z "${TRACEREVIEW_SOFFICE:-}" && -x "$bundled" && ! -x /Applications/LibreOffice.app/Contents/MacOS/soffice && ! -x "$HOME/Applications/LibreOffice.app/Contents/MacOS/soffice" ]] && ! command -v soffice >/dev/null && ! command -v libreoffice >/dev/null; then
  export TRACEREVIEW_SOFFICE="$bundled"
fi
exec python3.11 start.py "$@"
