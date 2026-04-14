# Phase 05: Skill Routing - Context

**Gathered:** 2026-04-14
**Status:** Ready for planning

<domain>
## Phase Boundary

Boss match task với worker skill, dispatch theo skill priority, fallback handling khi không có worker phù hợp, và load balancing khi có nhiều worker cùng skill.

**In scope:**
- Skill matching: exact match + keyword extraction từ task description
- Sequential dispatch cho multi-skill task (subtask tree)
- Fallback: notify user + queue task khi không có worker phù hợp
- Load balancing: least-loaded worker selection (future-proof cho scale up)
- Modify TaskDispatcher._select_worker() để thêm skill routing logic

**Out of scope:**
- Parallel multi-worker dispatch (Phase 6+)
- Dynamic skill registration at runtime (Phase 6+)
- LLM-based semantic matching (Phase 7+)
- Worker-to-worker communication (Phase 6+)

</domain>

<decisions>
## Implementation Decisions

### Matching Strategy
- **D-01:** Two-tier matching: Exact match ưu tiên (task có explicit skill_required → dùng find_workers_by_skill()), fallback xuống Keyword match (parse task description với static keyword map)
- **D-02:** Static keyword map — hardcoded dictionary mapping keyword → skill. Ví dụ: {'code': 'code_generation', 'test': 'unit_testing', 'debug': 'debugging', 'refactor': 'refactoring', 'research': 'web_research', 'write': 'documentation', 'analyze': 'architecture_review'}
- **D-03:** Keyword map có thể extend qua config (không phải code change) — để future-proof khi thêm skill mới
- **D-04:** Nếu multi-worker match (nhiều worker cùng skill) → dùng least-loaded strategy (D-06)

### Multi-Worker Dispatch
- **D-05:** Sequential dispatch cho task cần nhiều skill — dispatch worker A → chờ hoàn thành → dispatch worker B
- **D-06:** Dùng PersistentQueue subtask tree (1:N) hiện có — parent task có multiple subtasks, mỗi subtask cho 1 worker
- **D-07:** Boss monitor từng subtask individually qua BossTaskMonitor (Phase 3)
- **D-08:** Subtask order: code → test (theo thứ tự skill priority: code_generation trước unit_testing)

### Fallback Strategy
- **D-09:** Không có worker phù hợp → Boss notify user ngay: "No worker found with skill X"
- **D-10:** Inline keyboard: [Queue task] [Cancel] — user quyết định queue hay cancel
- **D-11:** Nếu user chọn Queue → task giữ lại trong PersistentQueue với status="queued_no_worker", chờ worker register skill mới
- **D-12:** Nếu user chọn Cancel → mark task failed với reason="no_matching_worker"
- **D-13:** KHÔNG graceful degradation (không dispatch worker sai skill) — an toàn hơn

### Load Balancing
- **D-14:** Least-loaded strategy — chọn worker có ít active tasks nhất (dựa vào BossTaskMonitor.get_active_tasks_status())
- **D-15:** Tie-breaker: first alphabetically (deterministic)
- **D-16:** Hiện tại chỉ có 1 worker/skill nên logic đơn giản — nhưng code phải future-proof

### Integration Point
- **D-17:** Enhance TaskDispatcher._select_worker() — không tạo class mới
- **D-18:** Matching flow: exact match → keyword match → least-loaded → fallback queue
- **D-19:** Add private methods: _match_by_exact_skill(), _match_by_keywords(), _select_least_loaded()

### Telegram Commands
- **D-20:** Add /skills command — user xem skill của tất cả workers
- **D-21:** Add /dispatch {task_description} — user dispatch task với auto skill matching
- **D-22:** Inline keyboard callback: skill_queue:{task_id} và skill_cancel:{task_id}

</decisions>

<canonical_refs>
## Canonical References

**Downstream agents MUST read these before planning or implementing.**

### Prior Phase Context
- `.planning/phases/01-boss-coordinator/01-CONTEXT.md` — Agent profiles, skill definitions, AgentRegistry architecture
- `.planning/phases/02-worker-protocol/02-CONTEXT.md` — Worker execution, TaskDispatcher, PersistentQueue integration
- `.planning/phases/03-status-reporting/03-CONTEXT.md` — BossTaskMonitor, active task status tracking

