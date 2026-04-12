# Phase 01: Boss Coordinator - Context

**Gathered:** 2026-04-10
**Status:** Ready for planning
**Phase Goal:** Boss agent nhận task từ user, dispatch tới worker bots qua Telegram API

<domain>
## Phase Boundary

Boss agent mở rộng từ bot "boss" hiện tại trong `config/multi-bot.yaml`. Phase này tập trung vào:

**In scope:**
- Task reception từ user qua Telegram
- Task parsing và dispatch tới worker bots
- Result collection từ workers
- Timeout enforcement
- Task queue cơ bản

**Out of scope:**
- Worker protocol implementation (Phase 2)
- Status reporting real-time (Phase 3)
- Recovery mechanism (Phase 4)
- Skill routing (Phase 5)
- Audit log (Phase 6)

</domain>

<decisions>
## Implementation Decisions

### Agent Profile Architecture
- **Central config:** `config/agent-profiles.yaml` — Định nghĩa TẤT CẢ agents, roles, skills, tools, permissions. Source of truth cho framework.
- **Per-agent file:** `{approved_directory}/AGENT.md` — Chứa role/skills/tools CỦA RIÊNG agent đó. Được inject vào system prompt để agent tự biết giới hạn của mình.
- **Loading:** Load MỘT LẦN khi startup service. Boss và workers KHÔNG tự reload — chỉ dùng thông tin đã load sẵn.
- **Loading flow:**
  1. Service startup → load `config/agent-profiles.yaml` → build global agent registry
  2. Với mỗi agent: load `{approved_directory}/AGENT.md` → inject vào system prompt của agent đó
  3. Agent registry available cho toàn bộ system — Boss lookup worker skills từ đây
- **Consistency:** `config/agent-profiles.yaml` là authoritative. `AGENT.md` phải match với entry tương ứng trong central config. Validation tại startup.

### Agent Profile Schema (config/agent-profiles.yaml)
```yaml
agents:
  boss:
    role: coordinator
    description: "Điều phối task, phân công worker, monitor status, recovery, báo cáo user"
    skills:
      - task_dispatch
      - status_monitoring
      - recovery_management
      - user_communication
    tools:
      - telegram_send_message
      - telegram_send_media
      - telegram_inline_keyboard
      - task_queue
    allowed_bots: ["coder", "researcher", "qa"]
    max_concurrent_tasks: 5
    timeout_seconds: 3600
    max_retries: 3
    can_dispatch_to: ["coder", "researcher", "qa"]
    can_receive_from: []

  coder:
    role: worker
    description: "Viết code, refactor, debug, implement features"
    skills:
      - code_generation
      - code_review
      - debugging
      - refactoring
    tools:
      - bash
      - read_file
      - write_file
      - edit_file
      - grep
      - glob
    allowed_bots: ["boss"]
    max_concurrent_tasks: 2
    timeout_seconds: 7200
    max_retries: 2
    can_dispatch_to: []
    can_receive_from: ["boss"]
    approved_directory: "D:\\autobot\\coder_agent"

  researcher:
    role: worker
    description: "Nghiên cứu domain, tìm patterns, best practices, alternatives"
    skills:
      - web_research
      - codebase_analysis
      - architecture_review
      - documentation
    tools:
      - web_search
      - web_fetch
      - read_file
      - write_file
    allowed_bots: ["boss"]
    max_concurrent_tasks: 3
    timeout_seconds: 1800
    max_retries: 2
    can_dispatch_to: []
    can_receive_from: ["boss"]
    approved_directory: "D:\\autobot\\researcher_agent"

  qa:
    role: worker
    description: "Viết test, chạy test, báo cáo coverage, phát hiện bugs"
    skills:
      - unit_testing
      - integration_testing
      - test_coverage
      - bug_detection
    tools:
      - bash
      - read_file
      - write_file
      - grep
      - glob
      - pytest
    allowed_bots: ["boss"]
    max_concurrent_tasks: 2
    timeout_seconds: 1800
    max_retries: 2
    can_dispatch_to: []
    can_receive_from: ["boss"]
    approved_directory: "D:\\autobot\\qa_agent"
```

