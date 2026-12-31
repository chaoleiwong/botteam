<div align="center">

# BotTeam

**Multi-Agent Terminal Workspace (TUI) for Orchestrating Antigravity (`agy`), OpenAI Codex CLI, Grok CLI & Muse**

*One unified full-screen terminal. Swappable lead coordinator, 4-column Kanban boards, live telemetry monitor, read-only workspace sandbox & local-first memory — **zero extra API keys required**.*

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](./LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB.svg)](https://www.python.org/downloads/)
[![Platform](https://img.shields.io/badge/Platform-macOS%20%7C%20Linux%20%7C%20Windows-10B981.svg)](#quick-start)
[![TUI: Textual](https://img.shields.io/badge/TUI-Textual-06B6D4.svg)](https://textual.textualize.io/)
[![GitHub Stars](https://img.shields.io/github/stars/chaoleiwong/botteam?style=social)](https://github.com/chaoleiwong/botteam/stargazers)

[**Full User Guide**](./USER_GUIDE.md) · [**Quick Start**](#quick-start) · [**Architecture**](#2-orchestration-architecture--kanban-lifecycle) · [**Cheat Sheet**](#4-one-page-quick-reference-cheat-sheet) · [**Contributing**](./CONTRIBUTING.md)

</div>

---

## Why BotTeam?

Most developers already pay for official AI CLI subscriptions (**Antigravity `agy`**, **OpenAI Codex CLI**, **Grok CLI**), yet end up juggling four separate terminal tabs, copy-pasting context between agents, and worrying about runaway token loops or accidental edits to source files.

**BotTeam** brings all of your existing CLI agents into a single, keyboard-and-mouse full-screen TUI built on **Python + Textual + SQLite**:

| Capability | BotTeam |
| :--- | :--- |
| **Zero Extra API Keys** | Directly reuses your locally authenticated `agy`, `codex`, `grok`, and `muse` CLIs |
| **Swappable Coordinator** | `@agy` leads by default; switch live to `@grok` or `@codex` anytime with `/coord` |
| **Anti-Spam Allowlist** | Simple Q&A triggers zero dispatches; explicit `@mentions` strictly lock worker scope |
| **4-Column Kanban Boards** | `todo` -> `doing` -> `review` -> `done` with mandatory human sign-off |
| **Budget Circuit Breaker** | Per-room cap (default `8 calls / 600s`) stops runaway loops before burning quota |
| **Read-Only Safety Guard** | Protects your original workspace by default; writes outputs to isolated `deliverables/` |
| **Live Telemetry (`F2`)** | 1s refresh per-agent timer, PID, active tool, 45s/120s stall watchdog & `/kill @bot` |
| **Local-First Memory** | Transparent global & per-room SQLite memory that survives restarts and `/reset` |

---

## 1. Full-Screen Interactive TUI Workspace

![BotTeam Full-Screen Interactive TUI Workspace](./docs/images/01_tui_workbench.png)

- **Priority Room Pinning**: Rooms awaiting Kanban review, user approval, or budget extension automatically pin to the top of the sidebar.
- **Swappable Lead Coordinator**: The active coordinator carries a `[LEAD]` badge in the sidebar and can be switched on the fly via `/coord agy|grok|codex`.
- **Ask-User Action Bar**: Contextual one-click buttons (`Approve`, `Retry`, `Budget +4`, `Kill Stalled`) appear directly above the input box whenever action is needed.
- **3-Tab Visual Drawer (`Ctrl+B`)**: Manage **Board**, **Memory**, and **Config** with direct mouse clicks — no memorization required.

---

## 2. Orchestration Architecture & Kanban Lifecycle

![BotTeam Multi-Engine Orchestration Architecture & Kanban Lifecycle](./docs/images/02_architecture_workflow.png)

- **On-Demand Dispatch Allowlist**: Code-level gating prevents the coordinator from needlessly waking other agents on simple questions, while honoring explicit multi-agent assignments.
- **Dual-Layer File Safety Sandbox**: Original workspace directories remain **Read-Only** by default (`Ctrl+W` to toggle); generated reports, CSVs, and spreadsheets are written to per-room `deliverables/<room>/`.
- **Human-in-the-Loop Kanban**: Finished tasks move automatically to **In Review** and wait for human confirmation (`Done` button or `/card done <id>`).

---

## 3. Live Bot Monitor (`F2`), Stall Watchdog & Local Memory

![Live Bot Monitor (F2), Stall Watchdog & Local-First Memory](./docs/images/03_monitor_and_safety.png)

- **1-Second Telemetry Dashboard (`F2`)**: Inspect every agent's PID, elapsed time, active tool call, success/error counts, and recent event stream.
- **Escalating Stall Watchdog**: Silent agents flag amber at `45s` and red at `120s` with native desktop notifications (macOS Notification Center / Linux `notify-send`).
- **Precision Single-Agent Kill (`/kill @bot`)**: Terminate one wedged subprocess without interrupting healthy teammates.
- **100% Transparent Local Memory (`/mem`)**: Persist project rules and global preferences in SQLite; inspect or delete any entry at any time.

---

## 4. One-Page Quick Reference Cheat Sheet

![BotTeam Quick Reference Cheat Sheet](./docs/images/04_quick_reference_card.png)

---

## Quick Start

**Requirements**: Python 3.10+ and at least one authenticated CLI (`agy`, `codex`, or `grok`) installed locally.

### macOS / Linux

```bash
git clone https://github.com/chaoleiwong/botteam.git
cd botteam
bash install.sh
```

`install.sh` creates an isolated `.venv`, installs dependencies (`textual`, `rich`, `openpyxl`, `pypdf`), and symlinks `botteam` to `~/.local/bin/botteam`.

### Windows 10 / 11 (PowerShell)

```powershell
git clone https://github.com/chaoleiwong/botteam.git
cd botteam
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

### Verify & Launch

```bash
# 1. Check installed CLIs, auth status & local proxy
botteam doctor

# 2. Launch the full-screen TUI workspace (defaults to read-only on your project dir)
botteam ~/your-project

# 3. Launch the multi-pane tmux cockpit (macOS / Linux)
botteam tmux ~/your-project
```

For full walkthroughs, custom bot personas, and troubleshooting, read the [Illustrated User Guide](./USER_GUIDE.md).

---

## Project Structure

```text
botteam/
├── botteam.py         # CLI entrypoint (tui / tmux / run / doctor)
├── tui.py             # Textual full-screen UI, F2 monitor, 3-tab drawer & modals
├── stream_engine.py   # Async streaming engine, allowlist dispatch, watchdog & budget guard
├── store.py           # SQLite WAL persistence (rooms, messages, Kanban cards, memory)
├── adapters.py        # AGY / Grok / Codex / Muse adapters & read-only sandbox guard
├── orchestrator.py    # Multi-stage batch orchestration runner
├── tmux_workspace.py  # Multi-pane tmux workspace launcher
├── muse_ax.swift      # macOS Muse.app Accessibility bridge source
├── install.sh         # macOS / Linux installer
├── install.ps1        # Windows PowerShell installer
├── docs/images/       # High-DPI diagrams & social preview banner
├── USER_GUIDE.md      # Complete illustrated user manual
└── requirements.txt   # Python dependencies
```

---

## Contributing & Community

Issues, feature requests, and pull requests are welcome! See [CONTRIBUTING.md](./CONTRIBUTING.md) to get started.

If BotTeam saves you time across your AI CLIs, consider giving the repo a **Star** — it helps other developers discover the project.

## License

[MIT](./LICENSE)
