# Phase 01: SDK Config Fixes — PLAN

**Phase:** 01-sdk-config-fixes  
**Plans:** 2 plans  
**Type:** execute (minimal, targeted fixes)

---

## Plan 01-01: Fix `max_budget_usd=0` blocking API spending

### Objective
When `claude_max_cost_per_request` is unset or explicitly set to `0`, the SDK interprets `max_budget_usd=0` as "zero budget allowed" and blocks ALL API spending. Fix by passing `None` when the value is falsy, which tells the SDK "no budget limit".

### Context

**File:** `src/claude/sdk_integration.py`  
**Line:** 325 (inside `execute_command()` method, `ClaudeAgentOptions` construction)

**Current code (line 325):**
```python
max_budget_usd=self.config.claude_max_cost_per_request,
```

**Problem:** `self.config.claude_max_cost_per_request` defaults to `5.0` (from `constants.py`), but if a user explicitly sets `CLAUDE_MAX_COST_PER_REQUEST=0` in their `.env`, the SDK receives `max_budget_usd=0` and blocks all spending.

**After fix:**
```python
max_budget_usd=self.config.claude_max_cost_per_request or None,
```

### Task

**Task 1: Apply `max_budget_usd` fix and add regression test**

**Files modified:**
- `src/claude/sdk_integration.py` (line 325)
- `tests/unit/test_claude/test_sdk_integration.py`

**Action:**
1. In `src/claude/sdk_integration.py` line 325, change:
   ```python
   max_budget_usd=self.config.claude_max_cost_per_request,
   ```
   to:
   ```python
   max_budget_usd=self.config.claude_max_cost_per_request or None,
   ```
2. Add a test `test_execute_command_max_budget_usd_zero_coerced_to_none` in `tests/unit/test_claude/test_sdk_integration.py` that:
   - Creates a config with `claude_max_cost_per_request=0`
   - Executes a command
   - Asserts `captured_options[0].max_budget_usd is None`

**Verify:**
```bash
pytest tests/unit/test_claude/test_sdk_integration.py::TestClaudeSDKManager::test_execute_command_max_budget_usd_zero_coerced_to_none -x
pytest tests/unit/test_claude/test_sdk_integration.py::TestClaudeSDKManager::test_execute_command_passes_max_budget_usd -x
```

**Done:**
- Line 325 reads `max_budget_usd=self.config.claude_max_cost_per_request or None`
- New test passes: `max_budget_usd=0` in config → `None` passed to SDK
- Existing test `test_execute_command_passes_max_budget_usd` still passes (default `5.0` → `5.0`)

---

## Plan 01-02: Add `max_buffer_size` to prevent buffer overflow on large sessions

### Objective
Large session outputs can overflow the default SDK subprocess pipe buffer, causing crashes. Set `max_buffer_size=10*1024*1024` (10 MB) on `ClaudeAgentOptions` to accommodate large responses.

### Context

**File:** `src/claude/sdk_integration.py`  
**Lines:** 322–339 (`ClaudeAgentOptions(...)` construction block in `execute_command()`)

**Current code:** `ClaudeAgentOptions(...)` does NOT include `max_buffer_size`.

**After fix:** Add `max_buffer_size=10*1024*1024,` as a new parameter in the `ClaudeAgentOptions(...)` call (after `max_budget_usd`, before `cwd`).

**Expected diff:**
```python
options = ClaudeAgentOptions(
    max_turns=self.config.claude_max_turns,
    model=self.config.claude_model or None,
    max_budget_usd=self.config.claude_max_cost_per_request or None,
    max_buffer_size=10 * 1024 * 1024,  # 10 MB — prevent pipe buffer overflow
    cwd=str(working_directory),
    ...
)
```

### Task

**Task 1: Add `max_buffer_size` parameter and regression test**

**Files modified:**
- `src/claude/sdk_integration.py` (line ~326, new line added)
- `tests/unit/test_claude/test_sdk_integration.py`

**Action:**
1. In `src/claude/sdk_integration.py`, add `max_buffer_size=10 * 1024 * 1024,` to the `ClaudeAgentOptions(...)` constructor call (insert after the `max_budget_usd` line).
2. Add a test `test_execute_command_max_buffer_size_set` that:
   - Executes a command with the standard fixture
   - Asserts `captured_options[0].max_buffer_size == 10 * 1024 * 1024`

**Verify:**
```bash
pytest tests/unit/test_claude/test_sdk_integration.py::TestClaudeSDKManager::test_execute_command_max_buffer_size_set -x
pytest tests/unit/test_claude/test_sdk_integration.py -x  # full suite
```

**Done:**
- `ClaudeAgentOptions` includes `max_buffer_size=10 * 1024 * 1024`
- New test confirms the value is passed
- Full test suite passes (no regressions)

---

## Definition of Done

1. [ ] `src/claude/sdk_integration.py` line 325: `max_budget_usd=self.config.claude_max_cost_per_request or None`
2. [ ] `src/claude/sdk_integration.py` line ~326: `max_buffer_size=10 * 1024 * 1024` added to `ClaudeAgentOptions`
3. [ ] Two new tests added and passing:
   - `test_execute_command_max_budget_usd_zero_coerced_to_none`
   - `test_execute_command_max_buffer_size_set`
4. [ ] Full test suite passes: `pytest tests/unit/test_claude/test_sdk_integration.py -x`
5. [ ] No other files modified

---

## Wave Structure

| Wave | Plan | Autonomous | Depends On |
|------|------|------------|------------|
| 1 | 01-01 | yes | — |
| 1 | 01-02 | yes | — |

Both plans modify the same file but at different locations (line 325 and a new line insertion). They can be applied sequentially in one execution pass. Since both are independent 1-line changes with independent tests, they can execute as Wave 1.

---

## Threat Model

| Boundary | Description |
|----------|-------------|
| Config → SDK options | User-supplied `claude_max_cost_per_request` flows into SDK; coercing `0 → None` prevents unintended budget blocking |

| Threat ID | Category | Component | Disposition | Mitigation Plan |
|-----------|----------|-----------|-------------|-----------------|
| T-01-01 | Integrity | `sdk_integration.py:ClaudeAgentOptions` | mitigate | Coerce falsy `max_budget_usd` to `None` to prevent SDK from interpreting `0` as a hard limit |
| T-01-02 | Availability | `sdk_integration.py:ClaudeAgentOptions` | mitigate | Set `max_buffer_size=10MB` to prevent pipe buffer overflow on large session outputs |
