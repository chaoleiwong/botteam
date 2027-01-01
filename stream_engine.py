#!/usr/bin/env python3
"""Async real-time streaming engine, serialized room queue, & closed-loop Grok Supervisor."""
from __future__ import annotations

import asyncio
import dataclasses
import json
from pathlib import Path
import re
import time
from typing import Any, Callable

from adapters import (
    GUARDRAIL_DELIVERABLE,
    GUARDRAIL_READONLY,
    GUARDRAIL_WRITE,
    MUSE_AX_BIN,
    VENV_PYTHON,
    build_agy_env,
    ensure_muse_ax_compiled,
    prepend_venv_path,
    resolve_agy_bin,
    resolve_codex_bin,
    resolve_grok_bin,
    room_deliverables_dir,
)
from store import BotProfile, ChatMessage, Room, TeamStore, TrackedTask


@dataclasses.dataclass
class StreamSnapshot:
    stream_id: str
    room_id: str
    bot: BotProfile
    text: str
    thinking: str
    tool_activity: str
    elapsed_sec: float
    done: bool = False
    ok: bool = True
    error: str = ""
    native_session_id: str = ""


@dataclasses.dataclass
class BotTelemetry:
    bot_id: str
    engine: str = ""
    state: str = "idle"  # idle | working | thinking | tool | streaming | error
    detail: str = "就绪"
    room_id: str = ""
    pid: int = 0
    started_at: float = 0.0
    last_event_at: float = 0.0
    current_tool: str = ""
    calls_ok: int = 0
    calls_err: int = 0
    total_sec: float = 0.0
    last_error: str = ""
    recent_events: list[str] = dataclasses.field(default_factory=list)


OnBotState = Callable[[str, str, str], None]  # (bot_id, state_kind, detail)
OnStreamUpdate = Callable[[StreamSnapshot], None]
OnMessageSaved = Callable[[ChatMessage], None]
OnTaskUpdated = Callable[[str, TrackedTask | None], None]  # (room_id, task)

DELIVERABLE_KEYWORDS = (
    "excel", "xlsx", "csv", "markdown", ".md", "pdf", "json",
    "deliverables", "清单", "生成", "导出", "交付", "报告", "路线图",
    "方案", "汇总", "写入", "落盘", "保存到", "输出到", "另存为",
    "save to", "write to", "export", "report", "deliverable",
)
WRITE_FAILURE_SIGNALS = (
    "写入审批请求失败", "尚未落盘", "未能落盘", "无法写入", "拒绝写入",
    "read-only file system", "permission denied", "approval failed",
)
COLLAB_KEYWORDS = ("协同", "分工", "大家", "全员", "所有人", "各智能体", "多智能体", "交叉复核", "共同", "一起", "分别")
TEAM_CTL_RE = re.compile(r"<team_ctl>\s*(\{.*?\})\s*</team_ctl>", flags=re.DOTALL)


def compute_dispatch_allowlist(
    user_text: str,
    members: dict[str, BotProfile],
    coord_id: str,
    active_task: TrackedTask | None = None,
) -> tuple[list[str], bool]:
    """Determine which worker IDs are allowed to be dispatched for this user message.

    Returns (allowed_worker_ids, force_direct_answer):
    - If user explicitly named ONLY grok / 'grok bot' / '总管' (and no other worker / collab keyword):
      -> ([], True): Grok answers directly in 1 turn, ZERO dispatches allowed!
    - If user named specific workers (by @id, plain id, or display name, e.g. '让agy复核，codex审查'):
      -> (named_workers, False): ONLY those exact workers may be dispatched!
    - If user asked a follow-up on an active in_progress task (like '继续', '现在就安排') without naming new bots:
      -> ([owners of unfinished steps in active_task], False)
    - Otherwise (general open request):
      - If no collaboration keywords are present, Grok may still answer directly (`dispatches: []`),
        and `muse` (GUI desktop app) is NEVER auto-included unless explicitly named by user!
    """
    low = user_text.lower()
    # Mask out "grok bot" / "grokbot" first so "bot" doesn't interfere, while noting grok was referenced
    mentions_coord = False
    coord_tokens = [f"@{coord_id}", coord_id, "总管"]
    if coord_id == "grok":
        coord_tokens.extend(["grok bot", "grokbot"])
    if any(k in low for k in coord_tokens):
        mentions_coord = True

    cleaned_for_workers = re.sub(r"grok\s*bot", " ", low)
    named_workers: list[str] = []
    if re.search(r"@(?:all|全体|所有人)", low) or any(k in low for k in ("全员", "所有智能体", "四个智能体")):
        named_workers = [bid for bid in members if bid != coord_id]
        return named_workers, False

    for bid, bp in members.items():
        if bid == coord_id:
            continue
        bname_low = bp.name.lower()
        # Match ASCII bot_id on word boundary or @bot_id, or Chinese display name substring
        id_hit = bool(re.search(rf"(?:@|(?<![a-z0-9_])){re.escape(bid)}(?![a-z0-9_])", cleaned_for_workers))
        name_hit = bool(bname_low and len(bname_low) >= 2 and bname_low in cleaned_for_workers)
        if id_hit or name_hit:
            named_workers.append(bid)

    wants_collab = any(k in low for k in COLLAB_KEYWORDS)

    # 1. User explicitly named ONLY specific worker(s) -> lock strictly to those workers!
    if named_workers:
        return named_workers, False

    # 2. User explicitly named ONLY Grok / Grok Bot / 总管 and no collab keyword -> direct answer ONLY!
    if mentions_coord and not wants_collab:
        return [], True

    # 3. Check if continuing an existing unfinished tracked task
    if active_task and active_task.status == "in_progress":
        pending_owners = []
        for s in active_task.steps:
            owner = str(s.get("owner") or "").lower().strip()
            if s.get("status") != "done" and owner in members and owner != coord_id and owner not in pending_owners:
                pending_owners.append(owner)
        if pending_owners and any(k in low for k in ("继续", "安排", "执行", "催", "没完", "未完成", "推进", "补")):
            return pending_owners, False

    # 4. General open prompt: if user didn't ask for multi-agent collab, only permit non-muse CLI workers IF genuinely needed
    if not wants_collab:
        # Short questions / status checks without collab keywords & without deliverable file requests -> direct answer!
        if len(user_text.strip()) <= 60 and not _wants_deliverable_file(user_text):
            return [], True

    # Exclude `muse` (GUI bridge) from uninvited background dispatches unless user explicitly named muse/@all
    eligible = [bid for bid, bp in members.items() if bid != coord_id and bp.engine != "muse"]
    return eligible, False


def extract_mentions(text: str, valid_bots: dict[str, BotProfile], exclude_id: str = "") -> list[str]:
    """Extract @bot_id, @bot_name, or @all/@全体 from message text (ignoring fenced code blocks & <team_ctl>)."""
    stripped = TEAM_CTL_RE.sub("", text)
    stripped = re.sub(r"```.*?```", "", stripped, flags=re.DOTALL)
    if re.search(r"(?:^|[\s，。！？、,:;(\[（])@(?:all|全体|所有人)(?=$|[\s，。！？、,:;)\]）])", stripped, flags=re.IGNORECASE):
        return [bid for bid in valid_bots if bid != exclude_id]

    found: list[str] = []
    for token in re.findall(r"@([A-Za-z0-9_\-\u4e00-\u9fff]+)", stripped):
        low = token.lower()
        for bid, bp in valid_bots.items():
            if bid == exclude_id:
                continue
            if low == bid or low == bp.name.lower():
                if bid not in found:
                    found.append(bid)
    return found


def parse_team_ctl(raw_text: str) -> tuple[str, dict[str, Any] | None]:
    """Separate visible reply text from <team_ctl>{...}</team_ctl> JSON control block."""
    match = None
    for m in TEAM_CTL_RE.finditer(raw_text):
        match = m
    if not match:
        # Also tolerate fenced ```team_ctl ... ``` if model used fences
        fenced = re.search(r"```team_ctl\s*(\{.*?\})\s*```", raw_text, flags=re.DOTALL)
        if not fenced:
            return raw_text.strip(), None
        match = fenced

    json_str = match.group(1).strip()
    visible = (raw_text[: match.start()] + raw_text[match.end() :]).strip()
    try:
        ctl = json.loads(json_str)
        if isinstance(ctl, dict):
            return visible, ctl
    except json.JSONDecodeError:
        # Try extracting outermost braces inside block
        b0, b1 = json_str.find("{"), json_str.rfind("}")
        if b0 != -1 and b1 > b0:
            try:
                ctl = json.loads(json_str[b0 : b1 + 1])
                if isinstance(ctl, dict):
                    return visible, ctl
            except json.JSONDecodeError:
                pass
    return visible or raw_text.strip(), None


def _wants_deliverable_file(text: str) -> bool:
    low = text.lower()
    return any(k in low for k in DELIVERABLE_KEYWORDS)


