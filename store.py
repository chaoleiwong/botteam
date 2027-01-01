#!/usr/bin/env python3
"""Persistent SQLite storage for BotTeam rooms, bots, messages, native sessions, and task tracking."""
from __future__ import annotations

import dataclasses
import datetime
import json
from pathlib import Path
import sqlite3
import sys
import threading
from typing import Any

DEFAULT_DB_PATH = Path(__file__).resolve().parent / "data" / "botteam.db"
SCHEMA_VERSION = 5


@dataclasses.dataclass
class BotProfile:
    bot_id: str
    name: str
    engine: str  # grok | agy | codex | muse
    role_title: str
    system_prompt: str
    color: str
    model: str
    is_builtin: bool


@dataclasses.dataclass
class Room:
    room_id: str
    name: str
    kind: str  # group | dm
    cwd: str
    write_enabled: bool
    coordinator_id: str
    auto_collab: bool
    max_hops: int
    budget_max_calls: int = 8
    budget_max_sec: int = 600


@dataclasses.dataclass
class BoardCard:
    card_id: int
    room_id: str
    title: str
    body: str
    col: str  # todo | doing | review | done
    assignee: str
    needs_you: bool
    last_reply: str
    error: str
    updated_at: str


@dataclasses.dataclass
class MemoryItem:
    mem_id: int
    scope: str  # 'global' | room_id
    content: str
    source: str
    pinned: bool
    created_at: str


@dataclasses.dataclass
class ChatMessage:
    msg_id: int
    room_id: str
    sender_id: str
    sender_name: str
    sender_kind: str  # user | bot | system
    content: str
    tool_log: str
    elapsed_sec: float
    ok: bool
    created_at: str


@dataclasses.dataclass
class TrackedTask:
    task_id: int
    room_id: str
    title: str
    goal: str
    constraints: list[str]
    steps: list[dict[str, Any]]
    deliverables: list[str]
    status: str  # in_progress | waiting_user | completed
    round_num: int
    updated_at: str


BUILTIN_BOTS: list[tuple[str, str, str, str, str, str]] = [
    (
        "grok",
        "Grok",
        "grok",
        "Grok CLI · 信息检索与通识问答",
        (
            "你是工作总群成员 `@grok`（基于本机 Grok CLI）。擅长系统与环境核查、软件使用指导、通识问答与快速信息检索。\n"
            "【执行铁律】当作为普通成员被总管派单时，请直接专注完成指派给你的那部分任务并给出清晰简洁的回答，不要越权去调度或转派其他成员的任务。"
        ),
        "#f97316",
    ),
    (
        "agy",
        "AGY",
        "agy",
        "Antigravity · 深度复核与逻辑审查",
        (
            "你是工作总群成员 `@agy`（基于本机 Google Antigravity CLI）。擅长工程台账/图纸/合同/定额合理性复核、深度推理与代码审查。\n"
            "【执行铁律】接到总管或用户任务后，**必须直接读取文件并完成完整分析，直接交付具体复核结果与问题明细**！"
            "严禁只写一份 `plan.md` 方案停下来等确认；遇到文件名差异等小疑问，先在文档内页核实并按最合理口径直接完成全量复核，把假设写在结论开头即可。"
        ),
        "#38bdf8",
    ),
    (
        "codex",
        "Codex",
        "codex",
        "OpenAI Codex · 数据审查与清单/代码交付",
        (
            "你是工作总群成员 `@codex`（基于本机 ChatGPT Codex CLI）。擅长用 Python 脚本精确审查 Excel/PDF 数据、算量核对、代码编写，以及生成干净简洁的 `.xlsx` / `.csv` / `.md` 交付文件。\n"
            "【执行铁律】当总管或用户要求交付文件（如问题清单 Excel）时，若原项目目录为只读，请直接将新生成的交付文件写入提示词指定的专属交付物目录 `deliverables_dir`（绝不修改原件），完成后在回执第一行写明生成文件的完整绝对路径与核验行数。"
        ),
        "#10b981",
    ),
    (
        "muse",
        "Muse",
        "muse",
        "Meta Muse · 独立视角盲审与精简把关",
        (
            "你是工作总群成员 `@muse`（基于本机 Muse.app 桌面助手）。擅长独立盲审、检查表达是否足够简洁直观、挑出逻辑漏洞。请直接给出精炼意见。"
        ),
        "#c084fc",
    ),
]


