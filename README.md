# BotTeam · 多智能体终端协同工作台

**BotTeam** 是一个跨平台（macOS / Linux）全屏终端多智能体协同工作台（基于 Python + Textual + SQLite），将本机已登录的 **Grok CLI**、**Antigravity (`agy`)**、**OpenAI Codex CLI** 与 **Muse.app**（macOS 辅助功能桥接）统一接入同一个终端界面中协同工作。

无需额外购买付费 API Key，直接复用你本机已登录的官方订阅 CLI。

---

## 核心特性

- **按需统筹调度 + 闭环跟踪**：群聊默认由 `@grok`（总管）接单，采用代码级硬白名单防过度派单；支持 `@agy` / `@codex` / `@muse` / `@all` 精准点名与多轮闭环核验，原件目录默认只读保护，交付文件自动落盘至独立 `deliverables/` 目录。
- **四列自动化任务看板（Boards）**：支持 `待办 (todo) → 进行中 (doing) → 待验收 (review) → 完成 (done)` 状态流转，任务完成后自动进入「待验收」等待人工确认，右侧三页签抽屉支持直接点击运行、验收或删除卡片。
- **等批置顶 + 提问变按钮**：有待验收卡片、待确认提问或预算触顶的群聊自动置顶高亮；输入框上方自动弹出 `✔️ 验收`、`✅ 同意执行`、`⚡ 预算+4次`、`🔪 终止卡顿` 等一键操作按钮。
- **Bot 实时监控大屏（`F2`）与静默卡死看门狗**：1 秒级刷新每个智能体的独立运行计时、底层 `PID`、当前调用工具、历史成功率与最近事件流；连续 `45s` 无输出标黄预警、`120s` 标红疑似卡死，支持**精准单杀（`/kill @bot`）**单个卡顿进程而不影响其他成员。
- **防烧穿预算熔断器（`/budget`）**：按房间独立设置单轮最大调用次数与累计耗时上限（默认 `8 次 / 600s`），超限自动拦截派单并提醒确认。
- **本地透明持久化记忆（`/mem`）**：支持全局与单群双作用域，跨会话、跨 `/reset` 永久生效，100% 本地透明可随时增删查看。
- **四角色军团一键编队（`/legion`）**：一键自动建立分工卡片并交由总管协同推进。
- **高质感交互细节**：深曜石三栏布局、右侧三页签可交互抽屉（`📋 看板` / `🧠 记忆` / `⚙️ 设置`）、零命令可视化弹窗、`Ctrl+K` 快速跳转与命令面板、智能滚屏（上翻历史不强行拉底）、`↑`/`↓` 历史翻阅、一键复制末条回复（`/copy`）与桌面通知提醒（`/notify`）。

---

## 快速安装

要求：Python 3.10+，本机已安装并登录至少一个受支持的 CLI（`grok` / `agy` / `codex`）。

```bash
git clone https://github.com/chaoleiwong/botteam.git
cd botteam
bash install.sh
```

`install.sh` 会自动创建独立 `.venv` 虚拟环境、安装依赖（`textual`、`rich`、`openpyxl`、`pypdf`）并将 `botteam` 软链接至 `~/.local/bin/botteam`。

---

## 启动与常用操作

```bash
# 1. 启动全屏交互终端（默认绑定当前目录，原件只读）
botteam ~/your-project

# 2. 启动 tmux 多窗格驾驶舱
botteam tmux ~/your-project

# 3. 检查四端 CLI 登录状态
botteam doctor
```

### 常用快捷键与斜杠指令

| 快捷键 / 指令 | 说明 |
| :--- | :--- |
| `F1` | 打开快捷键与指令帮助弹窗 |
| `F2` / `/monitor` | 打开 **Bot 实时监控大屏**（独立计时、卡死预警、精准单杀） |
| `Ctrl+K` | 打开 **快速跳转与命令面板**（模糊搜索群聊、单聊与指令） |
| `Alt+1` ~ `Alt+5` / `F3` / `F4` | 秒切项目群聊 |
| `Ctrl+W` / `/write on\|off` | 切换 `🔒 原件只读(交付可写)` / `✏️ 全工作区可写` |
| `Ctrl+N` / `Ctrl+R` | 新建项目群 / 修改当前群名 |
| `Ctrl+B` | 展开或收起右侧三页签抽屉（看板 / 记忆 / 设置） |
| `Esc` / `/kill @bot` | 停止全部运行 / 精准单杀单个卡顿 Bot |
| `/board` / `/card add\|run\|done\|del` | 四列任务看板管理 |
| `/mem` / `/mem add` / `/mem global` | 本地透明持久化记忆管理 |
| `/budget <次数> [秒数]` | 调整防烧穿预算熔断上限 |
| `/legion <任务描述>` | 一键启动四角色军团协同编队 |
| `/copy` / `/retry` / `/notify` / `/reload` | 复制末条回复 / 重试上轮 / 开关桌面通知 / 热重载界面 |

详细使用说明见 [使用说明.md](./使用说明.md)。

---

## 目录结构

```text
botteam/
├── botteam.py         # CLI 入口（tui / tmux / run / doctor）
├── tui.py             # Textual 全屏终端 UI、监控大屏、三页签抽屉与弹窗
├── stream_engine.py   # 异步流式引擎、按需白名单调度、遥测看门狗与预算熔断
├── store.py           # SQLite WAL 持久化（房间/消息/看板卡片/透明记忆）
├── adapters.py        # Grok / AGY / Codex / Muse 适配器与只读沙箱护栏
├── orchestrator.py    # 批处理多阶段协同编排器
├── tmux_workspace.py  # tmux 多窗格驾驶舱启动器
├── muse_ax.swift      # macOS Muse.app 辅助功能桥接源码
├── install.sh         # 一键安装脚本
└── requirements.txt   # Python 依赖清单
```

## License

[MIT](./LICENSE)