### AGENT.md Format (Per-Agent, Injected vào System Prompt)
Mỗi agent có file `AGENT.md` trong `{approved_directory}/AGENT.md` — chứa THÔNG TIN CỦA RIÊNG agent đó, không phải toàn bộ.

```markdown
---
agent_id: boss
role: coordinator
---

# Boss Agent

Bạn là Boss Agent — điều phối task giữa user và worker agents.

## Role
Điều phối task, phân công worker, monitor status, recovery, báo cáo user.

## Skills được phép
- task_dispatch
- status_monitoring
- recovery_management
- user_communication

## Tools được phép
- telegram_send_message
- telegram_send_media
- telegram_inline_keyboard
- task_queue

## Worker agents bạn có thể giao tiếp
- coder (code_generation, code_review, debugging, refactoring)
- researcher (web_research, codebase_analysis, architecture_review, documentation)
- qa (unit_testing, integration_testing, test_coverage, bug_detection)

## Giới hạn
- KHÔNG dispatch task cho bot ngoài danh sách allowed_bots
- KHÔNG dùng tools ngoài danh sách tools được phép
```

### Skill Enforcement (Defense in Depth)
- **Layer 1 (Boss):** Check worker có skill phù hợp TRƯỚC khi dispatch — prevent wasted dispatch
- **Layer 2 (Worker):** Worker self-validate task thuộc skill scope — self-protect nếu Boss bug
- **Conflict resolution:** Worker từ chối → Boss retry với worker khác hoặc báo user

### Tool Restrictions (System Enforce)
- **Framework block:** Middleware layer block tool calls không được phép — hard enforcement
- **Agent self-regulation:** KHÔNG tin agent tự check — agent có thể hallucinate hoặc bug
- **Dangerous tools list:** Bash, Write, Edit cần permission explicit cho mỗi agent
- **Safe tools:** Read, Grep, Glob auto-allowed cho mọi agent

### Communication Topology (Star)
- **Boss ↔ Worker only:** Worker KHÔNG nói chuyện trực tiếp với worker khác
- **Boss là bridge:** Nếu worker A cần kết quả từ worker B → Boss forward
- **Rationale:** Đơn giản, dễ debug, full observability, dễ recovery

### Agent Discovery (Dynamic Registration)
- **Worker register khi startup:** Gửi skill list + health status tới Boss qua Telegram API
- **Boss maintain registry:** Real-time knowledge of alive workers + their skills
- **Health check:** Boss ping worker định kỳ, remove khỏi registry nếu không reply
- **Fallback:** Static config từ `config/agent-profiles.yaml` làm baseline

### Task Dispatch Mechanism (Phase 1)
- **Telegram Bot API:** Boss gửi task qua `sendMessage` tới worker bot chat
- **Task format:** Structured JSON trong message text — `{task_id, type, description, skill_required, timeout, callback_chat_id}`
- **Result collection:** Worker reply qua Telegram — Boss poll hoặc nhận callback
- **Callback:** Boss pass `callback_chat_id` để worker biết gửi result về đâu

### Task Timeout
- **Hard timeout:** Sau N giây không có result → mark task failed
- **Default timeout:** 3600s (1 giờ) cho task thường
- **Configurable:** Mỗi agent profile có timeout riêng
- **Action on timeout:** Mark failed, báo user — KHÔNG retry (retry là Phase 4)

### Task Queue (Phase 1)
- **In-memory queue:** Simple asyncio.Queue trong Boss process
- **Priority levels:** high, normal, low — default normal
- **FIFO within priority:** Tasks cùng priority xử lý theo thứ tự đến
- **No persistence:** Queue mất khi restart — acceptable cho Phase 1

</decisions>

<canonical_refs>
## Canonical References

