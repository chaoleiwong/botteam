# Contributing to BotTeam

Thank you for your interest in contributing to **BotTeam**!

## Ways to Contribute

- **Report bugs** or edge cases on macOS, Linux, or Windows using [GitHub Issues](https://github.com/chaoleiwong/botteam/issues).
- **Suggest new adapters** (e.g., Claude Code, Gemini CLI, Ollama, OpenCode) or TUI workflow improvements.
- **Submit Pull Requests** with focused, well-tested changes.

## Development Setup

```bash
git clone https://github.com/chaoleiwong/botteam.git
cd botteam
bash install.sh        # macOS / Linux
# or: powershell -ExecutionPolicy Bypass -File .\install.ps1  (Windows)
```

Verify your environment:

```bash
botteam doctor
```

## Pull Request Guidelines

1. Keep PRs focused on a single feature or bug fix.
2. Never commit local runtime data (`data/`, `deliverables/`, `runs/`, `*.db*`, `.venv/`).
3. Test both CLI diagnostics (`botteam doctor`) and TUI startup before opening a PR.
4. Keep documentation and comments in clear English.
