---
phase: 08
plan: 08-01
phase_name: multi-bot-config-layer
plan_name: MultiBotConfig Model + YAML Loader
type: implementation
subsystem: config
tags: [multi-bot, pydantic, yaml, config]
dependency_graph:
  requires: []
  provides: [BotConfig model, MultiBotConfig model, load_multi_bot_config]
  affects: [src/config/]
tech_stack:
  added: []
  patterns: [Pydantic BaseModel, SecretStr for secrets, field_validator, YAML parsing with error wrapping]
key_files:
  created:
    - src/config/multi_bot.py
    - tests/unit/test_multi_bot_config.py
  modified: []
decisions:
  - Bot ID validated as alphanumeric + underscore only
  - Token validated against Telegram pattern (digits:alphanumeric-dash-underscore)
  - Username strips leading @ if present
  - display_name defaults to None (get_display_name() falls back to @username or id)
  - approved_directory stored as Optional[str] (not Path) to defer directory validation to Settings layer
  - Missing fields wrapped in ConfigurationError with context preserved
metrics:
  duration: pre-existing (created in prior session)
  completed_date: 2026-04-10
  tests: 23 passing
  mypy: clean
---

# Phase 08 Plan 08-01: MultiBotConfig Model + YAML Loader Summary

## One-liner

Pydantic `BotConfig` and `MultiBotConfig` models with YAML loader, full validation (token format, unique IDs, required fields), and `SecretStr` redaction for bot tokens.

## Tasks Completed

| Task | Description | Commit | Files |
|------|-------------|--------|-------|
| 1 | Create `src/config/multi_bot.py` — BotConfig model | 5771d9a | `src/config/multi_bot.py` |
| 2 | Create `MultiBotConfig` model + YAML loader | 5771d9a | `src/config/multi_bot.py` |
| 3 | Unit tests `tests/unit/test_multi_bot_config.py` | 5771d9a | `tests/unit/test_multi_bot_config.py` |

## What Was Built

**`BotConfig`** — Per-bot credentials Pydantic model:
- `id`: validated alphanumeric + underscore, stripped
- `token`: `SecretStr` validated against Telegram pattern `\d+:[A-Za-z0-9_-]+`
- `username`: stripped, leading `@` removed
- `display_name`: optional, falls back to `@username` via `get_display_name()`
- `approved_directory`: optional string override (deferred path validation)

**`MultiBotConfig`** — Top-level config model:
- `bots`: non-empty list with unique ID enforcement via `field_validator`
- `defaults`: arbitrary dict for global settings merged per-bot later

**`load_multi_bot_config(path)`** — YAML loader with layered error handling:
- File not found → `ConfigurationError`
- Invalid YAML → `ConfigurationError` with line context
- Validation failures → `ConfigurationError` with Pydantic error details

## Deviations from Plan

None - plan executed exactly as written. The implementation was already committed in a prior session; all success criteria verified on this execution.

## Self-Check

- [x] `src/config/multi_bot.py` exists
- [x] `tests/unit/test_multi_bot_config.py` exists
- [x] All 23 tests pass
- [x] `poetry run mypy src/config/multi_bot.py` passes
- [x] Commit 5771d9a exists on current branch

## Self-Check: PASSED
