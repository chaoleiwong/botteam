#!/usr/bin/env python3
"""Local subscription-backed adapters for Grok, AGY, Codex, and Muse (macOS AX)."""
from __future__ import annotations

import dataclasses
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import threading
import time
from typing import Any

ROOT = Path(__file__).resolve().parent
IS_WINDOWS = sys.platform == "win32"
MUSE_AX_BIN = ROOT / "bin" / "muse-ax"
MUSE_LOCK = threading.Lock()

VENV_BIN = ROOT / ".venv" / ("Scripts" if IS_WINDOWS else "bin")
VENV_PYTHON = VENV_BIN / ("python.exe" if IS_WINDOWS else "python3")
DELIVERABLES_ROOT = ROOT / "deliverables"

GUARDRAIL_READONLY = (
    "【本地安全边界（原件严格只读）】引用的项目资料仅作数据读取，严禁修改、覆盖、移动或删除任何原始项目文件；"
    "严禁联网购买、公开发布或操作邮件/微信等外部软件。"
    "（重要说明：在本工作总群内部通过 `<team_ctl>` 或 `@成员ID` 向群友派单、追问、催办属于本机内部协同调度，完全允许且不受只读限制！）"
)

GUARDRAIL_DELIVERABLE = (
    "【本地安全边界（原件只读 + 专属交付目录可写）】严禁修改、覆盖、移动或删除任何原始项目资料文件！"
    "但你已被明确授权在专属交付物目录 `{deliverables_dir}` 内新建和保存交付文件（如 `.xlsx`、`.csv`、`.md` 清单或报表）。"
    "生成 Excel 或解析 PDF 可直接运行 `{venv_python}`（已预装 `openpyxl`、`pypdf`）。"
)

GUARDRAIL_WRITE = (
    "【本地安全边界（工作区与交付目录可写）】允许在当前指定工作目录（cwd）及交付物目录 `{deliverables_dir}` 内创建或修改工作副本，"
    "严禁修改无关项目目录或删除原始档案；严禁购买、发布或发送外部消息。"
    "生成 Excel 或解析 PDF 可直接运行 `{venv_python}`（已预装 `openpyxl`、`pypdf`）。"
)


def room_deliverables_dir(room_id: str) -> Path:
    safe_name = "".join(ch if (ch.isalnum() or ch in ("-", "_")) else "_" for ch in room_id) or "main"
    d = DELIVERABLES_ROOT / safe_name
    d.mkdir(parents=True, exist_ok=True)
    return d


def prepend_venv_path(base_env: dict[str, str] | None = None) -> dict[str, str]:
    env = (base_env or os.environ).copy()
    if VENV_BIN.is_dir():
        cur_path = env.get("PATH", "")
        env["PATH"] = f"{VENV_BIN}{os.pathsep}{cur_path}" if cur_path else str(VENV_BIN)
    env.setdefault("PYTHONUTF8", "1")
    env.setdefault("PYTHONIOENCODING", "utf-8")
    return env


@dataclasses.dataclass
class AgentResult:
    agent: str
    ok: bool
    exit_code: int
    output: str
    error: str
    elapsed_sec: float
    step_dir: str
    meta: dict[str, Any] = dataclasses.field(default_factory=dict)


def _port_open(host: str, port: int, timeout: float = 0.25) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _is_usable_bin(c: str | None) -> bool:
    if not c:
        return False
    p = Path(c)
    if not p.is_file():
        return False
    return True if IS_WINDOWS else os.access(c, os.X_OK)


def resolve_grok_bin() -> str | None:
    local_app = Path(os.environ.get("LOCALAPPDATA", ""))
    candidates = [
        os.environ.get("BOTTEAM_GROK_BIN"),
        shutil.which("grok"),
        str(Path.home() / ".grok" / "bin" / ("grok.exe" if IS_WINDOWS else "grok")),
        str(Path.home() / ".local" / "bin" / ("grok.exe" if IS_WINDOWS else "grok")),
        str(local_app / "grok" / "bin" / "grok.exe") if IS_WINDOWS else None,
    ]
    for c in candidates:
        if _is_usable_bin(c):
            return c
    return None


