# Architectural Review: Worker Task Monitoring & Recovery

**Date:** 2026-04-14
**Author:** Independent Architecture Consultant
**Subject:** Multi-agent task delegation — replacing unreliable fire-and-forget dispatch with Telegram-based monitoring and recovery

---

## Problem Statement

Hệ thống multi-agent hiện tại dùng `asyncio.create_task(executor.execute())` (fire-and-forget) để dispatch task cho worker. Tỷ lệ task failed ~50%. Khi task thất bại:

1. **Không biết tình hình:** Boss không có visibility vào trạng thái running của worker
2. **Không resume được:** Không có checkpoint/session persistence, retry = chạy lại từ đầu
3. **Heartbeat blind spot:** Heartbeat watcher chỉ detect "chết" (no activity > 120s), không phân biệt được Claude đang "thinking" (hợp lệ) vs thực sự treo

### Root Causes (Verified from Codebase)

| Root Cause | File | Line | Evidence |
|------------|------|------|----------|
| Fire-and-forget dispatch | `src/boss/task_dispatcher.py` | 190 | `asyncio.create_task(executor.execute(task_data))` — no await, no feedback |
| Force new session every time | `src/bot/worker/execution.py` | 267 | `force_new=True` — không thể resume session cũ |
| Heartbeat = activity-only | `src/bot/worker/execution.py` | 228-237 | Chỉ check `time.monotonic() - self._last_activity`, Claude thinking > 120s → timeout |
| No checkpoint storage | `src/storage/models.py` | 323-379 | `TaskQueueItemModel` không có `session_id`, `checkpoint_data` fields |
| Recovery = reset to pending | `src/boss/persistent_queue.py` | 50-82 | `initialize()` reset `dispatched → pending`, không lưu context |
| Result only on completion | `src/events/types.py` | 82-101 | Chỉ có `TaskCompletedEvent` và `TaskFailedEvent`, không có `TaskStatusEvent` |

### Existing Infrastructure Available for Reuse

| Component | Status | Can Reuse? |
|-----------|--------|------------|
| Each worker has own Telegram bot | ✅ Implemented | `worker_bot.app.bot.send_message()` |
| PersistentQueue (SQLite-backed) | ✅ Implemented | Migration + new fields |
| EventBus (async pub/sub) | ✅ Implemented | Add `TaskStatusEvent` |
| BossHealthChecker (60s interval) | ✅ Implemented | Extend payload |
| WorkerHealthMonitor | ✅ Implemented | Extend to send task status |
| Retry fields in schema | ✅ Exists | `retry_count`, `max_retries` columns exist but unused |
| `task_queue_items` table | ✅ Migration 7 | Can ALTER to add fields |

---

## Bước 1: Liệt kê và Phân rã (Neutral Listing)

Ba cơ chế khả thi để giải quyết vấn đề monitoring + recovery của worker task:

### Phương án A: Telegram Status Stream (Monitoring + Manual Recovery)

**Mô tả kỹ thuật:**
- Worker chạy background task (`TaskStatusReporter`) song song với task chính
- Mỗi 30s, gửi JSON status về Boss qua Telegram Bot API `send_message`:
  ```json
  {"type": "task_status", "task_id": "...", "phase": "...", "elapsed_seconds": 45}
  ```
- Boss subscribe các status message này, lưu vào bảng `task_status_history` (SQLite)
- Boss expose Telegram commands: `/task_status {id}`, `/retry {id}`, `/cancel {id}`
- Inline keyboard trên status message: [🔄 Retry] [❌ Cancel] [📋 Details]
- Recovery: user trigger retry → re-enqueue vào PersistentQueue → chạy lại từ đầu

**Thành phần mới:**
- `TaskStatusReporter` (src/bot/worker/status_reporter.py)
- Migration thêm bảng `task_status_history`
- `BossTaskMonitor` (src/boss/task_monitor.py) — subscribe, lưu DB, query API
- Telegram command handlers trong orchestrator

**Thành phần sửa:**
- `WorkerHealthMonitor` — mở rộng gửi status ngoài health check
- `ResultHandler` — thêm notification với inline keyboard

---

### Phương án B: Checkpoint & Session Resume (Auto Recovery)

**Mô tả kỹ thuật:**
- Khi worker bắt đầu task, lưu `session_id` từ Claude's `ResultMessage` vào DB
- Trong streaming callback, mỗi khi có event: checkpoint vào DB:
  - `session_id`, `turn_count`, `last_tool_name`, `files_modified` (JSON)
