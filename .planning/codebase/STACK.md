# Technology Stack

**Analysis Date:** 2026-04-09

## Languages

**Primary:**
- Python 3.11+ — All application code, `src/` tree

## Runtime

**Environment:**
- Python 3.11 or 3.12 (classifiers in `pyproject.toml`)

**Package Manager:**
- Poetry 2.0+ (`build-backend = "poetry.core.masonry.api"`)
- Lockfile: `poetry.lock` present

## Frameworks

**Core:**
- `python-telegram-bot` ^22.6 (with rate-limiter extra) — Telegram Bot API client
- `claude-agent-sdk` ^0.1.39 — Claude Code Python SDK (primary integration method)
- `anthropic` ^0.40.0 — Anthropic API client (available, SDK preferred)

**API:**
- `fastapi` ^0.115.0 — Webhook API server
- `uvicorn` ^0.34.0 (with standard extra) — ASGI server for FastAPI

**Scheduling:**
- `apscheduler` ^3.10 — Cron job scheduler (AsyncIOScheduler)

**Configuration:**
- `pydantic` ^2.11.5 — Settings validation via Pydantic Settings v2
- `pydantic-settings` ^2.9.1 — Environment variable loading
- `python-dotenv` ^1.0.0 — `.env` file support
- `PyYAML` ^6.0.2 — Project registry YAML parsing

**Database:**
- `aiosqlite` ^0.21.0 — Async SQLite driver

**Logging:**
- `structlog` ^25.4.0 — Structured logging (JSON in prod, console in dev)

**File I/O:**
- `aiofiles` ^24.1.0 — Async file operations

**Testing:**
- `pytest` ^8.4.0 — Test runner
- `pytest-asyncio` ^1.0.0 — Async test support (`asyncio_mode = "auto"`)
- `pytest-cov` ^6.1.1 — Coverage reporting
- `pytest-mock` ^3.14.1 — Mocking

**Code Quality:**
- `black` ^25.1.0 — Code formatting (88 char line length)
- `isort` ^6.0.1 — Import sorting (black profile)
- `flake8` ^7.2.0 — Linting
- `mypy` ^1.16.0 — Type checking (strict: `disallow_untyped_defs = true`)
- `autoflake` ^2.3.2 — Unused import removal
- `pre-commit` ^4.0.0 — Git hooks

**Dev:**
- `watchfiles` ^1.1.1 — Auto-restart on code changes (`make run-watch`)

**Optional (voice transcription extras):**
- `mistralai` ^1.0.0 — Mistral Voxtral voice transcription
- `openai` ^1.0.0 — OpenAI Whisper voice transcription

## Key Dependencies

**Critical:**
- `claude-agent-sdk` ^0.1.39 — Direct Python SDK for Claude Code. Uses `ClaudeSDKClient` with async streaming. Replaces CLI subprocess approach. Session IDs from `ResultMessage.session_id`.
- `python-telegram-bot` ^22.6 — Telegram Bot API. Uses v22+ async API with `Application.builder()` pattern. `AIORateLimiter` for built-in rate limiting.

**Infrastructure:**
- `aiosqlite` — Async SQLite with connection pooling (pool size: 5)
- `apscheduler` — Persistent cron jobs stored in `scheduled_jobs` table
- `fastapi` + `uvicorn` — Webhook server on port 8080 (configurable)

## Configuration

**Environment:**
- Pydantic Settings v2 with `SettingsConfigDict(env_file=".env", case_sensitive=False)`
- `.env` file loaded automatically; `.env.example` present with template
- `Settings` class in `src/config/settings.py` with validators and computed properties
- `FeatureFlags` class in `src/config/features.py` gates feature availability

**Build:**
- `pyproject.toml` — Single source of truth for dependencies and tool config
- `Makefile` — Dev commands (`make dev`, `make test`, `make lint`, `make format`)
- Entry point: `claude-telegram-bot = "src.main:run"`

**Required env vars:**
- `TELEGRAM_BOT_TOKEN` — Bot token from BotFather
- `TELEGRAM_BOT_USERNAME` — Bot username (without @)
- `APPROVED_DIRECTORY` — Base directory for project access (must exist)
- `ALLOWED_USERS` — Comma-separated Telegram user IDs

**Key optional env vars:**
- `ANTHROPIC_API_KEY` — API key (optional if Claude CLI is already authenticated)
- `ENABLE_API_SERVER=true` — Start FastAPI webhook server
- `ENABLE_SCHEDULER=true` — Start APScheduler
- `ENABLE_PROJECT_THREADS=true` — Enable topic-per-project routing
- `AGENTIC_MODE=false` — Switch to classic 13-command mode
- `DISABLE_SECURITY_PATTERNS=true` — Relax input validation (trusted envs only)
- `DISABLE_TOOL_VALIDATION=true` — Allow all Claude tools (e.g. MCP tools)

## Platform Requirements

**Development:**
- Python 3.11+
- Claude Code CLI installed and authenticated (`claude auth status`)
- Poetry for dependency management
- Telegram Bot Token from @BotFather

**Production:**
- Linux/macOS (Windows untested — project uses Unix path conventions)
- Claude Code CLI accessible on PATH (or `CLAUDE_CLI_PATH` set)
- Persistent storage directory for SQLite database (`data/bot.db` default)
- Optional: systemd service (see `SYSTEMD_SETUP.md`)

**Deployment model:**
- Single-process async application
- Polling mode (default): Long-polls Telegram API
- Webhook mode (optional): `WEBHOOK_URL` + `WEBHOOK_PORT=8443`
- API server (optional): Separate FastAPI process on `API_SERVER_PORT=8080`
- No container/Docker config in repo — deploy via pip install or source

**Proxy support:**
- Reads `HTTPS_PROXY` / `HTTP_PROXY` env vars, configures httpx proxy explicitly (workaround for PTB not auto-detecting proxies)

## Version Management

- Single version source in `pyproject.toml`
- Read at runtime via `importlib.metadata`
- `make bump-patch/minor/major` — commits, tags, and pushes to trigger GitHub Release
- CI runs tests on tag push, generates GitHub Release with auto-notes

---

*Stack analysis: 2026-04-09*
