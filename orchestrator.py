#!/usr/bin/env python3
"""Grok-coordinated multi-agent pipeline modeled after Grok Bot '工作总群'."""
from __future__ import annotations

import concurrent.futures
import datetime
import json
import os
from pathlib import Path
import re
import threading
from typing import Any
import uuid

from adapters import AgentResult, ROOT, run_agent, run_grok

ALL_WORKERS = ("agy", "codex", "muse")
ALL_AGENTS = ("grok", "agy", "codex", "muse")

AGENT_PROFILES = {
    "grok": "工作总群总管（Coordinator）：负责任务拆解、按专长派单、跨成员上下文传递、产物核验与最终回执汇总。",
    "agy": "Antigravity CLI（本机已访问工作目录）：擅长复杂推理、长文档/规范/合同逻辑核查、架构审查与独立交叉复核。",
    "codex": "OpenAI Codex CLI（ChatGPT 订阅本地执行）：擅长编写与运行脚本、工程算量/表格数据核对、代码修改与自动化测试。",
    "muse": "Meta Muse 桌面端（通过 macOS 辅助功能 AX 桥接，无直接文件系统工具）：擅长独立视角盲审、方案建议、结构化梳理与文案打磨（派给 muse 的指令须自带所需背景摘要）。",
}


class GroupBoard:
    """Append-only shared message board mirroring Grok Bot group chat."""

    def __init__(self, run_dir: Path) -> None:
        self.run_dir = run_dir
        self.jsonl_path = run_dir / "board.jsonl"
        self.md_path = run_dir / "board.md"
        self._lock = threading.Lock()
        self._messages: list[dict[str, Any]] = []
        self.md_path.write_text("# 工作总群 · 协同消息板\n\n", encoding="utf-8")

    def post(self, sender: str, role: str, content: str, phase: str = "", ok: bool = True) -> None:
        now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        entry = {
            "timestamp": now,
            "sender": sender,
            "role": role,
            "phase": phase,
            "ok": ok,
            "content": content.strip(),
        }
        with self._lock:
            self._messages.append(entry)
            with self.jsonl_path.open("a", encoding="utf-8") as jf:
                jf.write(json.dumps(entry, ensure_ascii=False) + "\n")
            badge = "" if ok else " ⚠️ [执行异常/受阻]"
            phase_tag = f" `{phase}`" if phase else ""
            block = (
                f"## [{now}] {sender}（{role}）{phase_tag}{badge}\n\n"
                f"{content.strip()}\n\n---\n\n"
            )
            with self.md_path.open("a", encoding="utf-8") as mf:
                mf.write(block)

    def render_context(self, max_chars_per_msg: int = 4000) -> str:
        with self._lock:
            parts = []
            for m in self._messages:
                body = m["content"]
                if len(body) > max_chars_per_msg:
                    body = body[:max_chars_per_msg] + "\n...[已截断，完整输出见对应 step 目录 result.txt]..."
                status_note = "" if m["ok"] else " [状态: 失败/未就绪]"
                parts.append(f"【{m['sender']} | {m['role']}{status_note}】:\n{body}")
            return "\n\n".join(parts)


def create_run_dir(runs_root: Path | None = None, prefix: str = "") -> tuple[str, Path]:
    base = runs_root or (ROOT / "runs")
    tag = f"{prefix}-" if prefix else ""
    run_id = datetime.datetime.now().strftime("%Y%m%d-%H%M%S-") + tag + uuid.uuid4().hex[:8]
    folder = base / run_id
    folder.mkdir(parents=True, exist_ok=True)
    os.chmod(folder, 0o700)
    (folder / "steps").mkdir(exist_ok=True)
    return run_id, folder


