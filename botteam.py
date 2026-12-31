#!/usr/bin/env python3
"""BotTeam: Interactive multi-agent TUI, tmux cockpit, and CLI orchestrator.

Unifies AGY, Codex, Grok (Coordinator), and Muse.app in one terminal:
- `botteam [目录]`         -> Opens full-screen Grok Bot-style interactive TUI (default!)
- `botteam tmux [目录]`    -> Opens Claude-Squad / AWS-CAO style 4-pane tmux cockpit
- `botteam doctor`         -> Checks Grok / AGY / Codex subscriptions & Muse macOS AX permission
- `botteam run / broadcast / exec` -> Scriptable headless batch pipelines when needed
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

# Ensure we run inside .venv Python when TUI is invoked, even if called via `python botteam.py`
ROOT = Path(__file__).resolve().parent
IS_WINDOWS = sys.platform == "win32"
VENV_PYTHON = ROOT / ".venv" / ("Scripts" if IS_WINDOWS else "bin") / ("python.exe" if IS_WINDOWS else "python")


def _reexec_in_venv_if_needed() -> None:
    venv_root = (ROOT / ".venv").resolve()
    if VENV_PYTHON.is_file() and Path(sys.prefix).resolve() != venv_root:
        if IS_WINDOWS:
            raise SystemExit(subprocess.call([str(VENV_PYTHON), str(Path(__file__).resolve()), *sys.argv[1:]]))
        os.execv(str(VENV_PYTHON), [str(VENV_PYTHON), str(Path(__file__).resolve()), *sys.argv[1:]])


from adapters import MUSE_AX_BIN, check_all_agents, ensure_muse_ax_compiled  # noqa: E402
from orchestrator import ALL_AGENTS, ALL_WORKERS, execute_broadcast, execute_single, execute_team  # noqa: E402
from tmux_workspace import launch_tmux_cockpit  # noqa: E402


def _read_task(task: str | None, task_file: Path | None) -> str:
    if task_file is not None:
        p = task_file.expanduser().resolve(strict=True)
        text = p.read_text(encoding="utf-8").strip()
        if not text:
            raise SystemExit(f"任务文件为空: {p}")
        return text
    if task and task.strip():
        return task.strip()
    if not sys.stdin.isatty():
        text = sys.stdin.read().strip()
        if text:
            return text
    raise SystemExit("请通过 --task-file <路径> 或 --task \"任务内容\" 提供任务文本。")


def _resolve_cwd(cwd_arg: Path | None) -> Path:
    target = (cwd_arg or Path.cwd()).expanduser().resolve(strict=True)
    if not target.is_dir():
        raise SystemExit(f"目录无效: {target}")
    return target


def _add_common_task_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--task-file", type=Path, help="任务文本文件路径")
    p.add_argument("--task", "-t", type=str, help="直接传入任务文本字符串")
    p.add_argument("--cwd", type=Path, default=Path.cwd(), help="目标工作目录（默认当前目录）")
    p.add_argument("--write", action="store_true", help="允许在所选工作目录内写入工作副本（默认只读）")
    p.add_argument("--timeout", type=int, default=360, help="单个步骤超时秒数（默认 360）")
    p.add_argument("--runs-dir", type=Path, default=None, help="自定义 runs 输出根目录")
    p.add_argument("--muse-new-chat", action="store_true", help="调用 Muse.app 时先点击『新对话』")


def cmd_tui(args: argparse.Namespace) -> int:
    _reexec_in_venv_if_needed()
    from tui import run_tui

    explicit_dir = args.path or args.cwd
    cwd = _resolve_cwd(explicit_dir) if explicit_dir is not None else None
    return run_tui(cwd=cwd, room_id=args.room)


def cmd_tmux(args: argparse.Namespace) -> int:
    cwd = _resolve_cwd(args.path or args.cwd)
    return launch_tmux_cockpit(cwd=cwd, session_name=args.session, attach=not args.detach)


def cmd_doctor(args: argparse.Namespace) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    report = check_all_agents(prompt_ax=args.prompt_ax)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print("=== BotTeam · 四端连通性与权限核查 ===")
        for name in ("grok", "agy", "codex", "muse"):
            info = report.get(name, {})
            icon = "✓" if info.get("ok") else ("-" if (name == "muse" and sys.platform != "darwin") else "✗")
            print(f"[{icon}] {name:<6} | {info.get('role', '')}")
            print(f"           {info.get('detail', '')}")
    required = ("grok", "agy", "codex", "muse") if sys.platform == "darwin" else ("grok", "agy", "codex")
    all_ok = all(report.get(k, {}).get("ok") for k in required)
    return 0 if all_ok else 1


def cmd_run(args: argparse.Namespace) -> int:
    task = _read_task(args.task, args.task_file)
    cwd = _resolve_cwd(args.cwd)
    members = [m.strip().lower() for m in args.members.split(",") if m.strip()]
    invalid = [m for m in members if m not in ALL_WORKERS]
    if invalid:
        raise SystemExit(f"不支持的群成员: {invalid}")
    folder, result = execute_team(
        task=task,
        cwd=cwd,
        members=members,
        write=args.write,
        rounds=max(1, args.rounds),
        timeout=args.timeout,
        runs_root=args.runs_dir,
        muse_new_chat=args.muse_new_chat,
    )
    print(str(folder), flush=True)
    print(result)
    return 0


def cmd_broadcast(args: argparse.Namespace) -> int:
    task = _read_task(args.task, args.task_file)
    cwd = _resolve_cwd(args.cwd)
    agents = [a.strip().lower() for a in args.agents.split(",") if a.strip()]
    invalid = [a for a in agents if a not in ALL_AGENTS]
    if invalid:
        raise SystemExit(f"不支持的智能体: {invalid}")
    folder, results, final_text = execute_broadcast(
        agents=agents,
        task=task,
        cwd=cwd,
        write=args.write,
        summarize=not args.no_summary,
        timeout=args.timeout,
        runs_root=args.runs_dir,
        muse_new_chat=args.muse_new_chat,
    )
    print(str(folder), flush=True)
    print(final_text)
    return 0 if any(r.ok for r in results.values()) else 1


def cmd_exec(args: argparse.Namespace) -> int:
    task = _read_task(args.task, args.task_file)
    cwd = _resolve_cwd(args.cwd)
    folder, res = execute_single(
        agent=args.agent.lower(),
        task=task,
        cwd=cwd,
        write=args.write,
        timeout=args.timeout,
        runs_root=args.runs_dir,
        model=args.model,
        muse_new_chat=args.muse_new_chat,
    )
    print(str(folder), flush=True)
    if not res.ok:
        raise SystemExit(f"Task failed ({args.agent} exit={res.exit_code}): {res.error}")
    print(res.output)
    return 0


def cmd_muse_ax(args: argparse.Namespace) -> int:
    ok, msg = ensure_muse_ax_compiled()
    if not ok:
        print(msg, file=sys.stderr)
        return 1
    return subprocess.run([str(MUSE_AX_BIN)] + args.ax_args).returncode


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="botteam",
        description="BotTeam：将 Grok（总管）、AGY、Codex、Muse 集中在一个终端的交互式协同工作台",
    )
    sub = parser.add_subparsers(dest="subcommand")

    # 1. tui (default interactive full-screen Grok Bot style TUI)
    p_tui = sub.add_parser("tui", help="打开 Grok Bot 风格的全屏交互式多智能体群聊终端（默认）")
    p_tui.add_argument("path", nargs="?", type=Path, default=None, help="可选：绑定打开的工作目录路径")
    p_tui.add_argument("--cwd", type=Path, default=None, help="显式指定工作目录路径")
    p_tui.add_argument("--room", type=str, default="main", help="初始打开的房间 ID（默认 main 即 #工作总群）")
    p_tui.set_defaults(func=cmd_tui)

    # 2. tmux (Claude Squad / AWS CAO style multi-pane native CLI cockpit)
    p_tmux = sub.add_parser("tmux", help="启动 tmux 四分屏协同舱（左侧工作总群 TUI + 右侧 AGY / Codex / Grok 原生终端）")
    p_tmux.add_argument("path", nargs="?", type=Path, default=None, help="可选：工作目录路径")
    p_tmux.add_argument("--cwd", type=Path, default=Path.cwd(), help="工作目录路径")
    p_tmux.add_argument("--session", type=str, default="botteam", help="tmux 会话名称（默认 botteam）")
    p_tmux.add_argument("--detach", action="store_true", help="后台创建 tmux 会话而不立即挂载")
    p_tmux.set_defaults(func=cmd_tmux)

    # 3. doctor
    p_doc = sub.add_parser("doctor", help="检查四端登录态与 Muse.app 辅助功能（AX）权限")
    p_doc.add_argument("--prompt-ax", action="store_true", help="弹出 macOS 系统辅助功能授权框")
    p_doc.add_argument("--json", action="store_true", help="输出 JSON")
    p_doc.set_defaults(func=cmd_doctor)

    # 4. headless batch subcommands (kept for automation / scripts)
    p_run = sub.add_parser("run", help="无头脚本模式：由 Grok 总管派单协同并输出汇总")
    _add_common_task_args(p_run)
    p_run.add_argument("--members", type=str, default="agy,codex,muse")
    p_run.add_argument("--rounds", type=int, default=1)
    p_run.set_defaults(func=cmd_run)

    p_bc = sub.add_parser("broadcast", help="无头脚本模式：四端并行广播盲审")
    _add_common_task_args(p_bc)
    p_bc.add_argument("--agents", type=str, default="grok,agy,codex,muse")
    p_bc.add_argument("--no-summary", action="store_true")
    p_bc.set_defaults(func=cmd_broadcast)

    p_ex = sub.add_parser("exec", help="无头脚本模式：单智能体直连执行")
    _add_common_task_args(p_ex)
    p_ex.add_argument("--agent", "-a", required=True, choices=list(ALL_AGENTS))
    p_ex.add_argument("--model", type=str, default=None)
    p_ex.set_defaults(func=cmd_exec)

    p_ax = sub.add_parser("muse-ax", help="底层 Muse.app 辅助功能调试工具（check | dump | send）")
    p_ax.add_argument("ax_args", nargs=argparse.REMAINDER)
    p_ax.set_defaults(func=cmd_muse_ax)

    return parser


def main(argv: list[str] | None = None) -> int:
    raw_args = list(sys.argv[1:] if argv is None else argv)
    known = {"tui", "tmux", "doctor", "run", "broadcast", "exec", "muse-ax", "-h", "--help"}
    if not raw_args:
        raw_args = ["tui"]
    elif raw_args[0] not in known:
        # If user passed `botteam /some/dir`, open TUI in `/some/dir`; if `--task-file`, route to `run`
        if raw_args[0] in ("--task", "-t", "--task-file"):
            raw_args = ["run", *raw_args]
        else:
            raw_args = ["tui", *raw_args]

    parser = build_parser()
    args = parser.parse_args(raw_args)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
