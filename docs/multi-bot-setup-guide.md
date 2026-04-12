# Hướng Dẫn Cấu Hình Multi-Bot

## 1. Tổng Quan

Multi-bot cho phép chạy **nhiều Telegram bot** cùng lúc từ một codebase duy nhất. Mỗi bot có:
- Telegram token riêng
- Session, rate limit, auth, audit log **riêng biệt**
- Dùng chung: EventBus, SecurityValidator, Storage, Scheduler

## 2. Cấu Trúc File

Bạn cần tạo **2 file** chính:

### 2.1. `.env` — Cấu hình toàn cục

```bash
# --- Bắt buộc ---
TELEGRAM_BOT_TOKEN=123456:ABC-DEF1234ghIkl-zyx57W2v1u123ew11  # Token của bot đầu tiên (fallback)
TELEGRAM_BOT_USERNAME=MyClaudeBot
APPROVED_DIRECTORY=D:\claude-code-telegram\projects
ANTHROPIC_API_KEY=sk-ant-api03-xxxxx

# --- Kích hoạt multi-bot ---
MULTI_BOT_CONFIG=config/multi-bot.yaml

# --- Database (dùng chung cho tất cả bot) ---
DATABASE_URL=sqlite:///D:\claude-code-telegram\data\bot.db

# --- Rate Limiting (áp dụng cho từng bot) ---
RATE_LIMIT_REQUESTS=50
RATE_LIMIT_WINDOW=3600
RATE_LIMIT_BURST=10

# --- Cost Limiting (per user, per bot) ---
CLAUDE_MAX_COST_PER_USER=5.0

# --- Auth (dùng chung) ---
ALLOWED_USERS=123456789,987654321

# --- Optional: MCP, Git, Voice, v.v. ---
ENABLE_MCP=false
ENABLE_GIT_INTEGRATION=true
ENABLE_VOICE_MESSAGES=true
VERBOSE_LEVEL=1
```

### 2.2. `config/multi-bot.yaml` — Định nghĩa từng bot

```yaml
bots:
  - id: bot_alpha
    token: "111111:ABC-DEF1111ghIkl-zyx57W2v1u123ew11"
    username: ClaudeAlphaBot
    display_name: "Alpha - Development"
    # approved_directory:  # bỏ qua = dùng chung từ .env

  - id: bot_beta
    token: "222222:GHI-JKL2222mnoP-qr89X3w4v567fg888"
    username: ClaudeBetaBot
    display_name: "Beta - Production"
    approved_directory: "D:\claude-code-telegram\projects_beta"  # override riêng

defaults:
  # Các giá trị mặc định áp dụng cho tất cả bot (nếu cần)
  enable_git_integration: true
  enable_voice_messages: false
```

### Quy tắc YAML:
- **`id`**: alphanumeric + underscore, duy nhất (VD: `bot_alpha`, `dev_bot_1`)
- **`token`**: Telegram bot token từ BotFather, định dạng `digits:alphanumeric-dash-underscore`
- **`username`**: Username không có `@`
- **`display_name`**: (optional) Tên hiển thị thân thiện, nếu bỏ qua sẽ dùng `@username`
- **`approved_directory`**: (optional) Override thư mục làm việc riêng cho bot này

## 3. Cơ Chế Hoạt Động

### Chế độ phát hiện

```
MULTI_BOT_CONFIG không set          → Single-bot mode (1 bot, hoạt động như cũ)
MULTI_BOT_CONFIG set & file tồn tại → Multi-bot mode (N bots)
MULTI_BOT_CONFIG set & file KHÔNG tồn tại → Single-bot mode (fallback)
```

### Luồng khởi động

```
main.py
  ├── load_config() → phát hiện MULTI_BOT_CONFIG
  ├── create_application()
  │   ├── is_multi_bot_mode() → True
  │   ├── _create_multi_bot_application()
  │   │   ├── Load .env → global_settings
  │   │   ├── Load YAML → multi_config
  │   │   ├── Tạo shared services: EventBus, SecurityValidator, Storage
  │   │   ├── Tạo BotManager(multi_config, global_settings, storage)
  │   │   └── Trả về dict với "bot_manager" key
  │   └── (Nếu single) → _create_single_bot_application() (không đổi)
  └── run_application()
      ├── "bot_manager" trong app → _run_multi_bot_application()
      │   ├── event_bus.start()
      │   ├── bot_manager.start_all_bots(shared_bus, shared_validator)
      │   │   ├── Với mỗi bot config:
      │   │   │   ├── _create_bot_instance() → tạo ClaudeCodeBot
      │   │   │   │   ├── Per-bot: ClaudeIntegration, AuthManager, RateLimiter, AuditLogger
      │   │   │   │   └── Shared: EventBus, SecurityValidator, Storage
      │   │   │   ├── bot.initialize()
      │   │   │   └── asyncio.create_task(bot.start())
      │   │   └── Retry 3 lần với backoff 1s, 2s, 4s nếu lỗi
      │   └── asyncio.wait(tasks, FIRST_COMPLETED)
      └── (Nếu single) → _run_single_bot_application() (không đổi)
```

### Shared vs Per-Bot Services

| Service | Mode | Ghi chú |
|---------|------|---------|
| EventBus | **Shared** | Tất cả bot dùng chung, events có `bot_id` field |
| SecurityValidator | **Shared** | Stateless, cùng rules cho mọi bot |
| Storage | **Shared** | Multi-tenant, query theo `bot_id` |
| ClaudeIntegration | **Per-bot** | Session, API key riêng |
| AuthManager | **Per-bot** | Whitelist riêng |
| RateLimiter | **Per-bot** | Key theo `{bot_id}:{user_id}` |
| AuditLogger | **Per-bot** | Ghi `bot_id` vào mọi record |

