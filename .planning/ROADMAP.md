# Roadmap: Multi-Agent Coordination Architecture

## Overview

Mở rộng hệ thống multi-bot hiện tại (`config/multi-bot.yaml`) từ 4 bot độc lập thành kiến trúc **coordinator-worker** có điều phối, status reporting, và recovery.

**Bot hiện tại:** Boss, Coder, Researcher, QA — mỗi bot độc lập, không giao tiếp với nhau.
**Mục tiêu:** Boss làm coordinator, các bot còn lại làm workers với skill routing, status reporting, và auto-recovery.

Mỗi phase độc lập ship được — hệ thống measurable improvement sau mỗi phase. **Phase được chia nhỏ** (2-4 plans) để dễ ship, dễ test, dễ rollback.

## Phases

- [x] **Phase 01: Boss Coordinator** — Boss agent thành coordinator, dispatch task qua Telegram API
- [x] **Phase 01b: Persistent Queue + Jira Sync** — SQLite persistent queue, Jira Cloud outbound sync
- [x] **Phase 2: Worker Protocol** — Worker agents nhận task từ Boss, thực thi, báo cáo result (completed 2026-04-13)
- [ ] **Phase 3: Status Reporting** — Real-time status tracking giữa Boss và workers
- [x] **Phase 4: Recovery System** — Boss detect worker fail/stall và re-dispatch (completed 2026-04-14)
- [ ] **Phase 5: Skill Routing** — Boss match task với worker skill, fallback handling
- [ ] **Phase 6: Audit + Observability** — Audit log + structured result reporting
- [ ] **Phase 7: Resilience & Error Handling** — Enhanced error classification, context compaction, model failover (learned from OpenClaw pipeline analysis)

## Phase Details

### Phase 01: Boss Coordinator
**Goal:** Boss agent nhận task từ user, dispatch tới worker bots qua Telegram API
**Depends on**: Nothing (extends existing boss bot)
**Requirements**: REQ-01, REQ-05, REQ-08
**Success Criteria** (what must be TRUE):
  1. Boss nhận task description từ user qua Telegram
  2. Boss parse task để xác định worker cần dispatch (tạm thời hardcode)
  3. Boss gửi task tới worker bot qua Telegram Bot API (`sendMessage`)
  4. Boss nhận result từ worker (qua callback hoặc polling)
  5. Boss enforce timeout — nếu worker không reply sau N giây thì task timeout
**Plans**: 3 plans

Plans:
- [x] 01-01-PLAN.md — Agent profile config + registry + AGENT.md files
- [x] 01-02-PLAN.md — Task queue with priority support (REQ-05)
- [x] 01-03-PLAN.md — Task dispatch via Telegram API + timeout handling (REQ-01, REQ-08)

### Phase 01b: Persistent Queue + Jira Sync
**Goal:** Persistent task queue (SQLite), 1:N subtask tree, Jira Cloud outbound sync
**Depends on**: Phase 01 (có queue in-memory sẵn)
**Requirements**: REQ-11 (persistent queue), REQ-12 (Jira integration)
**Success Criteria** (what must be TRUE):
  1. Task queue tồn tại trong SQLite — survive restart, recover dispatched tasks sau crash
  2. Hỗ trợ 1:N subtask tree — 1 task cha có nhiều subtasks cho nhiều workers
  3. Jira Cloud integration — task hoàn thành → auto add comment + transition issue
  4. Error handling: fail-silent + retry (3 attempts, exponential backoff), không block task flow
  5. Feature flag `ENABLE_JIRA_INTEGRATION` — bật/tắt dễ dàng
  6. Jira webhook endpoint `/webhooks/jira` đã có sẵn cho future inbound sync
**Plans**: Implemented (không qua GSD workflow — implement trực tiếp)

Plans:
- [x] Migration v7: `task_queue_items` table với subtask support
- [x] `TaskQueueItemModel` + `TaskQueueRepository` (14 methods)
- [x] `PersistentQueue` — hybrid in-memory + SQLite, crash recovery
- [x] `TaskDispatcher` tích hợp persistent queue (`mark_dispatched`)
- [x] `JiraCloudClient` — wrapper Jira Cloud REST API (httpx, Basic Auth)
- [x] `JiraSyncService` — async sync, fail-silent + retry
- [x] Settings: 7 Jira config fields + FeatureFlag `jira_enabled`
- [x] EventBus: 4 event types (TaskQueued, TaskDispatched, TaskCompleted, TaskFailed)

**Files created:**
| File | Purpose |
|------|---------|
| `src/boss/persistent_queue.py` | PersistentQueue wrapper (hybrid in-memory + SQLite) |
| `src/integrations/jira.py` | JiraCloudClient (create, update, transition, comment, search) |
| `src/integrations/jira_sync.py` | JiraSyncService (async, fail-silent + retry) |