### Existing Code to Modify
- `src/boss/task_dispatcher.py` — TaskDispatcher._select_worker() — core modification point
- `src/config/agent_profile.py` — AgentRegistry.find_workers_by_skill() — existing skill lookup
- `src/boss/persistent_queue.py` — PersistentQueue for subtask dispatch
- `src/storage/repositories.py` — TaskQueueRepository for subtask CRUD
- `src/boss/task_monitor.py` — BossTaskMonitor for least-loaded lookup
- `src/bot/orchestrator.py` — Telegram command handlers (/skills, /dispatch)

### Config Files
- `config/agent-profiles.yaml` — Worker skill definitions (source of truth)
- `.planning/ROADMAP.md` — Phase 5 goal and success criteria

</canonical_refs>

<code_context>
## Existing Code Insights

### Reusable Assets
- `AgentRegistry.find_workers_by_skill(skill)` — Đã có, trả về list worker IDs có skill đó
- `AgentProfile.has_skill(skill)` — Đã có, check single profile
- `AgentRegistry.get_workers()` — Đã có, filter worker-only profiles
- `BossTaskMonitor.get_active_tasks_status()` — Đã có (Phase 3), return Dict[task_id, status] cho least-loaded
- `PersistentQueue` subtask tree — Đã có (Phase 01b), 1:N support
- `TaskDispatcher._select_worker()` — Method cần enhance

### Established Patterns
- Dependency injection qua `context.bot_data`
- Task format: JSON trong Telegram message
- Inline keyboard callbacks: `prefix:{task_id}` pattern
- Error handling: fail-silent + structured logging với structlog
- Bot ID scoping: mọi DB query có bot_id filter

### Integration Points
- TaskDispatcher.dispatch() → gọi _select_worker() → chọn worker → enqueue → mark_dispatched
- BossTaskMonitor → subscribe TaskStatusEvent → track active tasks per worker
- PersistentQueue → dequeue → TaskDispatchedEvent → WorkerExecutor.execute()
- Telegram commands → MessageOrchestrator → handler → TaskDispatcher

</code_context>

<specifics>
## Specific Ideas

### Keyword Map Structure
```python
SKILL_KEYWORD_MAP = {
    "code_generation": ["code", "implement", "feature", "api", "endpoint", "function", "class"],
    "debugging": ["debug", "fix", "bug", "error", "issue", "crash"],
    "refactoring": ["refactor", "clean", "restructure", "optimize", "simplify"],
    "code_review": ["review", "audit", "inspect", "check quality"],
    "web_research": ["research", "search", "find", "investigate", "explore"],
    "architecture_review": ["analyze", "architecture", "design", "structure", "pattern"],
    "documentation": ["write", "document", "readme", "docs", "comment"],
    "unit_testing": ["test", "pytest", "coverage", "unittest", "assertion"],
    "integration_testing": ["integration", "e2e", "end-to-end", "smoke"],
    "bug_detection": ["detect bug", "find bug", "scan", "lint"],
}
```

### Dispatch Flow
```
User input → Boss parses task description
  → Extract required skills (exact match first, then keyword match)
  → For each skill: find_workers_by_skill() → least-loaded selection
  → If worker found: enqueue subtask → mark_dispatched
  → If no worker: show fallback inline keyboard [Queue] [Cancel]
  → Monitor subtasks via BossTaskMonitor
  → Report completion to user
```

</specifics>

<deferred>
## Deferred Ideas

- Parallel multi-worker dispatch — Phase 6+ khi cần performance
- LLM-based semantic matching — Phase 7 (Resilience) có thể dùng Claude để parse task
- Dynamic skill registration at runtime — khi worker có thể thêm skill mới
- Worker-to-worker communication — Phase 6+ nếu cần
- Multi-skill task UI split — user tự chia subtasks manual (Phase 6 Audit)

None — discussion stayed within phase scope
</deferred>

---

*Phase: 05-skill-routing*
*Context gathered: 2026-04-14 via discuss-phase*
