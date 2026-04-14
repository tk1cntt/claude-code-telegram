# Phase 05: Skill Routing - Discussion Log

> **Audit trail only.** Do not use as input to planning, research, or execution agents.
> Decisions are captured in CONTEXT.md — this log preserves the alternatives considered.

**Date:** 2026-04-14
**Phase:** 05-skill-routing
**Areas discussed:** Matching Strategy, Multi-Worker Dispatch, Fallback Strategy, Load Balancing, Integration Point

---

## Matching Strategy

| Option | Description | Selected |
|--------|-------------|----------|
| Exact + Keyword matching | Two-tier: exact match first, keyword extraction fallback | ✓ |
| Exact match only | Rigid, user must know skill names | |
| Confidence-based scoring | Semantic scoring, complex | |
| User selects worker | High friction, manual | |

**User's choice:** Exact + Keyword (Recommended)
**Notes:** Static keyword map — hardcoded dictionary mapping keyword to skill, extendable via config.

## Multi-Worker Dispatch

| Option | Description | Selected |
|--------|-------------|----------|
| Sequential dispatch | Dispatch one worker at a time, wait for completion | ✓ |
| Parallel dispatch | Dispatch all workers simultaneously | |
| Manual split | User approves each subtask manually | |

**User's choice:** Sequential (Recommended)
**Notes:** Use existing PersistentQueue subtask tree (1:N). Boss monitors each subtask via BossTaskMonitor.

## Fallback Strategy

| Option | Description | Selected |
|--------|-------------|----------|
| Surface + Queue | Notify user + inline keyboard [Queue] [Cancel] | ✓ |
| Surface only | Notify and reject task | |
| Graceful degradation | Dispatch nearest skill match | |

**User's choice:** Surface + Queue (Recommended)
**Notes:** No graceful degradation — don't dispatch workers to tasks outside their skill scope.

## Load Balancing

| Option | Description | Selected |
|--------|-------------|----------|
| Least-loaded | Pick worker with fewest active tasks | ✓ |
| First-match | Take first worker found | |
| Round-robin | Rotate between workers | |
| Claude discretion | Claude decides | |

**User's choice:** Least-loaded (Recommended)
**Notes:** Tie-breaker: alphabetical. Future-proof for when multiple workers have same skill.

## Integration Point

| Option | Description | Selected |
|--------|-------------|----------|
| Modify TaskDispatcher | Enhance _select_worker() method | ✓ |
| New SkillRouter class | Separate abstraction | |
| Both | Modify now, extract later | |

**User's choice:** Modify TaskDispatcher (Recommended)
**Notes:** No new classes — enhance existing _select_worker() with skill routing logic.

---

## Claude's Discretion

None — all areas were decided by user.

## Deferred Ideas

- Parallel multi-worker dispatch — Phase 6+
- LLM-based semantic matching — Phase 7
- Dynamic skill registration at runtime — Phase 6+
- Worker-to-worker communication — Phase 6+
