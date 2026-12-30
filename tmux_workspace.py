#!/usr/bin/env python3
"""Claude-Squad / AWS-CAO style native tmux 4-pane workspace launcher."""
from __future__ import annotations

from pathlib import Path
import shlex
import shutil
import subprocess

from adapters import build_agy_env, resolve_agy_bin, resolve_codex_bin, resolve_grok_bin


def launch_tmux_cockpit(cwd: Path, session_name: str = "botteam", attach: bool = True) -> int:
    """Create or attach to a 4-pane tmux cockpit running BotTeam TUI + native Grok, AGY, Codex TUIs."""
    tmux = shutil.which("tmux") or "/opt/homebrew/bin/tmux"
    if not Path(tmux).is_file():
        print("未找到 tmux（可通过 brew install tmux 安装）")
        return 1

    has = subprocess.run([tmux, "has-session", "-t", session_name], capture_output=True)
    if has.returncode != 0:
        root = Path(__file__).resolve().parent
        tui_py = root / ".venv" / "bin" / "python"
        botteam_py = root / "botteam.py"
        grok = resolve_grok_bin() or "grok"
        agy = resolve_agy_bin() or "agy"
        codex = resolve_codex_bin() or "codex"
        _, proxy = build_agy_env()

        q_cwd = shlex.quote(str(cwd))
        tui_cmd = f"{shlex.quote(str(tui_py))} {shlex.quote(str(botteam_py))} tui --cwd {q_cwd}"
        if proxy:
            qp = shlex.quote(proxy)
            agy_cmd = (
                f"HTTP_PROXY={qp} HTTPS_PROXY={qp} http_proxy={qp} https_proxy={qp} "
                f"NO_PROXY=localhost,127.0.0.1 {shlex.quote(agy)} --model claude-sonnet-5-5-low"
            )
        else:
            agy_cmd = f"{shlex.quote(agy)} --model claude-sonnet-5-5-low"
        codex_cmd = shlex.quote(codex)
        grok_cmd = shlex.quote(grok)

        # Window 0: Full BotTeam Group Chat TUI (left 55%) + stacked native CLIs on the right (45%)
        subprocess.run([tmux, "new-session", "-d", "-s", session_name, "-n", "工作总群+三端原生", "-c", str(cwd), tui_cmd], check=True)
        subprocess.run([tmux, "set-option", "-t", session_name, "mouse", "on"], check=False)
        subprocess.run([tmux, "set-option", "-t", session_name, "status-style", "bg=#1e293b,fg=#f8fafc"], check=False)
        subprocess.run([tmux, "set-option", "-t", session_name, "status-left", " [BotTeam 协同舱] "], check=False)
        subprocess.run([tmux, "set-option", "-t", session_name, "status-right", " 鼠标点击切屏 | Ctrl+B D 挂起后台 "], check=False)

        # Split right column for native AGY, Codex, Grok TUIs
        subprocess.run([tmux, "split-window", "-h", "-p", "44", "-t", f"{session_name}:0.0", "-c", str(cwd), agy_cmd], check=True)
        subprocess.run([tmux, "split-window", "-v", "-p", "66", "-t", f"{session_name}:0.1", "-c", str(cwd), codex_cmd], check=True)
        subprocess.run([tmux, "split-window", "-v", "-p", "50", "-t", f"{session_name}:0.2", "-c", str(cwd), grok_cmd], check=True)
        subprocess.run([tmux, "select-pane", "-t", f"{session_name}:0.0"], check=False)

    if attach:
        return subprocess.run([tmux, "attach-session", "-t", session_name]).returncode
    return 0
