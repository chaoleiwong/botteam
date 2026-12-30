#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

echo "=== BotTeam 安装与环境初始化 ($(uname -s)) ==="
if command -v uv >/dev/null 2>&1; then
    uv venv .venv
    uv pip install --python .venv/bin/python textual rich openpyxl pypdf
else
    python3 -m venv .venv
    ./.venv/bin/pip install --upgrade pip
    ./.venv/bin/pip install textual rich openpyxl pypdf
fi

if [[ "$(uname -s)" == "Darwin" ]] && command -v swiftc >/dev/null 2>&1; then
    mkdir -p bin
    swiftc -O muse_ax.swift -o bin/muse-ax
fi

chmod +x "$ROOT/botteam.py"
mkdir -p "$HOME/.local/bin"
ln -sf "$ROOT/botteam.py" "$HOME/.local/bin/botteam"

echo "=== 安装完成：$HOME/.local/bin/botteam ==="
"$HOME/.local/bin/botteam" doctor || true