class TeamStore:
    def __init__(self, db_path: Path = DEFAULT_DB_PATH, default_cwd: Path | None = None) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.default_cwd = str((default_cwd or Path.cwd()).resolve())
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        return conn

    def _init_db(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS bots (
                    bot_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    engine TEXT NOT NULL,
                    role_title TEXT NOT NULL,
                    system_prompt TEXT NOT NULL DEFAULT '',
                    color TEXT NOT NULL DEFAULT '#60a5fa',
                    model TEXT NOT NULL DEFAULT '',
                    is_builtin INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS rooms (
                    room_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    cwd TEXT NOT NULL,
                    write_enabled INTEGER NOT NULL DEFAULT 0,
                    coordinator_id TEXT NOT NULL DEFAULT 'grok',
                    auto_collab INTEGER NOT NULL DEFAULT 1,
                    max_hops INTEGER NOT NULL DEFAULT 5,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS room_members (
                    room_id TEXT NOT NULL,
                    bot_id TEXT NOT NULL,
                    position INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (room_id, bot_id),
                    FOREIGN KEY (room_id) REFERENCES rooms(room_id) ON DELETE CASCADE,
                    FOREIGN KEY (bot_id) REFERENCES bots(bot_id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS messages (
                    msg_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    room_id TEXT NOT NULL,
                    sender_id TEXT NOT NULL,
                    sender_name TEXT NOT NULL,
                    sender_kind TEXT NOT NULL,
                    content TEXT NOT NULL,
                    tool_log TEXT NOT NULL DEFAULT '',
                    elapsed_sec REAL NOT NULL DEFAULT 0,
                    ok INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (room_id) REFERENCES rooms(room_id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS bot_sessions (
                    room_id TEXT NOT NULL,
                    bot_id TEXT NOT NULL,
                    native_session_id TEXT NOT NULL DEFAULT '',
                    last_synced_msg_id INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (room_id, bot_id)
                );

                CREATE TABLE IF NOT EXISTS tracked_tasks (
                    task_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    room_id TEXT NOT NULL,
                    title TEXT NOT NULL,
                    goal TEXT NOT NULL,
                    constraints_json TEXT NOT NULL DEFAULT '[]',
                    steps_json TEXT NOT NULL DEFAULT '[]',
                    deliverables_json TEXT NOT NULL DEFAULT '[]',
                    status TEXT NOT NULL DEFAULT 'in_progress',
                    round_num INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY (room_id) REFERENCES rooms(room_id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS board_cards (
                    card_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    room_id TEXT NOT NULL,
                    title TEXT NOT NULL,
                    body TEXT NOT NULL DEFAULT '',
                    col TEXT NOT NULL DEFAULT 'todo',
                    assignee TEXT NOT NULL DEFAULT 'agy',
                    needs_you INTEGER NOT NULL DEFAULT 0,
                    last_reply TEXT NOT NULL DEFAULT '',
                    error TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY (room_id) REFERENCES rooms(room_id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS memories (
                    mem_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    scope TEXT NOT NULL DEFAULT 'global',
                    content TEXT NOT NULL,
                    source TEXT NOT NULL DEFAULT 'user',
                    pinned INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL
                );
                """
            )
            # Safe column migration for budget guard on existing DBs
            room_cols = {r["name"] for r in conn.execute("PRAGMA table_info(rooms);").fetchall()}
            if "budget_max_calls" not in room_cols:
                conn.execute("ALTER TABLE rooms ADD COLUMN budget_max_calls INTEGER NOT NULL DEFAULT 8")
            if "budget_max_sec" not in room_cols:
                conn.execute("ALTER TABLE rooms ADD COLUMN budget_max_sec INTEGER NOT NULL DEFAULT 600")
            cur_ver = int(conn.execute("PRAGMA user_version;").fetchone()[0])
            now = self._now()
            for idx, (bid, name, eng, title, sp, color) in enumerate(BUILTIN_BOTS):
                conn.execute(
                    """
                    INSERT INTO bots (bot_id, name, engine, role_title, system_prompt, color, model, is_builtin, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, '', 1, ?)
                    ON CONFLICT(bot_id) DO UPDATE SET
                        name = CASE WHEN bots.is_builtin = 1 THEN excluded.name ELSE bots.name END,
                        role_title = CASE WHEN bots.is_builtin = 1 THEN excluded.role_title ELSE bots.role_title END,
                        system_prompt = CASE WHEN bots.is_builtin = 1 THEN excluded.system_prompt ELSE bots.system_prompt END,
                        color = CASE WHEN bots.is_builtin = 1 THEN excluded.color ELSE bots.color END
                    """,
                    (bid, name, eng, title, sp, color, now),
                )

            if cur_ver < SCHEMA_VERSION:
                # Clear old poisoned native CLI session IDs (while preserving all chat messages!)
                # so upgraded Supervisor & AGY auto-exec rules take effect immediately.
                conn.execute("UPDATE bot_sessions SET native_session_id = ''")
                conn.execute("UPDATE rooms SET max_hops = 5 WHERE kind = 'group' AND max_hops < 5")
                if cur_ver < 5:
                    # One-time migration: switch legacy group rooms created under old default ('grok') to 'agy'.
                    # Future explicit `/coord grok` choices are preserved since user_version will be >= 5.
                    conn.execute(
                        "UPDATE rooms SET coordinator_id = 'agy' WHERE kind = 'group' AND coordinator_id = 'grok'"
                    )
                    conn.execute(
                        "INSERT OR IGNORE INTO room_members (room_id, bot_id, position) "
                        "SELECT room_id, 'agy', 0 FROM rooms WHERE kind = 'group'"
                    )
                conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION};")

            cur = conn.execute("SELECT room_id FROM rooms WHERE room_id = 'main'").fetchone()
            if not cur:
                conn.execute(
                    """
                    INSERT INTO rooms (room_id, name, kind, cwd, write_enabled, coordinator_id, auto_collab, max_hops, created_at)
                    VALUES ('main', '工作总群', 'group', ?, 0, 'agy', 1, 5, ?)
                    """,
                    (self.default_cwd, now),
                )
                for idx, (bid, *_rest) in enumerate(BUILTIN_BOTS):
                    if sys.platform != "darwin" and bid == "muse":
                        continue
                    conn.execute(
                        "INSERT OR IGNORE INTO room_members (room_id, bot_id, position) VALUES ('main', ?, ?)",
                        (bid, idx),
                    )
                conn.execute(
                    """
                    INSERT INTO messages (room_id, sender_id, sender_name, sender_kind, content, created_at)
                    VALUES (
                        'main', 'system', '系统', 'system',
                        '欢迎进入「工作总群」。直接输入任务默认由当前总管（@agy，可用 /coord 切换）建立跟踪看板并按需调度成员闭环交付。按 F1 查看全部快捷指令。',
                        ?
                    )
                    """,
                    (now,),
                )

            conn.execute("UPDATE rooms SET name = '@grok (Grok)' WHERE room_id = 'dm:grok' AND name = '@grok (总管)'")

            bots = conn.execute("SELECT bot_id, name FROM bots ORDER BY is_builtin DESC, created_at ASC").fetchall()
            for b in bots:
                self._ensure_dm_room_conn(conn, b["bot_id"], b["name"], now)

    def _ensure_dm_room_conn(self, conn: sqlite3.Connection, bot_id: str, bot_name: str, now: str) -> None:
        dm_id = f"dm:{bot_id}"
        exists = conn.execute("SELECT room_id FROM rooms WHERE room_id = ?", (dm_id,)).fetchone()
        if not exists:
            conn.execute(
                """
                INSERT INTO rooms (room_id, name, kind, cwd, write_enabled, coordinator_id, auto_collab, max_hops, created_at)
                VALUES (?, ?, 'dm', ?, 0, ?, 0, 1, ?)
                """,
                (dm_id, f"@{bot_id} ({bot_name})", self.default_cwd, bot_id, now),
            )
            conn.execute(
                "INSERT OR IGNORE INTO room_members (room_id, bot_id, position) VALUES (?, ?, 0)",
                (dm_id, bot_id),
            )

    @staticmethod
    def _now() -> str:
        return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    def list_bots(self) -> list[BotProfile]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT * FROM bots ORDER BY is_builtin DESC, created_at ASC").fetchall()
            return [self._row_to_bot(r) for r in rows]

    def get_bot(self, bot_id: str) -> BotProfile | None:
        with self._lock, self._connect() as conn:
            r = conn.execute("SELECT * FROM bots WHERE bot_id = ?", (bot_id.lower(),)).fetchone()
            return self._row_to_bot(r) if r else None

    @staticmethod
    def _row_to_bot(r: sqlite3.Row) -> BotProfile:
        return BotProfile(
            bot_id=r["bot_id"],
            name=r["name"],
            engine=r["engine"],
            role_title=r["role_title"],
            system_prompt=r["system_prompt"],
            color=r["color"],
            model=r["model"],
            is_builtin=bool(r["is_builtin"]),
        )

    def add_custom_bot(
        self,
        bot_id: str,
        name: str,
        engine: str,
        role_title: str,
        system_prompt: str,
        color: str = "#f472b6",
        model: str = "",
        add_to_main: bool = True,
    ) -> BotProfile:
        bid = bot_id.lower().strip().lstrip("@")
        eng = engine.lower().strip()
        if eng not in ("grok", "agy", "codex", "muse"):
            raise ValueError(f"引擎必须是 grok / agy / codex / muse 之一（收到: {engine}）")
        now = self._now()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO bots (bot_id, name, engine, role_title, system_prompt, color, model, is_builtin, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?)
                """,
                (bid, name.strip(), eng, role_title.strip(), system_prompt.strip(), color, model.strip(), now),
            )
            self._ensure_dm_room_conn(conn, bid, name.strip(), now)
            if add_to_main:
                conn.execute(
                    "INSERT OR IGNORE INTO room_members (room_id, bot_id, position) VALUES ('main', ?, 99)",
                    (bid,),
                )
        bot = self.get_bot(bid)
        assert bot is not None
        return bot

    def remove_custom_bot(self, bot_id: str) -> bool:
        bid = bot_id.lower().strip().lstrip("@")
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT is_builtin FROM bots WHERE bot_id = ?", (bid,)).fetchone()
            if not row or row["is_builtin"]:
                return False
            conn.execute("DELETE FROM rooms WHERE room_id = ?", (f"dm:{bid}",))
            conn.execute("DELETE FROM bots WHERE bot_id = ?", (bid,))
            return True

    def list_rooms(self, kind: str | None = None) -> list[Room]:
        with self._lock, self._connect() as conn:
            if kind:
                rows = conn.execute(
                    "SELECT * FROM rooms WHERE kind = ? ORDER BY CASE WHEN room_id='main' THEN 0 ELSE 1 END, created_at ASC",
                    (kind,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM rooms ORDER BY CASE WHEN kind='group' THEN 0 ELSE 1 END, CASE WHEN room_id='main' THEN 0 ELSE 1 END, created_at ASC"
                ).fetchall()
            return [self._row_to_room(r) for r in rows]

    def get_room(self, room_id: str) -> Room | None:
        with self._lock, self._connect() as conn:
            r = conn.execute("SELECT * FROM rooms WHERE room_id = ?", (room_id,)).fetchone()
            if not r:
                return None
            room = self._row_to_room(r)
            if room.cwd and not Path(room.cwd).is_dir():
                healed = str(Path.home())
                conn.execute("UPDATE rooms SET cwd = ? WHERE room_id = ?", (healed, room_id))
                room = dataclasses.replace(room, cwd=healed)
            return room

    @staticmethod
    def _row_to_room(r: sqlite3.Row) -> Room:
        return Room(
            room_id=r["room_id"],
            name=r["name"],
            kind=r["kind"],
            cwd=r["cwd"],
            write_enabled=bool(r["write_enabled"]),
            coordinator_id=r["coordinator_id"],
            auto_collab=bool(r["auto_collab"]),
            max_hops=int(r["max_hops"]),
            budget_max_calls=int(r["budget_max_calls"]) if "budget_max_calls" in r.keys() else 8,
            budget_max_sec=int(r["budget_max_sec"]) if "budget_max_sec" in r.keys() else 600,
        )

    def create_group_room(
        self,
        room_id: str,
        name: str,
        cwd: str,
        member_ids: list[str] | None = None,
        coordinator_id: str = "agy",
    ) -> Room:
        rid = room_id.lower().strip().lstrip("#")
        now = self._now()
        members = member_ids or [b.bot_id for b in self.list_bots()]
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO rooms (room_id, name, kind, cwd, write_enabled, coordinator_id, auto_collab, max_hops, created_at)
                VALUES (?, ?, 'group', ?, 0, ?, 1, 5, ?)
                """,
                (rid, name.strip(), str(Path(cwd).expanduser().resolve()), coordinator_id, now),
            )
            conn.execute("DELETE FROM room_members WHERE room_id = ?", (rid,))
            for idx, bid in enumerate(members):
                conn.execute(
                    "INSERT OR IGNORE INTO room_members (room_id, bot_id, position) VALUES (?, ?, ?)",
                    (rid, bid, idx),
                )
        room = self.get_room(rid)
        assert room is not None
        return room

    def update_room_cwd(self, room_id: str, cwd: str) -> None:
        resolved = str(Path(cwd).expanduser().resolve())
        with self._lock, self._connect() as conn:
            conn.execute("UPDATE rooms SET cwd = ? WHERE room_id = ?", (resolved, room_id))
            conn.execute("UPDATE bot_sessions SET native_session_id = '' WHERE room_id = ?", (room_id,))

    def rename_group_room(self, room_id: str, new_name: str) -> bool:
        cleaned = new_name.strip().lstrip("#")
        if not cleaned:
            return False
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT kind FROM rooms WHERE room_id = ?", (room_id,)).fetchone()
            if not row or row["kind"] != "group":
                return False
            conn.execute("UPDATE rooms SET name = ? WHERE room_id = ?", (cleaned, room_id))
            return True

    def delete_group_room(self, room_id: str) -> bool:
        if room_id == "main":
            return False
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT kind FROM rooms WHERE room_id = ?", (room_id,)).fetchone()
            if not row or row["kind"] != "group":
                return False
            conn.execute("DELETE FROM rooms WHERE room_id = ?", (room_id,))
            return True

    def set_room_write(self, room_id: str, write_enabled: bool) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("UPDATE rooms SET write_enabled = ? WHERE room_id = ?", (1 if write_enabled else 0, room_id))
            # Reset codex session so sandbox flag (-s workspace-write vs read-only) updates cleanly
            conn.execute("UPDATE bot_sessions SET native_session_id = '' WHERE room_id = ? AND bot_id = 'codex'", (room_id,))

    def set_room_coordinator(self, room_id: str, bot_id: str) -> bool:
        bid = bot_id.lower().strip().lstrip("@")
        with self._lock, self._connect() as conn:
            bot = conn.execute("SELECT bot_id, engine FROM bots WHERE bot_id = ?", (bid,)).fetchone()
            if not bot or bot["engine"] == "muse":
                return False
            conn.execute("UPDATE rooms SET coordinator_id = ? WHERE room_id = ?", (bid, room_id))
            conn.execute("INSERT OR IGNORE INTO room_members (room_id, bot_id, position) VALUES (?, ?, 0)", (room_id, bid))
            # Reset new coordinator's native session so it adopts Supervisor instructions cleanly
            conn.execute("UPDATE bot_sessions SET native_session_id = '' WHERE room_id = ? AND bot_id = ?", (room_id, bid))
            return True

    def get_room_members(self, room_id: str) -> list[BotProfile]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT b.* FROM bots b
                JOIN room_members rm ON rm.bot_id = b.bot_id
                WHERE rm.room_id = ?
                ORDER BY rm.position ASC, b.created_at ASC
                """,
                (room_id,),
            ).fetchall()
            return [self._row_to_bot(r) for r in rows]

    def toggle_room_member(self, room_id: str, bot_id: str) -> bool:
        with self._lock, self._connect() as conn:
            exists = conn.execute(
                "SELECT 1 FROM room_members WHERE room_id = ? AND bot_id = ?",
                (room_id, bot_id),
            ).fetchone()
            if exists:
                conn.execute("DELETE FROM room_members WHERE room_id = ? AND bot_id = ?", (room_id, bot_id))
                return False
            conn.execute(
                "INSERT INTO room_members (room_id, bot_id, position) VALUES (?, ?, 50)",
                (room_id, bot_id),
            )
            return True

    def add_message(
        self,
        room_id: str,
        sender_id: str,
        sender_name: str,
        sender_kind: str,
        content: str,
        tool_log: str = "",
        elapsed_sec: float = 0.0,
        ok: bool = True,
    ) -> ChatMessage:
        now = self._now()
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO messages (room_id, sender_id, sender_name, sender_kind, content, tool_log, elapsed_sec, ok, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (room_id, sender_id, sender_name, sender_kind, content, tool_log, elapsed_sec, 1 if ok else 0, now),
            )
            mid = int(cur.lastrowid or 0)
            return ChatMessage(
                msg_id=mid,
                room_id=room_id,
                sender_id=sender_id,
                sender_name=sender_name,
                sender_kind=sender_kind,
                content=content,
                tool_log=tool_log,
                elapsed_sec=elapsed_sec,
                ok=ok,
                created_at=now,
            )

    def get_messages(self, room_id: str, limit: int = 200, after_id: int = 0) -> list[ChatMessage]:
        with self._lock, self._connect() as conn:
            if after_id > 0:
                rows = conn.execute(
                    "SELECT * FROM messages WHERE room_id = ? AND msg_id > ? ORDER BY msg_id ASC LIMIT ?",
                    (room_id, after_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM (SELECT * FROM messages WHERE room_id = ? ORDER BY msg_id DESC LIMIT ?) ORDER BY msg_id ASC",
                    (room_id, limit),
                ).fetchall()
            return [
                ChatMessage(
                    msg_id=r["msg_id"],
                    room_id=r["room_id"],
                    sender_id=r["sender_id"],
                    sender_name=r["sender_name"],
                    sender_kind=r["sender_kind"],
                    content=r["content"],
                    tool_log=r["tool_log"],
                    elapsed_sec=float(r["elapsed_sec"]),
                    ok=bool(r["ok"]),
                    created_at=r["created_at"],
                )
                for r in rows
            ]

    def clear_room_history(self, room_id: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM messages WHERE room_id = ?", (room_id,))
            conn.execute("DELETE FROM bot_sessions WHERE room_id = ?", (room_id,))
            conn.execute("DELETE FROM tracked_tasks WHERE room_id = ?", (room_id,))

    def reset_room_sessions(self, room_id: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("UPDATE bot_sessions SET native_session_id = '' WHERE room_id = ?", (room_id,))

    def get_bot_session(self, room_id: str, bot_id: str) -> tuple[str, int]:
        with self._lock, self._connect() as conn:
            r = conn.execute(
                "SELECT native_session_id, last_synced_msg_id FROM bot_sessions WHERE room_id = ? AND bot_id = ?",
                (room_id, bot_id),
            ).fetchone()
            if not r:
                return "", 0
            return str(r["native_session_id"]), int(r["last_synced_msg_id"])

    def save_bot_session(self, room_id: str, bot_id: str, native_session_id: str, last_synced_msg_id: int) -> None:
        now = self._now()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO bot_sessions (room_id, bot_id, native_session_id, last_synced_msg_id, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(room_id, bot_id) DO UPDATE SET
                    native_session_id = CASE WHEN excluded.native_session_id != '' THEN excluded.native_session_id ELSE bot_sessions.native_session_id END,
                    last_synced_msg_id = excluded.last_synced_msg_id,
                    updated_at = excluded.updated_at
                """,
                (room_id, bot_id, native_session_id, last_synced_msg_id, now),
            )

    # --- Persistent Task Tracking Ledger ---
    def get_latest_task(self, room_id: str, active_only: bool = False) -> TrackedTask | None:
        with self._lock, self._connect() as conn:
            if active_only:
                r = conn.execute(
                    "SELECT * FROM tracked_tasks WHERE room_id = ? AND status != 'completed' ORDER BY task_id DESC LIMIT 1",
                    (room_id,),
                ).fetchone()
            else:
                r = conn.execute(
                    "SELECT * FROM tracked_tasks WHERE room_id = ? ORDER BY task_id DESC LIMIT 1",
                    (room_id,),
                ).fetchone()
            return self._row_to_task(r) if r else None

    @staticmethod
    def _row_to_task(r: sqlite3.Row) -> TrackedTask:
        return TrackedTask(
            task_id=int(r["task_id"]),
            room_id=r["room_id"],
            title=r["title"],
            goal=r["goal"],
            constraints=json.loads(r["constraints_json"] or "[]"),
            steps=json.loads(r["steps_json"] or "[]"),
            deliverables=json.loads(r["deliverables_json"] or "[]"),
            status=r["status"],
            round_num=int(r["round_num"]),
            updated_at=r["updated_at"],
        )

    def upsert_tracked_task(
        self,
        room_id: str,
        title: str,
        goal: str,
        steps: list[dict[str, Any]],
        status: str = "in_progress",
        constraints: list[str] | None = None,
        deliverables: list[str] | None = None,
        round_num: int = 1,
        task_id: int | None = None,
    ) -> TrackedTask:
        now = self._now()
        with self._lock, self._connect() as conn:
            existing = None
            if task_id is not None:
                existing = conn.execute("SELECT * FROM tracked_tasks WHERE task_id = ?", (task_id,)).fetchone()
            if existing is None:
                existing = conn.execute(
                    "SELECT * FROM tracked_tasks WHERE room_id = ? AND status != 'completed' ORDER BY task_id DESC LIMIT 1",
                    (room_id,),
                ).fetchone()

            if existing:
                tid = int(existing["task_id"])
                old_constraints = json.loads(existing["constraints_json"] or "[]")
                merged_constraints = list(dict.fromkeys([*old_constraints, *(constraints or [])]))
                old_deliv = json.loads(existing["deliverables_json"] or "[]")
                merged_deliv = list(dict.fromkeys([*old_deliv, *(deliverables or [])]))
                new_steps = steps if steps else json.loads(existing["steps_json"] or "[]")
                conn.execute(
                    """
                    UPDATE tracked_tasks
                    SET title = ?, goal = ?, constraints_json = ?, steps_json = ?, deliverables_json = ?,
                        status = ?, round_num = ?, updated_at = ?
                    WHERE task_id = ?
                    """,
                    (
                        title or existing["title"],
                        goal or existing["goal"],
                        json.dumps(merged_constraints, ensure_ascii=False),
                        json.dumps(new_steps, ensure_ascii=False),
                        json.dumps(merged_deliv, ensure_ascii=False),
                        status,
                        round_num,
                        now,
                        tid,
                    ),
                )
            else:
                cur = conn.execute(
                    """
                    INSERT INTO tracked_tasks (room_id, title, goal, constraints_json, steps_json, deliverables_json, status, round_num, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        room_id,
                        title or "协同任务",
                        goal,
                        json.dumps(constraints or [], ensure_ascii=False),
                        json.dumps(steps, ensure_ascii=False),
                        json.dumps(deliverables or [], ensure_ascii=False),
                        status,
                        round_num,
                        now,
                    ),
                )
                tid = int(cur.lastrowid or 0)

            row = conn.execute("SELECT * FROM tracked_tasks WHERE task_id = ?", (tid,)).fetchone()
            assert row is not None
            return self._row_to_task(row)

    def append_task_constraint(self, room_id: str, note: str) -> TrackedTask | None:
        with self._lock, self._connect() as conn:
            r = conn.execute(
                "SELECT * FROM tracked_tasks WHERE room_id = ? ORDER BY task_id DESC LIMIT 1",
                (room_id,),
            ).fetchone()
            if not r:
                return None
            tid = int(r["task_id"])
            cons = json.loads(r["constraints_json"] or "[]")
            if note not in cons:
                cons.append(note)
            # Re-open task if user gave follow-up instructions on a recently completed/waiting task
            new_status = "in_progress" if r["status"] in ("waiting_user", "completed") else r["status"]
            conn.execute(
                "UPDATE tracked_tasks SET constraints_json = ?, status = ?, updated_at = ? WHERE task_id = ?",
                (json.dumps(cons, ensure_ascii=False), new_status, self._now(), tid),
            )
            updated = conn.execute("SELECT * FROM tracked_tasks WHERE task_id = ?", (tid,)).fetchone()
            return self._row_to_task(updated) if updated else None

    # ------------------------------------------------------------------
    # Budget Guard (Alma-style per-room call & time circuit breaker)
    # ------------------------------------------------------------------
    def set_room_budget(self, room_id: str, max_calls: int, max_sec: int = 600) -> None:
        mc = max(1, min(50, int(max_calls)))
        ms = max(60, min(7200, int(max_sec)))
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE rooms SET budget_max_calls = ?, budget_max_sec = ? WHERE room_id = ?",
                (mc, ms, room_id),
            )

    # ------------------------------------------------------------------
    # Kanban Board Cards (Alma Boards: todo -> doing -> review -> done)
    # ------------------------------------------------------------------
    @staticmethod
    def _row_to_card(r: sqlite3.Row) -> BoardCard:
        return BoardCard(
            card_id=int(r["card_id"]),
            room_id=r["room_id"],
            title=r["title"],
            body=r["body"],
            col=r["col"],
            assignee=r["assignee"],
            needs_you=bool(r["needs_you"]),
            last_reply=r["last_reply"],
            error=r["error"],
            updated_at=r["updated_at"],
        )

    def add_board_card(
        self,
        room_id: str,
        title: str,
        body: str = "",
        assignee: str = "agy",
        col: str = "todo",
    ) -> BoardCard:
        now = self._now()
        c_col = col if col in ("todo", "doing", "review", "done") else "todo"
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO board_cards (room_id, title, body, col, assignee, needs_you, last_reply, error, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, 0, '', '', ?, ?)
                """,
                (room_id, title.strip(), body.strip(), c_col, assignee.lower().strip().lstrip("@"), now, now),
            )
            cid = int(cur.lastrowid or 0)
            row = conn.execute("SELECT * FROM board_cards WHERE card_id = ?", (cid,)).fetchone()
            assert row is not None
            return self._row_to_card(row)

    def list_board_cards(self, room_id: str) -> list[BoardCard]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM board_cards WHERE room_id = ?
                ORDER BY CASE col WHEN 'doing' THEN 0 WHEN 'review' THEN 1 WHEN 'todo' THEN 2 ELSE 3 END,
                         needs_you DESC, card_id ASC
                """,
                (room_id,),
            ).fetchall()
            return [self._row_to_card(r) for r in rows]

    def get_board_card(self, card_id: int) -> BoardCard | None:
        with self._lock, self._connect() as conn:
            r = conn.execute("SELECT * FROM board_cards WHERE card_id = ?", (int(card_id),)).fetchone()
            return self._row_to_card(r) if r else None

    def update_board_card(
        self,
        card_id: int,
        *,
        col: str | None = None,
        needs_you: bool | None = None,
        last_reply: str | None = None,
        error: str | None = None,
        assignee: str | None = None,
    ) -> BoardCard | None:
        with self._lock, self._connect() as conn:
            r = conn.execute("SELECT * FROM board_cards WHERE card_id = ?", (int(card_id),)).fetchone()
            if not r:
                return None
            new_col = col if col in ("todo", "doing", "review", "done") else r["col"]
            new_ny = int(needs_you) if needs_you is not None else int(r["needs_you"])
            new_rep = last_reply if last_reply is not None else r["last_reply"]
            new_err = error if error is not None else r["error"]
            new_asg = assignee.lower().strip().lstrip("@") if assignee else r["assignee"]
            conn.execute(
                """
                UPDATE board_cards
                SET col = ?, needs_you = ?, last_reply = ?, error = ?, assignee = ?, updated_at = ?
                WHERE card_id = ?
                """,
                (new_col, new_ny, new_rep[:400], new_err[:300], new_asg, self._now(), int(card_id)),
            )
            out = conn.execute("SELECT * FROM board_cards WHERE card_id = ?", (int(card_id),)).fetchone()
            return self._row_to_card(out) if out else None

    def delete_board_card(self, card_id: int) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM board_cards WHERE card_id = ?", (int(card_id),))
            return cur.rowcount > 0

    def room_needs_attention(self, room_id: str) -> tuple[bool, str]:
        """Return (needs_attention, badge) for Alma-style priority room pinning."""
        with self._lock, self._connect() as conn:
            ny = conn.execute(
                "SELECT COUNT(*) FROM board_cards WHERE room_id = ? AND needs_you = 1 AND col != 'done'",
                (room_id,),
            ).fetchone()[0]
            if ny:
                return True, "🔔待确认"
            t = conn.execute(
                "SELECT status FROM tracked_tasks WHERE room_id = ? ORDER BY task_id DESC LIMIT 1",
                (room_id,),
            ).fetchone()
            if t and t["status"] == "waiting_user":
                return True, "🔔待确认"
            rev = conn.execute(
                "SELECT COUNT(*) FROM board_cards WHERE room_id = ? AND col = 'review'",
                (room_id,),
            ).fetchone()[0]
            if rev:
                return True, f"👀待验收({rev})"
            return False, ""

    # ------------------------------------------------------------------
    # Local-First Transparent Memory (Alma Memory: global + per-room)
    # ------------------------------------------------------------------
    @staticmethod
    def _row_to_memory(r: sqlite3.Row) -> MemoryItem:
        return MemoryItem(
            mem_id=int(r["mem_id"]),
            scope=r["scope"],
            content=r["content"],
            source=r["source"],
            pinned=bool(r["pinned"]),
            created_at=r["created_at"],
        )

    def add_memory(self, scope: str, content: str, source: str = "user", pinned: bool = True) -> MemoryItem:
        clean = content.strip()
        if not clean:
            raise ValueError("记忆内容不能为空")
        now = self._now()
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO memories (scope, content, source, pinned, created_at) VALUES (?, ?, ?, ?, ?)",
                (scope, clean, source, int(pinned), now),
            )
            mid = int(cur.lastrowid or 0)
            row = conn.execute("SELECT * FROM memories WHERE mem_id = ?", (mid,)).fetchone()
            assert row is not None
            return self._row_to_memory(row)

    def list_memories(self, room_id: str | None = None) -> list[MemoryItem]:
        with self._lock, self._connect() as conn:
            if room_id:
                rows = conn.execute(
                    "SELECT * FROM memories WHERE scope = 'global' OR scope = ? ORDER BY CASE WHEN scope='global' THEN 0 ELSE 1 END, mem_id ASC",
                    (room_id,),
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM memories ORDER BY mem_id ASC").fetchall()
            return [self._row_to_memory(r) for r in rows]

    def delete_memory(self, mem_id: int) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM memories WHERE mem_id = ?", (int(mem_id),))
            return cur.rowcount > 0

    def set_memory_pinned(self, mem_id: int, pinned: bool) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "UPDATE memories SET pinned = ? WHERE mem_id = ?",
                (1 if pinned else 0, int(mem_id)),
            )
            return cur.rowcount > 0

    def add_reflection(self, room_id: str, lesson: str, global_scope: bool = False) -> MemoryItem:
        """Persist a mistake-to-rule reflection as a pinned memory that is never evicted."""
        clean = lesson.strip()
        if not clean:
            raise ValueError("反思规则内容不能为空")
        if not clean.startswith("[REFLECT]"):
            clean = f"[REFLECT] {clean}"
        scope = "global" if global_scope else room_id
        return self.add_memory(scope, clean, source="reflect", pinned=True)

    def format_memories_for_prompt(self, room_id: str) -> str:
        mems = self.list_memories(room_id)
        if not mems:
            return ""
        # Pinned rules (including /reflect lessons) are ALWAYS injected first and never evicted by recent notes.
        pinned_mems = [m for m in mems if m.pinned]
        normal_mems = [m for m in mems if not m.pinned][-12:]
        selected = pinned_mems + normal_mems
        lines = []
        for m in selected:
            tag = "全局" if m.scope == "global" else "本群"
            pin_mark = "📌" if m.pinned else ""
            lines.append(f"- [#{m.mem_id} {pin_mark}{tag}] {m.content}")
        return "【本地透明持久化记忆（跨会话有效，置顶规则必须严格遵守）】\n" + "\n".join(lines)
