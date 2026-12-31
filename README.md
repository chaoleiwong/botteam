# BotTeam · 多智能体终端协同工作台

BotTeam 是一个跨平台（macOS / Linux / Windows 10/11）全屏终端多智能体协同工作台，基于 Python、Textual 与 SQLite 构建。它把本机已登录的 **Antigravity (`agy`)**、**Grok CLI**、**OpenAI Codex CLI** 与 **Muse.app**（macOS 桌面辅助功能桥接）统一接入同一个终端界面协同工作，直接复用官方订阅 CLI，无需额外付费 API Key。

- 完整图文手册见 [使用说明.md](./使用说明.md)
- 全部配图源码与高清图位于 [docs/images/](./docs/images/)

---

## 1. 全屏工作台总览

![BotTeam 全屏交互式工作台界面与功能区图解](./docs/images/01_tui_workbench.png)

- **等批置顶**：存在待验收卡片、待确认提问或预算触顶的项目群自动置顶并高亮提醒。
- **多引擎总管**：默认由 `@agy` 担任总管（侧栏带 `[总管]` 徽章），可随时执行 `/coord agy|grok|codex` 切换统筹引擎。
- **提问变按钮**：输入框上方根据实时状态自动弹出「验收」「重做」「预算 +4 次」「终止卡顿 Bot」等一键操作按钮。
- **三页签抽屉**：右侧抽屉集成「看板」「记忆」「设置」，支持直接鼠标点击运行、验收、删除与配置调整。

---

## 2. 调度架构与四列看板闭环

![BotTeam 多引擎总管调度架构与四列看板闭环流程](./docs/images/02_architecture_workflow.png)

- **按需白名单防乱派**：普通单问单答由当前总管直接回答，零额外派单；明确点名分工时严格锁定白名单，防止误派无关成员。
- **双层文件安全边界**：默认开启「原件只读 + `deliverables/` 独立可写」，保护原始图纸与合同台账不被覆盖或删除。
- **预算熔断防烧穿**：按房间独立统计单轮调用次数与累计耗时（默认 `8 次 / 600s`），触顶后自动拦截并等待人工确认续跑。
- **四列自动化看板**：支持 `待办 (todo)` -> `进行中 (doing)` -> `待验收 (review)` -> `完成 (done)`，任务完成后强制进入「待验收」，绝不跳过人工确认。

---

## 3. 实时监控大屏、看门狗与透明记忆

![Bot 实时监控大屏 (F2)、静默卡死看门狗与透明记忆机制](./docs/images/03_monitor_and_safety.png)

- **1 秒级监控大屏（`F2`）**：集中查看所有智能体的独立计时、底层 `PID`、当前调用工具、成功率与最近事件流。
- **静默卡死分级看门狗**：连续 `45s` 无输出自动标黄预警，超过 `120s` 标红告警并触发桌面通知，支持 `/kill @bot` 精准单杀卡顿进程而不影响其他成员。
- **本地透明持久化记忆（`/mem`）**：支持「全局记忆」与「本群记忆」双作用域，存储在本地 SQLite，跨会话、跨 `/reset` 永久有效，100% 透明可随时增删。

---

## 4. 一页纸快捷键与指令速查

![BotTeam 一页纸快捷键与指令速查卡](./docs/images/04_quick_reference_card.png)

---

## 快速安装与启动

环境要求：Python 3.10+，本机已安装并登录至少一个受支持的 CLI（`agy` / `grok` / `codex`）。

### macOS / Linux

```bash
git clone https://github.com/chaoleiwong/botteam.git
cd botteam
bash install.sh
```

`install.sh` 会自动创建独立 `.venv` 虚拟环境、安装依赖（`textual`、`rich`、`openpyxl`、`pypdf`）并将 `botteam` 链接至 `~/.local/bin/botteam`。

### Windows 10 / 11（PowerShell）

```powershell
git clone https://github.com/chaoleiwong/botteam.git
cd botteam
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

### 启动与自检

```bash
# 1. 启动全屏交互工作台（默认绑定当前目录，原件只读）
botteam ~/your-project

# 2. 启动 tmux 多窗格驾驶舱（macOS / Linux）
botteam tmux ~/your-project

# 3. 检查 agy / grok / codex 订阅登录状态与代理
botteam doctor
```

---

## 目录结构

```text
botteam/
├── botteam.py         # CLI 入口（tui / tmux / run / doctor）
├── tui.py             # Textual 全屏终端 UI、监控大屏、三页签抽屉与弹窗
├── stream_engine.py   # 异步流式引擎、按需白名单调度、遥测看门狗与预算熔断
├── store.py           # SQLite WAL 持久化（房间 / 消息 / 看板卡片 / 透明记忆）
├── adapters.py        # AGY / Grok / Codex / Muse 适配器与只读沙箱护栏
├── orchestrator.py    # 批处理多阶段协同编排器
├── tmux_workspace.py  # tmux 多窗格驾驶舱启动器
├── muse_ax.swift      # macOS Muse.app 辅助功能桥接源码
├── install.sh         # macOS / Linux 一键安装脚本
├── install.ps1        # Windows PowerShell 一键安装脚本
├── docs/images/       # 图文说明书高清配图
├── 使用说明.md         # 完整图文使用手册
└── requirements.txt   # Python 依赖清单
```

## License

[MIT](./LICENSE)