- Bảng mới `session_checkpoints` (task_id, session_id, turn_count, files_snapshot, created_at)
- Khi task failed, `RecoveryManager` đọc checkpoint → nếu có valid session_id → retry với:
  ```python
  run_command(session_id=old_session_id, force_new=False, prompt="continue...")
  ```
- Retry counter: `retry_count` tăng dần, max 3 lần, exponential backoff

**Thành phần mới:**
- Migration thêm cột `session_id` vào `task_queue_items`, bảng `session_checkpoints`
- `SessionCheckpoint` model + repository
- `RecoveryManager` (src/boss/recovery_manager.py)
- `TaskStatusEvent` trong events/types.py

**Thành phần sửa:**
- `WorkerExecutor.execute()` — check retry/ checkpoint, gọi `_run_with_resume`
- `WorkerExecutor._run_task()` — streaming callback lưu session_id checkpoint
- `ResultHandler` — trigger RecoveryManager thay vì chỉ mark_failed
- `TaskQueueItemModel` — thêm field `session_id`

---

### Phương án C: Telegram Task Supervisor (Full Lifecycle)

**Mô tả kỹ thuật:**
- Kết hợp A + B thành một hệ thống thống nhất
- Boss có `TaskMonitor` component theo dõi toàn bộ lifecycle
- Worker gửi status stream (như A) + lưu checkpoint (như B)
- Auto-recovery: failure → check checkpoint → resume session → retry (như B)
- Telegram control plane: user thấy real-time status, inline keyboard điều khiển (như A)
- Thêm `TaskLifecycle` state machine: `pending → dispatched → running → checkpointing → completed|failed → recovering → retrying`
- Status message được **edit** (không gửi mới) để tránh spam Telegram rate limit

**Thành phần mới:**
- Tất cả thành phần của A + B
- `TaskLifecycle` state machine
- `StatusMessageManager` — quản lý edit/track Telegram status messages
- `RecoveryPolicy` — configurable retry strategy per worker/skill

**Thành phần sửa:**
- Tất cả thành phần của A + B
- `TaskDispatcher` — wiring với TaskMonitor
- `BossHealthChecker` — merge với TaskMonitor

---

## Bước 2: Phân tích theo Tiêu chí (Attribute Mapping)

### 2.1 Tiêu chí: Visibility (Khả năng quan sát task đang chạy)

| Phương án | Score | Phân tích |
|-----------|-------|-----------|
| A: Status Stream | **9/10** | Real-time status qua Telegram, user biết ngay task đang làm gì, phase nào, bao lâu. Nhưng chỉ hiển thị — không có action tự động |
| B: Checkpoint Resume | **4/10** | Checkpoint chỉ lưu vào DB, user KHÔNG thấy gì cho đến khi task xong hoặc fail. Không giải quyết vấn đề "không biết tình hình" |
| C: Supervisor | **10/10** | Status stream (A) + checkpoint history = full observability. User thấy cả real-time lẫn historical |

**Mạnh nhất:** Phương án C, kế đến là A

### 2.2 Tiêu chí: Recovery Speed (Tốc độ khôi phục sau failure)

| Phương án | Score | Phân tích |
|-----------|-------|-----------|
| A: Status Stream | **2/10** | Retry = chạy lại từ đầu. Không tiết kiệm được thời gian. User phải manually trigger |
| B: Checkpoint Resume | **8/10** | Resume từ checkpoint → chỉ chạy lại phần còn lại. Tiết kiệm đáng kể. Auto-recovery không cần user |
| C: Supervisor | **9/10** | Như B, nhưng thêm retry policy thông minh (exponential backoff, skill-aware routing cho retry) |

**Mạnh nhất:** Phương án C, kế đến là B

### 2.3 Tiêu chí: Complexity & Risk (Độ phức tạp và rủi ro)

| Phương án | Score (thấp = tốt) | Phân tích |
|-----------|---------------------|-----------|
| A: Status Stream | **3/10** | Ít component mới nhất. Chỉ thêm background reporter + DB table + commands. Không sửa logic dispatch hiện tại |
| B: Checkpoint Resume | **6/10** | Phải sửa WorkerExecutor (core execution path). Session resume của Claude không guaranteed work. Risk cao hơn |
| C: Supervisor | **8/10** | Nhiều component nhất, state machine phức tạp, phải đảm bảo status message edit không race condition với Telegram API |

**Rủi ro thấp nhất:** Phương án A

