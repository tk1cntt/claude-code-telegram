# Phase 02: Worker Protocol - Context

**Gathered:** 2026-04-13
**Status:** Ready for planning
**Phase Goal:** Worker agents (Coder, Researcher, QA) nhận task từ Boss, thực thi, báo cáo result

<domain>
## Phase Boundary

Worker bots (Coder, Researcher, QA) implement protocol để nhận task từ Boss, thực thi theo skill, và báo cáo result structured. Phase này build trên foundation của Phase 01 (Boss Coordinator) và Phase 01b (Persistent Queue + Jira Sync).

**In scope:**
- Worker bots listen cho task messages từ Boss (phân biệt bằng prefix hoặc chat_id)
- Worker parse task để thực thi theo skill của mình
- Worker gửi result structured (JSON) về Boss qua Telegram API
- Worker lifecycle: receive → execute → report → idle
- Worker health check — Boss ping worker, worker reply
- Integration với PersistentQueue và EventBus từ Phase 01b

**Out of scope:**
- Status reporting real-time dashboard (Phase 3)
- Recovery mechanism / re-dispatch (Phase 4)
- Skill routing / auto-match (Phase 5)
- Audit log + metrics (Phase 6)

</domain>

<decisions>
## Implementation Decisions

### Task Reception Strategy
- **D-01:** Worker nên nhận task qua `PersistentQueue.dequeue()` + EventBus thay vì chỉ parse Telegram message text — đảm bảo crash recovery và structured communication
- **D-02:** Worker subscribe `TaskDispatchedEvent` từ EventBus để nhận task dispatch notification — clean hơn polling Telegram messages
- **D-03:** Boss vẫn dùng `sendMessage` qua Telegram API để truyền task content cho worker (đã có từ Phase 01), nhưng state tracking dùng persistent queue

### Result Reporting
- **D-04:** Worker report result dưới dạng JSON structured: `{success, output, artifacts, error}` — matching `TaskCompletedEvent` schema từ Phase 01b
- **D-05:** Boss gọi `mark_completed(task_id, result)` trên `TaskQueueRepository` sau khi nhận result — repository đã có sẵn method này
- **D-06:** Worker failure → Boss gọi `mark_failed(task_id)` — retry_count tự increment trong DB

### Subtask Awareness
- **D-07:** Worker cần biết mình đang chạy subtask nào (via `parent_task_id`) — để report context đúng
- **D-08:** Result JSON của worker được lưu vào `result` field của `task_queue_items` table — đã có sẵn schema

### Jira Integration
- **D-09:** Worker KHÔNG cần Jira credentials — chỉ Boss handle Jira sync qua `JiraSyncService`
- **D-10:** Jira sync trigger từ Boss side sau khi nhận result từ worker — worker không biết về Jira

### Worker Health Check
- **D-11:** Boss ping worker định kỳ qua Telegram `sendMessage`, worker reply với status JSON
- **D-12:** Health check response format: `{bot_id, status, active_tasks, last_task_completed_at}`

### Worker Execution
- **D-13:** Mỗi worker execute task trong approved directory của mình (từ `config/agent-profiles.yaml` và `AGENT.md`)
- **D-14:** Worker self-validate task thuộc skill scope — reject nếu không match (defense in depth layer 2)

### Claude's Discretion
- Exact Telegram message format cho task dispatch (JSON trong text vs inline keyboard)
- Worker execution timeout per task type (Phase 01 đã có default 3600s cho Boss, worker có thể khác)
- Health check interval frequency
- Error handling detail trong worker execution loop

</decisions>

<canonical_refs>
## Canonical References

**Downstream agents MUST read these before planning or implementing.**

### Phase 01 Foundation
- `.planning/phases/01-boss-coordinator/01-CONTEXT.md` — Boss coordinator decisions, agent profiles, star topology
- `src/boss/task_dispatcher.py` — Task dispatch logic
- `src/boss/task_queue.py` — `TaskPriority`, `QueuedTask` dataclass
- `src/boss/task_timeout.py` — `TaskTimeoutManager`

### Phase 01b Foundation
- `.planning/phases/01b-persistent-queue-jira-sync/01b-CONTEXT.md` — Persistent queue, Jira sync decisions
- `src/boss/persistent_queue.py` — `PersistentQueue` class (hybrid in-memory + SQLite)
- `src/storage/repositories.py` — `TaskQueueRepository` (14 methods: enqueue, dequeue, mark_dispatched, mark_completed, mark_failed, etc.)
- `src/storage/models.py` — `TaskQueueItemModel` dataclass
- `src/integrations/jira.py` — `JiraCloudClient` (worker không cần, chỉ để reference)
- `src/integrations/jira_sync.py` — `JiraSyncService` (worker không cần, chỉ để reference)
- `src/events/types.py` — `TaskDispatchedEvent`, `TaskCompletedEvent`, `TaskFailedEvent`

### Config
- `config/agent-profiles.yaml` — Worker definitions (coder, researcher, qa) với skills, tools, approved_directory
- `config/multi-bot.yaml` — Bot connection info
- `src/config/agent_profile.py` — `AgentRegistry` for worker discovery

### Existing Code
- `src/bot/manager.py` — `BotManager` class, multi-bot lifecycle
- `src/config/multi_bot.py` — `BotConfig` schema
- `src/events/bus.py` — EventBus pub/sub pattern
- `.planning/ROADMAP.md` — Phase 2 success criteria và requirements

</canonical_refs>

<code_context>
## Existing Code Insights

### Reusable Assets
- `PersistentQueue` — Already implemented, drop-in replacement cho in-memory TaskQueue
- `TaskQueueRepository` — 14 methods sẵn có, worker chỉ cần gọi dequeue/mark_completed/mark_failed
- `AgentRegistry` — Worker discovery qua `get_workers()` và `find_workers_by_skill()`
- `TaskTimeoutManager` — Timeout handling từ Phase 01, có thể reuse cho worker
- EventBus — `TaskDispatchedEvent`, `TaskCompletedEvent`, `TaskFailedEvent` đã defined

### Established Patterns
- Dependency injection qua `context.bot_data` trong bot handlers
- Feature flags qua `src/config/features.py` (e.g., `jira_enabled`)
- Pydantic Settings cho config management
- structlog cho logging
- SQLite với aiosqlite cho persistence

### Integration Points
- Worker bot startup → register với EventBus → subscribe `TaskDispatchedEvent`
- Worker task execution → call Claude SDK trong approved directory
- Worker result → publish `TaskCompletedEvent` → Boss handler nhận và mark_completed
- Health check → Boss sendMessage → Worker handler reply status JSON

</code_context>

<specifics>
## Specific Ideas

- Phase 2 dùng foundation có sẵn từ Phase 01 và 01b — không cần build lại queue, events, hay Jira
- Worker là standalone bot instances (từ `config/multi-bot.yaml`) — mỗi worker chạy trong approved directory riêng
- Star topology: Boss ↔ Worker only, worker KHÔNG nói chuyện trực tiếp với nhau

</specifics>

<deferred>
## Deferred Ideas

- Worker-to-worker communication (Phase 4+ nếu cần)
- Inbound Jira webhook (Jira → Bot sync)
- Circuit breaker cho Jira sync
- Configurable Jira transition IDs per workflow

</deferred>

---

*Phase: 02-worker-protocol*
*Context gathered: 2026-04-13 via discuss-phase*