def _deliverables_listing(deliv_dir: Path) -> str:
    files = sorted([p for p in deliv_dir.iterdir() if p.is_file() and not p.name.startswith(".")], key=lambda p: p.stat().st_mtime, reverse=True)
    if not files:
        return "（当前尚无已落盘交付文件）"
    lines = []
    for p in files[:15]:
        st = p.stat()
        ts = time.strftime("%H:%M:%S", time.localtime(st.st_mtime))
        lines.append(f"- `{p}` ({st.st_size} bytes, 更新于 {ts})")
    return "\n".join(lines)


def _snapshot_deliverables(deliv_dir: Path) -> dict[str, tuple[int, float]]:
    """Capture a lightweight (size, mtime_ns) snapshot of non-hidden files in deliverables dir."""
    if not deliv_dir.is_dir():
        return {}
    snap: dict[str, tuple[int, float]] = {}
    for p in deliv_dir.rglob("*"):
        if p.is_file() and not any(part.startswith(".") for part in p.relative_to(deliv_dir).parts):
            try:
                st = p.stat()
                snap[str(p.relative_to(deliv_dir))] = (st.st_size, float(st.st_mtime_ns))
            except OSError:
                continue
    return snap


def _verify_deliverables_evidence(
    deliv_dir: Path,
    before: dict[str, tuple[int, float]],
    reply_text: str,
) -> tuple[bool, list[str], str]:
    """Evidence Gate: verify that non-empty deliverable artifacts were actually created or updated."""
    after = _snapshot_deliverables(deliv_dir)
    changed: list[str] = []
    for rel, (size, mtime_ns) in sorted(after.items()):
        if size <= 0:
            continue
        prev = before.get(rel)
        if prev is None or prev[0] != size or prev[1] != mtime_ns:
            changed.append(f"{rel} ({size}B)")

    low_reply = (reply_text or "").lower()
    write_failed = any(sig in low_reply for sig in WRITE_FAILURE_SIGNALS)
    if changed and not write_failed:
        return True, changed, "已核验产物: " + ", ".join(changed[:5])
    if changed and write_failed:
        return False, changed, "回复包含写入失败提示，需人工核对产物: " + ", ".join(changed[:5])
    if write_failed:
        return False, [], "成员报告写入或审批失败，未检测到有效落盘产物"
    return False, [], "任务要求产出交付文件，但 deliverables/ 目录未检测到新增或更新的非空文件"