### 2.4 Tiêu chí: Telegram Integration (Tận dụng Telegram làm control plane)

| Phương án | Score | Phân tích |
|-----------|-------|-----------|
| A: Status Stream | **9/10** | Telegram là primary interface cho monitoring và recovery |
| B: Checkpoint Resume | **3/10** | Hoàn toàn headless. Không dùng Telegram cho recovery |
| C: Supervisor | **10/10** | Telegram cho cả monitoring + control + notification |

**Mạnh nhất:** Phương án C

### 2.5 Tiêu chí: Backward Compatibility (Không phá existing flow)

| Phương án | Score | Phân tích |
|-----------|-------|-----------|
| A: Status Stream | **9/10** | Thêm vào bên cạnh, không sửa dispatch logic. Nếu status reporter crash, task vẫn chạy bình thường |
| B: Checkpoint Resume | **7/10** | Sửa WorkerExecutor._run_task — nếu checkpoint logic có bug, có thể ảnh hưởng task đang chạy. Nhưng có fallback (no checkpoint → chạy thường) |
| C: Supervisor | **5/10** | Sửa nhiều file nhất. State machine mới có thể tạo race condition với existing EventBus flow |

**An toàn nhất:** Phương án A

### 2.6 Trade-off Analysis

**Nếu chọn A thay vì B:**
- ✅ Được: Visibility ngay, ít rủi ro, implement nhanh (1-2 ngày), user control qua Telegram
- ❌ Mất: Không có auto-recovery, không có session resume → retry vẫn tốn thời gian như cũ

**Nếu chọn B thay vì A:**
- ✅ Được: Auto-recovery với resume, tiết kiệm thời gian khi retry
- ❌ Mất: User vẫn "mù" khi task đang chạy. Không biết task đang làm gì cho đến khi xong hoặc fail

**Nếu chọn C:**
- ✅ Được: Hoàn chỉnh nhất — visibility + auto-recovery + control
- ❌ Mất: Phức tạp, nhiều component, risk cao, thời gian implement lâu (5-7 ngày), khó test hết edge cases

---

## Bước 3: Đề xuất dựa trên Context (Contextual Recommendation)

### Context của hệ thống hiện tại

**C1 — Multi-bot đang chạy:** 4 bots (boss, coder, researcher, qa) đã setup, mỗi bot có Telegram riêng, shared EventBus, shared SQLite
**C2 — Tỷ lệ fail 50%:** Vấn đề cấp bách nhất là **visibility** — hiện tại không biết tại sao fail, fail ở đâu, task có đang chạy hay không
**C3 — Session resume không reliable:** Claude CLI process có thể crash hoàn toàn → session_id không còn valid. Không nên phụ thuộc 100% vào resume
**C4 — User cần control:** Người dùng muốn monitor qua Telegram và có thể can thiệp khi cần
**C5 — Codebase đã có nền tảng:** PersistentQueue, EventBus, HealthChecker, retry fields sẵn có nhưng chưa dùng

### Đề xuất: Triển khai A → B → C theo thứ tự incremental

**Lựa chọn tối ưu: Bắt đầu với Phương án A (Telegram Status Stream), sau đó thêm B (Checkpoint Resume) trong phase tiếp theo.**

**Lý do:**

1. **A giải quyết pain point lớn nhất trước:** User hiện tại "mù" hoàn toàn. Status stream cho visibility ngay lập tức. Đây là 80% giá trị với 20% effort.

2. **A ít rủi ro nhất:** Không sửa execution path. Nếu `TaskStatusReporter` crash, task vẫn chạy. Rollback dễ dàng.

3. **A tạo nền tảng cho B:** Khi đã có status stream, việc thêm checkpoint là natural extension — cùng một background task, thêm logic lưu session_id vào DB.

4. **B không nên đứng một mình:** Checkpoint resume mà không có visibility = user vẫn không biết task đang chạy thế nào. B cần A để complete.

5. **Claude session resume có giới hạn:** Context window có limit, max turns có limit. Không nên design architecture phụ thuộc hoàn toàn vào resume.

### Implementation Plan (Phương án A)

