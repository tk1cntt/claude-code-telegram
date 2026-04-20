---
phase: 02
slug: worker-protocol
status: draft
nyquist_compliant: false
wave_0_complete: false
created: 2026-04-13
---

# Phase 02 — Validation Strategy

> Per-phase validation contract for feedback sampling during execution.

---

## Test Infrastructure

| Property | Value |
|----------|-------|
| **Framework** | pytest-asyncio with `asyncio_mode = "auto"` |
| **Config file** | `pyproject.toml` (pytest section) |
| **Quick run command** | `poetry run pytest tests/unit/test_worker/ -x` |
| **Full suite command** | `make test` |
| **Estimated runtime** | ~30 seconds |

---

## Sampling Rate

- **After every task commit:** `poetry run pytest tests/unit/test_worker/ -x`
- **After every plan wave:** `make test`
- **Before `/gsd-verify-work`:** Full suite must be green
- **Max feedback latency:** 30 seconds

---

## Per-Task Verification Map

| Task ID | Plan | Wave | Requirement | Threat Ref | Secure Behavior | Test Type | Automated Command | File Exists | Status |
|---------|------|------|-------------|------------|-----------------|-----------|-------------------|-------------|--------|
| 02-01-01 | 01 | 1 | REQ-02 | T-02-03 | Worker rejects malformed JSON, missing task_id | unit | `poetry run pytest tests/unit/test_worker/test_execution.py -x` | Wave 0 | pending |
| 02-01-02 | 01 | 1 | REQ-02 | T-02-05 | Worker executes only matching skills | unit | `poetry run pytest tests/unit/test_worker/test_middleware_bypass.py -x` | Wave 0 | pending |
| 02-01-03 | 01 | 1 | REQ-02 | — | ResultHandler marks completed/failed in persistent queue | unit | `poetry run pytest tests/unit/test_worker/test_execution.py -x` | Wave 0 | pending |
| 02-02-01 | 02 | 2 | REQ-06 | T-02-07 | WorkerHealthMonitor replies structured JSON to health ping | unit | `poetry run pytest tests/unit/test_worker/test_health_monitor.py -x` | Wave 0 | pending |
| 02-02-02 | 02 | 2 | REQ-06, REQ-07 | — | BossHealthChecker pings workers, tracks failures | integration | `poetry run pytest tests/integration/test_worker_lifecycle.py -x` | Wave 0 | pending |
| 02-02-03 | 02 | 2 | REQ-07 | — | TaskCompletedEvent/TaskFailedEvent published on result | unit | `poetry run pytest tests/unit/test_worker/test_health_monitor.py -x` | Wave 0 | pending |

*Status: pending · ✅ green · ❌ red · ⚠️ flaky*

---

## Wave 0 Requirements

- [ ] `tests/conftest.py` — shared fixtures (mock ClaudeIntegration, mock EventBus, mock TaskQueueRepository)
- [ ] `tests/unit/test_worker/test_execution.py` — WorkerExecutor + WorkerTaskHandler unit tests
- [ ] `tests/unit/test_worker/test_middleware_bypass.py` — worker_mode middleware filter bypass tests
- [ ] `tests/unit/test_worker/test_health_monitor.py` — WorkerHealthMonitor + BossHealthChecker tests
- [ ] `tests/integration/test_worker_lifecycle.py` — end-to-end worker lifecycle integration test

---

## Manual-Only Verifications

| Behavior | Requirement | Why Manual | Test Instructions |
|----------|-------------|------------|-------------------|
| Worker receives task from Boss via sendMessage | REQ-02 | Requires 2 live bot instances | Start Boss + worker, send task from Boss, verify worker executes |
| Health check round-trip (Boss ping → Worker reply) | REQ-06 | Requires running bot instances | Start both bots, verify Boss logs worker status replies |
| Worker executes in approved_directory, not outside | REQ-02 | Runtime filesystem behavior | Send task that reads `../.env`, verify rejected by SecurityValidator |

---

## Validation Sign-Off

- [ ] All tasks have `<automated>` verify or Wave 0 dependencies
- [ ] Sampling continuity: no 3 consecutive tasks without automated verify
- [ ] Wave 0 covers all MISSING references
- [ ] No watch-mode flags
- [ ] Feedback latency < 30s
- [ ] `nyquist_compliant: true` set in frontmatter

**Approval:** pending
