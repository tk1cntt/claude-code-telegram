---
phase: 08
plan: 08-02
phase_name: multi-bot-config-layer
plan_name: Settings Factory — create_bot_settings()
type: implementation
subsystem: config
tags: [multi-bot, factory, settings]
dependency_graph:
  requires: [08-01]
  provides: [create_bot_settings, load_all_bot_configs, _load_first_bot_for_compat, multi-bot detection in load_config]
  affects: [src/config/loader.py]
tech_stack:
  added: []
  patterns: [model_dump + model_validate for Settings cloning, SecretStr preservation, env var injection]
key_files:
  created: []
  modified:
    - src/config/loader.py
decisions:
  - create_bot_settings uses model_dump() + model_validate() instead of direct Settings(**values) to avoid pydantic-settings reading from env vars
  - None SecretStr fields preserved explicitly — model_dump() converts None → SecretStr('') which must be restored
  - _load_first_bot_for_compat provides backward compat for existing code calling load_config() expecting single Settings
  - Multi-bot detection happens at START of load_config() — checks MULTI_BOT_CONFIG env var before any other logic
metrics:
  duration: pre-existing (created in prior session)
  completed_date: 2026-04-10
  tests: included in test_settings_factory.py
  mypy: clean
---

# Phase 08 Plan 08-02: Settings Factory — create_bot_settings() Summary

## One-liner

Factory method `create_bot_settings()` clones global Settings + overrides per-bot fields (token, username, approved_directory). `load_all_bot_configs()` returns template + list of per-bot Settings.

## Tasks Completed

| Task | Description | Commit | Files |
|------|-------------|--------|-------|
| 1 | Add `create_bot_settings()` factory | 82464b1 | `src/config/loader.py` |
| 2 | Add `load_all_bot_configs()` | 82464b1 | `src/config/loader.py` |
| 3 | Update `load_config()` to detect multi-bot | 82464b1 | `src/config/loader.py` |
| 4 | Unit tests | 82464b1 | `tests/unit/test_settings_factory.py` |

## What Was Built

**`create_bot_settings(bot_config, global_settings)`** — Creates per-bot Settings:
- Uses `model_dump()` to extract all global settings as dict
- Overrides `telegram_bot_token`, `telegram_bot_username` from BotConfig
- Optionally overrides `approved_directory` if bot-specific path provided
- Preserves None SecretStr fields to avoid empty-string coercion
- Uses `model_validate()` to construct Settings without env var leakage

**`load_all_bot_configs(multi_config_path)`** — Returns `(global_settings, list_of_bot_settings)`:
- Loads global settings from .env via existing `load_config()`
- Loads multi-bot YAML via `load_multi_bot_config()` from 08-01
- Creates per-bot Settings via `create_bot_settings()`

**`_load_first_bot_for_compat()`** — Backward compat shim for existing code that calls `load_config()` expecting a single Settings instance.

**Multi-bot detection in `load_config()`** — Checks `MULTI_BOT_CONFIG` env var at start, routes to `_load_first_bot_for_compat()` if set.

## Deviations from Plan

None — plan executed exactly as written.

## Self-Check

- [x] `create_bot_settings()` creates Settings with correct token/username
- [x] Global settings preserved (feature flags, rate limits, MCP, etc.)
- [x] Per-bot approved_directory override works
- [x] Without approved_directory → uses global
- [x] `load_all_bot_configs()` returns correct list
- [x] No MULTI_BOT_CONFIG → `load_config()` unchanged behavior
- [x] Tests pass via test_settings_factory.py
- [x] `poetry run mypy src/config/loader.py` passes

## Self-Check: PASSED