**Files modified:**
| File | Change |
|------|--------|
| `src/storage/database.py` | Migration v7: `task_queue_items` table + indexes |
| `src/storage/models.py` | `TaskQueueItemModel` dataclass |
| `src/storage/repositories.py` | `TaskQueueRepository` (enqueue, dequeue, CRUD, recovery) |
| `src/storage/facade.py` | Thêm `task_queue` repository |
| `src/boss/__init__.py` | Export `PersistentQueue` |
| `src/boss/task_dispatcher.py` | Gọi `mark_dispatched` trên persistent queue |
| `src/config/settings.py` | |
| `src/config/features.py` | `jira_enabled` property |
| `src/events/types.py` | 4 event types |

**Jira config (`.env`):**
```
ENABLE_JIRA_INTEGRATION=true
JIRA_CLOUD_URL=https://aureus-jira.atlassian.net
JIRA_EMAIL=catlinh.studio@gmail.com
JIRA_API_TOKEN=ATATT3x...
JIRA_PROJECT_KEY=BOT
JIRA_DEFAULT_ISSUE_TYPE=Task
JIRA_AUTO_CREATE=false
```

### Phase 2: Worker Protocol
**Goal:** Worker agents (Coder, Researcher, QA) nhận task từ Boss, thực thi, báo cáo result
**Depends on**: Phase 01, Phase 01b
**Requirements**: REQ-02, REQ-06, REQ-07
**Success Criteria** (what must be TRUE):
  1. Worker bots listen cho task messages từ Boss (phân biệt bằng prefix hoặc chat_id)
  2. Worker parse task để thực thi theo skill của mình
  3. Worker gửi result structured (JSON) về Boss qua Telegram API
  4. Worker lifecycle: receive → execute → report → idle
  5. Worker health check — Boss ping worker, worker reply
**Plans**: 2 plans

Plans:
- [x] 02-01-PLAN.md — Worker module (WorkerExecutor, WorkerTaskHandler), middleware bypass, ResultHandler (REQ-02)
- [x] 02-02-PLAN.md — Worker lifecycle wiring, health monitoring, multi-bot startup integration (REQ-02, REQ-06, REQ-07)

### Phase 3: Status Reporting
**Goal:** Real-time status tracking — Boss biết state của mỗi worker, user monitor qua Telegram
**Depends on**: Phase 1, Phase 2
**Requirements**: REQ-03
**Success Criteria** (what must be TRUE):
  1. Worker báo cáo status định kỳ cho Boss qua Telegram Bot API (mỗi 30s): `{task_id, phase, tool_name, files_modified, elapsed_seconds}`
  2. Boss lưu status vào `task_status_history` table (SQLite) — query được lịch sử
  3. User query `/task_status {task_id}` — Boss reply chi tiết task đang chạy
  4. Khi task failed, user nhận notification với inline keyboard [🔄 Retry] [❌ Cancel] [📋 Details]
  5. Status reporter crash KHÔNG làm task chính fail (independent asyncio.Task)
  6. Dùng `edit_message_text` thay vì `send_message` để update status — tránh Telegram rate limit

**Design decision:** Incremental approach — Phase 3 (visibility) trước, Phase 4 (auto-recovery với checkpoint resume) sau. Xem `.planning/research/ARCH-REVIEW-task-monitoring-recovery.md` cho 4-step architectural review.

**Phase 3A Plans:**
- [ ] 03-01-PLAN.md — Migration 8 (task_status_history table), Migration 9 (session_id column), TaskStatusEvent, TaskStatusRepository
- [ ] 03-02-PLAN.md — TaskStatusReporter (worker-side background task), streaming callback lưu session_id
- [ ] 03-03-PLAN.md — BossTaskMonitor (subscribe status, lưu DB, detect anomaly), Telegram commands (/tasks, /task_status, /retry, /cancel)

**Phase 3B Plans (extend Phase 3):**
- [ ] 03-04-PLAN.md — Checkpoint persistence trong streaming callback, session_id lưu vào task_queue_items

### Phase 4: Recovery System
**Goal:** Boss detect worker fail/stall, auto-retry với checkpoint resume từ Claude session
**Depends on**: Phase 1, Phase 2, Phase 3
**Requirements**: REQ-04
**Success Criteria** (what must be TRUE):
  1. Boss detect worker stall — không có status update > 2 phút (anomaly detection từ Phase 3)
  2. Boss detect worker failure — TaskFailedEvent từ EventBus
  3. RecoveryManager đọc checkpoint: nếu có valid session_id → retry với `force_new=False, session_id=old`
  4. Retry policy: max 3 lần, exponential backoff, progress validation (nếu không progress sau 5 turn → fallback force_new=True)
  5. Task ID include attempt number để tránh race condition (`task_abc123_attempt1` vs `task_abc123_attempt2`)
  6. Không có orphaned Claude CLI processes sau timeout/recovery
  7. Recovery log — Boss record mỗi lần fail/recovery với reason, checkpoint data, outcome

