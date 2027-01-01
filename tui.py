#!/usr/bin/env python3
"""Grok Bot + AgentPipe style full-screen interactive Terminal UI for BotTeam."""
from __future__ import annotations

import asyncio
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import time
from typing import Any

from rich.text import Text
from textual import events, on
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Footer, Input, Label, Markdown, Static, TabbedContent, TabPane

from adapters import check_all_agents, room_deliverables_dir
from store import BotProfile, ChatMessage, TeamStore, TrackedTask
from stream_engine import RoomEngine, StreamSnapshot


HELP_TEXT = """### 快捷操作与斜杠命令

- **群聊默认统筹**：在 `#工作总群` 直接输入任务并回车，默认由 **`@grok`（总管）** 接单；总管在回复中 `@codex`、`@agy`、`@muse` 时，系统自动并行唤醒对应成员流式执行，完成后自动交回总管核验汇总。
- **手动点名 / 全员盲审**：输入 `@agy @codex 对比方案` 或 `@all 各自独立审查`（也可点击输入框上方的快捷标签）直接并行唤醒指定成员。
- **左侧栏切换**：点击左侧「群聊」或任意「智能体」可随时在群聊与 1v1 独立持久单聊之间切换。

| 命令或快捷键 | 作用 |
| :--- | :--- |
| `Esc` 或 `/stop` | 立即终止当前正在运行的智能体进程 |
| `Ctrl+W` 或 `/write on\\|off` | 切换 `🔒原件只读(交付可写)` / `✏️工作区可写` 模式 |
| `Ctrl+B` | 展开或收起右侧「任务跟踪看板与群成员」面板 |
| `/cwd <目录路径>` | 切换当前群聊或单聊绑定的本地工作目录 |
| `/task [done\\|clear]` | 查看、标记完结或归档当前房间的总管任务跟踪看板 |
| `/reset` | 保留聊天记录，仅重置底层智能体会话句柄 |
| `Ctrl+N` 或 `/room new <名称> [目录]` | 新建一个独立项目群聊 |
| `Ctrl+R` 或 `/rename <新群名>` | 修改当前群聊名称（也可直接点顶栏 **`✏️ 群改名`** 按钮，或 `/room rename 旧名 新名`） |
| `/reload` | 热重载新版界面代码（更新代码后无需退出重进） |
| `F3` / `F4` 或 `/room <序号或群名>` | 在不同项目群聊之间切换（输入 `/room` 查看群列表，`/room del <序号>` 删除群） |
| `/bot add <id> <grok\\|agy\\|codex\\|muse> <显示名> <角色提示词>` | 新建自定义职能 Bot（如造价复核、OA 开发）并加入总群 |
| `/board` 或 `/card add\\|run\\|done\\|del ...` | 四列自动化任务看板（待办→进行中→待验收→完成，参考 Alma Boards） |
| `/mem` / `/mem add <内容>` / `/mem global <内容>` / `/mem del <id>` | 本地透明持久化记忆（跨会话与 `/reset` 始终生效，可随时查看增删） |
| `/budget <最大调用次数> [最大耗时秒]` | 设置当前房间的防烧穿预算熔断上限（默认 `8 次 / 600s`） |
| `/legion <任务描述>` | 一键启动四角色 Agent 军团编队（自动建看板卡片 + 预算保护） |
| `/coord <agy\\|grok\\|codex>` | 切换当前群聊的**总管智能体**（默认 `agy`，可随时切换为 `grok` 或 `codex`） |
| `F2` 或 `/monitor` | 打开**实时 Bot 监控大屏**（独立计时、静默卡死预警、PID、最近事件流与精准单杀） |
| `Ctrl+K` | 打开**快速跳转与命令面板**（模糊搜索群聊、单聊与斜杠指令） |
| `/kill @bot` / `/retry` / `/copy` | 精准单杀指定卡顿 Bot / 一键重试上轮指令 / 复制最后一条智能体回复到剪贴板 |
| `/notify on\\|off` | 开关桌面系统通知与完成提示音（默认开启，长任务完成或需确认时弹窗提醒） |
| `↑` / `↓`（在输入框内） | 快速翻阅历史发送记录 |
| `/doctor` | 在群内运行四端登录态与 Muse 辅助功能自检 |
| `/ax` | 弹出 macOS 系统辅助功能授权提示以接通 `Muse.app` |
| `/clear` | 清空当前聊天窗口历史并重置该房间的底层会话记忆 |
"""


class NewRoomModal(ModalScreen[tuple[str, str] | None]):
    """Modal dialog to create a new project group room."""

    CSS = """
    NewRoomModal {
        align: center middle;
    }
    #modal-box {
        width: 68;
        height: auto;
        background: #1e293b;
        border: thick #38bdf8;
        padding: 1 2;
    }
    .modal-title {
        text-style: bold;
        color: #f8fafc;
        margin-bottom: 1;
    }
    .modal-row {
        height: auto;
        margin-top: 1;
        align-horizontal: right;
    }
    """

    def __init__(self, default_cwd: str) -> None:
        super().__init__()
        self.default_cwd = default_cwd

    def compose(self) -> ComposeResult:
        with Vertical(id="modal-box"):
            yield Label("新建项目群聊", classes="modal-title")
            yield Label("群聊名称（如：工程造价复核）：")
            yield Input(placeholder="输入群聊名称...", id="room-name-input")
            yield Label("绑定本地工作目录（cwd）：")
            yield Input(value=self.default_cwd, id="room-cwd-input")
            with Horizontal(classes="modal-row"):
                yield Button("取消", id="cancel-btn")
                yield Button("创建群聊", variant="primary", id="ok-btn")

    @on(Button.Pressed, "#cancel-btn")
    def _cancel(self) -> None:
        self.dismiss(None)

    @on(Button.Pressed, "#ok-btn")
    def _confirm(self) -> None:
        name = self.query_one("#room-name-input", Input).value.strip()
        cwd = self.query_one("#room-cwd-input", Input).value.strip() or self.default_cwd
        if not name:
            return
        self.dismiss((name, cwd))


class RenameRoomModal(ModalScreen[str | None]):
    """Modal dialog to rename the current group room."""

    CSS = """
    RenameRoomModal {
        align: center middle;
    }
    #rename-modal-box {
        width: 60;
        height: auto;
        background: #1e293b;
        border: thick #38bdf8;
        padding: 1 2;
    }
    .modal-title {
        text-style: bold;
        color: #f8fafc;
        margin-bottom: 1;
    }
    .modal-row {
        height: auto;
        margin-top: 1;
        align-horizontal: right;
    }
    """

    def __init__(self, current_name: str) -> None:
        super().__init__()
        self.current_name = current_name

    def compose(self) -> ComposeResult:
        with Vertical(id="rename-modal-box"):
            yield Label("修改当前群聊名称", classes="modal-title")
            yield Input(value=self.current_name, placeholder="输入新的群聊名称...", id="rename-input")
            with Horizontal(classes="modal-row"):
                yield Button("取消", id="cancel-rename-btn")
                yield Button("保存名称", variant="primary", id="ok-rename-btn")

    def on_mount(self) -> None:
        inp = self.query_one("#rename-input", Input)
        inp.focus()
        inp.cursor_position = len(inp.value)

    @on(Input.Submitted, "#rename-input")
    def _enter(self) -> None:
        self._confirm()

    @on(Button.Pressed, "#cancel-rename-btn")
    def _cancel(self) -> None:
        self.dismiss(None)

    @on(Button.Pressed, "#ok-rename-btn")
    def _confirm(self) -> None:
        val = self.query_one("#rename-input", Input).value.strip().lstrip("#")
        if not val:
            return
        self.dismiss(val)


class NewBotModal(ModalScreen[tuple[str, str, str, str] | None]):
    """Modal dialog to create a specialized custom Bot (Grok Bot style)."""

    CSS = """
    NewBotModal {
        align: center middle;
    }
    #bot-modal-box {
        width: 74;
        height: auto;
        background: #1e293b;
        border: thick #f472b6;
        padding: 1 2;
    }
    .modal-title {
        text-style: bold;
        color: #f8fafc;
        margin-bottom: 1;
    }
    .modal-row {
        height: auto;
        margin-top: 1;
        align-horizontal: right;
    }
    """

    def compose(self) -> ComposeResult:
        with Vertical(id="bot-modal-box"):
            yield Label("新建专业职能智能体（参考 Grok Bot 角色分工）", classes="modal-title")
            yield Label("点名 ID（英文或简短标识，如 cost、cad、oa）：")
            yield Input(placeholder="例如: cost", id="bot-id-input")
            yield Label("显示名称（如：造价鉴定、OA开发、资料助手）：")
            yield Input(placeholder="例如: 造价鉴定", id="bot-name-input")
            yield Label("底层驱动引擎（填 agy / codex / grok / muse）：")
            yield Input(value="agy", id="bot-engine-input")
            yield Label("专属职责与边界提示词：")
            yield Input(placeholder="例如: 你专职负责水利工程定额与合同计价口径复核，原件只读...", id="bot-prompt-input")
            with Horizontal(classes="modal-row"):
                yield Button("取消", id="cancel-bot-btn")
                yield Button("创建并拉入工作总群", variant="primary", id="ok-bot-btn")

    @on(Button.Pressed, "#cancel-bot-btn")
    def _cancel(self) -> None:
        self.dismiss(None)

    @on(Button.Pressed, "#ok-bot-btn")
    def _confirm(self) -> None:
        bid = self.query_one("#bot-id-input", Input).value.strip().lstrip("@")
        name = self.query_one("#bot-name-input", Input).value.strip()
        eng = self.query_one("#bot-engine-input", Input).value.strip().lower()
        sp = self.query_one("#bot-prompt-input", Input).value.strip()
        if not bid or not name or eng not in ("grok", "agy", "codex", "muse"):
            return
        self.dismiss((bid, name, eng, sp))


def _copy_to_clipboard(text: str) -> bool:
    cmds = (["clip"],) if sys.platform == "win32" else (["pbcopy"], ["xclip", "-selection", "clipboard"], ["xsel", "--clipboard", "--input"])
    for cmd in cmds:
        if shutil.which(cmd[0]):
            try:
                enc = "utf-16le" if cmd[0] == "clip" else "utf-8"
                subprocess.run(cmd, input=text.encode(enc), check=True, timeout=3)
                return True
            except Exception:
                pass
    return False


