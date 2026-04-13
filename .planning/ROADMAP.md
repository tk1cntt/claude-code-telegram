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
- [ ] **Phase 4: Recovery System** — Boss detect worker fail/stall và re-dispatch
- [ ] **Phase 5: Skill Routing** — Boss match task với worker skill, fallback handling
- [ ] **Phase 6: Audit + Observability** — Audit log + structured result reporting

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
| `src/config/settings.py` | 7 Jira config fields |
| `src/config/features.py` | `jira_enabled` property |
| `src/events/types.py` | 4 task event types |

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
**Goal:** Real-time status tracking — Boss biết state của mỗi worker
**Depends on**: Phase 1, Phase 2
**Requirements**: REQ-03
**Success Criteria** (what must be TRUE):
  1. Worker báo cáo status định kỳ cho Boss (idle, working, done, failed)
  2. Boss có status dashboard — query `/status` thấy state mỗi worker
  3. Status update real-time — Boss push status cho user khi có change
  4. Status history — Boss lưu lịch sử state transitions
**Plans**: TBD

Plans:
- [ ] TBD (run /gsd-plan-phase 3 to break down)

### Phase 4: Recovery System
**Goal:** Boss detect worker fail/stall và re-dispatch task
**Depends on**: Phase 1, Phase 2, Phase 3
**Requirements**: REQ-04
**Success Criteria** (what must be TRUE):
  1. Boss detect worker stall — không có heartbeat sau N giây
  2. Boss detect worker failure — result báo lỗi hoặc timeout
  3. Boss re-dispatch task tới worker khác (cùng skill)
  4. Recovery log — Boss record mỗi lần fail/recovery
  5. Max retry limit — không retry vô hạn (default: 3 lần)
**Plans**: TBD

Plans:
- [ ] TBD (run /gsd-plan-phase 4 to break down)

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
**Plans**: TBD

Plans:
- [ ] TBD (run /gsd-plan-phase 5 to break down)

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

## Progress

**Execution Order:**
Phases execute in numeric order: 01 -> 01b -> 02 -> 03 -> 04 -> 05 -> 06

| Phase | Plans Complete | Status | Completed |
|-------|----------------|--------|-----------|
| 01. Boss Coordinator | 3/3 | Complete | 2026-04-12 |
| 01b. Persistent Queue + Jira Sync | Impl. | Complete | 2026-04-13 |
| 02. Worker Protocol | 2/2 | Complete   | 2026-04-13 |
| 03. Status Reporting | 0/0 | Pending | -- |
| 04. Recovery System | 0/0 | Pending | -- |
| 05. Skill Routing | 0/0 | Pending | -- |
| 06. Audit + Observability | 0/0 | Pending | -- |

## Coverage validation

| Requirement | Phase | Status |
|-------------|-------|--------|
| REQ-01: Task dispatch via Telegram API | Phase 01 | Complete |
| REQ-02: Worker isolation + roles | Phase 2 | Planned |
| REQ-03: Real-time status | Phase 3 | Pending |
| REQ-04: Recovery mechanism | Phase 4 | Pending |
| REQ-05: Task queue + priority | Phase 01 | Complete |
| REQ-06: Agent lifecycle | Phase 2 | Planned |
| REQ-07: Structured results | Phase 2 | Planned |
| REQ-08: Timeout handling | Phase 01 | Complete |
| REQ-09: Skill routing | Phase 5 | Pending |
| REQ-10: Audit log | Phase 6 | Pending |
| REQ-11: Persistent task queue | Phase 01b | Complete |
| REQ-12: Jira Cloud sync | Phase 01b | Complete |

**Mapped: 12/12** — All requirements assigned, no orphans.