## 4. Các Lệnh Quản Lý Bot

### `/list_bots` — Xem trạng thái tất cả bot

```
Bot Status (2 bots)

Bot ID       | Status    | Last Heartbeat
-------------|-----------|----------------
bot_alpha    | ✅ Running | 2026-04-11 15:30:00
bot_beta     | ⏹ Stopped  | 2026-04-11 15:29:58
```

Status icons:
- ✅ `Running` — Đang hoạt động
- ⏹ `Stopped` — Đã dừng
- ❌ `Error` — Có lỗi
- ⏳ `Initializing` — Đang khởi tạo

### `/status` — Xem trạng thái chi tiết

Trong multi-bot mode, `/status` hiển thị thêm:
- Bot ID hiện tại đang tương tác
- Health summary của tất cả bots
- Số session per-bot

## 5. Health Monitoring

BotManager duy trì health registry nội bộ:

```python
{
    "bot_alpha": BotHealth(
        bot_id="bot_alpha",
        status="running",
        last_heartbeat=datetime(2026, 4, 11, 15, 30, 0, tzinfo=UTC),
        error_message=None,
        created_at=datetime(...)
    ),
    "bot_beta": BotHealth(
        bot_id="bot_beta",
        status="error",
        last_heartbeat=datetime(2026, 4, 11, 15, 29, 58, tzinfo=UTC),
        error_message="Failed after 3 attempts: TelegramError: Unauthorized",
        created_at=datetime(...)
    )
}
```

## 6. Xử Lý Lỗi & Fault Tolerance

### Retry khi startup thất bại
- **3 lần retry** với exponential backoff: 1s → 2s → 4s
- Sau 3 lần vẫn fail → đánh dấu `error` với message chi tiết
- **Các bot khác vẫn khởi động bình thường** — 1 bot fail không crash cả hệ thống

### Graceful shutdown
Thứ tự dừng:
1. Stop tất cả bots (ngược thứ tự, cancel polling tasks)
2. ClaudeIntegration shutdown cho mỗi bot
3. EventBus stop
4. Storage close

## 7. Isolation & Multi-Tenancy

Mỗi bot hoàn toàn isolated ở các lớp:

### Rate Limiting
```python
# Cùng user_id 123, nhưng khác bot → khác bucket
_bucket_key(123, "bot_alpha")  # → "bot_alpha:123"
_bucket_key(123, "bot_beta")   # → "bot_beta:123"
# → User không "ăn cắp" rate limit giữa các bot
```

### Session & Storage
```python
# Cùng (user_id, project_path), khác bot → khác session
get_or_create_session(123, "/projects", bot_id="bot_alpha")
get_or_create_session(123, "/projects", bot_id="bot_beta")
# → 2 session_id khác nhau
```

### Audit Log
```python
# Mọi action đều ghi bot_id
log_auth_attempt(user_id=123, bot_id="bot_alpha", ...)
log_command(user_id=123, bot_id="bot_alpha", command="/new", ...)
# → Query audit theo bot_id để biết bot nào làm gì
```

## 8. Backward Compatibility

Khi **không** set `MULTI_BOT_CONFIG`:
- Code hoạt động y hệt trước (single-bot mode)
- Tất cả dùng `bot_id="default"`
- Không có `bot_manager` trong deps dict
- Handler `/list_bots` trả về "Single-bot mode"

## 9. Ví Dụ Triển Khai Thực Tế

### Scenario: 2 bot cho 2 môi trường

```yaml
# config/multi-bot.yaml
bots:
  - id: dev_bot
    token: "123456:ABC-..."
    username: ClaudeDevBot
    display_name: "Dev Bot"
    approved_directory: "D:\projects\dev"

  - id: prod_bot
    token: "789012:DEF-..."
    username: ClaudeProdBot
    display_name: "Production Bot"
    approved_directory: "D:\projects\prod"
```

```bash
# .env
MULTI_BOT_CONFIG=config/multi-bot.yaml
TELEGRAM_BOT_TOKEN=123456:ABC-...  # Fallback, không dùng khi multi-bot
TELEGRAM_BOT_USERNAME=ClaudeDevBot  # Fallback
APPROVED_DIRECTORY=D:\projects\default  # Default nếu bot không override
DATABASE_URL=sqlite:///D:\claude-code-telegram\data\bot.db
ALLOWED_USERS=123456789
ANTHROPIC_API_KEY=sk-ant-api03-xxxxx
```

## 10. Troubleshooting

| Vấn đề | Nguyên nhân | Giải pháp |
|--------|-------------|-----------|
| Chỉ 1 bot chạy | File YAML không tìm thấy | Kiểm tra `MULTI_BOT_CONFIG` path đúng |
| Bot fail "Unauthorized" | Token sai hoặc revoked | Regenerate token từ BotFather |
| Duplicate bot ID | YAML có 2 bot cùng `id` | Đảm bảo `id` duy nhất |
| Rate limit quá nhanh | Cấu hình rate limit thấp | Tăng `RATE_LIMIT_REQUESTS` trong `.env` |
| Bot không thấy lệnh khác | `/list_bots` chỉ hiện trên bot có BotManager | Commands đăng ký per-bot, tất cả bot đều có |