def workspace_snapshot(cwd: Path, limit: int = 40) -> str:
    try:
        entries = sorted(cwd.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
        items = []
        for p in entries[:limit]:
            if p.name == ".DS_Store":
                continue
            suffix = "/" if p.is_dir() else f" ({p.stat().st_size} B)"
            items.append(f"- {p.name}{suffix}")
        extra = f"\n- ...（其余 {len(entries) - limit} 项略）" if len(entries) > limit else ""
        return "\n".join(items) + extra if items else "（空目录）"
    except OSError as exc:
        return f"（读取目录概览失败: {exc}）"


def extract_json_object(text: str) -> dict[str, Any] | None:
    # Try fenced ```json ... ``` first
    fenced = re.findall(r"```(?:json)?\s*(\{.*?\})\s*```", text, flags=re.DOTALL)
    candidates = list(fenced)
    # Also try outermost { ... }
    first = text.find("{")
    last = text.rfind("}")
    if first != -1 and last > first:
        candidates.append(text[first : last + 1])
    for cand in candidates:
        try:
            obj = json.loads(cand)
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            continue
    return None


def _write_status(folder: Path, state: dict[str, Any]) -> None:
    (folder / "status.json").write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def execute_single(
    agent: str,
    task: str,
    cwd: Path,
    write: bool = False,
    timeout: int = 360,
    runs_root: Path | None = None,
    model: str | None = None,
    muse_new_chat: bool = False,
) -> tuple[Path, AgentResult]:
    run_id, folder = create_run_dir(runs_root, prefix=agent)
    (folder / "task.txt").write_text(task, encoding="utf-8")
    board = GroupBoard(folder)
    board.post("You", "用户", task, phase="task")

    state: dict[str, Any] = {
        "id": run_id,
        "mode": "exec",
        "agent": agent,
        "cwd": str(cwd),
        "write": write,
        "status": "running",
    }
    _write_status(folder, state)

    step_dir = folder / "steps" / f"01-{agent}"
    res = run_agent(agent, task, cwd, step_dir, write=write, timeout=timeout, model=model, muse_new_chat=muse_new_chat)
    board.post(
        agent,
        AGENT_PROFILES.get(agent, agent).split("：")[0],
        res.output if res.ok else f"执行失败 (exit={res.exit_code}): {res.error or res.output}",
        phase="exec",
        ok=res.ok,
    )

    if res.ok:
        (folder / "result.txt").write_text(res.output, encoding="utf-8")
        state.update(status="completed", exit_code=res.exit_code, elapsed_sec=res.elapsed_sec)
    else:
        state.update(status="failed", exit_code=res.exit_code, error=res.error, elapsed_sec=res.elapsed_sec)
    _write_status(folder, state)
    return folder, res


def execute_broadcast(
    agents: list[str],
    task: str,
    cwd: Path,
    write: bool = False,
    summarize: bool = True,
    timeout: int = 360,
    runs_root: Path | None = None,
    muse_new_chat: bool = False,
) -> tuple[Path, dict[str, AgentResult], str]:
    run_id, folder = create_run_dir(runs_root, prefix="broadcast")
    (folder / "task.txt").write_text(task, encoding="utf-8")
    board = GroupBoard(folder)
    board.post("You", "用户（工作总群广播）", task, phase="broadcast")

    state: dict[str, Any] = {
        "id": run_id,
        "mode": "broadcast",
        "coordinator": "grok" if summarize else None,
        "agents": agents,
        "cwd": str(cwd),
        "write": write,
        "status": "running",
        "steps": {},
    }
    _write_status(folder, state)

    results: dict[str, AgentResult] = {}

    def _worker(idx_agent: tuple[int, str]) -> tuple[str, AgentResult]:
        idx, ag = idx_agent
        sdir = folder / "steps" / f"{idx:02d}-{ag}"
        # In broadcast mode, never let multiple agents concurrently mutate the same workspace unless single-agent
        ag_write = write and (len(agents) == 1)
        r = run_agent(ag, task, cwd, sdir, write=ag_write, timeout=timeout, muse_new_chat=muse_new_chat)
        return ag, r

    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, len(agents))) as pool:
        futs = [pool.submit(_worker, (i + 1, a)) for i, a in enumerate(agents)]
        for fut in concurrent.futures.as_completed(futs):
            ag, r = fut.result()
            results[ag] = r

    # Post in requested agent order for clean board transcript
    for ag in agents:
        r = results[ag]
        board.post(
            ag,
            AGENT_PROFILES.get(ag, ag).split("：")[0],
            r.output if r.ok else f"未完成 (exit={r.exit_code}): {r.error or r.output}",
            phase="member_reply",
            ok=r.ok,
        )
        state["steps"][ag] = {
            "ok": r.ok,
            "exit_code": r.exit_code,
            "elapsed_sec": r.elapsed_sec,
            "error": r.error or None,
            "step_dir": r.step_dir,
        }

    final_text = ""
    if summarize:
        sum_dir = folder / "steps" / f"{len(agents) + 1:02d}-grok-summary"
        summary_prompt = (
            "你是「工作总群」总管（Grok）。刚刚用户在群内向多位成员发起了广播任务，以下是群消息板的实际回执记录。\n"
            "请严格基于各成员的实际回复（不得虚构未收到的回复，若有成员失败或受阻须如实写明原因）进行汇总对比，"
            "并在结尾按「已验证 / 待核实 / 缺少的来源或权限」三项给出清晰结论。\n\n"
            f"=== 群消息板实录 ===\n{board.render_context()}"
        )
        sum_res = run_grok(summary_prompt, cwd, sum_dir, write=False, timeout=timeout, pure_coordinator=True)
        state["steps"]["grok_summary"] = {
            "ok": sum_res.ok,
            "exit_code": sum_res.exit_code,
            "elapsed_sec": sum_res.elapsed_sec,
            "step_dir": sum_res.step_dir,
        }
        if sum_res.ok:
            board.post("总管 (grok)", "工作总群总管", sum_res.output, phase="summary", ok=True)
            final_text = sum_res.output

    if not final_text:
        blocks = []
        for ag in agents:
            r = results[ag]
            head = f"### {ag} ({'OK' if r.ok else 'FAILED'})"
            blocks.append(f"{head}\n{r.output if r.ok else r.error}")
        final_text = "\n\n".join(blocks)

    (folder / "result.txt").write_text(final_text, encoding="utf-8")
    any_ok = any(r.ok for r in results.values())
    state.update(status="completed" if any_ok else "failed")
    _write_status(folder, state)
    return folder, results, final_text