```
Phase A1: Infrastructure (1 ngày)
├── Migration 8: Thêm task_status_history table
├── Migration 9: ALTER task_queue_items ADD session_id TEXT
├── TaskStatusEvent trong events/types.py
└── TaskStatusRepository

Phase A2: Worker Status Reporter (1 ngày)
├── TaskStatusReporter (src/bot/worker/status_reporter.py)
│   ├── Background asyncio.Task trong WorkerExecutor
│   ├── Thu thập state từ streaming callback
│   ├── Gửi JSON status về Boss qua Telegram mỗi 30s
│   └── Graceful shutdown khi task hoàn thành
└── Sửa WorkerExecutor._run_task để cập nhật activity state

Phase A3: Boss Monitor + Commands (1-2 ngày)
├── BossTaskMonitor (src/boss/task_monitor.py)
│   ├── Subscribe task status messages từ worker
│   ├── Lưu vào task_status_history
│   └── Detect anomalies (no status > 2 min)
├── Telegram commands: /tasks, /task_status, /retry, /cancel
└── Inline keyboards trên status/failure messages

Phase A4: RecoveryManager (Phase B — 2-3 ngày sau)
├── Auto-retry với checkpoint resume
├── Retry policy: exponential backoff, max 3 lần
└── Fallback: không có checkpoint → retry từ đầu
```

---

## Bước 4: Chế độ Phản biện Nghịch đảo (Adversarial Mode)

Giả sử chọn **Phương án A → B incremental** như đề xuất ở Bước 3. Đây là các kịch bản THẤT BẠI:

### Fail Scenario 1: Telegram Rate Limiting + Message Flood

**Kịch bản:** Worker gửi status mỗi 30s. Nếu có 3 worker chạy đồng thời × 2 msg/minute = 6 msg/minute. Telegram giới hạn 30 msg/second/bot, nhưng với private chat có thể bị rate limit sớm hơn. Nếu status message bị drop, Boss mất visibility.

**Rủi ro thực tế:** Thấp. 6 msg/minute << 30 msg/second limit. Nhưng nếu implement sai (gửi mỗi 5s thay vì 30s, hoặc gửi từng tool call thay vì aggregate), có thể flood.

**Mitigation:** Dùng `edit_message_text` thay vì `send_message` để update cùng 1 message. Aggregate status thay vì gửi từng event.

### Fail Scenario 2: Claude Session Resume Silent Failure

**Kịch bản (Phase B):** Task fail, RecoveryManager retry với `force_new=False, session_id=old_session_id`. Claude CLI chấp nhận session_id nhưng:
- Session đã expired (CLI process đã chết hoàn toàn)
- Context window đầy → Claude trả về response cụt
- Session corrupt → Claude loop vô tận

Boss không detect được "silent failure" này vì task vẫn "running" (có activity), nhưng thực tế không progress.

**Rủi ro thực tế:** Trung bình-cao. Claude CLI session resume không phải là API chính thức — nó phụ thuộc vào implementation nội bộ của CLI.

**Mitigation:**
- Luôn có fallback: nếu resume không tạo ra progress sau N turn → fallback `force_new=True`
- Progress validation: so sánh số files modified giữa các checkpoint, nếu không change sau 5 turn → consider stalled

### Fail Scenario 3: State Machine Race Condition (Phase C)

**Kịch bản:** Task đang `running` → heartbeat timeout → Boss mark `failed` → trigger RecoveryManager → re-dispatch → task mới `dispatched`. Nhưng worker cũ vẫn còn chạy (timeout chỉ cancel asyncio task, Claude CLI process có thể vẫn sống) → worker cũ publish `TaskCompletedEvent` → ResultHandler nhận result của task đã được retry → corruption.

**Rủi ro thực tế:** Cao. Đây là classic distributed system race condition. Hiện tại `TaskTimeoutManager` chỉ mark failed trong DB, không kill Claude CLI process.

**Mitigation:**
- Task ID phải include attempt number: `task_abc123` → `task_abc123_attempt1`, `task_abc123_attempt2`
- ResultHandler check: nếu nhận result cho task đã có retry mới → ignore
- WorkerExecutor check: trước khi publish result, verify task chưa bị superseded

### Fail Scenario 4: SQLite Write Contention

**Kịch bản:** Worker đang chạy → streaming callback lưu checkpoint mỗi turn → status reporter lưu status mỗi 30s → Boss cũng đang lưu status history → concurrent writes vào SQLite. Mặc dù WAL mode đã enabled (migration 3), nhưng nếu tần suất writes cao, có thể gặp `database is locked` errors.

**Rủi ro thực tế:** Thấp-trung bình. SQLite WAL mode cho phép concurrent readers + 1 writer. Nhưng với nhiều workers viết checkpoint cùng lúc, writer queue có thể buildup.

**Mitigation:**
- Batch checkpoint writes: buffer 5 turns rồi flush 1 lần
- Status writes dùng INSERT OR IGNORE để không block
- Monitor SQLite `busy_timeout` settings