def _send_desktop_notify(title: str, body: str) -> None:
    """Non-blocking desktop notification + terminal bell (macOS osascript / Linux notify-send)."""
    try:
        sys.stdout.write("\a")
        sys.stdout.flush()
    except Exception:
        pass
    clean_t = title.replace('"', "'")[:60]
    clean_b = body.replace('"', "'").replace("\n", " ")[:120]
    try:
        if sys.platform == "darwin" and shutil.which("osascript"):
            subprocess.Popen(
                ["osascript", "-e", f'display notification "{clean_b}" with title "{clean_t}" sound name "Glass"'],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        elif shutil.which("notify-send"):
            subprocess.Popen(
                ["notify-send", clean_t, clean_b],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
    except Exception:
        pass


class MonitorModal(ModalScreen[tuple[str, str] | None]):
    """Live Bot Observability & Precision-Control Dashboard (F2)."""

    CSS = """
    MonitorModal {
        align: center middle;
    }
    #mon-box {
        width: 92;
        max-height: 85%;
        background: #0f172a;
        border: thick #38bdf8;
        padding: 1 2;
    }
    .mon-title {
        text-style: bold;
        color: #f8fafc;
        margin-bottom: 1;
    }
    #mon-scroll {
        height: 1fr;
        background: #111827;
        border: solid #334155;
        padding: 1;
    }
    #mon-body {
        height: auto;
        color: #e2e8f0;
    }
    #mon-kill-row {
        height: auto;
        margin-top: 1;
    }
    .mon-btn {
        min-width: 14;
        height: 2;
        margin-right: 1;
    }
    """

    BINDINGS = [Binding("escape", "close_mon", "关闭", show=True)]

    def __init__(self, engine: RoomEngine) -> None:
        super().__init__()
        self.engine = engine

    def compose(self) -> ComposeResult:
        with Vertical(id="mon-box"):
            yield Label("📡 Bot 实时监控大屏（1s 自动刷新 · 静默 >45s 预警 · >120s 疑似卡死）", classes="mon-title")
            with VerticalScroll(id="mon-scroll"):
                yield Static("正在采集遥测数据...", id="mon-body")
            yield Horizontal(id="mon-kill-row")
            with Horizontal(classes="modal-row"):
                yield Button("🩺 四端连通自检", id="mon-doctor", classes="mon-btn")
                yield Button("⏹ 全部停止", id="mon-stop-all", variant="error", classes="mon-btn")
                yield Button("关闭 (Esc)", id="mon-close", variant="primary", classes="mon-btn")

    def on_mount(self) -> None:
        self._refresh_telemetry()
        self.set_interval(1.0, self._refresh_telemetry)

    def _refresh_telemetry(self) -> None:
        rows = self.engine.get_all_telemetry()
        lines: list[str] = []
        active_ids: list[str] = []
        for r in rows:
            st = r["state"]
            stall = r["stall_level"]
            if stall == "stalled":
                badge = f"🔴 疑似卡死 (静默 {int(r['silent_sec'])}s)"
            elif stall == "warn":
                badge = f"⚠️ 静默预警 ({int(r['silent_sec'])}s 无输出)"
            elif r["active"]:
                badge = f"🟡 运行中 ({int(r['elapsed_sec'])}s)"
            elif st == "error":
                badge = "🔴 最近异常"
            else:
                badge = "🟢 就绪待命"

            if r["active"]:
                active_ids.append(r["bot_id"])

            pid_str = f"PID:{r['pid']}" if r["pid"] else "PID:-"
            tool_str = f" | 工具: {r['current_tool'][:30]}" if r["current_tool"] else ""
            lines.append(
                f"▶ @{r['bot_id']} ({r['name']} · {r['engine']})  {badge}  [{pid_str}]{tool_str}\n"
                f"   统计: 成功 {r['calls_ok']} 次 / 异常 {r['calls_err']} 次 | 平均耗时 {r['avg_sec']:.1f}s | 状态: {r['detail'][:48]}"
            )
            if r["last_error"]:
                lines.append(f"   最近报错: {r['last_error'][:76]}")
            if r["recent_events"]:
                ev_tail = "  →  ".join(r["recent_events"][-3:])
                lines.append(f"   事件流: {ev_tail[:110]}")
            lines.append("")

        self.query_one("#mon-body", Static).update("\n".join(lines).strip())

        krow = self.query_one("#mon-kill-row", Horizontal)
        krow.remove_children()
        if active_ids:
            for bid in active_ids:
                krow.mount(Button(f"🔪 单杀 @{bid}", name=f"mon-kill:{bid}", variant="warning", classes="mon-btn"))
        else:
            krow.mount(Static("当前无活跃子进程，所有 Bot 均已就绪。"))

    def action_close_mon(self) -> None:
        self.dismiss(None)

    @on(Button.Pressed)
    def _on_btn(self, event: Button.Pressed) -> None:
        bid = event.button.id or ""
        bname = event.button.name or ""
        if bid == "mon-close":
            self.dismiss(None)
        elif bid == "mon-stop-all":
            self.dismiss(("stop_all", ""))
        elif bid == "mon-doctor":
            self.dismiss(("doctor", ""))
        elif bname.startswith("mon-kill:"):
            self.dismiss(("kill_bot", bname.split(":", 1)[1]))


class QuickPaletteModal(ModalScreen[tuple[str, str] | None]):
    """Alma/VSCode-style Ctrl+K quick switcher for rooms, DMs, and commands."""

    CSS = """
    QuickPaletteModal {
        align: center middle;
    }
    #pal-box {
        width: 72;
        max-height: 75%;
        background: #1e293b;
        border: thick #38bdf8;
        padding: 1 2;
    }
    #pal-list {
        height: 16;
        margin-top: 1;
        background: #0f172a;
        padding: 0 1;
    }
    .pal-item {
        width: 100%;
        height: 2;
        content-align: left middle;
        background: #1e293b;
        border: none;
        margin-top: 0;
    }
    """

    BINDINGS = [Binding("escape", "close_pal", "关闭", show=True)]

    def __init__(self, items: list[tuple[str, str, str]]) -> None:
        super().__init__()
        self.all_items = items
        self.filtered = list(items)

    def compose(self) -> ComposeResult:
        with Vertical(id="pal-box"):
            yield Label("⚡ 快速跳转与命令面板 (Ctrl+K · 输入过滤，回车执行首项)", classes="modal-title")
            yield Input(placeholder="搜索群聊、智能体单聊或命令（如 看板 / 记忆 / 监控 / 复制）...", id="pal-input")
            yield VerticalScroll(id="pal-list")

    def on_mount(self) -> None:
        self._render_items("")
        self.query_one("#pal-input", Input).focus()

    def _render_items(self, q: str) -> None:
        ql = q.strip().lower()
        self.filtered = [it for it in self.all_items if not ql or ql in it[0].lower() or ql in it[2].lower()]
        box = self.query_one("#pal-list", VerticalScroll)
        box.remove_children()
        for idx, (lbl, kind, payload) in enumerate(self.filtered[:20]):
            box.mount(Button(lbl, name=f"pal:{idx}", classes="pal-item"))

    @on(Input.Changed, "#pal-input")
    def _on_q(self, event: Input.Changed) -> None:
        self._render_items(event.value)

    @on(Input.Submitted, "#pal-input")
    def _on_enter(self) -> None:
        if self.filtered:
            _, kind, payload = self.filtered[0]
            self.dismiss((kind, payload))

    @on(Button.Pressed)
    def _on_pick(self, event: Button.Pressed) -> None:
        bname = event.button.name or ""
        if bname.startswith("pal:"):
            idx = int(bname.split(":", 1)[1])
            if 0 <= idx < len(self.filtered):
                _, kind, payload = self.filtered[idx]
                self.dismiss((kind, payload))

    def action_close_pal(self) -> None:
        self.dismiss(None)


class NewCardModal(ModalScreen[tuple[str, str, str] | None]):
    """Zero-CLI modal to create a Kanban board card (Alma Boards)."""

    CSS = """
    NewCardModal { align: center middle; }
    #card-modal-box {
        width: 68; height: auto; background: #162033;
        border: thick #38bdf8; padding: 1 2;
    }
    """

    def compose(self) -> ComposeResult:
        with Vertical(id="card-modal-box"):
            yield Label("📋 新建看板任务卡片", classes="modal-title")
            yield Label("卡片标题：")
            yield Input(placeholder="例如：复核人行道压膜混凝土面积", id="card-title-inp")
            yield Label("指派给（agy / codex / grok / muse）：")
            yield Input(value="agy", id="card-assignee-inp")
            yield Label("详细执行要求（可选）：")
            yield Input(placeholder="输入具体文件路径或验收标准...", id="card-body-inp")
            with Horizontal(classes="modal-row"):
                yield Button("取消", id="card-cancel")
                yield Button("创建卡片", variant="primary", id="card-ok")

    def on_mount(self) -> None:
        self.query_one("#card-title-inp", Input).focus()

    @on(Button.Pressed, "#card-cancel")
    def _cancel(self) -> None:
        self.dismiss(None)

    @on(Button.Pressed, "#card-ok")
    def _ok(self) -> None:
        t = self.query_one("#card-title-inp", Input).value.strip()
        a = self.query_one("#card-assignee-inp", Input).value.strip().lstrip("@") or "agy"
        b = self.query_one("#card-body-inp", Input).value.strip()
        if not t:
            return
        self.dismiss((t, a, b or t))


class NewMemoryModal(ModalScreen[tuple[str, str] | None]):
    """Zero-CLI modal to add a transparent persistent memory (Alma Memory)."""

    CSS = """
    NewMemoryModal { align: center middle; }
    #mem-modal-box {
        width: 68; height: auto; background: #162033;
        border: thick #a78bfa; padding: 1 2;
    }
    """

    def compose(self) -> ComposeResult:
        with Vertical(id="mem-modal-box"):
            yield Label("🧠 新增本地透明记忆（跨会话自动注入）", classes="modal-title")
            yield Label("作用域（输入 global 为全局生效，留空为仅当前群生效）：")
            yield Input(placeholder="留空=本群；填 global=全局", id="mem-scope-inp")
            yield Label("记忆内容（口径、偏好、约束等）：")
            yield Input(placeholder="例如：所有原始工程图纸严格只读，交付表格统一放 deliverables", id="mem-content-inp")
            with Horizontal(classes="modal-row"):
                yield Button("取消", id="mem-cancel")
                yield Button("保存记忆", variant="primary", id="mem-ok")

    def on_mount(self) -> None:
        self.query_one("#mem-content-inp", Input).focus()

    @on(Button.Pressed, "#mem-cancel")
    def _cancel(self) -> None:
        self.dismiss(None)

    @on(Button.Pressed, "#mem-ok")
    def _ok(self) -> None:
        sc = self.query_one("#mem-scope-inp", Input).value.strip().lower()
        ct = self.query_one("#mem-content-inp", Input).value.strip()
        if not ct:
            return
        self.dismiss(("global" if sc == "global" else "room", ct))


class HelpModal(ModalScreen[None]):
    """Clean scrollable shortcut & command help modal (F1) without cluttering chat history."""

    CSS = """
    HelpModal { align: center middle; }
    #help-box {
        width: 92; max-height: 85%; background: #0f172a;
        border: thick #38bdf8; padding: 1 2;
    }
    #help-scroll { height: 1fr; background: #111827; padding: 1; }
    """
    BINDINGS = [Binding("escape", "close_help", "关闭", show=True)]

    def compose(self) -> ComposeResult:
        with Vertical(id="help-box"):
            yield Label("❓ BotTeam 快捷键与指令速查 (Esc 关闭)", classes="modal-title")
            with VerticalScroll(id="help-scroll"):
                yield Markdown(HELP_TEXT)
            with Horizontal(classes="modal-row"):
                yield Button("关闭 (Esc)", variant="primary", id="help-close")

    def action_close_help(self) -> None:
        self.dismiss(None)

    @on(Button.Pressed, "#help-close")
    def _close(self) -> None:
        self.dismiss(None)


class MessageBubble(Vertical):
    """Single persisted or live-streaming chat card."""

    def __init__(
        self,
        sender_label: str,
        border_color: str,
        content: str,
        meta_line: str = "",
        status_line: str = "",
        bubble_id: str | None = None,
    ) -> None:
        super().__init__(id=bubble_id, classes="msg-bubble")
        self.sender_label = sender_label
        self.border_color = border_color
        self.initial_content = content
        self.initial_meta = meta_line
        self.initial_status = status_line
        self._last_render_ts = 0.0

    def compose(self) -> ComposeResult:
        header = Static(self._format_header(self.initial_meta), classes="msg-header")
        yield header
        status = Static(self.initial_status, classes="msg-status")
        status.display = bool(self.initial_status)
        yield status
        yield Markdown(self.initial_content or "…", classes="msg-body")

    def on_mount(self) -> None:
        self.styles.border = ("heavy", self.border_color)

    def _format_header(self, meta: str) -> Text:
        t = Text()
        t.append(f" {self.sender_label} ", style=f"bold {self.border_color}")
        if meta:
            t.append(f"  {meta}", style="#94a3b8")
        return t

    def update_live(self, snap: StreamSnapshot, force: bool = False) -> None:
        now = time.monotonic()
        if not force and not snap.done and (now - self._last_render_ts) < 0.12:
            return
        self._last_render_ts = now

        meta_parts = [f"引擎:{snap.bot.engine}", f"⏱ {snap.elapsed_sec:.1f}s"]
        if snap.tool_activity:
            meta_parts.append(f"🔧 {snap.tool_activity}")
        if not snap.done:
            meta_parts.append("⚡ 实时流式生成中")

        header_w = self.query_one(".msg-header", Static)
        header_w.update(self._format_header(" | ".join(meta_parts)))

        status_w = self.query_one(".msg-status", Static)
        if not snap.done and snap.thinking:
            status_w.update(f"💭 {snap.thinking}")
            status_w.display = True
        else:
            status_w.display = False

        body_w = self.query_one(".msg-body", Markdown)
        if snap.done and not snap.ok:
            body_w.update(f"⚠️ **执行未完成**：{snap.error or snap.text or '已中断'}")
        else:
            body_w.update(snap.text if snap.text else ("*正在思考与调度本机工具…*" if not snap.done else ""))


class BotTeamApp(App[None]):
    """Full-screen multi-agent collaboration terminal modeled after Grok Bot."""

    TITLE = "BotTeam · 多智能体协同终端"
    CSS = """
    Screen {
        background: #0f172a;
        color: #e2e8f0;
    }
    #topbar {
        height: 3;
        background: #0b1120;
        border-bottom: solid #1e293b;
        padding: 0 1;
        align-vertical: middle;
    }
    #room-banner {
        width: 1fr;
        content-align: left middle;
        height: 3;
    }
    .top-btn {
        min-width: 11;
        height: 3;
        margin-left: 1;
    }
    #main-area {
        height: 1fr;
    }
    #sidebar {
        width: 29;
        background: #0b1120;
        border-right: solid #1e293b;
        padding: 1 1;
    }
    #group-list, #dm-list, #live-status-lines, #member-toggles, #board-cards-list, #memory-items-list {
        height: auto;
    }
    .sec-title {
        color: #64748b;
        text-style: bold;
        margin: 1 0 0 0;
    }
    .nav-btn {
        width: 100%;
        margin-top: 0;
        content-align: left middle;
        background: #111827;
        color: #cbd5e1;
        border: none;
        height: 2;
    }
    .nav-btn:hover {
        background: #1e293b;
        color: #f8fafc;
    }
    .nav-btn.-active {
        background: #0369a1;
        color: #ffffff;
        text-style: bold;
    }
    .nav-btn.-attention {
        background: #78350f;
        color: #fde68a;
        text-style: bold;
    }
    #action-prompt-bar {
        height: auto;
        max-height: 3;
        background: #172554;
        padding: 0 1;
        margin-bottom: 0;
        align-vertical: middle;
    }
    .act-btn {
        min-width: 10;
        height: 2;
        margin-right: 1;
        background: #1d4ed8;
        color: #f8fafc;
        border: none;
    }
    #jump-bottom-btn {
        width: 100%;
        height: 1;
        background: #0369a1;
        color: #f8fafc;
        border: none;
        display: none;
    }
    .add-btn {
        width: 100%;
        margin-top: 1;
        height: 2;
        background: #111827;
        color: #38bdf8;
        border: none;
    }
    #bot-status-box {
        margin-top: 1;
        padding-top: 1;
        border-top: solid #1e293b;
        height: auto;
    }
    .status-line {
        height: 1;
        color: #cbd5e1;
    }
    #center-col {
        width: 1fr;
        height: 1fr;
    }
    #chat-scroll {
        height: 1fr;
        padding: 1 2;
        background: #0f172a;
    }
    .msg-bubble {
        height: auto;
        background: #162033;
        padding: 0 1 1 1;
        margin-bottom: 1;
    }
    .msg-bubble.-user {
        background: #172554;
    }
    .msg-bubble.-system {
        background: #111827;
        color: #94a3b8;
        padding: 0 1;
    }
    .msg-header {
        height: 1;
        margin-bottom: 0;
    }
    .msg-status {
        height: auto;
        color: #fbbf24;
        margin-bottom: 0;
    }
    .msg-body {
        height: auto;
        margin: 0;
    }
    #composer-area {
        height: auto;
        background: #0b1120;
        border-top: solid #1e293b;
        padding: 0 1 1 1;
    }
    #quick-tags {
        height: 2;
        margin-top: 0;
        align-vertical: middle;
    }
    .tag-btn {
        min-width: 8;
        height: 2;
        margin-right: 1;
        background: #162033;
        color: #7dd3fc;
        border: none;
    }
    #input-row {
        height: 3;
    }
    #chat-input {
        width: 1fr;
    }
    #send-btn {
        min-width: 10;
        margin-left: 1;
    }
    #inspector {
        width: 38;
        background: #0b1120;
        border-left: solid #1e293b;
        padding: 0 1;
    }
    #task-tracker-card {
        background: #162033;
        border: solid #0369a1;
        padding: 0 1;
        margin-bottom: 1;
        height: auto;
    }
    .card-row {
        height: auto;
        background: #162033;
        margin-bottom: 1;
        padding: 0 1;
    }
    .card-row-title {
        height: auto;
        color: #e2e8f0;
    }
    .card-row-btns {
        height: 2;
        margin-top: 0;
    }
    .mini-btn {
        min-width: 6;
        height: 2;
        margin-right: 1;
        background: #1e293b;
        color: #7dd3fc;
        border: none;
    }
    .member-btn {
        width: 100%;
        height: 2;
        border: none;
        margin-top: 0;
        content-align: left middle;
        background: #162033;
    }
    .util-btn {
        width: 100%;
        height: 3;
        margin-top: 1;
    }
    """

    BINDINGS = [
        Binding("escape", "stop_agents", "停止", show=True),
        Binding("f1", "open_help", "帮助", show=True),
        Binding("f2", "open_monitor", "监控", show=True),
        Binding("ctrl+k", "open_palette", "快捷面板", show=True),
        Binding("f3", "prev_room", "上群", show=False),
        Binding("f4", "next_room", "下群", show=False),
        Binding("alt+1", "switch_group_1", "群1", show=False),
        Binding("alt+2", "switch_group_2", "群2", show=False),
        Binding("alt+3", "switch_group_3", "群3", show=False),
        Binding("alt+4", "switch_group_4", "群4", show=False),
        Binding("alt+5", "switch_group_5", "群5", show=False),
        Binding("ctrl+w", "toggle_write", "只读/可写", show=True),
        Binding("ctrl+b", "toggle_inspector", "侧栏", show=True),
        Binding("ctrl+n", "new_room", "新建群", show=True),
        Binding("ctrl+r", "rename_room", "改名", show=False),
        Binding("ctrl+l", "clear_chat", "清空", show=False),
        Binding("ctrl+q", "quit", "退出", show=True),
    ]

    def __init__(self, initial_cwd: Path | None = None, initial_room: str = "main") -> None:
        super().__init__()
        self.initial_cwd = (initial_cwd or Path.cwd()).resolve()
        self.store = TeamStore(default_cwd=self.initial_cwd)
        # Align main room cwd to current launch directory if explicitly provided
        if initial_cwd is not None:
            main_room = self.store.get_room("main")
            if main_room and main_room.cwd != str(self.initial_cwd):
                self.store.update_room_cwd("main", str(self.initial_cwd))
        self.current_room_id = initial_room
        self.bot_states: dict[str, tuple[str, str]] = {}  # bot_id -> (kind, detail)
        self.live_bubbles: dict[str, MessageBubble] = {}
        self._last_rendered_msg_id: int = 0
        self._last_task_stamp: str = ""
        self._busy_since: float | None = None
        self.notify_enabled: bool = True
        self._stall_notified: set[str] = set()
        self.input_history: list[str] = []
        self.history_idx: int = -1
        self._running_tasks: set[asyncio.Task[Any]] = set()
        self.engine = RoomEngine(
            store=self.store,
            on_bot_state=self._handle_bot_state,
            on_stream_update=self._handle_stream_update,
            on_message_saved=self._handle_message_saved,
            on_task_updated=self._handle_task_updated,
        )

    def compose(self) -> ComposeResult:
        with Horizontal(id="topbar"):
            yield Static("", id="room-banner")
            yield Button("📡 监控", id="top-monitor-btn", classes="top-btn")
            yield Button("🔒 只读", id="write-toggle-btn", classes="top-btn", variant="success")
            yield Button("📋 侧栏", id="insp-toggle-btn", classes="top-btn")

        with Horizontal(id="main-area"):
            with VerticalScroll(id="sidebar"):
                yield Label("群聊空间 (Alt+1~5)", classes="sec-title")
                yield Vertical(id="group-list")
                yield Button("+ 新建项目群", id="new-room-btn", classes="add-btn")
                yield Label("智能体单聊 (DIRECT)", classes="sec-title")
                yield Vertical(id="dm-list")
                yield Button("+ 新建职能 Bot", id="new-bot-btn", classes="add-btn")
                with Vertical(id="bot-status-box"):
                    yield Label("实时监控 (F2大屏)", classes="sec-title")
                    yield Vertical(id="live-status-lines")

            with Vertical(id="center-col"):
                yield VerticalScroll(id="chat-scroll")
                yield Button("⬇️ 回到最新消息", id="jump-bottom-btn")
                with Vertical(id="composer-area"):
                    yield Horizontal(id="action-prompt-bar")
                    with Horizontal(id="quick-tags"):
                        yield Button("@grok", id="tag-grok", classes="tag-btn")
                        yield Button("@agy", id="tag-agy", classes="tag-btn")
                        yield Button("@codex", id="tag-codex", classes="tag-btn")
                        yield Button("@all", id="tag-all", classes="tag-btn")
                        yield Button("📋 复制", id="tag-copy", classes="tag-btn")
                        yield Button("🔄 重试", id="tag-retry", classes="tag-btn")
                        yield Button("⚡ Ctrl+K", id="tag-palette", classes="tag-btn")
                        yield Button("❓ F1", id="tag-help", classes="tag-btn")
                    with Horizontal(id="input-row"):
                        yield Input(
                            placeholder="直接发消息由当前总管（@agy）统筹；/coord 切换总管；Ctrl+K 快捷面板；F2 监控大屏",
                            id="chat-input",
                        )
                        yield Button("发送 ⏎", id="send-btn", variant="primary")

            with Vertical(id="inspector"):
                with TabbedContent(initial="tab-board"):
                    with TabPane("📋 看板", id="tab-board"):
                        with VerticalScroll():
                            yield Label("总管闭环跟踪", classes="sec-title")
                            yield Static("暂无跟踪中的任务", id="task-tracker-card")
                            yield Label("四列任务卡片 (可点击操作)", classes="sec-title")
                            yield Vertical(id="board-cards-list")
                            yield Button("+ 新建看板卡片", id="btn-new-card", classes="add-btn")
                    with TabPane("🧠 记忆", id="tab-mem"):
                        with VerticalScroll():
                            yield Label("本地透明记忆 (跨会话生效)", classes="sec-title")
                            yield Vertical(id="memory-items-list")
                            yield Button("+ 新增透明记忆", id="btn-new-mem", classes="add-btn")
                    with TabPane("⚙️ 设置", id="tab-cfg"):
                        with VerticalScroll():
                            yield Label("房间与预算", classes="sec-title")
                            yield Static("", id="inspector-info")
                            yield Button("⚡ 放宽预算 (+4次)", id="btn-bump-budget", classes="util-btn")
                            yield Button("👑 切换总管 (agy/grok/codex)", id="btn-cycle-coord", classes="util-btn")
                            yield Label("群内参与成员（点击开关）", classes="sec-title")
                            yield Vertical(id="member-toggles")
                            yield Label("快捷工具", classes="sec-title")
                            yield Button("✏️ 修改当前群名 (Ctrl+R)", id="btn-rename-room", classes="util-btn")
                            yield Button("⏹ 停止全部运行 (Esc)", id="stop-btn", variant="error", classes="util-btn")
                            yield Button("🩺 四端连通性自检", id="btn-doctor", classes="util-btn")
                            yield Button("🔓 授权 Muse 辅助功能", id="btn-ax", classes="util-btn")
                            yield Button("🧹 清空本房间记录", id="btn-clear", classes="util-btn")

        yield Footer()

    def on_mount(self) -> None:
        for b in self.store.list_bots():
            self.bot_states[b.bot_id] = ("idle", "就绪")
        self._load_room(self.current_room_id)
        self.set_interval(1.0, self._tick_live_ui)
        self.query_one("#chat-input", Input).focus()

    def _tick_live_ui(self) -> None:
        """1s heartbeat: updates topbar elapsed timer & syncs any new DB messages/tasks."""
        active_bots = [bid for bid, (k, _) in self.bot_states.items() if k not in ("idle", "error")]
        if active_bots or self.engine.is_room_busy(self.current_room_id):
            if self._busy_since is None:
                self._busy_since = time.monotonic()
        else:
            self._busy_since = None

        self._refresh_banner_only()
        self._refresh_status_lines()

        tel_rows = self.engine.get_all_telemetry()
        stalled_now = [r for r in tel_rows if r["stall_level"] in ("warn", "stalled")]
        if stalled_now:
            self._refresh_action_prompt_bar(self.current_room_id)
            for r in stalled_now:
                key = f"{r['bot_id']}:{r['stall_level']}"
                if r["stall_level"] == "stalled" and key not in self._stall_notified:
                    self._stall_notified.add(key)
                    if self.notify_enabled:
                        _send_desktop_notify("BotTeam 卡死预警", f"@{r['bot_id']} 已连续 {int(r['silent_sec'])}s 无输出，可按 F2 单杀或重试")
        else:
            self._stall_notified.clear()

        # Sync any messages written to SQLite not yet mounted in chat_scroll
        new_msgs = self.store.get_messages(self.current_room_id, limit=50, after_id=self._last_rendered_msg_id)
        if new_msgs:
            bots_map = {b.bot_id: b for b in self.store.list_bots()}
            scroll = self.query_one("#chat-scroll", VerticalScroll)
            for m in new_msgs:
                self._last_rendered_msg_id = max(self._last_rendered_msg_id, m.msg_id)
                scroll.mount(self._build_bubble_from_msg(m, bots_map))
            scroll.scroll_end(animate=False)

        # Sync task tracker card if updated
        latest_t = self.store.get_latest_task(self.current_room_id, active_only=False)
        stamp = f"{latest_t.task_id}:{latest_t.updated_at}:{latest_t.status}:{latest_t.round_num}" if latest_t else "none"
        if stamp != self._last_task_stamp:
            self._last_task_stamp = stamp
            self._render_task_tracker(latest_t)

    def _refresh_navigation(self) -> None:
        group_box = self.query_one("#group-list", Vertical)
        group_box.remove_children()
        groups = self.store.list_rooms(kind="group")
        scored = []
        for idx, r in enumerate(groups):
            needs, badge = self.store.room_needs_attention(r.room_id)
            scored.append((0 if needs else 1, idx, r, needs, badge))
        scored.sort(key=lambda x: (x[0], x[1]))
        for _, _, r, needs, badge in scored:
            label = f"{badge} #{r.name}" if needs else f"# {r.name}"
            btn = Button(label, name=f"nav-room:{r.room_id}", classes="nav-btn")
            if r.room_id == self.current_room_id:
                btn.add_class("-active")
            elif needs:
                btn.add_class("-attention")
            group_box.mount(btn)

        dm_box = self.query_one("#dm-list", Vertical)
        dm_box.remove_children()
        cur_room = self.store.get_room(self.current_room_id)
        cur_coord = cur_room.coordinator_id if (cur_room and cur_room.kind == "group") else ""
        for b in self.store.list_bots():
            dm_id = f"dm:{b.bot_id}"
            crown = "👑 " if b.bot_id == cur_coord else ""
            btn = Button(f"{crown}@{b.bot_id} · {b.name}", name=f"nav-dm:{b.bot_id}", classes="nav-btn")
            if dm_id == self.current_room_id:
                btn.add_class("-active")
            dm_box.mount(btn)

        self._refresh_status_lines()
        self._refresh_inspector()

    def _refresh_status_lines(self) -> None:
        box = self.query_one("#live-status-lines", Vertical)
        icons = {
            "idle": "🟢",
            "working": "🟡",
            "thinking": "💭",
            "tool": "🔧",
            "streaming": "✍️",
            "error": "🔴",
        }
        lines = []
        for r in self.engine.get_all_telemetry():
            kind = r["state"]
            ic = icons.get(kind, "🟢")
            if r["stall_level"] == "stalled":
                ic = "🔴"
                det = f"卡死? 静{int(r['silent_sec'])}s"
            elif r["stall_level"] == "warn":
                ic = "⚠️"
                det = f"{int(r['elapsed_sec'])}s 静{int(r['silent_sec'])}s"
            elif r["active"]:
                det = f"{int(r['elapsed_sec'])}s {r['detail'][:10]}"
            else:
                det = f"就绪({r['calls_ok']}✓)" if r["calls_ok"] else r["detail"][:12]
            lines.append(f"{ic} @{r['bot_id']:<6} {det}")
        existing = list(box.query(".status-summary"))
        summary_txt = "\n".join(lines)
        if existing and isinstance(existing[0], Static):
            existing[0].update(summary_txt)
        else:
            box.remove_children()
            box.mount(Static(summary_txt, classes="status-summary"))

    def _refresh_banner_only(self) -> None:
        room = self.store.get_room(self.current_room_id)
        if not room:
            return
        prefix = "#" if room.kind == "group" else "💬"
        banner = Text()
        banner.append(f" {prefix} {room.name} ", style="bold #f8fafc on #0369a1")
        active_bots = [f"@{bid}" for bid, (k, _) in self.bot_states.items() if k not in ("idle", "error")]
        if self._busy_since is not None:
            secs = int(time.monotonic() - self._busy_since)
            who = "、".join(active_bots) if active_bots else "总管调度中"
            banner.append(f"  ⚡ 运行中 {secs}s ({who}) ", style="bold #fbbf24")
        else:
            banner.append("  🟢 待命 ", style="#4ade80")
        used_c, cap_c = self.engine.get_room_budget_usage(room.room_id)
        banner.append(f" ⚡预算 {used_c}/{cap_c} ", style="#38bdf8" if used_c < cap_c else "bold #f87171")
        banner.append(f" 📁 {room.cwd}", style="#94a3b8")
        self.query_one("#room-banner", Static).update(banner)

    def _refresh_header_and_inspector(self) -> None:
        room = self.store.get_room(self.current_room_id)
        if not room:
            return
        self._refresh_banner_only()

        wbtn = self.query_one("#write-toggle-btn", Button)
        if room.write_enabled:
            wbtn.label = "✏️ 可写"
            wbtn.variant = "warning"
        else:
            wbtn.label = "🔒 只读"
            wbtn.variant = "success"

        inp = self.query_one("#chat-input", Input)
        if room.kind == "group":
            inp.placeholder = f"在 #{room.name} 发言（默认 @{room.coordinator_id} 总管统筹；支持 @agy @codex @muse @all 点名）"
        else:
            inp.placeholder = f"与 {room.name} 连续单聊（自动保持跨轮记忆）..."

        self._refresh_inspector()

    def _refresh_inspector(self) -> None:
        room = self.store.get_room(self.current_room_id)
        if not room:
            return
        deliv_dir = room_deliverables_dir(room.room_id)
        info = (
            f"类型: {'群聊闭环协同' if room.kind == 'group' else '1v1 独立单聊'}\n"
            f"总管: @{room.coordinator_id}\n"
            f"权限: {'工作区+交付目录可写' if room.write_enabled else '原件只读 / 交付目录可写'}\n"
            f"预算上限: {room.budget_max_calls} 次调用 / {room.budget_max_sec}s\n"
            f"原目录:\n{room.cwd}\n"
            f"交付目录:\n{deliv_dir}"
        )
        self.query_one("#inspector-info", Static).update(info)
        self._render_task_tracker(self.store.get_latest_task(room.room_id, active_only=False))
        self._render_board_and_memories(room.room_id)
        self._refresh_action_prompt_bar(room.room_id)

        toggles = self.query_one("#member-toggles", Vertical)
        toggles.remove_children()
        current_ids = {m.bot_id for m in self.store.get_room_members(room.room_id)}
        for b in self.store.list_bots():
            checked = "✓" if b.bot_id in current_ids else " "
            btn = Button(
                f"[{checked}] @{b.bot_id} ({b.name})",
                name=f"mem-toggle:{b.bot_id}",
                classes="member-btn",
                disabled=(room.kind == "dm"),
            )
            toggles.mount(btn)

    def _render_task_tracker(self, task: TrackedTask | None) -> None:
        card = self.query_one("#task-tracker-card", Static)
        deliv_dir = room_deliverables_dir(self.current_room_id)
        disk_files = sorted(
            [p.name for p in deliv_dir.iterdir() if p.is_file() and not p.name.startswith(".")]
        )
        if not task:
            extra = f"\n已落盘交付物: {', '.join(disk_files)}" if disk_files else ""
            card.update(f"当前尚无活动任务看板\n（发消息后由 @grok 自动建立并连续跟踪）{extra}")
            return

        st_map = {
            "in_progress": f"🟡 闭环跟踪中 (第{task.round_num}轮)",
            "waiting_user": "⏸ 等待你确认",
            "completed": f"✅ 已闭环完成 (共{task.round_num}轮)",
        }
        step_icons = {
            "done": "✅",
            "in_progress": "🟡",
            "rework": "🔄",
            "pending": "⬜",
        }
        lines = [f"【{task.title}】", f"状态: {st_map.get(task.status, task.status)}"]
        if task.constraints:
            lines.append("口径约束:")
            for c in task.constraints[-4:]:
                short_c = c if len(c) <= 28 else c[:27] + "…"
                lines.append(f" • {short_c}")
        if task.steps:
            lines.append("分工进度:")
            for s in task.steps:
                ic = step_icons.get(str(s.get("status", "pending")), "⬜")
                owner = s.get("owner", "?")
                stitle = s.get("title", "")
                note = f" ({s.get('note')})" if s.get("note") else ""
                lines.append(f" {ic} @{owner}: {stitle}{note}")
        shown_files = disk_files or [Path(p).name for p in task.deliverables]
        if shown_files:
            lines.append("已生成交付文件:")
            for fn in shown_files[:5]:
                lines.append(f" 📄 {fn}")
        card.update("\n".join(lines))

    def _render_board_and_memories(self, room_id: str) -> None:
        cards = self.store.list_board_cards(room_id)
        b_list = self.query_one("#board-cards-list", Vertical)
        b_list.remove_children()
        if not cards:
            b_list.mount(Static("暂无看板卡片，点击下方「+ 新建看板卡片」创建。"))
        else:
            col_ic = {"doing": "🟡进行中", "review": "👀待验收", "todo": "⬜待办", "done": "✅完成"}
            for c in cards[:12]:
                ny = " 🔔" if c.needs_you else ""
                row = Vertical(classes="card-row")
                row_lbl = Static(f"{col_ic.get(c.col, c.col)}{ny} #{c.card_id} @{c.assignee}\n{c.title}", classes="card-row-title")
                btn_bar = Horizontal(classes="card-row-btns")
                b_list.mount(row)
                row.mount(row_lbl)
                row.mount(btn_bar)
                if c.col in ("todo", "review"):
                    btn_bar.mount(Button("▶ 执行", name=f"act-card-run:{c.card_id}", classes="mini-btn"))
                if c.col != "done":
                    btn_bar.mount(Button("✔️ 验收", name=f"act-card-done:{c.card_id}", classes="mini-btn"))
                btn_bar.mount(Button("✕ 删", name=f"act-card-del:{c.card_id}", classes="mini-btn"))

        mems = self.store.list_memories(room_id)
        m_list = self.query_one("#memory-items-list", Vertical)
        m_list.remove_children()
        if not mems:
            m_list.mount(Static("暂无透明记忆，点击下方「+ 新增透明记忆」添加。"))
        else:
            for m in mems[-12:]:
                tag = "全局" if m.scope == "global" else "本群"
                row = Vertical(classes="card-row")
                m_list.mount(row)
                row.mount(Static(f"#{m.mem_id} [{tag}] {m.content}", classes="card-row-title"))
                btn_bar = Horizontal(classes="card-row-btns")
                row.mount(btn_bar)
                btn_bar.mount(Button("✕ 删除", name=f"act-mem-del:{m.mem_id}", classes="mini-btn"))

    def _refresh_action_prompt_bar(self, room_id: str) -> None:
        """Alma Ask-User-to-Buttons: surface one-click approval/review buttons when needed."""
        bar = self.query_one("#action-prompt-bar", Horizontal)
        bar.remove_children()
        actions: list[tuple[str, str]] = []

        for r in self.engine.get_all_telemetry():
            if r["stall_level"] in ("warn", "stalled"):
                actions.append((f"🔪 终止卡顿@{r['bot_id']}({int(r['silent_sec'])}s)", f"act-kill-bot:{r['bot_id']}"))

        review_cards = [c for c in self.store.list_board_cards(room_id) if c.col == "review"]
        for c in review_cards[:2]:
            actions.append((f"✔️ 验收卡片#{c.card_id}", f"act-card-done:{c.card_id}"))
            actions.append((f"🔄 重做#{c.card_id}", f"act-card-run:{c.card_id}"))

        t = self.store.get_latest_task(room_id, active_only=False)
        if t and t.status == "waiting_user":
            actions.append(("✅ 确认继续", "act-send:继续执行"))
            actions.append(("⚡ 预算+4次", "act-budget-bump"))
            actions.append(("🔓 切换可写", "act-toggle-write"))

        msgs = self.store.get_messages(room_id, limit=1)
        if msgs and msgs[-1].sender_kind == "bot":
            tail = msgs[-1].content.strip()[-120:]
            if any(k in tail for k in ("是否", "请确认", "确认吗", "同意吗", "继续吗", "？", "?")):
                if not any(a[1] == "act-send:继续执行" for a in actions):
                    actions.append(("✅ 同意，直接执行", "act-send:同意，请直接执行并给出结果"))
                    actions.append(("⏸ 暂不执行", "act-send:暂不执行，先停在这里"))

        if not actions:
            bar.display = False
            return
        bar.display = True
        for lbl, act_name in actions[:5]:
            bar.mount(Button(lbl, name=act_name, classes="act-btn"))

    def _handle_task_updated(self, room_id: str, task: TrackedTask | None) -> None:
        if room_id == self.current_room_id:
            self._render_task_tracker(task)

    def _load_room(self, room_id: str) -> None:
        room = self.store.get_room(room_id)
        if not room:
            return
        self.current_room_id = room_id
        self.live_bubbles.clear()
        self._refresh_navigation()
        self._refresh_header_and_inspector()

        scroll = self.query_one("#chat-scroll", VerticalScroll)
        scroll.remove_children()
        bots_map = {b.bot_id: b for b in self.store.list_bots()}
        self._last_rendered_msg_id = 0
        for msg in self.store.get_messages(room_id, limit=120):
            self._last_rendered_msg_id = max(self._last_rendered_msg_id, msg.msg_id)
            scroll.mount(self._build_bubble_from_msg(msg, bots_map))
        scroll.scroll_end(animate=False)

    def _build_bubble_from_msg(self, msg: ChatMessage, bots_map: dict[str, BotProfile]) -> MessageBubble:
        if msg.sender_kind == "user":
            label = "你 (You)"
            color = "#3b82f6"
            meta = msg.created_at[-8:]
        elif msg.sender_kind == "system":
            label = "系统通知"
            color = "#64748b"
            meta = msg.created_at[-8:]
        else:
            bp = bots_map.get(msg.sender_id)
            color = bp.color if bp else "#10b981"
            eng = bp.engine if bp else msg.sender_id
            label = f"@{msg.sender_id} · {msg.sender_name}"
            parts = [f"引擎:{eng}"]
            if msg.elapsed_sec > 0:
                parts.append(f"⏱ {msg.elapsed_sec:.1f}s")
            if msg.tool_log:
                parts.append(f"🔧 {msg.tool_log}")
            parts.append(msg.created_at[-8:])
            meta = " | ".join(parts)
        bubble = MessageBubble(label, color, msg.content, meta_line=meta)
        if msg.sender_kind == "user":
            bubble.add_class("-user")
        elif msg.sender_kind == "system":
            bubble.add_class("-system")
        return bubble

    def _smart_scroll_end(self) -> None:
        """Alma Smart Auto-Scroll: follow stream only if user is near bottom; else show jump button."""
        scroll = self.query_one("#chat-scroll", VerticalScroll)
        jbtn = self.query_one("#jump-bottom-btn", Button)
        if scroll.scroll_y >= max(0.0, scroll.max_scroll_y - 4.0):
            scroll.scroll_end(animate=False)
            jbtn.display = False
        else:
            jbtn.display = True

    # --- Engine callbacks ---
    def _handle_bot_state(self, bot_id: str, kind: str, detail: str) -> None:
        self.bot_states[bot_id] = (kind, detail)
        self._refresh_status_lines()

    def _handle_stream_update(self, snap: StreamSnapshot) -> None:
        if snap.room_id != self.current_room_id:
            return
        scroll = self.query_one("#chat-scroll", VerticalScroll)
        bubble = self.live_bubbles.get(snap.stream_id)
        if bubble is None and not snap.done:
            bubble = MessageBubble(
                sender_label=f"@{snap.bot.bot_id} · {snap.bot.name}",
                border_color=snap.bot.color,
                content="",
                meta_line=f"引擎:{snap.bot.engine} | ⚡ 启动中",
                status_line=f"💭 {snap.thinking}" if snap.thinking else "",
            )
            self.live_bubbles[snap.stream_id] = bubble
            scroll.mount(bubble)
            self._smart_scroll_end()
        elif bubble is not None:
            bubble.update_live(snap, force=snap.done)
            if snap.done:
                self.live_bubbles.pop(snap.stream_id, None)
                bubble.remove()
            else:
                self._smart_scroll_end()

    def _handle_message_saved(self, msg: ChatMessage) -> None:
        if msg.room_id != self.current_room_id:
            return
        if msg.msg_id <= self._last_rendered_msg_id:
            return
        self._last_rendered_msg_id = msg.msg_id
        bots_map = {b.bot_id: b for b in self.store.list_bots()}
        scroll = self.query_one("#chat-scroll", VerticalScroll)
        scroll.mount(self._build_bubble_from_msg(msg, bots_map))
        self._smart_scroll_end()
        self._render_board_and_memories(self.current_room_id)
        self._refresh_action_prompt_bar(self.current_room_id)
        self._refresh_navigation()
        if self.notify_enabled and msg.sender_kind == "bot" and msg.elapsed_sec >= 15.0:
            _send_desktop_notify(f"BotTeam · @{msg.sender_id} 已完成", msg.content.strip()[:90])
        elif self.notify_enabled and msg.sender_kind == "system" and ("待验收" in msg.content or "预算熔断" in msg.content):
            _send_desktop_notify("BotTeam 需要你确认", msg.content.strip()[:90])

    def _post_system_notice(self, text: str) -> None:
        msg = self.store.add_message(self.current_room_id, "system", "系统", "system", text)
        self._handle_message_saved(msg)

    # --- UI Events & Slash Commands ---
    @on(Button.Pressed)
    async def _on_any_button(self, event: Button.Pressed) -> None:
        bid = event.button.id or ""
        bname = event.button.name or ""
        if bid == "send-btn":
            await self._submit_input()
        elif bid == "write-toggle-btn":
            self.action_toggle_write()
        elif bid == "stop-btn":
            await self.action_stop_agents()
        elif bid == "insp-toggle-btn":
            self.action_toggle_inspector()
        elif bid == "new-room-btn":
            self.action_new_room()
        elif bid == "new-bot-btn":
            self._open_new_bot_modal()
        elif bid in ("btn-rename-room", "top-rename-btn"):
            self.action_rename_room()
        elif bid == "top-monitor-btn":
            self.action_open_monitor()
        elif bid == "jump-bottom-btn":
            self.query_one("#chat-scroll", VerticalScroll).scroll_end(animate=False)
            self.query_one("#jump-bottom-btn", Button).display = False
        elif bid == "btn-new-card":
            self._open_new_card_modal()
        elif bid == "btn-new-mem":
            self._open_new_memory_modal()
        elif bid == "btn-bump-budget":
            room = self.store.get_room(self.current_room_id)
            if room:
                self.store.set_room_budget(room.room_id, room.budget_max_calls + 4, room.budget_max_sec + 300)
                self._refresh_header_and_inspector()
                self._post_system_notice(f"⚡ 已将本房间预算放宽至 `{room.budget_max_calls + 4}` 次 / `{room.budget_max_sec + 300}s`。")
        elif bid == "btn-cycle-coord":
            room = self.store.get_room(self.current_room_id)
            if room and room.kind == "group":
                order = ["agy", "grok", "codex"]
                nxt = order[(order.index(room.coordinator_id) + 1) % len(order)] if room.coordinator_id in order else "agy"
                if self.store.set_room_coordinator(room.room_id, nxt):
                    self._refresh_header_and_inspector()
                    self._post_system_notice(f"👑 已将当前群总管切换为 **`@{nxt}`**。")
        elif bid == "btn-doctor":
            await self._run_doctor(prompt_ax=False)
        elif bid == "btn-ax":
            await self._run_doctor(prompt_ax=True)
        elif bid == "btn-clear":
            self.action_clear_chat()
        elif bname.startswith("nav-room:"):
            rid = bname[len("nav-room:") :]
            self._load_room(rid)
        elif bname.startswith("nav-dm:"):
            bot_id = bname[len("nav-dm:") :]
            self._load_room(f"dm:{bot_id}")
        elif bname.startswith("mem-toggle:"):
            bot_id = bname[len("mem-toggle:") :]
            added = self.store.toggle_room_member(self.current_room_id, bot_id)
            self._refresh_inspector()
            self._post_system_notice(f"已将 `@{bot_id}` {'加入' if added else '移出'}当前群聊。")
        elif bname.startswith("act-kill-bot:"):
            target_bid = bname.split(":", 1)[1]
            ok = await self.engine.stop_bot(target_bid)
            self._refresh_status_lines()
            self._refresh_action_prompt_bar(self.current_room_id)
            self._post_system_notice(f"🔪 {'已精准终止' if ok else '未找到运行中的'} `@{target_bid}` 子进程。")
        elif bname.startswith("act-card-del:"):
            cid = int(bname.split(":", 1)[1])
            self.store.delete_board_card(cid)
            self._refresh_navigation()
            self._refresh_inspector()
        elif bname.startswith("act-mem-del:"):
            mid = int(bname.split(":", 1)[1])
            self.store.delete_memory(mid)
            self._refresh_inspector()
        elif bname.startswith("act-card-done:"):
            cid = int(bname.split(":", 1)[1])
            card = self.store.get_board_card(cid)
            if card and card.error.startswith("[EVIDENCE_MISSING]"):
                self._post_system_notice(
                    f"⚠️ 看板卡片 **#{cid}** 当前处于「证据缺失拦截」状态（{card.error}）。\n"
                    f"请先核对产物或重新执行；如确认强制完结，请输入 `/card done {cid} --force`。"
                )
            else:
                self.store.update_board_card(cid, col="done", needs_you=False, error="")
                self._refresh_navigation()
                self._refresh_inspector()
                self._post_system_notice(f"✅ 已验收并完结看板卡片 **#{cid}**。")
        elif bname.startswith("act-card-run:"):
            cid = int(bname.split(":", 1)[1])
            task = asyncio.create_task(self.engine.run_board_card(self.current_room_id, cid))
            self._running_tasks.add(task)
            task.add_done_callback(self._running_tasks.discard)
        elif bname == "act-budget-bump":
            room = self.store.get_room(self.current_room_id)
            if room:
                self.store.set_room_budget(room.room_id, room.budget_max_calls + 4, room.budget_max_sec + 300)
                self._refresh_header_and_inspector()
                self._post_system_notice(f"⚡ 已将本房间预算放宽至 `{room.budget_max_calls + 4}` 次 / `{room.budget_max_sec + 300}s`。")
        elif bname == "act-toggle-write":
            self.action_toggle_write()
        elif bname.startswith("act-send:"):
            reply_txt = bname.split(":", 1)[1]
            task = asyncio.create_task(self.engine.handle_user_message(self.current_room_id, reply_txt))
            self._running_tasks.add(task)
            task.add_done_callback(self._running_tasks.discard)
        elif bid.startswith("tag-"):
            tag = bid[len("tag-") :]
            inp = self.query_one("#chat-input", Input)
            if tag == "help":
                self.action_open_help()
            elif tag == "palette":
                self.action_open_palette()
            elif tag == "board":
                await self._handle_slash_command("/board")
            elif tag == "mem":
                await self._handle_slash_command("/mem")
            elif tag == "copy":
                await self._handle_slash_command("/copy")
            elif tag == "retry":
                await self._handle_slash_command("/retry")
            else:
                prefix = f"@{tag} "
                cur = inp.value
                if prefix.strip() not in cur:
                    inp.value = (cur + (" " if cur and not cur.endswith(" ") else "") + prefix)
                inp.focus()
                inp.cursor_position = len(inp.value)

    def on_key(self, event: events.Key) -> None:
        """Up/Down history navigation when focus is inside #chat-input."""
        try:
            inp = self.query_one("#chat-input", Input)
        except Exception:
            return
        if not inp.has_focus or not self.input_history:
            return
        if event.key == "up":
            if self.history_idx > 0:
                self.history_idx -= 1
            elif self.history_idx < 0:
                self.history_idx = len(self.input_history) - 1
            inp.value = self.input_history[self.history_idx]
            inp.cursor_position = len(inp.value)
            event.stop()
        elif event.key == "down":
            if self.history_idx < len(self.input_history) - 1:
                self.history_idx += 1
                inp.value = self.input_history[self.history_idx]
            else:
                self.history_idx = len(self.input_history)
                inp.value = ""
            inp.cursor_position = len(inp.value)
            event.stop()

    @on(Input.Submitted, "#chat-input")
    async def _on_input_enter(self) -> None:
        await self._submit_input()

    async def _submit_input(self) -> None:
        inp = self.query_one("#chat-input", Input)
        raw = inp.value.strip()
        if not raw:
            return
        inp.value = ""
        self.input_history.append(raw)
        self.history_idx = len(self.input_history)

        if raw.startswith("/"):
            await self._handle_slash_command(raw)
            return

        task = asyncio.create_task(self.engine.handle_user_message(self.current_room_id, raw))
        self._running_tasks.add(task)
        task.add_done_callback(self._running_tasks.discard)

    def _execute_rename_args(self, args: list[str]) -> None:
        groups = self.store.list_rooms(kind="group")
        room = self.store.get_room(self.current_room_id)
        if not args:
            self.action_rename_room()
            return
        t_room = None
        new_name = ""
        if len(args) >= 2:
            first = args[0].strip().lstrip("#")
            if first.isdigit() and 1 <= int(first) <= len(groups):
                t_room = groups[int(first) - 1]
                new_name = " ".join(args[1:]).strip()
            else:
                matched = next((g for g in groups if g.name.lower() == first.lower() or g.room_id.lower() == first.lower()), None)
                if matched:
                    t_room = matched
                    new_name = " ".join(args[1:]).strip()
        if t_room is None:
            if not room or room.kind != "group":
                self._post_system_notice("⚠️ 当前在单聊窗口，请用 `/rename <群序号或旧群名> <新群名>` 指定要改名的群。")
                return
            t_room = room
            new_name = " ".join(args).strip()

        old_name = t_room.name
        if self.store.rename_group_room(t_room.room_id, new_name):
            self._refresh_navigation()
            self._refresh_header_and_inspector()
            self._post_system_notice(f"✅ 已将群聊 `#{old_name}` 改名为 **`#{new_name.lstrip('#')}`**。")
        else:
            self._post_system_notice("⚠️ 群名不能为空。")

    async def _handle_slash_command(self, cmdline: str) -> None:
        try:
            tokens = shlex.split(cmdline)
        except ValueError:
            tokens = cmdline.split()
        cmd = tokens[0].lower()
        args = tokens[1:]

        if cmd in ("/help", "/h"):
            self._post_system_notice(HELP_TEXT)
        elif cmd == "/stop":
            await self.action_stop_agents()
        elif cmd == "/rename":
            self._execute_rename_args(args)
        elif cmd == "/reload":
            os.execv(sys.executable, [sys.executable, *sys.argv])
        elif cmd == "/clear":
            self.action_clear_chat()
        elif cmd == "/reset":
            self.store.reset_room_sessions(self.current_room_id)
            self._post_system_notice("已重置本房间所有智能体的底层会话句柄（历史消息与任务看板仍保留）。")
        elif cmd == "/task":
            t = self.store.get_latest_task(self.current_room_id, active_only=False)
            if args and args[0].lower() in ("done", "clear"):
                if t:
                    self.store.upsert_tracked_task(
                        self.current_room_id, t.title, t.goal, t.steps, status="completed", round_num=t.round_num, task_id=t.task_id
                    )
                self._refresh_inspector()
                self._post_system_notice("已将当前跟踪任务标记为完结归档。")
            else:
                self._refresh_inspector()
                if not t:
                    self._post_system_notice("当前房间尚无跟踪任务。")
                else:
                    deliv_dir = room_deliverables_dir(self.current_room_id)
                    self._post_system_notice(f"当前跟踪任务：**{t.title}**（状态：`{t.status}`，第 `{t.round_num}` 轮）\n专属交付物目录：`{deliv_dir}`")
        elif cmd == "/doctor":
            await self._run_doctor(prompt_ax=False)
        elif cmd == "/ax":
            await self._run_doctor(prompt_ax=True)
        elif cmd == "/write":
            room = self.store.get_room(self.current_room_id)
            if not room:
                return
            if args and args[0].lower() in ("on", "true", "1"):
                new_val = True
            elif args and args[0].lower() in ("off", "false", "0"):
                new_val = False
            else:
                new_val = not room.write_enabled
            self.store.set_room_write(room.room_id, new_val)
            self._refresh_header_and_inspector()
            self._post_system_notice(f"当前房间权限已切换为：**{'✏️ 允许工作区写入 (--write)' if new_val else '🔒 严格只读保护'}**")
        elif cmd == "/cwd":
            if not args:
                room = self.store.get_room(self.current_room_id)
                self._post_system_notice(f"当前工作目录：`{room.cwd if room else ''}`")
                return
            target = Path(args[0]).expanduser()
            if not target.is_dir():
                self._post_system_notice(f"⚠️ 目录不存在：`{target}`")
                return
            self.store.update_room_cwd(self.current_room_id, str(target.resolve()))
            self._refresh_header_and_inspector()
            self._post_system_notice(f"已切换当前工作目录至：`{target.resolve()}`（已自动重置底层会话上下文以对齐新目录）")
        elif cmd in ("/room", "/rooms"):
            groups = self.store.list_rooms(kind="group")
            if not args:
                lines = ["### 当前项目群聊列表（点击左侧栏、按 `F3`/`F4` 或输入 `/room <序号>` 切换）\n"]
                for idx, g in enumerate(groups, start=1):
                    cur_mark = " 👈 **当前所在**" if g.room_id == self.current_room_id else ""
                    lines.append(f"{idx}. **`#{g.name}`** (`{g.room_id}`) — 目录：`{g.cwd}`{cur_mark}")
                self._post_system_notice("\n".join(lines))
                return
            sub_act = args[0].lower()
            if sub_act == "new" and len(args) >= 2:
                rname = args[1]
                rcwd = args[2] if len(args) >= 3 else str(self.initial_cwd)
                if not Path(rcwd).expanduser().is_dir():
                    self._post_system_notice(f"⚠️ 目录不存在：`{rcwd}`")
                    return
                rid = f"grp-{int(time.time()) % 100000}"
                room = self.store.create_group_room(rid, rname, rcwd)
                self._load_room(room.room_id)
                self._post_system_notice(f"已创建并切入项目群 `#{room.name}`，绑定工作目录：`{room.cwd}`")
            elif sub_act in ("rename", "mv"):
                self._execute_rename_args(args[1:])
            elif sub_act in ("del", "rm", "delete") and len(args) >= 2:
                key = args[1]
                target_room = None
                if key.isdigit() and 1 <= int(key) <= len(groups):
                    target_room = groups[int(key) - 1]
                else:
                    target_room = next((g for g in groups if key.lower() in (g.room_id.lower(), g.name.lower()) or key.lower() in g.name.lower()), None)
                if not target_room or target_room.room_id == "main":
                    self._post_system_notice("⚠️ 未找到该自定义群聊（默认 `#工作总群` 不可删除）。")
                    return
                deleted_name = target_room.name
                self.store.delete_group_room(target_room.room_id)
                if self.current_room_id == target_room.room_id:
                    self._load_room("main")
                else:
                    self._refresh_navigation()
                self._post_system_notice(f"已删除项目群 `#{deleted_name}`。")
            else:
                # Switch by index or name substring!
                key = " ".join(args).strip().lstrip("#")
                target_room = None
                if key.isdigit() and 1 <= int(key) <= len(groups):
                    target_room = groups[int(key) - 1]
                else:
                    target_room = next((g for g in groups if key.lower() == g.room_id.lower() or key.lower() in g.name.lower()), None)
                if target_room:
                    self._load_room(target_room.room_id)
                else:
                    self._post_system_notice(f"⚠️ 未找到匹配的群聊 `{key}`（输入 `/room` 查看序号列表）。")
        elif cmd == "/bot":
            if len(args) >= 4 and args[0].lower() == "add":
                bid, eng, bname = args[1], args[2], args[3]
                sp = " ".join(args[4:]) if len(args) > 4 else f"你是工作总群专业成员 {bname}。"
                try:
                    bp = self.store.add_custom_bot(bid, bname, eng, f"{bname} ({eng})", sp)
                    self.bot_states[bp.bot_id] = ("idle", "就绪")
                    self._refresh_navigation()
                    self._post_system_notice(f"已创建自定义职能智能体 `@{bp.bot_id}`（{bp.name}，引擎 `{bp.engine}`），并已加入 `#工作总群`。")
                except ValueError as exc:
                    self._post_system_notice(f"⚠️ 创建失败：{exc}")
            elif len(args) >= 2 and args[0].lower() in ("rm", "del", "remove"):
                ok = self.store.remove_custom_bot(args[1])
                self._refresh_navigation()
                self._post_system_notice(f"{'已移除' if ok else '无法移除（内置核心智能体不可删除或 ID 不存在）：'} `@{args[1]}`")
            else:
                self._post_system_notice("用法：`/bot add <id> <grok|agy|codex|muse> <名称> <职责提示词>` 或 `/bot remove <id>`")
        elif cmd in ("/board", "/card"):
            await self._handle_board_command(cmd, args)
        elif cmd in ("/mem", "/memory"):
            self._handle_memory_command(args)
        elif cmd == "/reflect":
            if not args:
                self._post_system_notice("用法：`/reflect <踩坑教训或铁律>` 或 `/reflect global <全局铁律>`（自动写入置顶记忆，永不被挤出）")
            else:
                is_global = args[0].lower() == "global" and len(args) >= 2
                lesson = " ".join(args[1:] if is_global else args)
                m = self.store.add_reflection(self.current_room_id, lesson, global_scope=is_global)
                self._refresh_inspector()
                scope_lbl = "全局" if is_global else "本群"
                self._post_system_notice(f"📌 已固化为{scope_lbl}置顶反思规则 `#{m.mem_id}`（永不被挤出）：{m.content}")
        elif cmd == "/budget":
            room = self.store.get_room(self.current_room_id)
            if not room:
                return
            if not args:
                used_c, cap_c = self.engine.get_room_budget_usage(room.room_id)
                self._post_system_notice(
                    f"⚡ 当前房间预算：本轮已用 `{used_c}/{cap_c}` 次，耗时上限 `{room.budget_max_sec}s`。\n"
                    "修改用法：`/budget <最大调用次数> [最大耗时秒]`（例如 `/budget 12 900`）"
                )
                return
            try:
                mc = int(args[0])
                ms = int(args[1]) if len(args) >= 2 else room.budget_max_sec
                self.store.set_room_budget(room.room_id, mc, ms)
                self._refresh_header_and_inspector()
                self._post_system_notice(f"✅ 已更新本房间防烧穿预算上限：`{mc}` 次调用 / `{ms}s`。")
            except ValueError:
                self._post_system_notice("⚠️ 用法：`/budget <整数次数> [整数秒数]`")
        elif cmd == "/legion":
            if not args:
                self._post_system_notice("用法：`/legion <复杂协同任务描述>`（一键组建四角色军团 + 自动建看板卡片 + 预算保护）")
                return
            task_desc = " ".join(args).strip()
            task = asyncio.create_task(self.engine.run_legion(self.current_room_id, task_desc))
            self._running_tasks.add(task)
            task.add_done_callback(self._running_tasks.discard)
        elif cmd in ("/coord", "/coordinator"):
            room = self.store.get_room(self.current_room_id)
            if not room or room.kind != "group":
                self._post_system_notice("⚠️ 仅项目群聊支持切换总管。")
                return
            if not args:
                self._post_system_notice(f"当前群总管为 **`@{room.coordinator_id}`**。切换用法：`/coord agy` | `/coord grok` | `/coord codex`")
                return
            target = args[0].lower().strip().lstrip("@")
            if self.store.set_room_coordinator(room.room_id, target):
                self._refresh_header_and_inspector()
                self._post_system_notice(f"👑 已将当前群总管切换为 **`@{target}`**（已自动重置其会话句柄以立即接管统筹）。")
            else:
                self._post_system_notice(f"⚠️ 无法切换总管为 `{target}`（请指定有效的 `agy`、`grok` 或 `codex`）。")
        elif cmd in ("/monitor", "/mon", "/status"):
            self.action_open_monitor()
        elif cmd == "/kill":
            if not args:
                self._post_system_notice("用法：`/kill @agy`（精准终止单个卡顿智能体，不影响其他成员）")
                return
            tbid = args[0].lstrip("@").lower()
            ok = await self.engine.stop_bot(tbid)
            self._refresh_status_lines()
            self._post_system_notice(f"🔪 {'已精准终止' if ok else '未找到运行中的'} `@{tbid}` 子进程。")
        elif cmd == "/retry":
            self._post_system_notice("🔄 正在重新发送上一条指令…")
            task = asyncio.create_task(self.engine.retry_last(self.current_room_id))
            self._running_tasks.add(task)
            task.add_done_callback(self._running_tasks.discard)
        elif cmd == "/copy":
            bot_msgs = [m for m in self.store.get_messages(self.current_room_id, limit=30) if m.sender_kind == "bot"]
            if not bot_msgs:
                self._post_system_notice("⚠️ 当前房间暂无智能体回复可复制。")
                return
            ok = _copy_to_clipboard(bot_msgs[-1].content)
            self._post_system_notice("📋 已将最后一条智能体回复复制到系统剪贴板。" if ok else "⚠️ 未检测到系统剪贴板工具（pbcopy / xclip）。")
        elif cmd == "/notify":
            if args and args[0].lower() in ("off", "0", "false"):
                self.notify_enabled = False
            elif args and args[0].lower() in ("on", "1", "true"):
                self.notify_enabled = True
            else:
                self.notify_enabled = not self.notify_enabled
            self._post_system_notice(f"🔔 桌面通知与提示音已{'开启' if self.notify_enabled else '关闭'}。")
        elif cmd in ("/quit", "/exit", "/q"):
            self.exit()
        else:
            self._post_system_notice(f"未知命令 `{cmd}`，输入 `/help` 查看支持的全部命令。")

    async def _handle_board_command(self, cmd: str, args: list[str]) -> None:
        if cmd == "/board" or not args:
            cards = self.store.list_board_cards(self.current_room_id)
            if not cards:
                self._post_system_notice(
                    "### 📋 四列任务看板（Alma Boards）\n当前尚无卡片。\n"
                    "- 新建：`/card add 复核人行道面积 @agy 说明内容`\n"
                    "- 启动：`/card run <卡片号>`（完成后自动流转至 **待验收 review**）\n"
                    "- 验收：`/card done <卡片号>`"
                )
                return
            col_titles = [("doing", "🟡 进行中 (doing)"), ("review", "👀 待验收 (review)"), ("todo", "⬜ 待办 (todo)"), ("done", "✅ 已完成 (done)")]
            lines = ["### 📋 四列任务看板（Alma Boards）"]
            for ck, ct in col_titles:
                sub = [c for c in cards if c.col == ck]
                if not sub:
                    continue
                lines.append(f"\n**{ct}** ({len(sub)})")
                for c in sub:
                    ny = " 🔔待确认" if c.needs_you else ""
                    rep = f" — {c.last_reply[:45]}…" if c.last_reply else ""
                    lines.append(f"- `#{c.card_id}` **@{c.assignee}** {c.title}{ny}{rep}")
            self._post_system_notice("\n".join(lines))
            return

        sub = args[0].lower()
        if sub == "add" and len(args) >= 2:
            assignee = "agy"
            rest = []
            for tok in args[1:]:
                if tok.startswith("@") and len(tok) > 1:
                    assignee = tok[1:].lower()
                else:
                    rest.append(tok)
            title = rest[0] if rest else "新任务卡片"
            body = " ".join(rest[1:]) if len(rest) > 1 else title
            c = self.store.add_board_card(self.current_room_id, title, body, assignee=assignee)
            self._refresh_inspector()
            self._post_system_notice(f"✅ 已新建看板卡片 **#{c.card_id}**（指派 `@{c.assignee}`）：{c.title}\n输入 `/card run {c.card_id}` 立即派发执行。")
        elif sub == "run" and len(args) >= 2 and args[1].lstrip("#").isdigit():
            cid = int(args[1].lstrip("#"))
            task = asyncio.create_task(self.engine.run_board_card(self.current_room_id, cid))
            self._running_tasks.add(task)
            task.add_done_callback(self._running_tasks.discard)
        elif sub == "done" and len(args) >= 2 and args[1].lstrip("#").isdigit():
            cid = int(args[1].lstrip("#"))
            force = "--force" in args[2:] or "-f" in args[2:]
            card = self.store.get_board_card(cid)
            if not card:
                self._post_system_notice(f"⚠️ 未找到卡片 `#{cid}`。")
            elif card.error.startswith("[EVIDENCE_MISSING]") and not force:
                self._post_system_notice(
                    f"⚠️ 看板卡片 **#{cid}** 尚未通过证据链核验（{card.error}）。\n"
                    f"请先重跑产出交付文件，或使用 `/card done {cid} --force` 强制归档。"
                )
            elif self.store.update_board_card(cid, col="done", needs_you=False, error=""):
                self._refresh_navigation()
                self._refresh_inspector()
                self._post_system_notice(f"✅ 看板卡片 **#{cid}** 已验收归档至 `done`。")
        elif sub in ("del", "rm", "delete") and len(args) >= 2 and args[1].lstrip("#").isdigit():
            cid = int(args[1].lstrip("#"))
            ok = self.store.delete_board_card(cid)
            self._refresh_navigation()
            self._refresh_inspector()
            self._post_system_notice(f"{'🗑️ 已删除卡片' if ok else '⚠️ 未找到卡片'} `#{cid}`。")
        else:
            self._post_system_notice("用法：`/board` | `/card add <标题> [@bot] [说明]` | `/card run <id>` | `/card done <id>` | `/card del <id>`")

    def _handle_memory_command(self, args: list[str]) -> None:
        if not args:
            mems = self.store.list_memories(self.current_room_id)
            if not mems:
                self._post_system_notice(
                    "### 🧠 本地透明记忆（Alma Memory）\n当前尚无记忆条目。\n"
                    "- 添加本群记忆：`/mem add 原件目录严格只读，交付物放专属目录`\n"
                    "- 添加全局记忆：`/mem global 回复尽量简短，表格展示核心数据`\n"
                    "- 删除记忆：`/mem del <编号>`"
                )
                return
            lines = ["### 🧠 本地透明持久化记忆（📌 置顶规则永不被挤出，跨会话自动注入所有智能体）"]
            for m in mems:
                tag = "全局" if m.scope == "global" else "本群"
                pin = "📌" if m.pinned else ""
                lines.append(f"- `#{m.mem_id}` **{pin}[{tag}]** {m.content}")
            self._post_system_notice("\n".join(lines))
            return

        sub = args[0].lower()
        if sub == "add" and len(args) >= 2:
            m = self.store.add_memory(self.current_room_id, " ".join(args[1:]), pinned=False)
            self._refresh_inspector()
            self._post_system_notice(f"🧠 已写入本群持久化记忆 `#{m.mem_id}`：{m.content}")
        elif sub == "global" and len(args) >= 2:
            m = self.store.add_memory("global", " ".join(args[1:]), pinned=True)
            self._refresh_inspector()
            self._post_system_notice(f"🧠 已写入全局置顶记忆 `#{m.mem_id}`：{m.content}")
        elif sub in ("pin", "unpin") and len(args) >= 2 and args[1].lstrip("#").isdigit():
            mid = int(args[1].lstrip("#"))
            flag = sub == "pin"
            ok = self.store.set_memory_pinned(mid, flag)
            self._refresh_inspector()
            self._post_system_notice(f"{'📌 已置顶记忆' if flag else '取消置顶记忆'} `#{mid}`" if ok else f"⚠️ 未找到记忆 `#{mid}`。")
        elif sub in ("del", "rm", "delete") and len(args) >= 2 and args[1].lstrip("#").isdigit():
            mid = int(args[1].lstrip("#"))
            ok = self.store.delete_memory(mid)
            self._refresh_inspector()
            self._post_system_notice(f"{'🗑️ 已删除记忆' if ok else '⚠️ 未找到记忆'} `#{mid}`。")
        else:
            self._post_system_notice("用法：`/mem` | `/mem add <本群记忆>` | `/mem global <全局置顶>` | `/mem pin|unpin <编号>` | `/mem del <编号>` | `/reflect <教训>`")

    async def _run_doctor(self, prompt_ax: bool) -> None:
        self._post_system_notice("正在检查本机 Grok / AGY / Codex 登录态与 Muse.app 辅助功能权限...")
        report = await asyncio.to_thread(check_all_agents, prompt_ax)
        lines = ["### 四端连通性与权限核查结果\n"]
        for name in ("grok", "agy", "codex", "muse"):
            info = report.get(name, {})
            icon = "✅" if info.get("ok") else "⚠️"
            lines.append(f"- {icon} **`@{name}`**（{info.get('role', '')}）：{info.get('detail', '')}")
        self._post_system_notice("\n".join(lines))

    # --- Keybinding Actions ---
    async def action_stop_agents(self) -> None:
        killed = await self.engine.stop_room(self.current_room_id)
        if killed:
            self._post_system_notice(f"⏹ 已中断当前正在运行的 {killed} 个智能体子进程。")

    def action_toggle_write(self) -> None:
        room = self.store.get_room(self.current_room_id)
        if not room:
            return
        new_val = not room.write_enabled
        self.store.set_room_write(room.room_id, new_val)
        self._refresh_header_and_inspector()
        self._post_system_notice(f"当前房间权限已切换为：**{'✏️ 允许工作区写入 (--write)' if new_val else '🔒 严格只读保护'}**")

    def action_toggle_inspector(self) -> None:
        insp = self.query_one("#inspector", Vertical)
        insp.display = not insp.display

    def action_open_help(self) -> None:
        self.push_screen(HelpModal(), lambda _r: self.query_one("#chat-input", Input).focus())

    def _switch_group_by_index(self, idx: int) -> None:
        groups = self.store.list_rooms(kind="group")
        if 0 <= idx < len(groups):
            self._load_room(groups[idx].room_id)

    def action_switch_group_1(self) -> None:
        self._switch_group_by_index(0)

    def action_switch_group_2(self) -> None:
        self._switch_group_by_index(1)

    def action_switch_group_3(self) -> None:
        self._switch_group_by_index(2)

    def action_switch_group_4(self) -> None:
        self._switch_group_by_index(3)

    def action_switch_group_5(self) -> None:
        self._switch_group_by_index(4)

    def _open_new_card_modal(self) -> None:
        def _after_card(res: tuple[str, str, str] | None) -> None:
            self.query_one("#chat-input", Input).focus()
            if not res:
                return
            t, a, b = res
            c = self.store.add_board_card(self.current_room_id, t, b, assignee=a)
            self._refresh_inspector()
            self._post_system_notice(f"✅ 已新建看板卡片 **#{c.card_id}**（指派 `@{c.assignee}`）：{c.title}（可在右侧「📋 看板」点击 `▶ 执行`）。")

        self.push_screen(NewCardModal(), _after_card)

    def _open_new_memory_modal(self) -> None:
        def _after_mem(res: tuple[str, str] | None) -> None:
            self.query_one("#chat-input", Input).focus()
            if not res:
                return
            sc, ct = res
            scope = "global" if sc == "global" else self.current_room_id
            m = self.store.add_memory(scope, ct)
            self._refresh_inspector()
            self._post_system_notice(f"🧠 已写入{'全局' if scope == 'global' else '本群'}透明记忆 `#{m.mem_id}`：{m.content}")

        self.push_screen(NewMemoryModal(), _after_mem)

    def action_prev_room(self) -> None:
        groups = self.store.list_rooms(kind="group")
        if len(groups) <= 1:
            return
        ids = [g.room_id for g in groups]
        cur_idx = ids.index(self.current_room_id) if self.current_room_id in ids else 0
        self._load_room(ids[(cur_idx - 1) % len(ids)])

    def action_next_room(self) -> None:
        groups = self.store.list_rooms(kind="group")
        if len(groups) <= 1:
            return
        ids = [g.room_id for g in groups]
        cur_idx = ids.index(self.current_room_id) if self.current_room_id in ids else -1
        self._load_room(ids[(cur_idx + 1) % len(ids)])

    def action_clear_chat(self) -> None:
        self.store.clear_room_history(self.current_room_id)
        self._load_room(self.current_room_id)
        self._post_system_notice("已清空当前房间的聊天记录并重置底层会话 ID。")

    def action_rename_room(self) -> None:
        room = self.store.get_room(self.current_room_id)
        if not room or room.kind != "group":
            self._post_system_notice("⚠️ 请先切入需要改名的项目群聊再执行改名。")
            return

        def _after_rename(new_name: str | None) -> None:
            self.query_one("#chat-input", Input).focus()
            if not new_name or new_name == room.name:
                return
            old_name = room.name
            if self.store.rename_group_room(room.room_id, new_name):
                self._refresh_navigation()
                self._refresh_header_and_inspector()
                self._post_system_notice(f"✅ 已将群聊 `#{old_name}` 改名为 **`#{new_name}`**。")

        self.push_screen(RenameRoomModal(room.name), _after_rename)

    def action_new_room(self) -> None:
        room = self.store.get_room(self.current_room_id)
        base_cwd = room.cwd if room else str(self.initial_cwd)

        def _after_room(res: tuple[str, str] | None) -> None:
            self.query_one("#chat-input", Input).focus()
            if not res:
                return
            rname, rcwd = res
            if not Path(rcwd).expanduser().is_dir():
                self._post_system_notice(f"⚠️ 目录不存在：`{rcwd}`")
                return
            rid = f"grp-{int(time.time()) % 100000}"
            created = self.store.create_group_room(rid, rname, rcwd)
            self._load_room(created.room_id)
            self._post_system_notice(f"已创建项目群 `#{created.name}`，绑定工作目录：`{created.cwd}`")

        self.push_screen(NewRoomModal(base_cwd), _after_room)

    def action_open_monitor(self) -> None:
        def _after_mon(res: tuple[str, str] | None) -> None:
            self.query_one("#chat-input", Input).focus()
            if not res:
                return
            act, payload = res
            if act == "stop_all":
                asyncio.create_task(self.action_stop_agents())
            elif act == "doctor":
                asyncio.create_task(self._run_doctor(prompt_ax=False))
            elif act == "kill_bot" and payload:
                async def _do_kill() -> None:
                    ok = await self.engine.stop_bot(payload)
                    self._refresh_status_lines()
                    self._post_system_notice(f"🔪 {'已从监控大屏精准终止' if ok else '未找到运行中的'} `@{payload}`。")
                asyncio.create_task(_do_kill())

        self.push_screen(MonitorModal(self.engine), _after_mon)

    def action_open_palette(self) -> None:
        items: list[tuple[str, str, str]] = []
        for g in self.store.list_rooms(kind="group"):
            needs, badge = self.store.room_needs_attention(g.room_id)
            items.append((f"{badge + ' ' if needs else ''}# 切换群聊：{g.name}", "room", g.room_id))
        for b in self.store.list_bots():
            items.append((f"💬 1v1 单聊：@{b.bot_id} ({b.name})", "room", f"dm:{b.bot_id}"))
        items.extend(
            [
                ("📡 打开 Bot 实时监控大屏 (F2)", "cmd", "/monitor"),
                ("📋 查看四列任务看板 (/board)", "cmd", "/board"),
                ("🧠 查看本地透明记忆 (/mem)", "cmd", "/mem"),
                ("⚡ 查看预算熔断设置 (/budget)", "cmd", "/budget"),
                ("📋 复制最后一条智能体回复 (/copy)", "cmd", "/copy"),
                ("🔄 重试上一轮指令 (/retry)", "cmd", "/retry"),
                ("🩺 四端连通性与权限自检 (/doctor)", "cmd", "/doctor"),
                ("🔔 开关桌面提醒 (/notify)", "cmd", "/notify"),
                ("🔄 热重载新版界面 (/reload)", "cmd", "/reload"),
            ]
        )

        def _after_pal(res: tuple[str, str] | None) -> None:
            self.query_one("#chat-input", Input).focus()
            if not res:
                return
            kind, payload = res
            if kind == "room":
                self._load_room(payload)
            elif kind == "cmd":
                asyncio.create_task(self._handle_slash_command(payload))

        self.push_screen(QuickPaletteModal(items), _after_pal)

    def _open_new_bot_modal(self) -> None:
        def _after_bot(res: tuple[str, str, str, str] | None) -> None:
            self.query_one("#chat-input", Input).focus()
            if not res:
                return
            bid, bname, eng, sp = res
            bp = self.store.add_custom_bot(bid, bname, eng, f"{bname} ({eng})", sp or f"你是工作总群专业成员 {bname}。")
            self.bot_states[bp.bot_id] = ("idle", "就绪")
            self._refresh_navigation()
            self._post_system_notice(f"已创建专业智能体 `@{bp.bot_id}`（{bp.name}，引擎 `{bp.engine}`），并加入 `#工作总群`。")

        self.push_screen(NewBotModal(), _after_bot)


def run_tui(cwd: Path | None = None, room_id: str = "main") -> int:
    app = BotTeamApp(initial_cwd=cwd, initial_room=room_id)
    app.run()
    return 0
