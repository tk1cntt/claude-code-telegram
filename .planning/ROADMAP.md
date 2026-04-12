# Roadmap: Multi-Agent Coordination Architecture

## Overview

M? r?ng h? th?ng multi-bot hi?n t?i (`config/multi-bot.yaml`) t? 4 bot ??c l?p ? thành ki?n trúc **coordinator-worker** có ?i?u ph?i, status reporting, và recovery.

**Bot hi?n t?i:** Boss, Coder, Researcher, QA — m?i bot ??c l?p, không giao ti?p v?i nhau.
**M?c tiêu:** Boss làm coordinator, các bot còn l?i làm workers v?i skill routing, status reporting, và auto-recovery.

M?i phase ??c l?p ship ???c — h? th?ng measurable improvement sau m?i phase. **Phase ???c chia nh?** (2-4 plans) ?? d? ship, d? test, d? rollback.

## Phases

- [ ] **Phase 1: Boss Coordinator** — Boss agent thành coordinator, dispatch task qua Telegram API
- [ ] **Phase 2: Worker Protocol** — Worker agents nh?n task t? Boss, báo cáo result
- [ ] **Phase 3: Status Reporting** — Real-time status tracking gi?a Boss và workers
- [ ] **Phase 4: Recovery System** — Boss detect worker fail/stall và re-dispatch
- [ ] **Phase 5: Skill Routing** — Boss match task ? worker skill, fallback handling
- [ ] **Phase 6: Audit + Observability** — Audit log + structured result reporting

## Phase Details

### Phase 1: Boss Coordinator
**Goal:** Boss agent nh?n task t? user, dispatch t?i worker bots qua Telegram API
**Depends on**: Nothing (extends existing boss bot)
**Requirements**: REQ-01, REQ-05, REQ-08
**Success Criteria** (what must be TRUE):
  1. Boss nh?n task description t? user qua Telegram
  2. Boss parse task ? xác ??nh worker c?n dispatch (t?m th?i hardcode)
  3. Boss g?i task t?i worker bot qua Telegram Bot API (`sendMessage`)
  4. Boss nh?n result t? worker (qua callback ho?c polling)
  5. Boss enforce timeout — n?u worker không reply sau N giây ? task timeout
**Plans**: 3 plans

Plans:
- [x] 01-01-PLAN.md — Agent profile config + registry + AGENT.md files
- [x] 01-02-PLAN.md — Task queue with priority support (REQ-05)
- [x] 01-03-PLAN.md — Task dispatch via Telegram API + timeout handling (REQ-01, REQ-08)

### Phase 2: Worker Protocol
**Goal:** Worker agents (Coder, Researcher, QA) nh?n task t? Boss, th?c thi, báo cáo result
**Depends on**: Phase 1
**Requirements**: REQ-02, REQ-06, REQ-07
**Success Criteria** (what must be TRUE):
  1. Worker bots listen cho task messages t? Boss (phân bi?t b?ng prefix ho?c chat_id)
  2. Worker parse task ? th?c thi theo skill c?a mình
  3. Worker g?i result structured (JSON) v? Boss qua Telegram API
  4. Worker lifecycle: receive ? execute ? report ? idle
  5. Worker health check — Boss ping worker, worker reply
**Plans**: TBD

Plans:
- [ ] TBD (run /gsd-plan-phase 2 to break down)

### Phase 3: Status Reporting
**Goal:** Real-time status tracking — Boss bi?t state c?a m?i worker
**Depends on**: Phase 1, Phase 2
**Requirements**: REQ-03
**Success Criteria** (what must be TRUE):
  1. Worker báo cáo status ??nh k? cho Boss (idle, working, done, failed)
  2. Boss có status dashboard — query `/status` th?y state m?i worker
  3. Status update real-time — Boss push status cho user khi có change
  4. Status history — Boss l?u l?ch s? state transitions
**Plans**: TBD

Plans:
- [ ] TBD (run /gsd-plan-phase 3 to break down)

### Phase 4: Recovery System
**Goal:** Boss detect worker fail/stall và re-dispatch task
**Depends on**: Phase 1, Phase 2, Phase 3
**Requirements**: REQ-04
**Success Criteria** (what must be TRUE):
  1. Boss detect worker stall — không có heartbeat sau N giây
  2. Boss detect worker failure — result báo l?i ho?c timeout
  3. Boss re-dispatch task t?i worker khác (cùng skill)
  4. Recovery log — Boss record m?i l?n fail/recovery
  5. Max retry limit — không retry vô h?n (default: 3 l?n)
**Plans**: TBD

Plans:
- [ ] TBD (run /gsd-plan-phase 4 to break down)

### Phase 5: Skill Routing
**Goal:** Boss match task ? worker skill, fallback handling
**Depends on**: Phase 2
**Requirements**: REQ-09
**Success Criteria** (what must be TRUE):
  1. Worker register skills v?i Boss khi startup (t? multi-bot.yaml config)
  2. Boss parse task ? extract required skills ? match v?i worker
  3. Skill matching: code ? Coder, research ? Researcher, test ? QA
  4. Fallback — không có worker phù h?p ? Boss báo user ho?c queue
  5. Multi-skill task — Boss split ? dispatch t?i nhi?u workers
**Plans**: TBD

Plans:
- [ ] TBD (run /gsd-plan-phase 5 to break down)

### Phase 6: Audit + Observability
**Goal:** Audit log + structured result reporting
**Depends on**: Phase 1, Phase 3
**Requirements**: REQ-10
**Success Criteria** (what must be TRUE):
  1. Boss log m?i event: dispatch, complete, fail, recover, timeout
  2. Structured result — worker tr? v? `{success, output, artifacts, error}`
  3. Audit query — user query `/audit` th?y l?ch s? task
  4. Metrics — Boss báo cáo throughput, failure rate, avg completion time
**Plans**: TBD

Plans:
- [ ] TBD (run /gsd-plan-phase 6 to break down)

## Progress

**Execution Order:**
Phases execute in numeric order: 1 -> 2 -> 3 -> 4 -> 5 -> 6

| Phase | Plans Complete | Status | Completed |
|-------|----------------|--------|-----------|
| 1. Boss Coordinator | 3/3 | Complete | 2026-04-12 |
| 2. Worker Protocol | 0/0 | Pending | -- |
| 3. Status Reporting | 0/0 | Pending | -- |
| 4. Recovery System | 0/0 | Pending | -- |
| 5. Skill Routing | 0/0 | Pending | -- |
| 6. Audit + Observability | 0/0 | Pending | -- |

## Coverage validation

| Requirement | Phase | Status |
|-------------|-------|--------|
| REQ-01: Task dispatch via Telegram API | Phase 1 | Complete |
| REQ-02: Worker isolation + roles | Phase 2 | Pending |
| REQ-03: Real-time status | Phase 3 | Pending |
| REQ-04: Recovery mechanism | Phase 4 | Pending |
| REQ-05: Task queue + priority | Phase 1 | Complete |
| REQ-06: Agent lifecycle | Phase 2 | Pending |
| REQ-07: Structured results | Phase 2 | Pending |
| REQ-08: Timeout handling | Phase 1 | Complete |
| REQ-09: Skill routing | Phase 5 | Pending |
| REQ-10: Audit log | Phase 6 | Pending |

**Mapped: 10/10 ?** — All requirements assigned, no orphans.
