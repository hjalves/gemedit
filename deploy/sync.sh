#!/bin/sh
# Install/refresh the app environment with uv. The interpreter is kept in ./.python
# (not ~/.local/share/uv) because the service runs with ProtectHome=yes.
# Usage: ./sync.sh            (add packages with: ./sync.sh add <pkg>, upgrade: ./sync.sh lock --upgrade)
set -e
cd "$(dirname "$0")"
export UV_PYTHON_INSTALL_DIR="$PWD/.python"
UV="${UV:-$(command -v uv || echo "$HOME/.local/bin/uv")}"
if [ $# -eq 0 ]; then exec "$UV" sync --locked 2>/dev/null || exec "$UV" sync; fi
"$UV" "$@" && "$UV" sync