class RoomEngine:
    """Manages serialized per-room execution, live streaming, and multi-round Grok Supervisor control."""

    def __init__(
        self,
        store: TeamStore,
        on_bot_state: OnBotState,
        on_stream_update: OnStreamUpdate,
        on_message_saved: OnMessageSaved,
        on_task_updated: OnTaskUpdated | None = None,
    ) -> None:
        self.store = store
        self._ext_on_bot_state = on_bot_state
        self._ext_on_stream_update = on_stream_update
        self.on_message_saved = on_message_saved
        self.on_task_updated = on_task_updated or (lambda _rid, _t: None)
        self._active_procs: set[asyncio.subprocess.Process] = set()
        self._bot_procs: dict[str, asyncio.subprocess.Process] = {}
        self._telemetry: dict[str, BotTelemetry] = {}
        self._last_user_prompt: dict[str, str] = {}
        self._cancel_flags: dict[str, bool] = {}
        self._room_busy: dict[str, bool] = {}
        self._room_budget_calls: dict[str, int] = {}
        self._pending_inputs: dict[str, list[str]] = {}
        self._muse_async_lock = asyncio.Lock()
        self._stream_seq = 0
        for b in self.store.list_bots():
            self._telemetry[b.bot_id] = BotTelemetry(bot_id=b.bot_id, engine=b.engine)

    def _get_tel(self, bot_id: str, engine: str = "") -> BotTelemetry:
        tel = self._telemetry.get(bot_id)
        if tel is None:
            bp = self.store.get_bot(bot_id)
            tel = BotTelemetry(bot_id=bot_id, engine=engine or (bp.engine if bp else ""))
            self._telemetry[bot_id] = tel
        elif engine and not tel.engine:
            tel.engine = engine
        return tel

    def _log_tel_event(self, tel: BotTelemetry, msg: str) -> None:
        ts = time.strftime("%H:%M:%S")
        entry = f"[{ts}] {msg}"
        if not tel.recent_events or tel.recent_events[-1] != entry:
            tel.recent_events.append(entry)
            if len(tel.recent_events) > 8:
                tel.recent_events = tel.recent_events[-8:]

    def on_bot_state(self, bot_id: str, kind: str, detail: str) -> None:
        tel = self._get_tel(bot_id)
        now = time.monotonic()
        if kind in ("working", "thinking", "tool", "streaming"):
            if tel.state in ("idle", "error") or tel.started_at == 0.0:
                tel.started_at = now
            tel.last_event_at = now
            if kind == "tool":
                tel.current_tool = detail
        elif kind in ("idle", "error"):
            if tel.started_at > 0:
                tel.total_sec += max(0.0, now - tel.started_at)
            tel.started_at = 0.0
            tel.current_tool = ""
            tel.pid = 0
            if kind == "error":
                tel.calls_err += 1
                tel.last_error = detail
            elif tel.state not in ("idle", "error"):
                tel.calls_ok += 1
        tel.state = kind
        tel.detail = detail
        self._log_tel_event(tel, f"{kind}: {detail[:50]}")
        self._ext_on_bot_state(bot_id, kind, detail)

    def on_stream_update(self, snap: StreamSnapshot) -> None:
        tel = self._get_tel(snap.bot.bot_id, snap.bot.engine)
        tel.room_id = snap.room_id
        tel.last_event_at = time.monotonic()
        if snap.tool_activity:
            tel.current_tool = snap.tool_activity
        if snap.done and not snap.ok and snap.error:
            tel.last_error = snap.error[:120]
        self._ext_on_stream_update(snap)

    def get_all_telemetry(self) -> list[dict[str, Any]]:
        now = time.monotonic()
        rows: list[dict[str, Any]] = []
        for b in self.store.list_bots():
            tel = self._get_tel(b.bot_id, b.engine)
            active = tel.state not in ("idle", "error")
            elapsed = (now - tel.started_at) if (active and tel.started_at > 0) else 0.0
            silent = (now - tel.last_event_at) if (active and tel.last_event_at > 0) else 0.0
            stall_level = "ok"
            if active and silent >= 120.0:
                stall_level = "stalled"
            elif active and silent >= 45.0:
                stall_level = "warn"
            total_calls = tel.calls_ok + tel.calls_err
            avg_sec = (tel.total_sec / total_calls) if total_calls > 0 else 0.0
            rows.append(
                {
                    "bot_id": b.bot_id,
                    "name": b.name,
                    "engine": b.engine,
                    "state": tel.state,
                    "detail": tel.detail,
                    "room_id": tel.room_id,
                    "pid": tel.pid,
                    "active": active,
                    "elapsed_sec": elapsed,
                    "silent_sec": silent,
                    "stall_level": stall_level,
                    "current_tool": tel.current_tool,
                    "calls_ok": tel.calls_ok,
                    "calls_err": tel.calls_err,
                    "avg_sec": avg_sec,
                    "last_error": tel.last_error,
                    "recent_events": list(tel.recent_events),
                }
            )
        return rows

    async def stop_bot(self, bot_id: str) -> bool:
        """Precision-kill a single stalled/runaway bot subprocess without stopping the whole room."""
        bid = bot_id.lower().strip().lstrip("@")
        proc = self._bot_procs.get(bid)
        if proc and proc.returncode is None:
            try:
                proc.terminate()
                self._bot_procs.pop(bid, None)
                self.on_bot_state(bid, "error", "已人工单杀中断")
                return True
            except ProcessLookupError:
                pass
        return False

    async def retry_last(self, room_id: str) -> bool:
        last_txt = self._last_user_prompt.get(room_id, "").strip()
        if not last_txt:
            # Fallback to last user message in SQLite
            msgs = [m for m in self.store.get_messages(room_id, limit=30) if m.sender_kind == "user"]
            if msgs:
                last_txt = msgs[-1].content.strip()
        if not last_txt:
            return False
        await self.handle_user_message(room_id, last_txt)
        return True

    def _next_stream_id(self, bot_id: str) -> str:
        self._stream_seq += 1
        return f"s{self._stream_seq}-{bot_id}"

    def is_room_busy(self, room_id: str) -> bool:
        return bool(self._room_busy.get(room_id))

    def get_room_budget_usage(self, room_id: str) -> tuple[int, int]:
        room = self.store.get_room(room_id)
        cap = room.budget_max_calls if room else 8
        return self._room_budget_calls.get(room_id, 0), cap

    async def stop_room(self, room_id: str) -> int:
        self._cancel_flags[room_id] = True
        self._pending_inputs.pop(room_id, None)
        killed = 0
        for proc in list(self._active_procs):
            if proc.returncode is None:
                try:
                    proc.terminate()
                    killed += 1
                except ProcessLookupError:
                    pass
        return killed

    def _select_guardrail(self, room: Room, bot: BotProfile, allow_deliverable_write: bool) -> str:
        deliv_dir = room_deliverables_dir(room.room_id)
        if room.write_enabled and bot.engine != "muse":
            return GUARDRAIL_WRITE.format(deliverables_dir=deliv_dir, venv_python=VENV_PYTHON)
        if allow_deliverable_write and bot.engine != "muse":
            return GUARDRAIL_DELIVERABLE.format(deliverables_dir=deliv_dir, venv_python=VENV_PYTHON)
        return GUARDRAIL_READONLY

    def _build_worker_prompt(
        self,
        room: Room,
        bot: BotProfile,
        native_sid: str,
        last_synced_id: int,
        direct_instruction: str,
        allow_deliverable_write: bool = False,
    ) -> tuple[str, int]:
        msgs = self.store.get_messages(room.room_id, limit=80, after_id=last_synced_id)
        latest_msg_id = msgs[-1].msg_id if msgs else last_synced_id
        deliv_dir = room_deliverables_dir(room.room_id)

        parts: list[str] = [self._select_guardrail(room, bot, allow_deliverable_write)]

        if not native_sid or bot.engine == "muse":
            if bot.system_prompt:
                parts.append(f"【你的身份与执行规范】\n{bot.system_prompt}")
            parts.append(f"【当前所在房间】#{room.name} | 原始工作目录: `{room.cwd}` | 专属交付物输出目录: `{deliv_dir}`")
        elif allow_deliverable_write:
            parts.append(f"【本轮交付物输出授权】你可将新生成的交付文件写入：`{deliv_dir}`（Python 解释器：`{VENV_PYTHON}`，已装 `openpyxl`、`pypdf`）。严禁修改原始资料文件！")

        mem_block = self.store.format_memories_for_prompt(room.room_id)
        if mem_block:
            parts.append(mem_block)

        active_task = self.store.get_latest_task(room.room_id, active_only=False)
        if active_task and active_task.constraints:
            cons_lines = "\n".join(f"- {c}" for c in active_task.constraints[-8:])
            parts.append(f"【用户已确认的全局口径与约束（必须严格遵守）】\n{cons_lines}")

        relevant_msgs = [m for m in msgs if m.sender_kind != "system" and m.sender_id != bot.bot_id]
        if relevant_msgs:
            lines = []
            for m in relevant_msgs[-12:]:
                body = m.content.strip()
                if len(body) > 3500:
                    body = body[:3500] + "\n...[长消息已截断]..."
                tag = "用户" if m.sender_kind == "user" else f"@{m.sender_id} ({m.sender_name})"
                lines.append(f"[{tag}]:\n{body}")
            parts.append("=== 群内最新相关上下文 ===\n" + "\n\n".join(lines))

        if direct_instruction:
            parts.append(f"=== 本轮指派给你的具体任务 ===\n{direct_instruction}")

        return "\n\n".join(parts), latest_msg_id

    def _build_supervisor_prompt(
        self,
        room: Room,
        coord: BotProfile,
        last_synced_id: int,
        trigger_note: str,
        round_idx: int,
        max_rounds: int,
        is_followup_check: bool,
        allowed_worker_ids: list[str] | None = None,
    ) -> tuple[str, int]:
        """Build the continuous closed-loop Supervisor prompt with strict on-demand allowlist."""
        msgs = self.store.get_messages(room.room_id, limit=80, after_id=last_synced_id)
        latest_msg_id = msgs[-1].msg_id if msgs else last_synced_id
        deliv_dir = room_deliverables_dir(room.room_id)
        all_workers = [m for m in self.store.get_room_members(room.room_id) if m.bot_id != coord.bot_id]
        if allowed_worker_ids is not None:
            members = [m for m in all_workers if m.bot_id in allowed_worker_ids]
        else:
            members = all_workers
        roster_desc = "\n".join(f"- `{m.bot_id}` ({m.name}): {m.role_title}" for m in members) or "（本轮无需派单给其他成员，请由你直接处理回答）"
        worker_ids = [m.bot_id for m in members]

        mem_block = self.store.format_memories_for_prompt(room.room_id)
        if mem_block:
            parts.append(mem_block)

        active_task = self.store.get_latest_task(room.room_id, active_only=False)
        if active_task:
            task_snapshot = json.dumps(
                {
                    "task_id": active_task.task_id,
                    "title": active_task.title,
                    "status": active_task.status,
                    "round_num": active_task.round_num,
                    "user_constraints": active_task.constraints,
                    "steps": active_task.steps,
                    "deliverables": active_task.deliverables,
                },
                ensure_ascii=False,
                indent=2,
            )
        else:
            task_snapshot = "（当前尚无进行中的跟踪台账，请根据用户指令建立）"

        delta_lines = []
        for m in [x for x in msgs if x.sender_kind != "system" and x.sender_id != coord.bot_id][-14:]:
            body = m.content.strip()
            if len(body) > 4000:
                body = body[:4000] + "\n...[已截断]..."
            tag = "用户" if m.sender_kind == "user" else f"@{m.sender_id} ({m.sender_name})"
            delta_lines.append(f"[{tag}]:\n{body}")
        delta_block = "\n\n".join(delta_lines) if delta_lines else "（无新增消息）"

        mode_desc = (
            f"工作目录 `{room.cwd}` 可写，且专属交付目录 `{deliv_dir}` 可写"
            if room.write_enabled
            else f"原始工作目录 `{room.cwd}` 严格只读（严禁改原件），但**专属交付物目录 `{deliv_dir}` 始终允许群成员新建输出文件（如 Excel `.xlsx`、`.csv`、`.md`）**！"
        )

        phase_hint = (
            f"当前是闭环跟踪 **第 {round_idx}/{max_rounds} 轮（成员回执核验与续派检查）**。\n"
            "请严格检查：① 各被派单成员是否已真正完成分析（若如 `agy` 只交了方案没做实质核查，必须立刻在 `dispatches` 中续派它直接执行到底，不要停！）；"
            "② 用户要求的交付物（如问题清单 Excel）是否已真实出现在下方「专属交付目录已落盘文件」中（若已出现，请用只读 Python 脚本核验其工作表和行数；若未生成或不合格，立刻在 `dispatches` 中派 `codex` 并设 `\"allow_deliverable_write\": true` 立即生成！）。"
            if is_followup_check
            else f"当前是闭环跟踪 **第 {round_idx}/{max_rounds} 轮（接收用户指令并调度推进）**。\n"
            "若用户提出了新任务、调整了口径或催办未完成项（如要求某成员审查/复核/交付问题清单），请立即在 `<team_ctl>` 的 `dispatches` 中向对应成员下达明确可执行指令！"
        )

        mem_block = self.store.format_memories_for_prompt(room.room_id)
        mem_section = f"\n{mem_block}\n" if mem_block else ""

        supervisor_identity = (
            f"【你就是本群当前唯一总管：@{coord.bot_id}（{coord.name} · 引擎 {coord.engine}）】\n"
            "重要：无论你平时角色是什么，**现在你就是本群总管（Coordinator）**！绝不要说「由总管调度、我不派单」——你本人就是负责统筹、派单与闭环核验的总管！\n"
            "请严格遵守以下按需调度原则：\n"
            f"1. **点谁派谁**：只要用户在消息中明确分配了给其他成员（白名单 `{worker_ids}` 内）的任务，**你必须在末尾 `<team_ctl>` 的 `dispatches` 数组中立刻为每个被点到的白名单成员生成派单对象**，系统才能唤醒他们执行！\n"
            "2. **能自己干且未点名他人时直接答**：若用户只问了你的事且未点名其他成员，自己直接答完并设 `dispatches: []`、`status: completed`。\n"
            f"3. **不乱派、不生造文件**：只允许调度白名单 `{worker_ids}` 中的成员；除非用户明确要求生成文件，严禁擅自要求成员写报告文件。"
        )

        prompt = f"""{supervisor_identity}
{mem_section}
=== 当前环境与权限真相（每次必读） ===
1. 权限状态：{mode_desc}
2. 预装工具：本机 `{VENV_PYTHON}` 已预装 `openpyxl`、`pypdf`，需要生成或核验 `.xlsx` / `.pdf` 时可直接告知成员使用该解释器。
3. 本群当前可调度的成员 ID：{worker_ids}
{roster_desc}
4. 专属交付物目录 `{deliv_dir}` 当前已落盘文件：
{_deliverables_listing(deliv_dir)}

=== 当前任务跟踪看板（SQLite 持久化状态） ===
{task_snapshot}

=== 群内最新对话与成员回执 ===
{delta_block}

=== 本轮总管行动指引 ===
{phase_hint}
{f'最新触发消息：{trigger_note}' if trigger_note else ''}

请在回复正文中先向用户简明汇报当前判断/核验情况或派单安排，然后在回复**最末尾必须输出 `<team_ctl>` JSON 控制块**（系统将自动解析该块来唤醒成员并更新右侧任务看板）：

<team_ctl>
{{
  "task_title": "简短任务名，如 示例项目台账复核与清单交付",
  "status": "in_progress 或 completed 或 waiting_user",
  "constraints": ["把用户确认的关键规则写进这里，如 保持原件只读", "问题清单要求尽量简单"],
  "steps": [
    {{"id": "S1", "owner": "agy", "title": "复核台账合理性", "status": "pending|in_progress|rework|done", "note": "一句话进度"}},
    {{"id": "S2", "owner": "codex", "title": "审查并交付简明问题清单Excel", "status": "pending|in_progress|rework|done", "note": "一句话进度"}}
  ],
  "deliverables": ["已核验落盘的交付文件绝对路径（未落盘则留空列表）"],
  "dispatches": [
    {{
      "agent": "填 {worker_ids} 中的成员ID",
      "allow_deliverable_write": true,
      "instruction": "发给该成员的完整指令：写明原文件绝对路径、用户已确认的口径（无需再问）、以及若需生成文件则写明保存到 {deliv_dir}/具体文件名.xlsx 及精简列要求"
    }}
  ]
}}
</team_ctl>

【控制块铁律】：
- **禁止乱派单**：本轮系统允许你调度的成员白名单严格限定为 `{worker_ids}`（白名单之外的任何智能体严禁调度）！如果一件事你自己用本机只读命令就能查清回答，或者用户并没有要求多智能体分工，请直接回答并设 `"dispatches": []`、`"status": "completed"`！
- **禁止生造文件**：除非用户明确要求生成某种文件（如 Excel 清单），否则**严禁**让成员去写 `.md` 或 `.csv` 报告文件！
- 只有当用户明确要求的分工步骤尚未完成（或要求的交付文件尚未落盘）时，才在 `"dispatches"` 中填入下一步需要唤醒的白名单成员。
"""
        return prompt, latest_msg_id

    async def handle_user_message(self, room_id: str, text: str) -> None:
        room = self.store.get_room(room_id)
        if not room:
            return
        self._cancel_flags[room_id] = False
        self._last_user_prompt[room_id] = text
        user_msg = self.store.add_message(room_id, "user", "你", "user", text)
        self.on_message_saved(user_msg)

        # Record user follow-up into active task constraints if a task exists in this group room
        if room.kind == "group":
            existing_task = self.store.get_latest_task(room_id, active_only=False)
            if existing_task and len(text) <= 240:
                updated_t = self.store.append_task_constraint(room_id, text)
                if updated_t:
                    self.on_task_updated(room_id, updated_t)

        # Serialized room queue: if room is already running a turn, queue input for next Supervisor tick!
        self._pending_inputs.setdefault(room_id, []).append(text)
        if self._room_busy.get(room_id):
            notice = self.store.add_message(
                room_id,
                "system",
                "系统",
                "system",
                "📌 已记录你的补充指示，当前正在执行的步骤返回后，总管将立即吸收并继续调度（如需立即打断重排请按 `Esc`）。",
            )
            self.on_message_saved(notice)
            return

        self._room_busy[room_id] = True
        try:
            while self._pending_inputs.get(room_id) and not self._cancel_flags.get(room_id):
                batch = list(self._pending_inputs[room_id])
                self._pending_inputs[room_id].clear()
                combined_user_text = "\n".join(batch)
                await self._process_serialized_turn(room_id, combined_user_text)
        finally:
            self._room_busy[room_id] = False

    async def _process_serialized_turn(self, room_id: str, text: str) -> None:
        room = self.store.get_room(room_id)
        if not room:
            return
        members = {b.bot_id: b for b in self.store.get_room_members(room_id)}
        if not members:
            sys_msg = self.store.add_message(room_id, "system", "系统", "system", "当前群聊没有启用任何智能体成员，请在右侧面板勾选成员。")
            self.on_message_saved(sys_msg)
            return

        # 1-on-1 DM mode
        if room.kind == "dm":
            target_bot = next(iter(members.values()))
            await self._invoke_worker_bot(
                room, target_bot, text, allow_deliverable_write=_wants_deliverable_file(text)
            )
            return

        # Group mode: check if user explicitly used @bot_id direct call.
        # - If user mentions ONLY non-coordinator workers (e.g. "@codex check this"), run fast parallel direct call.
        # - If user mentions BOTH the coordinator and worker(s) (e.g. "@grok ... @codex ..."), route through
        #   the Closed-Loop Supervisor so the coordinator synthesizes & closes the loop after workers return!
        explicit_mentions = extract_mentions(text, members)
        coord = members.get(room.coordinator_id) or next(iter(members.values()))

        if explicit_mentions and coord.bot_id not in explicit_mentions:
            want_deliv = _wants_deliverable_file(text)
            dispatches = [
                {"agent": bid, "allow_deliverable_write": want_deliv, "instruction": text}
                for bid in explicit_mentions
            ]
            await self._execute_dispatches(room, members, dispatches)
            return

        # Continuous Closed-Loop Supervisor Control Loop (with strict allowlist guardrails!)
        active_task = self.store.get_latest_task(room_id, active_only=True)
        allowed_workers, force_direct = compute_dispatch_allowlist(text, members, coord.bot_id, active_task)

        # Fast Direct-Answer Path: user asked Grok directly (e.g. "让grok bot查看我登录可用的电脑") or simple single-turn query!
        if force_direct or not allowed_workers or not room.auto_collab:
            await self._invoke_worker_bot(
                room=room,
                bot=coord,
                instruction=text,
                allow_deliverable_write=_wants_deliverable_file(text),
            )
            return

        max_rounds = max(2, min(room.max_hops, 4))
        round_idx = 1
        trigger_text = text
        is_followup = False
        worker_attempts: dict[str, int] = {}
        turn_t0 = time.monotonic()
        self._room_budget_calls[room_id] = 0

        while round_idx <= max_rounds and not self._cancel_flags.get(room_id):
            # Alma-style Budget Guard: check time & call limits before next Supervisor round
            used_calls = self._room_budget_calls.get(room_id, 0)
            elapsed_turn = time.monotonic() - turn_t0
            if used_calls >= room.budget_max_calls or elapsed_turn >= room.budget_max_sec:
                t_cur = self.store.get_latest_task(room_id, active_only=False)
                if t_cur:
                    updated_t = self.store.upsert_tracked_task(
                        room_id, t_cur.title, t_cur.goal, t_cur.steps,
                        status="waiting_user", round_num=round_idx, task_id=t_cur.task_id,
                    )
                    self.on_task_updated(room_id, updated_t)
                alert = self.store.add_message(
                    room_id, "system", "系统", "system",
                    f"🛑 **触发预算熔断保护（防烧穿）**：本轮累计调用 `{used_calls}/{room.budget_max_calls}` 次，耗时 `{elapsed_turn:.0f}s/{room.budget_max_sec}s`。\n"
                    "已自动暂停后续派单并置顶提醒，请点击下方「放宽预算」或发送「继续」确认续跑。",
                )
                self.on_message_saved(alert)
                break

            if self._pending_inputs.get(room_id):
                mid_notes = list(self._pending_inputs[room_id])
                self._pending_inputs[room_id].clear()
                mid_joined = "；".join(mid_notes)
                trigger_text = (trigger_text + "\n【用户中途补充指示】：" + mid_joined).strip()
                # Re-evaluate allowlist in case user named an additional agent mid-flight
                extra_allowed, _ = compute_dispatch_allowlist(mid_joined, members, coord.bot_id, active_task)
                for ea in extra_allowed:
                    if ea not in allowed_workers:
                        allowed_workers.append(ea)

            # Exclude workers that already ran >= 2 times in this loop to prevent infinite nagging
            effective_allowlist = [w for w in allowed_workers if worker_attempts.get(w, 0) < 2]

            self._room_budget_calls[room_id] = self._room_budget_calls.get(room_id, 0) + 1
            coord_msg, ctl = await self._invoke_supervisor_turn(
                room=room,
                coord=coord,
                trigger_note=trigger_text,
                round_idx=round_idx,
                max_rounds=max_rounds,
                is_followup_check=is_followup,
                allowed_worker_ids=effective_allowlist,
            )
            if not coord_msg or not coord_msg.ok or self._cancel_flags.get(room_id):
                break

            dispatches: list[dict[str, Any]] = []
            if ctl and isinstance(ctl.get("dispatches"), list):
                for d in ctl["dispatches"]:
                    if not isinstance(d, dict):
                        continue
                    ag = str(d.get("agent") or "").lower().strip().lstrip("@")
                    # HARD CODE-LEVEL ENFORCEMENT: drop any agent not in effective_allowlist!
                    if ag in members and ag != coord.bot_id and ag in effective_allowlist:
                        dispatches.append(
                            {
                                "agent": ag,
                                "allow_deliverable_write": bool(d.get("allow_deliverable_write", False))
                                or _wants_deliverable_file(str(d.get("instruction") or "")),
                                "instruction": str(d.get("instruction") or trigger_text).strip(),
                            }
                        )
            else:
                prose_ids = extract_mentions(coord_msg.content, members, exclude_id=coord.bot_id)
                for ag in prose_ids:
                    if ag in effective_allowlist:
                        dispatches.append(
                            {
                                "agent": ag,
                                "allow_deliverable_write": _wants_deliverable_file(coord_msg.content),
                                "instruction": coord_msg.content,
                            }
                        )

            if not dispatches:
                break

            # Enforce call budget cap before dispatching workers
            remaining = max(0, room.budget_max_calls - self._room_budget_calls.get(room_id, 0))
            if remaining <= 0:
                t_cur = self.store.get_latest_task(room_id, active_only=False)
                if t_cur:
                    updated_t = self.store.upsert_tracked_task(
                        room_id, t_cur.title, t_cur.goal, t_cur.steps,
                        status="waiting_user", round_num=round_idx, task_id=t_cur.task_id,
                    )
                    self.on_task_updated(room_id, updated_t)
                alert = self.store.add_message(
                    room_id, "system", "系统", "system",
                    f"🛑 **预算调用上限已达 `{room.budget_max_calls}` 次**：已拦截本轮派单 `{[d['agent'] for d in dispatches]}`。如需继续，请点「⚡ 放宽预算」或使用 `/budget`。",
                )
                self.on_message_saved(alert)
                break
            if len(dispatches) > remaining:
                dispatches = dispatches[:remaining]

            for d in dispatches:
                worker_attempts[d["agent"]] = worker_attempts.get(d["agent"], 0) + 1
                self._room_budget_calls[room_id] = self._room_budget_calls.get(room_id, 0) + 1

            await self._execute_dispatches(room, members, dispatches)
            if self._cancel_flags.get(room_id):
                break

            round_idx += 1
            is_followup = True
            trigger_text = ""

    async def run_board_card(self, room_id: str, card_id: int) -> None:
        """Execute a Kanban board card (Alma Boards lifecycle: todo -> doing -> review / needs_you)."""
        room = self.store.get_room(room_id)
        card = self.store.get_board_card(card_id)
        if not room or not card or card.room_id != room_id:
            return
        bot = self.store.get_bot(card.assignee) or self.store.get_bot(room.coordinator_id)
        if not bot:
            return

        self.store.update_board_card(card.card_id, col="doing", needs_you=False, error="")
        open_cards = [c for c in self.store.list_board_cards(room_id) if c.col != "done"]
        board_ctx = "\n".join(f"- #{c.card_id} [{c.col}] @{c.assignee}: {c.title}" for c in open_cards[:12])
        instruction = (
            f"请执行看板卡片 **#{card.card_id}：{card.title}**\n"
            f"{card.body or card.title}\n\n"
            f"---\n[Board context]\n当前房间：#{room.name} | 卡片状态：doing\n"
            f"看板其他未完成卡片：\n{board_ctx}"
        )
        notice = self.store.add_message(
            room_id, "system", "系统", "system",
            f"📌 看板卡片 **#{card.card_id}《{card.title}》** 已进入 **进行中 (doing)** → 指派 `@{bot.bot_id}` 执行。",
        )
        self.on_message_saved(notice)

        self._cancel_flags[room_id] = False
        self._room_busy[room_id] = True
        try:
            want_deliv = _wants_deliverable_file(f"{card.title} {card.body}")
            deliv_dir = room_deliverables_dir(room_id)
            before_deliv = _snapshot_deliverables(deliv_dir) if want_deliv else {}
            self._room_budget_calls[room_id] = self._room_budget_calls.get(room_id, 0) + 1
            saved = await self._invoke_worker_bot(
                room=room,
                bot=bot,
                instruction=instruction,
                allow_deliverable_write=want_deliv,
            )
            if saved and saved.ok and not self._cancel_flags.get(room_id):
                if want_deliv:
                    ev_ok, _changed, ev_summary = _verify_deliverables_evidence(deliv_dir, before_deliv, saved.content)
                    if not ev_ok:
                        self.store.update_board_card(
                            card.card_id,
                            col="doing",
                            needs_you=True,
                            last_reply=saved.content.strip().replace("\n", " ")[:180],
                            error=f"[EVIDENCE_MISSING] {ev_summary}",
                        )
                        warn_notice = self.store.add_message(
                            room_id, "system", "系统", "system",
                            f"⚠️ **证据链验收拦截** — 看板卡片 **#{card.card_id}《{card.title}》** 未自动流转至待验收：\n"
                            f"- 原因：{ev_summary}\n"
                            f"- 建议：检查权限后点击重跑，或确认无误后执行 `/card done {card.card_id} --force`。",
                        )
                        self.on_message_saved(warn_notice)
                        return
                    clip = f"[📎 {ev_summary}] " + saved.content.strip().replace("\n", " ")[:140]
                    ev_line = f"\n📎 **产物核验通过**：{ev_summary}"
                else:
                    clip = saved.content.strip().replace("\n", " ")[:180]
                    ev_line = ""
                self.store.update_board_card(card.card_id, col="review", needs_you=False, last_reply=clip, error="")
                done_notice = self.store.add_message(
                    room_id, "system", "系统", "system",
                    f"👀 看板卡片 **#{card.card_id}《{card.title}》** 已完成执行，自动流转至 **待验收 (review)**（可点击「✔️ 验收」或输入 `/card done {card.card_id}` 确认完结）。{ev_line}",
                )
                self.on_message_saved(done_notice)
            else:
                err_txt = (saved.content if saved else "执行被中断")[:160]
                self.store.update_board_card(card.card_id, col="doing", needs_you=True, error=err_txt)
        finally:
            self._room_busy[room_id] = False

    async def run_legion(self, room_id: str, task_text: str) -> None:
        """Alma Legion 4-role squad deployment: auto-scaffold Kanban cards + coordinated execution."""
        room = self.store.get_room(room_id)
        if not room:
            return
        members = {b.bot_id: b for b in self.store.get_room_members(room_id)}
        coord_id = room.coordinator_id
        created = []
        role_map = [
            ("agy", "深度审查"),
            ("codex", "数据/代码交付"),
            ("grok", "信息核查与统筹"),
            ("muse", "独立盲审"),
        ]
        for bid, rlabel in role_map:
            if bid in members and bid != coord_id:
                created.append(self.store.add_board_card(room_id, f"[{rlabel}] {task_text[:28]}", task_text, assignee=bid, col="todo"))
        card_list = "、".join(f"#{c.card_id}(@{c.assignee})" for c in created)
        notice = self.store.add_message(
            room_id, "system", "系统", "system",
            f"⚔️ **四角色 Agent 军团已集结**（预算上限 `{room.budget_max_calls}` 次 / `{room.budget_max_sec}s`）\n"
            f"已自动创建看板卡片：{card_list}\n正在移交 `@{coord_id}` 总管统一协同推进…",
        )
        self.on_message_saved(notice)
        await self.handle_user_message(room_id, f"全员协同分工执行以下任务（按军团编队推进并严格遵守预算上限）：{task_text}")

    async def _invoke_supervisor_turn(
        self,
        room: Room,
        coord: BotProfile,
        trigger_note: str,
        round_idx: int,
        max_rounds: int,
        is_followup_check: bool,
        allowed_worker_ids: list[str] | None = None,
    ) -> tuple[ChatMessage | None, dict[str, Any] | None]:
        native_sid, last_synced = self.store.get_bot_session(room.room_id, coord.bot_id)
        prompt, synced_to = self._build_supervisor_prompt(
            room=room,
            coord=coord,
            last_synced_id=last_synced,
            trigger_note=trigger_note,
            round_idx=round_idx,
            max_rounds=max_rounds,
            is_followup_check=is_followup_check,
            allowed_worker_ids=allowed_worker_ids,
        )
        stream_id = self._next_stream_id(coord.bot_id)
        phase_label = f"第{round_idx}轮核验跟踪" if is_followup_check else f"第{round_idx}轮统筹调度"
        self.on_bot_state(coord.bot_id, "working", phase_label)

        snap = StreamSnapshot(
            stream_id=stream_id,
            room_id=room.room_id,
            bot=coord,
            text="",
            thinking=f"总管正在{phase_label}...",
            tool_activity="",
            elapsed_sec=0.0,
        )
        self.on_stream_update(snap)

        try:
            deliv_dir = room_deliverables_dir(room.room_id)
            exec_cwd = Path(room.cwd) if Path(room.cwd).is_dir() else Path.home()
            if coord.engine == "agy":
                final_snap = await self._stream_agy(
                    snap,
                    prompt,
                    exec_cwd,
                    deliv_dir,
                    native_sid,
                    allow_workspace_write=room.write_enabled,
                    allow_deliverable_write=False,
                )
            elif coord.engine == "codex":
                final_snap = await self._stream_codex(
                    snap,
                    prompt,
                    exec_cwd,
                    deliv_dir,
                    native_sid,
                    allow_workspace_write=room.write_enabled,
                    allow_deliverable_write=False,
                )
            else:
                final_snap = await self._stream_grok(
                    snap, prompt, exec_cwd, native_sid, allow_write=room.write_enabled
                )
        except Exception as exc:
            final_snap = dataclasses.replace(snap, done=True, ok=False, error=str(exc))

        self.on_bot_state(coord.bot_id, "idle" if final_snap.ok else "error", "就绪" if final_snap.ok else "异常")
        self.on_stream_update(final_snap)

        visible_text, ctl = parse_team_ctl(final_snap.text)
        tracked: TrackedTask | None = None
        if ctl:
            status_val = str(ctl.get("status") or "in_progress")
            steps_val = ctl.get("steps") if isinstance(ctl.get("steps"), list) else []
            cons_val = [str(x) for x in (ctl.get("constraints") or []) if str(x).strip()]
            deliv_val = [str(x) for x in (ctl.get("deliverables") or []) if str(x).strip()]

            # Evidence Gate for Supervisor completion: if deliverables were declared, verify they exist & are non-empty.
            missing_delivs: list[str] = []
            if status_val == "completed" and deliv_val:
                for dpath in deliv_val:
                    dp = Path(dpath)
                    if not dp.is_absolute():
                        dp = deliv_dir / dpath
                    if not dp.is_file() or dp.stat().st_size <= 0:
                        missing_delivs.append(dpath)
                if missing_delivs:
                    status_val = "waiting_user"
                    visible_text = (
                        f"{visible_text}\n\n---\n⚠️ **证据链门禁拦截完结**：以下声明的交付文件尚未落盘或为空，任务已转为「待确认」：\n"
                        + "\n".join(f"- `{m}`" for m in missing_delivs[:8])
                    ).strip()

            tracked = self.store.upsert_tracked_task(
                room_id=room.room_id,
                title=str(ctl.get("task_title") or "协同跟踪任务"),
                goal=trigger_note or "多智能体协同任务",
                steps=steps_val,
                status=status_val,
                constraints=cons_val,
                deliverables=deliv_val,
                round_num=round_idx,
            )
            self.on_task_updated(room.room_id, tracked)

            disps = ctl.get("dispatches") if isinstance(ctl.get("dispatches"), list) else []
            allowed_set = set(allowed_worker_ids) if allowed_worker_ids is not None else None
            valid_disps = [
                d for d in disps
                if isinstance(d, dict)
                and d.get("agent")
                and (allowed_set is None or str(d.get("agent")).lower().strip().lstrip("@") in allowed_set)
            ]
            if valid_disps:
                targets = "、".join(
                    f"@{d.get('agent')}{' (交付可写)' if d.get('allow_deliverable_write') else ''}"
                    for d in valid_disps
                )
                visible_text = f"{visible_text}\n\n---\n📋 **总管按需调度** → 已派单唤醒：{targets}".strip()
            elif status_val == "completed":
                visible_text = f"{visible_text}\n\n---\n✅ **总管核验闭环**（第 {round_idx} 轮）".strip()

        content = visible_text if final_snap.ok else f"⚠️ 总管调度异常：{final_snap.error or visible_text or '已中断'}"
        saved = self.store.add_message(
            room_id=room.room_id,
            sender_id=coord.bot_id,
            sender_name=coord.name,
            sender_kind="bot",
            content=content,
            tool_log=final_snap.tool_activity,
            elapsed_sec=final_snap.elapsed_sec,
            ok=final_snap.ok,
        )
        if final_snap.ok:
            self.store.save_bot_session(
                room.room_id,
                coord.bot_id,
                final_snap.native_session_id or native_sid,
                max(synced_to, saved.msg_id),
            )
        self.on_message_saved(saved)
        return saved, ctl

    async def _execute_dispatches(
        self,
        room: Room,
        members: dict[str, BotProfile],
        dispatches: list[dict[str, Any]],
    ) -> list[ChatMessage | None]:
        # Deduplicate by agent in a single parallel batch (merge instructions if Grok listed same agent twice)
        merged_by_agent: dict[str, dict[str, Any]] = {}
        for d in dispatches:
            ag = d["agent"]
            if ag not in merged_by_agent:
                merged_by_agent[ag] = dict(d)
            else:
                merged_by_agent[ag]["instruction"] += "\n\n" + d["instruction"]
                merged_by_agent[ag]["allow_deliverable_write"] = (
                    merged_by_agent[ag]["allow_deliverable_write"] or d["allow_deliverable_write"]
                )

        tasks = []
        workspace_writer_granted = False
        items = list(merged_by_agent.values())
        for item in items:
            bot = members[item["agent"]]
            allow_ws_write = False
            if room.write_enabled and bot.engine != "muse":
                if len(items) == 1 or not workspace_writer_granted:
                    allow_ws_write = True
                    workspace_writer_granted = True
            tasks.append(
                self._invoke_worker_bot(
                    room=room,
                    bot=bot,
                    instruction=item["instruction"],
                    allow_workspace_write=allow_ws_write,
                    allow_deliverable_write=bool(item.get("allow_deliverable_write", False)),
                )
            )
        return list(await asyncio.gather(*tasks))

    async def _invoke_worker_bot(
        self,
        room: Room,
        bot: BotProfile,
        instruction: str,
        allow_workspace_write: bool | None = None,
        allow_deliverable_write: bool = False,
    ) -> ChatMessage | None:
        if self._cancel_flags.get(room.room_id):
            return None

        ws_write = room.write_enabled if allow_workspace_write is None else allow_workspace_write
        native_sid, last_synced = self.store.get_bot_session(room.room_id, bot.bot_id)
        prompt, synced_to = self._build_worker_prompt(
            room, bot, native_sid, last_synced, instruction, allow_deliverable_write=allow_deliverable_write
        )
        cwd = Path(room.cwd) if Path(room.cwd).is_dir() else Path.home()
        deliv_dir = room_deliverables_dir(room.room_id)
        stream_id = self._next_stream_id(bot.bot_id)

        self.on_bot_state(bot.bot_id, "working", f"执行中 ({room.name})")
        snap = StreamSnapshot(
            stream_id=stream_id,
            room_id=room.room_id,
            bot=bot,
            text="",
            thinking="正在连接本机引擎...",
            tool_activity="",
            elapsed_sec=0.0,
        )
        self.on_stream_update(snap)

        try:
            if bot.engine == "grok":
                grok_cwd = deliv_dir if (allow_deliverable_write and not ws_write) else cwd
                final_snap = await self._stream_grok(
                    snap, prompt, grok_cwd, native_sid, allow_write=(ws_write or allow_deliverable_write)
                )
            elif bot.engine == "agy":
                final_snap = await self._stream_agy(
                    snap, prompt, cwd, deliv_dir, native_sid,
                    allow_workspace_write=ws_write, allow_deliverable_write=allow_deliverable_write
                )
            elif bot.engine == "codex":
                final_snap = await self._stream_codex(
                    snap, prompt, cwd, deliv_dir, native_sid,
                    allow_workspace_write=ws_write, allow_deliverable_write=allow_deliverable_write
                )
            elif bot.engine == "muse":
                final_snap = await self._stream_muse(snap, prompt, cwd)
            else:
                final_snap = dataclasses.replace(snap, done=True, ok=False, error=f"未知引擎: {bot.engine}")
        except Exception as exc:
            final_snap = dataclasses.replace(snap, done=True, ok=False, error=str(exc))

        self.on_bot_state(bot.bot_id, "idle" if final_snap.ok else "error", "就绪" if final_snap.ok else (final_snap.error[:24] or "异常"))
        self.on_stream_update(final_snap)

        visible_body, _ = parse_team_ctl(final_snap.text)
        content = visible_body.strip() if final_snap.ok else f"⚠️ 执行未完成：{final_snap.error or visible_body or '已取消或返回空结果'}"
        saved = self.store.add_message(
            room_id=room.room_id,
            sender_id=bot.bot_id,
            sender_name=bot.name,
            sender_kind="bot",
            content=content,
            tool_log=final_snap.tool_activity,
            elapsed_sec=final_snap.elapsed_sec,
            ok=final_snap.ok,
        )
        if final_snap.ok:
            # Note: if codex ran in temporary deliverable-write sandbox mode while room is read-only,
            # don't overwrite a read-only thread_id with a different cwd's thread_id unless consistent
            save_sid = final_snap.native_session_id or native_sid
            self.store.save_bot_session(
                room.room_id,
                bot.bot_id,
                save_sid,
                max(synced_to, saved.msg_id),
            )
        self.on_message_saved(saved)
        return saved

    async def _stream_grok(
        self,
        snap: StreamSnapshot,
        prompt: str,
        cwd: Path,
        native_sid: str,
        allow_write: bool,
        retry_count: int = 0,
    ) -> StreamSnapshot:
        grok = resolve_grok_bin()
        if not grok:
            return dataclasses.replace(snap, done=True, ok=False, error="未找到 grok CLI")

        env = prepend_venv_path()
        cmd = [grok, "-p", prompt, "--output-format", "stream-json", "--cwd", str(cwd), "--no-subagents"]
        if snap.bot.model:
            cmd.extend(["--model", snap.bot.model])
        if native_sid:
            cmd.extend(["-r", native_sid])
        if allow_write:
            cmd.extend(["--permission-mode", "acceptEdits", "--always-approve"])
        else:
            cmd.extend(["--permission-mode", "auto", "--disallowed-tools", "Write,Edit"])

        t0 = time.monotonic()
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=str(cwd),
            env=env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            limit=4 * 1024 * 1024,
        )
        self._active_procs.add(proc)
        self._bot_procs[snap.bot.bot_id] = proc
        self._get_tel(snap.bot.bot_id, snap.bot.engine).pid = proc.pid or 0
        sid = native_sid
        thinking_buf = ""
        text_parts: list[str] = []
        tools_used: list[str] = []
        final_result_str = ""

        try:
            assert proc.stdout is not None
            while True:
                line = await proc.stdout.readline()
                if not line:
                    break
                raw = line.decode("utf-8", errors="replace").strip()
                if not raw or not raw.startswith("{"):
                    continue
                try:
                    ev = json.loads(raw)
                except json.JSONDecodeError:
                    continue

                ev_type = ev.get("type")
                if ev.get("session_id"):
                    sid = str(ev["session_id"])

                if ev_type == "thinking":
                    if ev.get("subtype") == "delta":
                        thinking_buf += str(ev.get("text") or "")
                        tail = thinking_buf.strip().replace("\n", " ")[-90:]
                        self.on_bot_state(snap.bot.bot_id, "thinking", "思考中...")
                        snap = dataclasses.replace(
                            snap,
                            thinking=f"思考中: {tail}",
                            elapsed_sec=round(time.monotonic() - t0, 1),
                            native_session_id=sid,
                        )
                        self.on_stream_update(snap)
                elif ev_type == "assistant":
                    msg = ev.get("message") or {}
                    for blk in msg.get("content") or []:
                        btype = blk.get("type")
                        if btype == "text" and blk.get("text"):
                            txt = str(blk["text"])
                            if not text_parts or text_parts[-1] != txt:
                                text_parts.append(txt)
                            self.on_bot_state(snap.bot.bot_id, "streaming", "正在输出...")
                        elif btype in ("tool_use", "server_tool_use"):
                            tname = str(blk.get("name") or "tool")
                            tools_used.append(tname)
                            self.on_bot_state(snap.bot.bot_id, "tool", f"工具: {tname}")
                    visible_preview, _ = parse_team_ctl("\n\n".join(text_parts))
                    snap = dataclasses.replace(
                        snap,
                        text=visible_preview,
                        thinking="",
                        tool_activity=" → ".join(tools_used[-4:]),
                        elapsed_sec=round(time.monotonic() - t0, 1),
                        native_session_id=sid,
                    )
                    self.on_stream_update(snap)
                elif ev_type == "tool_call" and ev.get("subtype") == "started":
                    tc = ev.get("tool_call") or {}
                    label = "tool"
                    if "shellToolCall" in tc:
                        cstr = str(((tc["shellToolCall"].get("args") or {}).get("command")) or "shell")
                        label = f"shell: {cstr[:28]}..." if len(cstr) > 30 else f"shell: {cstr}"
                    elif tc:
                        label = next(iter(tc.keys())).replace("ToolCall", "")
                    if not tools_used or tools_used[-1] != label:
                        tools_used.append(label)
                    self.on_bot_state(snap.bot.bot_id, "tool", label)
                    snap = dataclasses.replace(
                        snap,
                        tool_activity=" → ".join(tools_used[-4:]),
                        elapsed_sec=round(time.monotonic() - t0, 1),
                        native_session_id=sid,
                    )
                    self.on_stream_update(snap)
                elif ev_type == "result":
                    if ev.get("result"):
                        final_result_str = str(ev["result"])

            rc = await proc.wait()
            err_bytes = await proc.stderr.read() if proc.stderr else b""
            err_str = err_bytes.decode("utf-8", errors="replace").strip()
        finally:
            self._active_procs.discard(proc)

        full_text = "\n\n".join(text_parts).strip() or final_result_str.strip()
        is_net_err = any(k in err_str.lower() for k in ("connection failed", "error_kind\": \"http", "econnreset", "timed out", "network"))
        if rc != 0 and not self._cancel_flags.get(snap.room_id):
            if is_net_err and retry_count < 2:
                self.on_bot_state(snap.bot.bot_id, "working", f"网络波动自动重试 ({retry_count + 1}/2)...")
                await asyncio.sleep(2.0 * (retry_count + 1))
                return await self._stream_grok(snap, prompt, cwd, sid or native_sid, allow_write, retry_count=retry_count + 1)
            if native_sid and retry_count == 0:
                return await self._stream_grok(snap, prompt, cwd, "", allow_write, retry_count=1)

        ok = (rc == 0) and bool(full_text)
        return dataclasses.replace(
            snap,
            text=full_text,
            thinking="",
            tool_activity=" → ".join(tools_used[-5:]),
            elapsed_sec=round(time.monotonic() - t0, 1),
            done=True,
            ok=ok,
            error="" if ok else (err_str[-300:] or f"grok 退出码 {rc}"),
            native_session_id=sid,
        )

    async def _stream_agy(
        self,
        snap: StreamSnapshot,
        prompt: str,
        cwd: Path,
        deliv_dir: Path,
        native_sid: str,
        allow_workspace_write: bool,
        allow_deliverable_write: bool,
    ) -> StreamSnapshot:
        agy = resolve_agy_bin()
        if not agy:
            return dataclasses.replace(snap, done=True, ok=False, error="未找到 agy CLI")

        env, _proxy = build_agy_env()
        model = snap.bot.model or env.get("BOTTEAM_AGY_MODEL", "claude-sonnet-5-5-low")
        cmd = [
            agy,
            "--model", model,
            "--add-dir", str(cwd),
            "--add-dir", str(deliv_dir),
            "--dangerously-skip-permissions",
            "--output-format", "stream-json",
        ]
        if native_sid:
            cmd.extend(["--resume", native_sid])
        # CRITICAL: Never use `--mode plan` here; `--mode auto` executes read-only checks to completion!
        if allow_workspace_write or allow_deliverable_write:
            cmd.extend(["--mode", "accept-edits"])
        else:
            cmd.extend(["--mode", "auto", "--sandbox"])
        cmd.extend(["-p", prompt])

        exec_cwd = deliv_dir if (allow_deliverable_write and not allow_workspace_write) else cwd
        t0 = time.monotonic()
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=str(exec_cwd),
            env=env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            limit=4 * 1024 * 1024,
        )
        self._active_procs.add(proc)
        self._bot_procs[snap.bot.bot_id] = proc
        self._get_tel(snap.bot.bot_id, snap.bot.engine).pid = proc.pid or 0
        cid = native_sid
        text_buf = ""
        final_resp = ""
        tools_used: list[str] = []

        try:
            assert proc.stdout is not None
            while True:
                line = await proc.stdout.readline()
                if not line:
                    break
                raw = line.decode("utf-8", errors="replace").strip()
                if not raw or not raw.startswith("{"):
                    continue
                try:
                    ev = json.loads(raw)
                except json.JSONDecodeError:
                    continue

                ename = ev.get("event")
                if ename == "init":
                    cid = str(ev.get("conversation_id") or cid)
                elif ename == "step_update":
                    su = ev.get("step_update") or {}
                    cid = str(su.get("conversation_id") or cid)
                    stype = str(su.get("step_type") or "")
                    tname = str(su.get("tool_name") or stype)
                    delta = str(su.get("text_delta") or "")
                    if stype == "agent_response" and delta:
                        text_buf += delta
                        self.on_bot_state(snap.bot.bot_id, "streaming", "正在流式回复...")
                    elif stype and stype not in ("user_input", "agent_response"):
                        if not tools_used or tools_used[-1] != tname:
                            tools_used.append(tname)
                        self.on_bot_state(snap.bot.bot_id, "tool", f"工具: {tname}")
                    snap = dataclasses.replace(
                        snap,
                        text=text_buf.strip(),
                        thinking="" if text_buf else f"正在执行: {tname}",
                        tool_activity=" → ".join(tools_used[-5:]),
                        elapsed_sec=round(time.monotonic() - t0, 1),
                        native_session_id=cid,
                    )
                    self.on_stream_update(snap)
                elif ename == "result":
                    res = ev.get("result") or {}
                    cid = str(res.get("conversation_id") or cid)
                    if res.get("response"):
                        final_resp = str(res["response"])

            rc = await proc.wait()
            err_bytes = await proc.stderr.read() if proc.stderr else b""
            err_str = err_bytes.decode("utf-8", errors="replace").strip()
        finally:
            self._active_procs.discard(proc)

        if rc != 0 and native_sid and not self._cancel_flags.get(snap.room_id):
            return await self._stream_agy(
                snap, prompt, cwd, deliv_dir, "", allow_workspace_write, allow_deliverable_write
            )

        full_text = text_buf.strip() or final_resp.strip()
        ok = (rc == 0) and bool(full_text)
        return dataclasses.replace(
            snap,
            text=full_text,
            thinking="",
            tool_activity=" → ".join(tools_used[-5:]),
            elapsed_sec=round(time.monotonic() - t0, 1),
            done=True,
            ok=ok,
            error="" if ok else (err_str[-300:] or f"agy 退出码 {rc}"),
            native_session_id=cid,
        )

    async def _stream_codex(
        self,
        snap: StreamSnapshot,
        prompt: str,
        cwd: Path,
        deliv_dir: Path,
        native_sid: str,
        allow_workspace_write: bool,
        allow_deliverable_write: bool,
    ) -> StreamSnapshot:
        codex = resolve_codex_bin()
        if not codex:
            return dataclasses.replace(snap, done=True, ok=False, error="未找到 codex CLI")

        env = prepend_venv_path()
        # Safe kernel-level isolation:
        # - If workspace write is ON: cwd is writable + deliv_dir added via --add-dir
        # - If workspace write is OFF (originals read-only!) but deliverable write is ON:
        #   Set Codex root `-C deliv_dir -s workspace-write`! Then macOS Seatbelt keeps OneDrive/originals
        #   strictly READ-ONLY at the OS kernel level while allowing new `.xlsx` creation inside `deliv_dir`!
        if allow_workspace_write:
            exec_cwd = cwd
            sandbox_mode = "workspace-write"
            can_resume = bool(native_sid)
        elif allow_deliverable_write:
            exec_cwd = deliv_dir
            sandbox_mode = "workspace-write"
            # Don't resume a previous read-only session whose sandbox was locked to read-only!
            can_resume = False
        else:
            exec_cwd = cwd
            sandbox_mode = "read-only"
            can_resume = bool(native_sid)

        if can_resume and native_sid:
            cmd = [
                codex, "exec", "resume",
                "--ignore-user-config",
                "--skip-git-repo-check",
                "--json",
            ]
            if snap.bot.model:
                cmd.extend(["-m", snap.bot.model])
            cmd.extend([native_sid, "-"])
        else:
            cmd = [
                codex, "exec",
                "--ignore-user-config",
                "--skip-git-repo-check",
                "-s", sandbox_mode,
                "-C", str(exec_cwd),
            ]
            if allow_workspace_write and exec_cwd != deliv_dir:
                cmd.extend(["--add-dir", str(deliv_dir)])
            cmd.append("--json")
            if snap.bot.model:
                cmd.extend(["-m", snap.bot.model])
            cmd.append("-")

        t0 = time.monotonic()
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=str(exec_cwd),
            env=env,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            limit=4 * 1024 * 1024,
        )
        self._active_procs.add(proc)
        self._bot_procs[snap.bot.bot_id] = proc
        self._get_tel(snap.bot.bot_id, snap.bot.engine).pid = proc.pid or 0
        tid = native_sid if can_resume else ""
        messages_by_id: dict[str, str] = {}
        msg_order: list[str] = []
        tools_used: list[str] = []
        thinking_preview = "正在推理..."

        try:
            if proc.stdin:
                proc.stdin.write(prompt.encode("utf-8"))
                await proc.stdin.drain()
                proc.stdin.close()

            assert proc.stdout is not None
            while True:
                line = await proc.stdout.readline()
                if not line:
                    break
                raw = line.decode("utf-8", errors="replace").strip()
                if not raw or not raw.startswith("{"):
                    continue
                try:
                    ev = json.loads(raw)
                except json.JSONDecodeError:
                    continue

                etype = str(ev.get("type") or "")
                if etype == "thread.started" and ev.get("thread_id"):
                    tid = str(ev["thread_id"])
                elif etype in ("item.started", "item.updated", "item.completed"):
                    item = ev.get("item") or {}
                    itype = str(item.get("type") or "")
                    iid = str(item.get("id") or f"k{len(msg_order)}")
                    if itype == "agent_message":
                        txt = str(item.get("text") or "")
                        if iid not in messages_by_id:
                            msg_order.append(iid)
                        messages_by_id[iid] = txt
                        self.on_bot_state(snap.bot.bot_id, "streaming", "正在输出回复...")
                    elif itype == "reasoning":
                        rtxt = str(item.get("text") or item.get("summary") or "")
                        thinking_preview = f"推理中: {rtxt.replace(chr(10), ' ')[-80:]}" if rtxt else "推理中..."
                        self.on_bot_state(snap.bot.bot_id, "thinking", "推理中...")
                    elif itype == "command_execution":
                        cmd_str = str(item.get("command") or "shell")
                        short_cmd = cmd_str if len(cmd_str) <= 36 else cmd_str[:33] + "..."
                        if not tools_used or tools_used[-1] != short_cmd:
                            tools_used.append(short_cmd)
                        self.on_bot_state(snap.bot.bot_id, "tool", f"命令: {short_cmd}")
                    elif itype:
                        if not tools_used or tools_used[-1] != itype:
                            tools_used.append(itype)

                    combined = "\n\n".join(messages_by_id[k] for k in msg_order if messages_by_id.get(k)).strip()
                    snap = dataclasses.replace(
                        snap,
                        text=combined,
                        thinking="" if combined else thinking_preview,
                        tool_activity=" → ".join(tools_used[-4:]),
                        elapsed_sec=round(time.monotonic() - t0, 1),
                        native_session_id=tid,
                    )
                    self.on_stream_update(snap)

            rc = await proc.wait()
            err_bytes = await proc.stderr.read() if proc.stderr else b""
            err_str = err_bytes.decode("utf-8", errors="replace").strip()
        finally:
            self._active_procs.discard(proc)

        if rc != 0 and can_resume and native_sid and not self._cancel_flags.get(snap.room_id):
            return await self._stream_codex(
                snap, prompt, cwd, deliv_dir, "", allow_workspace_write, allow_deliverable_write
            )

        full_text = "\n\n".join(messages_by_id[k] for k in msg_order if messages_by_id.get(k)).strip()
        ok = (rc == 0) and bool(full_text)
        # Preserve original read-only native_sid if this was a one-off deliverable-write run
        returned_sid = native_sid if (allow_deliverable_write and not allow_workspace_write and native_sid) else tid
        return dataclasses.replace(
            snap,
            text=full_text,
            thinking="",
            tool_activity=" → ".join(tools_used[-4:]),
            elapsed_sec=round(time.monotonic() - t0, 1),
            done=True,
            ok=ok,
            error="" if ok else (err_str[-300:] or f"codex 退出码 {rc}"),
            native_session_id=returned_sid,
        )

    async def _stream_muse(self, snap: StreamSnapshot, prompt: str, cwd: Path) -> StreamSnapshot:
        ok_bin, msg = await asyncio.to_thread(ensure_muse_ax_compiled)
        if not ok_bin:
            return dataclasses.replace(snap, done=True, ok=False, error=msg)

        tmp_dir = Path(__file__).resolve().parent / "data" / "tmp"
        tmp_dir.mkdir(parents=True, exist_ok=True)
        pfile = tmp_dir / f"{snap.stream_id}.txt"
        pfile.write_text(prompt, encoding="utf-8")

        t0 = time.monotonic()
        async with self._muse_async_lock:
            self.on_bot_state(snap.bot.bot_id, "tool", "驱动 Muse.app 窗口...")
            snap = dataclasses.replace(snap, thinking="正在通过 macOS 辅助功能向 Muse.app 发送并等待回复...")
            self.on_stream_update(snap)

            proc = await asyncio.create_subprocess_exec(
                str(MUSE_AX_BIN), "send", "--prompt-file", str(pfile), "--timeout", "120",
                cwd=str(cwd),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            self._active_procs.add(proc)
            try:
                out_b, err_b = await proc.communicate()
            finally:
                self._active_procs.discard(proc)
                pfile.unlink(missing_ok=True)

        raw_out = out_b.decode("utf-8", errors="replace").strip()
        raw_err = err_b.decode("utf-8", errors="replace").strip()
        try:
            payload = json.loads(raw_out) if raw_out else {}
        except json.JSONDecodeError:
            payload = {"ok": False, "reply": raw_out, "error": raw_err or "Muse AX 返回解析失败"}

        reply = str(payload.get("reply") or "").strip()
        err_msg = str(payload.get("error") or raw_err or "").strip()
        ok = bool(payload.get("ok")) and bool(reply)
        return dataclasses.replace(
            snap,
            text=reply,
            thinking="",
            tool_activity=str(payload.get("method") or "macOS AX"),
            elapsed_sec=round(time.monotonic() - t0, 1),
            done=True,
            ok=ok,
            error=err_msg,
        )