### Fail Scenario 5: TaskStatusReporter Crashes Task Execution

**Kịch bản:** `TaskStatusReporter` chạy như `asyncio.create_task` song song với task chính. Nếu reporter có unhandled exception, nó KHÔNG làm crash task chính (asyncio isolates tasks). NHƯNG: nếu reporter share state với task chính (ví dụ: cùng đọc `_last_activity`), race condition có thể gây corrupt state.

**Rủi ro thực tế:** Trung bình. Python asyncio là single-threaded nên data race ít xảy ra, nhưng `await` points có thể tạo interleaving không mong muốn.

**Mitigation:**
- TaskStatusReporter chỉ đọc state, không ghi
- Dùng `asyncio.Lock` cho shared state nếu cần ghi
- Independent error handling: reporter exception ≠ task failure

### Rủi ro kiến trúc thường bị bỏ qua

| Rủi ro | Mô tả | Impact |
|--------|-------|--------|
| **Orphaned Claude CLI processes** | Khi task timeout, asyncio task bị cancel nhưng Claude CLI child process có thể orphan, tiếp tục consume API credits | Cao — cost leak |
| **Session_id reuse** | Nếu Claude tái sử dụng session_id cho task khác, checkpoint có thể bị nhầm | Trung bình |
| **Telegram message ordering** | Telegram không guarantee message ordering. Status message đến sau completion message → Boss hiển thị sai state | Thấp |
| **Disk space growth** | task_status_history table grows unbounded. Mỗi task có thể có 100+ status entries | Trung bình (dài hạn) |
| **Worker bot token rotation** | Nếu worker bot token bị revoke, status delivery fails → Boss mất visibility | Thấp (hiếm) |

---

## Kết luận: Lựa chọn cuối cùng

**Chọn: Phương án A (Telegram Status Stream) làm Phase 1, với thiết kế sẵn sàng cho Phase B (Checkpoint Resume).**

### Lý do cuối cùng:

1. **Giải quyết pain point lớn nhất trước** — visibility, không phải recovery
2. **Incremental risk thấp** — không sửa execution path
3. **Tận dụng hạ tầng có sẵn** — mỗi worker đã có Telegram bot
4. **User-centric** — user thấy được progress, có thể can thiệp
5. **Nền tảng cho Phase B** — cùng background task, thêm checkpoint logic

### Các file sẽ thay đổi:

| File | Action | Mô tả |
|------|--------|-------|
| `src/storage/database.py` | MODIFY | Migration 8 (task_status_history), Migration 9 (session_id column) |
| `src/storage/models.py` | MODIFY | Thêm `TaskStatusHistoryModel`, sửa `TaskQueueItemModel` thêm `session_id` |
| `src/storage/repositories.py` | MODIFY | Thêm `TaskStatusRepository` |
| `src/events/types.py` | MODIFY | Thêm `TaskStatusEvent` |
| `src/bot/worker/status_reporter.py` | CREATE | TaskStatusReporter |
| `src/bot/worker/execution.py` | MODIFY | Wire TaskStatusReporter, streaming callback lưu session_id |
| `src/boss/task_monitor.py` | CREATE | BossTaskMonitor |
| `src/boss/recovery_manager.py` | CREATE (Phase 2) | RecoveryManager |
| `src/bot/orchestrator.py` | MODIFY | Thêm commands /tasks, /task_status, /retry, /cancel |
| `src/boss/result_handler.py` | MODIFY | Thêm inline keyboard cho failure notification |

### Success Criteria (để kiểm thử sau này):

| # | Criteria | Method |
|---|----------|--------|
| SC1 | User có thể xem status của mọi task đang chạy qua `/task_status {id}` | Manual test |
| SC2 | Status được update ít nhất mỗi 60s khi task đang chạy | Log analysis |
| SC3 | Khi task failed, user nhận notification trong < 5s | Timing test |
| SC4 | Inline keyboard [🔄 Retry] re-enqueue task thành công | Manual test |
| SC5 | Task status history được lưu vào DB và query được | DB query |
| SC6 | Status reporter crash KHÔNG làm task chính fail | Chaos test |
| SC7 | Retry với checkpoint resume (Phase 2) tiết kiệm > 50% thời gian | Benchmark |
| SC8 | Không có orphaned Claude CLI processes sau timeout | Process monitoring |

---

*Document này sẽ được dùng làm baseline cho implementation và UAT testing.*
