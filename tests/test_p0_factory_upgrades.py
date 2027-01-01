#!/usr/bin/env python3
"""Automated regression tests for BotTeam P0 Software-Factory upgrades."""
from __future__ import annotations

import asyncio
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from store import TeamStore  # noqa: E402
from stream_engine import (  # noqa: E402
    _snapshot_deliverables,
    _verify_deliverables_evidence,
    _wants_deliverable_file,
    extract_mentions,
)


class TestP0FactoryUpgrades(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmp.name)
        self.store = TeamStore(db_path=self.tmp_path / "test_botteam.db")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_deliverable_keyword_detection(self) -> None:
        self.assertTrue(_wants_deliverable_file("最后汇总输出可落地的升级方案并保存到 deliverables/"))
        self.assertTrue(_wants_deliverable_file("Please export the audit report to markdown"))
        self.assertFalse(_wants_deliverable_file("你好，介绍一下自己"))

    def test_evidence_gate_blocks_missing_or_failed_write_and_passes_on_file(self) -> None:
        deliv = self.tmp_path / "deliverables"
        deliv.mkdir(parents=True, exist_ok=True)
        before = _snapshot_deliverables(deliv)

        # Case 1: No file written (regression for grp-9204 Codex read-only failure)
        ok, changed, reason = _verify_deliverables_evidence(
            deliv, before, "报告草稿 87 行，写入审批请求失败，尚未落盘。"
        )
        self.assertFalse(ok)
        self.assertEqual(changed, [])
        self.assertIn("失败", reason)

        # Case 2: Empty 0-byte file must also fail
        empty = deliv / "empty.md"
        empty.write_text("", encoding="utf-8")
        ok2, changed2, _ = _verify_deliverables_evidence(deliv, before, "已完成输出")
        self.assertFalse(ok2)
        self.assertEqual(changed2, [])

        # Case 3: Real non-empty deliverable written -> passes Evidence Gate
        report = deliv / "roadmap.md"
        report.write_text("# BotTeam Roadmap\n- P0 Evidence Gate\n", encoding="utf-8")
        ok3, changed3, summary3 = _verify_deliverables_evidence(deliv, before, "报告已成功写入 deliverables/roadmap.md")
        self.assertTrue(ok3)
        self.assertEqual(len(changed3), 1)
        self.assertIn("roadmap.md", summary3)

    def test_pinned_and_reflect_memories_never_evicted(self) -> None:
        room = self.store.create_group_room("test-room", "Test Room", str(self.tmp_path))
        ref = self.store.add_reflection(room.room_id, "禁止在未核验落盘文件前宣布任务完成", global_scope=True)
        self.assertTrue(ref.pinned)
        self.assertTrue(ref.content.startswith("[REFLECT]"))

        # Add 25 ordinary unpinned memories to verify pinned rule is NOT evicted by sliding window
        for i in range(25):
            self.store.add_memory(room.room_id, f"普通记录 #{i}", pinned=False)

        ctx = self.store.format_memories_for_prompt(room.room_id)
        self.assertIn("禁止在未核验落盘文件前宣布任务完成", ctx)
        self.assertIn("📌", ctx)
        self.assertIn("普通记录 #24", ctx)
        self.assertNotIn("普通记录 #0\n", ctx)

        # Test pin / unpin toggle
        self.assertTrue(self.store.set_memory_pinned(ref.mem_id, False))
        mems = {m.mem_id: m for m in self.store.list_memories(room.room_id)}
        self.assertFalse(mems[ref.mem_id].pinned)

    def test_room_invalid_cwd_auto_heals(self) -> None:
        ghost_dir = self.tmp_path / "deleted_dir"
        ghost_dir.mkdir()
        room = self.store.create_group_room("ghost-room", "Ghost Room", str(ghost_dir))
        ghost_dir.rmdir()

        healed = self.store.get_room(room.room_id)
        self.assertIsNotNone(healed)
        assert healed is not None
        self.assertTrue(Path(healed.cwd).is_dir())
        self.assertEqual(Path(healed.cwd), Path.home())

    def test_explicit_mentions_with_coordinator_detected(self) -> None:
        room = self.store.create_group_room("collab-room", "Collab", str(self.tmp_path), coordinator_id="grok")
        members = {b.bot_id: b for b in self.store.get_room_members(room.room_id)}
        mentions = extract_mentions("由 @grok 调研，@codex 对照源码", members)
        self.assertIn("grok", mentions)
        self.assertIn("codex", mentions)


if __name__ == "__main__":
    unittest.main(verbosity=2)
