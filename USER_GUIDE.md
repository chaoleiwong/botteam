# BotTeam Illustrated User Guide

This guide walks through installation, workspace layout, coordinator switching, Kanban automation, live monitoring, local memory, and troubleshooting for **BotTeam** on macOS, Linux, and Windows 10/11.

---

## 1. Quick Start

### Install

- **macOS / Linux**:

```bash
git clone https://github.com/chaoleiwong/botteam.git
cd botteam
bash install.sh
```

- **Windows 10 / 11 (PowerShell)**:

```powershell
git clone https://github.com/chaoleiwong/botteam.git
cd botteam
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

### Health Check & Launch

```bash
# Verify locally installed CLIs (agy / grok / codex) and proxy status
botteam doctor

# Start the full-screen TUI bound to your project directory
botteam ~/your-project
```

By default, BotTeam opens `# main-room` with your workspace in **Read-Only** mode and routes all generated deliverables into an isolated `deliverables/` directory.

---

## 2. Workspace Layout & UI Controls

![BotTeam Full-Screen Interactive TUI Workspace](./docs/images/01_tui_workbench.png)

### Top Status Bar
- Displays the active room name, running agents with live elapsed time, current budget usage (`calls / limit`), bound working directory, and clickable buttons for **F2 Monitor**, **Read-Only / Writable**, and **Drawer**.

### Left Sidebar
- **Rooms (`Alt+1` ~ `Alt+5`)**: Rooms with cards in **Review**, pending user confirmation, or tripped budget limits automatically pin to the top and highlight in amber. Use `Ctrl+N` to create a room and `Ctrl+R` to rename it.
- **Agents (Direct Messages)**: Click `@agy`, `@grok`, `@codex`, or `@muse` for isolated 1-on-1 chats. The active group coordinator displays a `[LEAD]` badge.
- **Live Telemetry Preview**: Compact real-time status for every agent; press `F2` to expand the full monitoring dashboard.

### Center Chat Stream & Action Bar
- **Smart Auto-Scroll**: Scrolling up to read history pauses auto-scroll; returning to the bottom automatically resumes live streaming.
- **Ask-User Action Bar**: Whenever a card finishes, a budget cap triggers, or an agent stalls, one-click buttons (`Approve`, `Retry`, `Budget +4`, `Kill Stalled`) appear right above the input bar.
- **Input History**: Press `Up` / `Down` arrows inside the input box to cycle through previous prompts.

### Right 3-Tab Drawer (`Ctrl+B`)
- **Board**: Shows coordinator loop tracking and clickable 4-column Kanban cards (`Run`, `Done`, `Del`, `+ New Kanban Card`).
- **Memory**: Displays global and room-scoped local memories with one-click creation and deletion.
- **Config**: Adjust active coordinator, budget caps, workspace read/write mode, notifications, and working directory.

---

## 3. Orchestration, Coordinator Switching & Kanban

![BotTeam Multi-Engine Orchestration Architecture & Kanban Lifecycle](./docs/images/02_architecture_workflow.png)

### Built-in Agents

| Agent | Underlying CLI | Typical Strengths |
| :--- | :--- | :--- |
| `@agy` | Antigravity CLI | Default coordinator; deep reasoning, cross-file audits, planning & dispatch |
| `@grok` | Grok CLI | Fast lookups, research, general Q&A & quick verification |
| `@codex` | OpenAI Codex CLI | Code generation, Python scripting, CSV/XLSX processing & precise deliverables |
| `@muse` | Muse.app (macOS) | Accessibility desktop bridge & independent second-opinion review |

### Switching the Coordinator (`/coord`)

`@agy` leads by default. Switch the active room's coordinator at any time:

```text
/coord agy     # Set AGY as coordinator (default)
/coord grok    # Set Grok as coordinator
/coord codex   # Set Codex as coordinator
```

### Three Ways to Collaborate

1. **Natural Language**: Message the room directly. Simple questions are answered directly by the coordinator with zero extra dispatches; multi-step tasks are split and dispatched via the allowlist.
2. **Explicit `@mentions`**: e.g. `@codex audit the API routes read-only and @grok draft the migration checklist` — strictly locks dispatch to the named agents in parallel.
3. **Blind Review (`@all`)**: e.g. `@all review this architecture proposal and flag risks` — every available agent responds independently.

### 4-Column Kanban & Agent Squads

- Cards flow through `todo` -> `doing` -> `review` -> `done`.
- Completed cards always stop in **Review** so a human verifies deliverables before clicking **Done** or running `/card done <id>`.
- Run `/legion <task description>` to spin up a 4-role squad and auto-populate Kanban cards for each role.

### Dual-Layer File Safety Sandbox

- **Read-Only Workspace (Default)**: Agents cannot overwrite, move, or delete files in your bound project folder.
- **Isolated `deliverables/`**: All generated reports, tables, and artifacts are written safely to `deliverables/<room>/`.
- **Writable Mode**: Press `Ctrl+W` or run `/write on` when you intentionally want agents to edit files in place; run `/write off` to lock again.

---

## 4. Live Monitor (`F2`), Stall Watchdog & Local Memory

![Live Bot Monitor (F2), Stall Watchdog & Local-First Memory](./docs/images/03_monitor_and_safety.png)

### Silent Stall Watchdog & Precision Kill

1. **0s – 45s (Healthy)**: Real-time streaming with per-agent elapsed time and active tool name.
2. **45s – 120s (Silent Warning)**: Sidebar highlights the agent in amber and surfaces a quick kill button.
3. **> 120s (Suspected Stall)**: Alerts in red and fires a native desktop notification. Press `F2` and click **Kill** for that agent, or run `/kill @bot`. Other running agents are unaffected.
4. Run `/retry` to re-run the last prompt cleanly.

### Local-First Transparent Memory (`/mem`)

Store recurring rules (coding conventions, formatting rules, project constraints) in local SQLite memory that persists across restarts and `/reset`:

```text
/mem                                        # List all active global & room memories
/mem add Always format currency to 2 dp     # Save room-scoped memory
/mem global Cite file paths in all audits   # Save global memory for every room
/mem del 3                                  # Delete memory #3
```

### Desktop Notifications (`/notify`)

Native notifications trigger on long jobs (>15s), cards entering Review, budget circuit breakers, and suspected stalls (macOS Notification Center / Linux `notify-send`). Toggle with `/notify on` or `/notify off`.

---

## 5. One-Page Quick Reference Cheat Sheet

![BotTeam Quick Reference Cheat Sheet](./docs/images/04_quick_reference_card.png)

---

## 6. Troubleshooting

| Symptom | Resolution |
| :--- | :--- |
| An agent shows unavailable or auth error | Exit and run `botteam doctor`, then re-authenticate the flagged CLI (`agy`, `codex`, or `grok`) |
| One agent hangs with no output | Press `F2` to inspect its PID and silent timer; run `/kill @bot`, then `/retry` |
| Timeouts behind a local proxy | Verify your local proxy is running; BotTeam auto-detects standard local proxy ports |
| Bound working directory was moved or deleted | Run `/cwd <valid-path>`; the engine automatically falls back to `$HOME` if a stored path no longer exists |
| Budget circuit breaker pauses dispatch | Click **Budget +4** above the input box, or raise limits via `/budget 12 900` |
| Want updated code to take effect immediately | Run `/reload` inside the TUI to hot-reload without exiting |