def execute_team(
    task: str,
    cwd: Path,
    members: list[str] | None = None,
    write: bool = False,
    rounds: int = 1,
    timeout: int = 360,
    runs_root: Path | None = None,
    muse_new_chat: bool = False,
) -> tuple[Path, str]:
    active_members = [m for m in (members or list(ALL_WORKERS)) if m in ALL_WORKERS]
    run_id, folder = create_run_dir(runs_root, prefix="team")
    (folder / "task.txt").write_text(task, encoding="utf-8")
    board = GroupBoard(folder)
    board.post("You", "用户", task, phase="user_request")

    state: dict[str, Any] = {
        "id": run_id,
        "mode": "team",
        "coordinator": "grok",
        "members": active_members,
        "cwd": str(cwd),
        "write": write,
        "rounds": rounds,
        "status": "running",
        "steps": [],
    }
    _write_status(folder, state)

    step_counter = 0

    def next_step_dir(label: str) -> Path:
        nonlocal step_counter
        step_counter += 1
        return folder / "steps" / f"{step_counter:02d}-{label}"

    # Phase 1: Grok Coordinator Dispatch Plan
    member_desc = "\n".join(f"- `{m}`: {AGENT_PROFILES[m]}" for m in active_members)
    snap = workspace_snapshot(cwd)
    mode_str = "工作区可写（--write 已开启，同一阶段最多只允许指派 1 个智能体执行写操作）" if write else "严格只读（默认 --write 未开启，所有成员只能读取和核查，不得修改文件）"

    dispatch_prompt = f"""你是这台 Mac 本地「工作总群」的总管（Grok），延续 Grok Bot 工作总群管理规范：
1. 只使用本机已有订阅工具协同完成用户任务，不虚构通信结果，不越权修改原件。
2. 当前工作目录 (`cwd`): `{cwd}`
   目录顶层概览：
{snap}
3. 当前权限模式：{mode_str}
4. 本群当前可调度的专业成员：
{member_desc}

请先阅读下面的用户任务，制定清晰的分工派单计划，并**仅输出一个合法的 JSON 对象**（不要加多余解释，放在 ```json 代码块中即可），格式严格如下：
```json
{{
  "announcement": "总管发在工作总群的简短派单说明（向用户与群成员交代分工）",
  "stages": [
    {{
      "stage_name": "阶段名称，如 并行初查 / 脚本执行 / 交叉复核",
      "parallel": true,
      "tasks": [
        {{
          "agent": "只能填 {', '.join(active_members)} 之一",
          "duty": "该成员在本任务中的职责简称",
          "allow_write": false,
          "instruction": "发给该成员的具体执行指令。注意：只传必要上下文；如果派给 muse，因为 muse 是桌面窗口无直接读盘工具，必须在 instruction 中把需要它审视的要点或文本一并写清楚！"
        }}
      ]
    }}
  ]
}}
```
派单原则：
- 若用户点名了特定成员（如提到了 agy、codex、muse 或“所有成员”），必须按要求调度对应成员；
- 若任务适合多视角协同（如代码/方案/算量/文档核查），优先利用多阶段或并行交叉复核（例如 Stage 1 让 `codex` 与 `agy` 并行核查或一写一审，同时或 Stage 2 让 `muse` 提供独立视角建议）；
- 若开启了 `--write`，同一并行 stage 中最多只能有一个任务的 `"allow_write": true`；若未开启 `--write`，所有 `"allow_write"` 必须为 `false`。

=== 用户任务 ===
{task}
"""

    disp_dir = next_step_dir("grok-dispatch")
    disp_res = run_grok(dispatch_prompt, cwd, disp_dir, write=False, timeout=timeout, pure_coordinator=True)
    state["steps"].append({
        "phase": "dispatch",
        "agent": "grok",
        "ok": disp_res.ok,
        "exit_code": disp_res.exit_code,
        "elapsed_sec": disp_res.elapsed_sec,
        "step_dir": disp_res.step_dir,
    })
    _write_status(folder, state)

    if not disp_res.ok:
        err = f"总管 (grok) 派单阶段执行失败: {disp_res.error or disp_res.output}"
        board.post("总管 (grok)", "工作总群总管", err, phase="dispatch", ok=False)
        state.update(status="failed", error=err)
        _write_status(folder, state)
        raise RuntimeError(err)

    plan = extract_json_object(disp_res.output)
    if not plan or not isinstance(plan.get("stages"), list) or not plan["stages"]:
        # Fallback: fan out to all active_members in parallel so task still progresses
        plan = {
            "announcement": "总管（自动兜底派单）：将任务分发给群内可用成员并行核查后由总管汇总。",
            "stages": [
                {
                    "stage_name": "群成员并行处理",
                    "parallel": True,
                    "tasks": [
                        {"agent": m, "duty": "协同执行", "allow_write": False, "instruction": task}
                        for m in active_members
                    ],
                }
            ],
        }

    announcement = str(plan.get("announcement") or "已按职责完成工作总群派单。").strip()
    board.post("总管 (grok)", "工作总群总管", announcement, phase="dispatch", ok=True)
    (folder / "dispatch_plan.json").write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")

    def _run_stages(stages: list[dict[str, Any]], round_idx: int) -> None:
        for s_idx, stage in enumerate(stages, start=1):
            raw_tasks = stage.get("tasks") or []
            valid_tasks = [t for t in raw_tasks if isinstance(t, dict) and str(t.get("agent", "")).lower() in active_members]
            if not valid_tasks:
                continue
            is_parallel = bool(stage.get("parallel", True)) and len(valid_tasks) > 1
            prior_board = board.render_context(max_chars_per_msg=3000)

            # Enforce at most one writer in parallel stage
            writer_assigned = False
            prepared: list[tuple[Path, str, str, str, bool]] = []
            for t in valid_tasks:
                ag = str(t["agent"]).lower().strip()
                duty = str(t.get("duty") or "专业成员").strip()
                instr = str(t.get("instruction") or task).strip()
                want_write = bool(t.get("allow_write", False)) and write and ag != "muse"
                if is_parallel and want_write:
                    if writer_assigned:
                        want_write = False
                    else:
                        writer_assigned = True

                member_prompt = (
                    f"你是「工作总群」成员 `{ag}`（本轮职责：{duty}）。总管（Grok）向你派发了以下子任务：\n\n"
                    f"=== 你的具体任务 ===\n{instr}\n\n"
                    f"=== 群消息板前序上下文（供参考） ===\n{prior_board}\n\n"
                    "请直接执行并在回复中给出清晰结论、实际依据/文件路径及未尽事项。"
                )
                sdir = next_step_dir(f"r{round_idx}s{s_idx}-{ag}")
                prepared.append((sdir, ag, duty, member_prompt, want_write))

            if is_parallel:
                res_map: dict[int, AgentResult] = {}
                with concurrent.futures.ThreadPoolExecutor(max_workers=len(prepared)) as pool:
                    fut_to_idx = {
                        pool.submit(
                            run_agent, ag, mp, cwd, sdir,
                            write=wflag, timeout=timeout, muse_new_chat=muse_new_chat
                        ): i
                        for i, (sdir, ag, _, mp, wflag) in enumerate(prepared)
                    }
                    for fut in concurrent.futures.as_completed(fut_to_idx):
                        i = fut_to_idx[fut]
                        res_map[i] = fut.result()

                for i, (sdir, ag, duty, _, wflag) in enumerate(prepared):
                    r = res_map[i]
                    board.post(
                        ag, duty,
                        r.output if r.ok else f"执行未完成 (exit={r.exit_code}): {r.error or r.output}",
                        phase=f"round{round_idx}_stage{s_idx}",
                        ok=r.ok,
                    )
                    state["steps"].append({
                        "phase": f"round{round_idx}_stage{s_idx}",
                        "agent": ag,
                        "duty": duty,
                        "write": wflag,
                        "ok": r.ok,
                        "exit_code": r.exit_code,
                        "elapsed_sec": r.elapsed_sec,
                        "error": r.error or None,
                        "step_dir": r.step_dir,
                    })
                    _write_status(folder, state)
            else:
                for sdir, ag, duty, _, wflag in prepared:
                    # Refresh board context before each sequential task so downstream sees upstream output!
                    fresh_board = board.render_context(max_chars_per_msg=3500)
                    instr_only = next(
                        str(t.get("instruction") or task).strip()
                        for t in valid_tasks
                        if str(t["agent"]).lower().strip() == ag
                    )
                    seq_prompt = (
                        f"你是「工作总群」成员 `{ag}`（本轮职责：{duty}）。总管（Grok）向你派发了以下子任务：\n\n"
                        f"=== 你的具体任务 ===\n{instr_only}\n\n"
                        f"=== 群消息板最新上下文（含前序成员产出） ===\n{fresh_board}\n\n"
                        "请直接执行并在回复中给出清晰结论、实际依据/文件路径及未尽事项。"
                    )
                    r = run_agent(ag, seq_prompt, cwd, sdir, write=wflag, timeout=timeout, muse_new_chat=muse_new_chat)
                    board.post(
                        ag, duty,
                        r.output if r.ok else f"执行未完成 (exit={r.exit_code}): {r.error or r.output}",
                        phase=f"round{round_idx}_stage{s_idx}",
                        ok=r.ok,
                    )
                    state["steps"].append({
                        "phase": f"round{round_idx}_stage{s_idx}",
                        "agent": ag,
                        "duty": duty,
                        "write": wflag,
                        "ok": r.ok,
                        "exit_code": r.exit_code,
                        "elapsed_sec": r.elapsed_sec,
                        "error": r.error or None,
                        "step_dir": r.step_dir,
                    })
                    _write_status(folder, state)

    # Execute Round 1 stages
    _run_stages(plan["stages"], round_idx=1)

    # Optional additional follow-up rounds if --rounds >= 2
    for r_idx in range(2, rounds + 1):
        review_dir = next_step_dir(f"grok-round{r_idx}-check")
        check_prompt = f"""你是「工作总群」总管（Grok）。目前已完成第 {r_idx - 1} 轮群成员协同，请审阅下方群消息板记录：
如果结果已经充分或受限于外部权限无需追问，请返回：
```json
{{"done": true, "reason": "无需追加派单的原因"}}
```
如果发现成员之间结论存在关键矛盾、遗漏或需要另一位成员交叉复核，请返回：
```json
{{
  "done": false,
  "announcement": "总管追加复核说明",
  "stages": [
    {{
      "stage_name": "第{r_idx}轮补充复核",
      "parallel": true,
      "tasks": [
        {{"agent": "成员名", "duty": "复核职责", "allow_write": false, "instruction": "具体追问指令"}}
      ]
    }}
  ]
}}
```

=== 群消息板当前记录 ===
{board.render_context()}
"""
        chk_res = run_grok(check_prompt, cwd, review_dir, write=False, timeout=timeout, pure_coordinator=True)
        chk_plan = extract_json_object(chk_res.output) if chk_res.ok else None
        if not chk_plan or chk_plan.get("done", True) or not chk_plan.get("stages"):
            break
        board.post("总管 (grok)", "工作总群总管", str(chk_plan.get("announcement") or f"发起第 {r_idx} 轮交叉复核"), phase=f"round{r_idx}_dispatch")
        _run_stages(chk_plan["stages"], round_idx=r_idx)

    # Final Phase: Grok Coordinator Verification & Synthesis
    final_dir = next_step_dir("grok-final-summary")
    final_prompt = f"""你是这台 Mac 本地「工作总群」的总管（Grok）。请审阅下方完整的群消息板回执，必要时使用只读工具核验工作目录 `{cwd}` 中实际生成或引用的文件是否存在，然后向用户出具正式的总管汇总报告。

汇总规范（严格延续总管配置）：
1. 如实汇总每位实际参与成员（如 `agy`、`codex`、`muse`）的回执重点与异同；若有成员因权限（例如 macOS 辅助功能未授权）未能返回结果，必须如实写明，严禁口头扮演或伪造该成员的回复。
2. 进程退出只代表命令结束，若任务涉及文件产物，请核实文件路径与内容后再确认。
3. 报告末尾必须单列三项核验清单：
   - **已验证**：（列出实际收到回执或已核验本地文件的事项）
   - **待核实**：（列出存在分歧或需人工业务把关的事项）
   - **缺少的来源或权限**：（列出缺失的资料、登录态或系统权限；若无则写“无”）

=== 工作总群完整消息板 ===
{board.render_context(max_chars_per_msg=5000)}
"""
    # Allow read-only filesystem inspection for Grok during final verification!
    final_res = run_grok(final_prompt, cwd, final_dir, write=False, timeout=timeout, pure_coordinator=False)
    state["steps"].append({
        "phase": "final_summary",
        "agent": "grok",
        "ok": final_res.ok,
        "exit_code": final_res.exit_code,
        "elapsed_sec": final_res.elapsed_sec,
        "step_dir": final_res.step_dir,
    })

    if not final_res.ok:
        err = f"总管 (grok) 最终汇总失败: {final_res.error or final_res.output}"
        board.post("总管 (grok)", "工作总群总管", err, phase="final_summary", ok=False)
        state.update(status="failed", error=err)
        _write_status(folder, state)
        raise RuntimeError(err)

    board.post("总管 (grok)", "工作总群总管", final_res.output, phase="final_summary", ok=True)
    (folder / "result.txt").write_text(final_res.output, encoding="utf-8")
    state.update(status="completed", exit_code=0)
    _write_status(folder, state)
    return folder, final_res.output