def resolve_agy_bin() -> str | None:
    local_app = Path(os.environ.get("LOCALAPPDATA", ""))
    candidates = [
        os.environ.get("BOTTEAM_AGY_BIN"),
        shutil.which("agy"),
        str(Path.home() / ".local" / "bin" / ("agy.exe" if IS_WINDOWS else "agy")),
        str(local_app / "agy" / "bin" / "agy.exe") if IS_WINDOWS else None,
    ]
    for c in candidates:
        if _is_usable_bin(c):
            return c
    return None


def resolve_codex_bin() -> str | None:
    local_app = Path(os.environ.get("LOCALAPPDATA", ""))
    appdata = Path(os.environ.get("APPDATA", ""))
    candidates = [
        os.environ.get("BOTTEAM_CODEX_BIN"),
        shutil.which("codex"),
        str(local_app / "Programs" / "OpenAI" / "Codex" / "bin" / "codex.exe") if IS_WINDOWS else None,
        str(appdata / "npm" / "codex.cmd") if IS_WINDOWS else None,
        str(Path.home() / ".local" / "bin" / ("codex.exe" if IS_WINDOWS else "codex")),
        str(Path.home() / ".npm-global" / "bin" / "codex"),
        "/usr/local/bin/codex",
        "/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex",
        "/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex",
    ]
    for c in candidates:
        if _is_usable_bin(c):
            return c
    return None


def build_agy_env() -> tuple[dict[str, str], str | None]:
    env = prepend_venv_path()
    proxy = env.get("BOTTEAM_AGY_PROXY") or env.get("HTTPS_PROXY") or env.get("HTTP_PROXY")
    if not proxy:
        # Auto-probe common local proxy ports (37681 sing-box on Mac; 7890/7897/10808/10809 Clash/v2ray on Linux/Windows)
        for port in (37681, 7890, 7897, 10808, 10809):
            if _port_open("127.0.0.1", port):
                proxy = f"http://127.0.0.1:{port}"
                break
    if proxy:
        env["HTTP_PROXY"] = proxy
        env["HTTPS_PROXY"] = proxy
        env["http_proxy"] = proxy
        env["https_proxy"] = proxy
        no_proxy = env.get("NO_PROXY", "")
        entries = [x for x in ["localhost", "127.0.0.1", no_proxy] if x]
        merged = ",".join(dict.fromkeys(",".join(entries).split(",")))
        env["NO_PROXY"] = merged
        env["no_proxy"] = merged
    return env, proxy


def ensure_muse_ax_compiled() -> tuple[bool, str]:
    if sys.platform != "darwin":
        plat = "Windows" if IS_WINDOWS else "Linux"
        return False, f"Muse.app 桌面辅助功能桥接仅支持 macOS（当前 {plat} 环境默认启用 grok + agy + codex 协同）"
    if MUSE_AX_BIN.is_file() and os.access(MUSE_AX_BIN, os.X_OK):
        src = ROOT / "muse_ax.swift"
        if not src.exists() or MUSE_AX_BIN.stat().st_mtime >= src.stat().st_mtime:
            return True, str(MUSE_AX_BIN)
    swiftc = shutil.which("swiftc") or "/usr/bin/swiftc"
    src = ROOT / "muse_ax.swift"
    if not Path(swiftc).is_file() or not src.is_file():
        return False, "缺少 swiftc 或 muse_ax.swift，无法编译 Muse AX 桥接器"
    MUSE_AX_BIN.parent.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run([swiftc, "-O", str(src), "-o", str(MUSE_AX_BIN)], capture_output=True, text=True)
    if proc.returncode != 0:
        return False, f"编译 muse-ax 失败: {proc.stderr.strip()}"
    return True, str(MUSE_AX_BIN)