**Design decision:** Checkpoint resume KHÔNG phải là primary recovery strategy. Claude CLI session có thể corrupt/expired. Luôn có fallback: no checkpoint → re-dispatch từ đầu. Xem `.planning/research/ARCH-REVIEW-task-monitoring-recovery.md` cho adversarial analysis.

**Phase 4 Plans:**
- [x] 04-01-PLAN.md — RecoveryManager (boss-side), retry policy, attempt-based task IDs, race condition prevention
- [x] 04-02-PLAN.md — WorkerExecutor resume support: `_run_with_resume()`, session_id validation, progress checkpoint
- [x] 04-03-PLAN.md — Recovery logging + integration tests + chaos testing

### Phase 5: Skill Routing
**Goal:** Boss match task với worker skill, fallback handling
**Depends on**: Phase 2
**Requirements**: REQ-09
**Success Criteria** (what must be TRUE):
  1. Worker register skills với Boss khi startup (từ multi-bot.yaml config)
  2. Boss parse task để extract required skills → match với worker
  3. Skill matching: code → Coder, research → Researcher, test → QA
  4. Fallback — không có worker phù hợp → Boss báo user hoặc queue
  5. Multi-skill task — Boss split và dispatch tới nhiều workers
**Plans**: 2 plans

Plans:
- [x] 05-01-PLAN.md — Two-tier skill matching (exact + keyword), least-loaded selection, enhanced _select_worker
- [x] 05-02-PLAN.md — Multi-skill sequential dispatch, /dispatch and /skills commands, fallback queue/cancel callbacks

### Phase 6: Audit + Observability
**Goal:** Audit log + structured result reporting
**Depends on**: Phase 1, Phase 3
**Requirements**: REQ-10
**Success Criteria** (what must be TRUE):
  1. Boss log mọi event: dispatch, complete, fail, recover, timeout
  2. Structured result — worker trả về `{success, output, artifacts, error}`
  3. Audit query — user query `/audit` thấy lịch sử task
  4. Metrics — Boss báo cáo throughput, failure rate, avg completion time
**Plans**: TBD

Plans:
- [ ] TBD (run /gsd-plan-phase 6 to break down)

### Phase 7: Resilience & Error Handling
**Goal:** Nâng cấp hệ thống resilience học từ OpenClaw execution pipeline
**Depends on**: Phase 3, Phase 4
**Requirements**: REQ-04 (enhanced), REQ-03 (enhanced)
**Success Criteria** (what must be TRUE):
  1. Error classification — phân loại lỗi: rate_limit, context_overflow, auth_failure, timeout, billing_error — mỗi loại recovery strategy riêng
  2. Context compaction — session dài tự động truncate/nén old tool results
  3. Retry strategy table — không retry blind, dựa vào error type để quyết định backoff/rotate/failover/surface
  4. Progress-based recovery — nếu task không progress (turn_count không đổi) sau N turn → force recovery
  5. Graceful degradation — khi worker down, Boss vẫn nhận task và queue cho khi worker back online
**Plans**: TBD (research phase — learn from OpenClaw pipeline at `D:\openclaw\.planning\research\execution-pipeline-report.md`)

Plans:
- [ ] TBD (run /gsd-plan-phase 7 to break down)

## Progress

**Execution Order:**
Phases execute in numeric order: 01 -> 01b -> 02 -> 03 -> 04 -> 05 -> 06 -> 07

| Phase | Plans Complete | Status | Completed |
|-------|----------------|--------|-----------|
| 01. Boss Coordinator | 3/3 | Complete | 2026-04-12 |
| 01b. Persistent Queue + Jira Sync | Impl. | Complete | 2026-04-13 |
| 02. Worker Protocol | 2/2 | Complete   | 2026-04-13 |
| 03. Status Reporting | 0/0 | Pending | -- |
| 04. Recovery System | 3/3 | **Complete** | 2026-04-14 |
| 05. Skill Routing | 2/2 | Complete    | 2026-04-14 |
| 06. Audit + Observability | 0/0 | Pending | -- |
| 07. Resilience & Error Handling | 0/0 | Pending | -- |

## Coverage validation

| Requirement | Phase | Status |
|-------------|-------|--------|
| REQ-01: Task dispatch via Telegram API | Phase 01 | Complete |
| REQ-02: Worker isolation + roles | Phase 2 | Complete |
| REQ-03: Real-time status | Phase 3 | Pending |
| REQ-04: Recovery mechanism | Phase 4 | **Complete** |
| REQ-05: Task queue + priority | Phase 01 | Complete |
| REQ-06: Agent lifecycle | Phase 2 | Complete |
| REQ-07: Structured results | Phase 2 | Complete |
| REQ-08: Timeout handling | Phase 01 | Complete |
| REQ-09: Skill routing | Phase 5 | **Complete** |
| REQ-10: Audit log | Phase 6 | Pending |
| REQ-11: Persistent task queue | Phase 01b | Complete |
| REQ-12: Jira Cloud sync | Phase 01b | Complete |

**Mapped: 12/12** — All requirements assigned, no orphans.