**Downstream agents MUST read these before planning or implementing.**

### Config
- `config/multi-bot.yaml` — Bot connection info (tokens, usernames, directories)
- `config/agent-profiles.yaml` — (NEW) Agent roles, skills, tools, permissions

### Existing Code
- `src/bot/manager.py` — BotManager class, multi-bot lifecycle management
- `src/config/multi_bot.py` — Multi-bot config loader
- `src/config/loader.py` — Config loading, multi-bot mode detection
- `src/events/bus.py` — Event bus with bot_id support
- `src/events/types.py` — Event types with bot_id field

### Database
- `src/storage/database.py` — Schema với bot_id isolation (lines 316-515)
- `src/storage/repositories.py` — Multi-tenant repositories với bot_id

### Planning
- `.planning/PROJECT.md` — Project context và requirements
- `.planning/ROADMAP.md` — Phase structure và dependencies

</canonical_refs>

<specifics>
## Specific Implementation Details

### AGENT.md File Locations
Mỗi agent có file `AGENT.md` trong thư mục workspace của mình:

| Agent | File Location |
|-------|---------------|
| Boss | `D:\autobot\boss_agent\AGENT.md` |
| Coder | `D:\autobot\coder_agent\AGENT.md` |
| Researcher | `D:\autobot\researcher_agent\AGENT.md` |
| QA | `D:\autobot\qa_agent\AGENT.md` |

### AGENT.md Format Example (Boss)
```markdown
---
agent_id: boss
role: coordinator
description: "Điều phối task, phân công worker, monitor status, recovery, báo cáo user"
skills:
  - task_dispatch
  - status_monitoring
  - recovery_management
  - user_communication
tools:
  - telegram_send_message
  - telegram_send_media
  - telegram_inline_keyboard
  - task_queue
allowed_bots: ["coder", "researcher", "qa"]
max_concurrent_tasks: 5
timeout_seconds: 3600
max_retries: 3
can_dispatch_to: ["coder", "researcher", "qa"]
can_receive_from: []
---

# Boss Agent

Điều phối task giữa user và worker agents.
```

### Agent Profile Loading Flow
1. **Service startup:** Load `config/agent-profiles.yaml` → parse tất cả agent definitions → build global agent registry `Dict[str, AgentProfile]`
2. **Per-agent setup:** Với mỗi agent, load `{approved_directory}/AGENT.md` → parse frontmatter → inject nội dung vào system prompt của agent đó
3. **Validation:** Cross-check `config/agent-profiles.yaml` với từng `AGENT.md` — nếu mismatch → warning log, dùng central config làm authoritative
4. **Health check:** Boss ping mỗi worker để verify alive → update registry status
5. **Runtime:** Agent registry available cho toàn bộ system. Boss lookup worker skills từ registry. Workers tự biết giới hạn từ system prompt (đã inject sẵn).

### Task Message Format (JSON trong Telegram message)
```json
{
  "task_id": "uuid-4",
  "type": "code_generation",
  "description": "Implement user authentication endpoint",
  "skill_required": "code_generation",
  "priority": "normal",
  "timeout_seconds": 7200,
  "callback_chat_id": "-1001234567890",
  "created_at": "2026-04-10T12:00:00Z"
}
```

### Worker Registration Message Format
```json
{
  "type": "agent_registration",
  "bot_id": "coder",
  "skills": ["code_generation", "code_review", "debugging"],
  "status": "ready",
  "max_concurrent_tasks": 2,
  "registered_at": "2026-04-10T12:00:00Z"
}
```

</specifics>

<deferred>
## Deferred Ideas

- Worker-to-worker communication (Phase 4+ nếu cần)
- Persistent task queue (Phase 4 với recovery)
- Dynamic skill registration at runtime
- Agent auto-scaling based on load
- Multi-machine distributed execution
</deferred>

---

*Phase: 01-boss-coordinator*
*Context gathered: 2026-04-10 via discuss-phase*