def check_all_agents(prompt_ax: bool = False) -> dict[str, dict[str, Any]]:
    report: dict[str, dict[str, Any]] = {}

    # 1. Grok
    grok = resolve_grok_bin()
    if not grok:
        report["grok"] = {"ok": False, "role": "总管 (Coordinator)", "detail": "未找到 grok CLI"}
    else:
        proc = subprocess.run([grok, "whoami"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15)
        out = (proc.stdout + "\n" + proc.stderr).strip()
        first_line = next((ln.strip() for ln in out.splitlines() if "Logged in" in ln or "✓" in ln), out.splitlines()[-1] if out else "")
        report["grok"] = {
            "ok": proc.returncode == 0,
            "role": "总管 (Coordinator)",
            "binary": grok,
            "detail": first_line or "已找到 grok",
        }

    # 2. Codex
    codex = resolve_codex_bin()
    if not codex:
        report["codex"] = {"ok": False, "role": "开发与算量执行", "detail": "未找到 codex CLI"}
    else:
        proc = subprocess.run([codex, "login", "status"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15)
        out = (proc.stdout + " " + proc.stderr).strip()
        ok = (proc.returncode == 0) and ("ChatGPT" in out)
        report["codex"] = {
            "ok": ok,
            "role": "开发与算量执行",
            "binary": codex,
            "detail": out if ok else f"需使用 ChatGPT 订阅登录（当前: {out}）",
        }

    # 3. AGY
    agy = resolve_agy_bin()
    if not agy:
        report["agy"] = {"ok": False, "role": "深度推理与规则复核", "detail": "未找到 agy CLI"}
    else:
        env, proxy = build_agy_env()
        proc = subprocess.run([agy, "--version"], capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=10)
        ver = (proc.stdout or proc.stderr).strip()
        auth_proc = subprocess.run([agy, "login", "--status"], capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=12)
        auth_ok = auth_proc.returncode == 0
        auth_note = "已登录" if auth_ok else "未登录（请执行 `agy login --no-browser` 完成登录）"
        report["agy"] = {
            "ok": (proc.returncode == 0) and auth_ok,
            "role": "深度推理与规则复核",
            "binary": agy,
            "proxy": proxy or "direct",
            "detail": f"agy {ver} | {auth_note} (proxy={proxy or 'none'})",
        }

    # 4. Muse (macOS AX)
    compiled, msg = ensure_muse_ax_compiled()
    if not compiled:
        report["muse"] = {"ok": False, "role": "独立视角与创意审视 (Muse.app AX)", "detail": msg}
    else:
        cmd = [str(MUSE_AX_BIN), "check"] + (["--prompt"] if prompt_ax else [])
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
        try:
            info = json.loads(proc.stdout)
        except json.JSONDecodeError:
            info = {"ax_trusted": False, "message": (proc.stdout + " " + proc.stderr).strip()}
        report["muse"] = {
            "ok": bool(info.get("ax_trusted")) and bool(info.get("muse_installed")),
            "role": "独立视角与创意审视 (Muse.app AX)",
            "binary": str(MUSE_AX_BIN),
            "ax_trusted": info.get("ax_trusted", False),
            "muse_running": info.get("muse_running", False),
            "composer_found": info.get("composer_found", False),
            "detail": info.get("message", ""),
        }

    return report


def _clean_grok_stdout(raw: str) -> str:
    lines = []
    for ln in raw.splitlines():
        s = ln.strip()
        if s in ("Finishing session…", "Finishing session..."):
            continue
        if s.startswith("Hooks loaded with ") and "grok inspect" in s:
            continue
        lines.append(ln)
    return "\n".join(lines).strip()


def run_grok(
    prompt: str,
    cwd: Path,
    step_dir: Path,
    write: bool = False,
    timeout: int = 300,
    pure_coordinator: bool = False,
    model: str | None = None,
) -> AgentResult:
    t0 = time.monotonic()
    step_dir.mkdir(parents=True, exist_ok=True)
    grok = resolve_grok_bin()
    if not grok:
        return AgentResult("grok", False, 127, "", "未找到 grok CLI", 0.0, str(step_dir))

    guard = GUARDRAIL_WRITE if (write and not pure_coordinator) else GUARDRAIL_READONLY
    full_prompt = prompt if pure_coordinator else f"{guard}\n\n{prompt}"
    prompt_file = step_dir / "prompt.txt"
    prompt_file.write_text(full_prompt, encoding="utf-8")

    cmd = [grok, "--prompt-file", str(prompt_file), "--cwd", str(cwd), "--no-subagents"]
    if model:
        cmd.extend(["--model", model])
    if pure_coordinator:
        cmd.extend([
            "--disable-web-search",
            "--permission-mode", "auto",
            "--disallowed-tools", "Write,Edit,MultiEdit,NotebookEdit",
        ])
    elif write:
        cmd.extend(["--permission-mode", "acceptEdits", "--always-approve"])
    else:
        cmd.extend([
            "--permission-mode", "auto",
            "--disallowed-tools", "Write,Edit,MultiEdit,NotebookEdit",
        ])

    stdout_path = step_dir / "stdout.log"
    stderr_path = step_dir / "stderr.log"
    result_path = step_dir / "result.txt"

    try:
        with stdout_path.open("w", encoding="utf-8") as out_f, stderr_path.open("w", encoding="utf-8") as err_f:
            proc = subprocess.run(cmd, cwd=str(cwd), stdout=out_f, stderr=err_f, text=True, timeout=timeout)
        raw_out = stdout_path.read_text(encoding="utf-8", errors="replace")
        raw_err = stderr_path.read_text(encoding="utf-8", errors="replace")
        cleaned = _clean_grok_stdout(raw_out)
        if not cleaned and raw_err:
            # Fallback check if response was emitted elsewhere
            cleaned = _clean_grok_stdout(raw_err) if proc.returncode == 0 else ""
        result_path.write_text(cleaned, encoding="utf-8")
        elapsed = round(time.monotonic() - t0, 2)
        ok = proc.returncode == 0 and bool(cleaned)
        meta = {"cmd": cmd, "exit_code": proc.returncode, "elapsed_sec": elapsed, "write": write}
        (step_dir / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        return AgentResult("grok", ok, proc.returncode, cleaned, raw_err.strip(), elapsed, str(step_dir), meta)
    except subprocess.TimeoutExpired:
        elapsed = round(time.monotonic() - t0, 2)
        meta = {"cmd": cmd, "exit_code": 124, "elapsed_sec": elapsed, "write": write, "timeout": True}
        (step_dir / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        return AgentResult("grok", False, 124, "", f"Grok 执行超时 ({timeout}s)", elapsed, str(step_dir), meta)


def run_codex(
    prompt: str,
    cwd: Path,
    step_dir: Path,
    write: bool = False,
    timeout: int = 360,
    model: str | None = None,
) -> AgentResult:
    t0 = time.monotonic()
    step_dir.mkdir(parents=True, exist_ok=True)
    codex = resolve_codex_bin()
    if not codex:
        return AgentResult("codex", False, 127, "", "未找到 codex CLI", 0.0, str(step_dir))

    auth = subprocess.run([codex, "login", "status"], capture_output=True, text=True, timeout=15)
    if auth.returncode != 0 or "ChatGPT" not in (auth.stdout + auth.stderr):
        return AgentResult(
            "codex", False, 126, "",
            "Codex 未通过 ChatGPT 订阅登录，本启动器拒绝使用付费 API Key。",
            round(time.monotonic() - t0, 2), str(step_dir),
        )

    guard = GUARDRAIL_WRITE if write else GUARDRAIL_READONLY
    full_prompt = f"{guard}\n\n{prompt}"
    (step_dir / "prompt.txt").write_text(full_prompt, encoding="utf-8")
    result_path = step_dir / "result.txt"
    events_path = step_dir / "events.jsonl"
    stderr_path = step_dir / "stderr.log"

    cmd = [
        codex, "exec",
        "--ignore-user-config",
        "--skip-git-repo-check",
        "-s", "workspace-write" if write else "read-only",
        "-C", str(cwd),
        "--json",
        "-o", str(result_path),
    ]
    if model:
        cmd.extend(["-m", model])
    cmd.append("-")

    try:
        with events_path.open("w", encoding="utf-8") as out_f, stderr_path.open("w", encoding="utf-8") as err_f:
            proc = subprocess.run(cmd, input=full_prompt, cwd=str(cwd), stdout=out_f, stderr=err_f, text=True, timeout=timeout)
        output = result_path.read_text(encoding="utf-8", errors="replace").strip() if result_path.exists() else ""
        err_txt = stderr_path.read_text(encoding="utf-8", errors="replace").strip()
        elapsed = round(time.monotonic() - t0, 2)
        ok = proc.returncode == 0 and bool(output)
        meta = {"cmd": cmd, "exit_code": proc.returncode, "elapsed_sec": elapsed, "write": write}
        (step_dir / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        return AgentResult("codex", ok, proc.returncode, output, err_txt, elapsed, str(step_dir), meta)
    except subprocess.TimeoutExpired:
        elapsed = round(time.monotonic() - t0, 2)
        meta = {"cmd": cmd, "exit_code": 124, "elapsed_sec": elapsed, "write": write, "timeout": True}
        (step_dir / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        return AgentResult("codex", False, 124, "", f"Codex 执行超时 ({timeout}s)", elapsed, str(step_dir), meta)


def run_agy(
    prompt: str,
    cwd: Path,
    step_dir: Path,
    write: bool = False,
    timeout: int = 360,
    model: str | None = None,
) -> AgentResult:
    t0 = time.monotonic()
    step_dir.mkdir(parents=True, exist_ok=True)
    agy = resolve_agy_bin()
    if not agy:
        return AgentResult("agy", False, 127, "", "未找到 agy CLI", 0.0, str(step_dir))

    env, proxy = build_agy_env()
    chosen_model = model or env.get("BOTTEAM_AGY_MODEL", "claude-sonnet-5-5-low")
    guard = GUARDRAIL_WRITE if write else GUARDRAIL_READONLY
    full_prompt = f"{guard}\n\n{prompt}"
    (step_dir / "prompt.txt").write_text(full_prompt, encoding="utf-8")

    cmd = [
        agy,
        "--model", chosen_model,
        "--add-dir", str(cwd),
        "--dangerously-skip-permissions",
    ]
    if write:
        cmd.extend(["--mode", "accept-edits"])
    else:
        cmd.extend(["--mode", "auto", "--sandbox"])
    cmd.extend(["-p", full_prompt])

    stdout_path = step_dir / "stdout.log"
    stderr_path = step_dir / "stderr.log"
    result_path = step_dir / "result.txt"

    try:
        with stdout_path.open("w", encoding="utf-8") as out_f, stderr_path.open("w", encoding="utf-8") as err_f:
            proc = subprocess.run(cmd, cwd=str(cwd), env=env, stdout=out_f, stderr=err_f, text=True, timeout=timeout)
        output = stdout_path.read_text(encoding="utf-8", errors="replace").strip()
        err_txt = stderr_path.read_text(encoding="utf-8", errors="replace").strip()
        result_path.write_text(output, encoding="utf-8")
        elapsed = round(time.monotonic() - t0, 2)
        ok = proc.returncode == 0 and bool(output)
        meta = {
            "cmd": cmd[:-1] + ["<prompt>"],
            "model": chosen_model,
            "proxy": proxy,
            "exit_code": proc.returncode,
            "elapsed_sec": elapsed,
            "write": write,
        }
        (step_dir / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        return AgentResult("agy", ok, proc.returncode, output, err_txt, elapsed, str(step_dir), meta)
    except subprocess.TimeoutExpired:
        elapsed = round(time.monotonic() - t0, 2)
        meta = {"cmd": cmd[:-1] + ["<prompt>"], "exit_code": 124, "elapsed_sec": elapsed, "write": write, "timeout": True}
        (step_dir / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        return AgentResult("agy", False, 124, "", f"AGY 执行超时 ({timeout}s)", elapsed, str(step_dir), meta)


def run_muse(
    prompt: str,
    cwd: Path,
    step_dir: Path,
    write: bool = False,
    timeout: int = 150,
    new_chat: bool = False,
) -> AgentResult:
    t0 = time.monotonic()
    step_dir.mkdir(parents=True, exist_ok=True)
    compiled, msg = ensure_muse_ax_compiled()
    if not compiled:
        return AgentResult("muse", False, 127, "", msg, 0.0, str(step_dir))

    # Muse runs as desktop GUI assistant; supply compact workspace header and read-only note
    full_prompt = (
        f"[BotTeam 工作总群任务 | 工作目录: {cwd.name}]\n"
        f"{GUARDRAIL_READONLY}\n\n"
        f"{prompt.strip()}"
    )
    prompt_file = step_dir / "prompt.txt"
    prompt_file.write_text(full_prompt, encoding="utf-8")
    stdout_path = step_dir / "stdout.log"
    stderr_path = step_dir / "stderr.log"
    result_path = step_dir / "result.txt"

    cmd = [
        str(MUSE_AX_BIN), "send",
        "--prompt-file", str(prompt_file),
        "--timeout", str(max(15, int(timeout - 5))),
    ]
    if new_chat:
        cmd.append("--new-chat")

    with MUSE_LOCK:
        try:
            with stdout_path.open("w", encoding="utf-8") as out_f, stderr_path.open("w", encoding="utf-8") as err_f:
                proc = subprocess.run(cmd, cwd=str(cwd), stdout=out_f, stderr=err_f, text=True, timeout=timeout + 10)
            raw_out = stdout_path.read_text(encoding="utf-8", errors="replace").strip()
            raw_err = stderr_path.read_text(encoding="utf-8", errors="replace").strip()
            payload: dict[str, Any] = {}
            try:
                payload = json.loads(raw_out) if raw_out else {}
            except json.JSONDecodeError:
                payload = {"ok": False, "reply": raw_out, "error": raw_err or "解析 muse-ax JSON 失败"}

            reply = str(payload.get("reply") or "").strip()
            err_msg = str(payload.get("error") or raw_err or "").strip()
            ok = bool(payload.get("ok")) and bool(reply)
            if ok:
                result_path.write_text(reply, encoding="utf-8")
            elapsed = round(time.monotonic() - t0, 2)
            meta = {
                "cmd": cmd,
                "exit_code": proc.returncode,
                "elapsed_sec": elapsed,
                "method": payload.get("method"),
                "pid": payload.get("pid"),
            }
            (step_dir / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
            return AgentResult("muse", ok, proc.returncode, reply, err_msg, elapsed, str(step_dir), meta)
        except subprocess.TimeoutExpired:
            elapsed = round(time.monotonic() - t0, 2)
            meta = {"cmd": cmd, "exit_code": 124, "elapsed_sec": elapsed, "timeout": True}
            (step_dir / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
            return AgentResult("muse", False, 124, "", f"Muse AX 执行超时 ({timeout}s)", elapsed, str(step_dir), meta)


def run_agent(
    agent: str,
    prompt: str,
    cwd: Path,
    step_dir: Path,
    write: bool = False,
    timeout: int = 360,
    model: str | None = None,
    muse_new_chat: bool = False,
) -> AgentResult:
    name = agent.lower().strip()
    if name == "grok":
        return run_grok(prompt, cwd, step_dir, write=write, timeout=timeout, model=model)
    if name == "codex":
        return run_codex(prompt, cwd, step_dir, write=write, timeout=timeout, model=model)
    if name == "agy":
        return run_agy(prompt, cwd, step_dir, write=write, timeout=timeout, model=model)
    if name == "muse":
        return run_muse(prompt, cwd, step_dir, write=False, timeout=min(timeout, 180), new_chat=muse_new_chat)
    raise ValueError(f"不支持的智能体名称: {agent}（可选: grok, agy, codex, muse）")
