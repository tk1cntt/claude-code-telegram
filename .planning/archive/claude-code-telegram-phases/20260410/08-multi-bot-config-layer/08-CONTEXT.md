# Phase 8: Multi-Bot Config Layer - Context

**Gathered:** 2026-04-10
**Status:** Ready for planning

<domain>
## Phase Boundary

YAML config định nghĩa danh sách bot credentials (token, username), merge với global settings từ `.env`. Mỗi bot có Settings instance riêng. Single-bot mode (env vars) vẫn hoạt động không thay đổi. Không thay đổi runtime — chỉ config layer, không start thêm bot nào.

</domain>

<decisions>
## Implementation Decisions

### Config format — `.env` + YAML split
- **D-01:** `.env` giữ nguyên làm global settings cho TẤT CẢ bots — không thay đổi cấu trúc `.env` hiện tại
- **D-02:** YAML file (`config/bots.yaml`) chỉ chứa bot credentials: `id` (required, unique), `token` (required), `username` (required), `display_name` (optional), `approved_directory` (optional — override global)
- **D-03:** Env var `MULTI_BOT_CONFIG=config/bots.yaml` kích hoạt multi mode — không set → single mode bình thường
- **D-04:** Nhiều bot có thể dùng chung `approved_directory` từ global — bot nào cần dir riêng thì override trong YAML

### Settings factory — clone + override
- **D-05:** Load global Settings từ `.env` trước → clone per-bot → override token/username/directory
- **D-06:** Factory method: `create_bot_settings(bot_id, global_settings, bot_config) → Settings instance`
- **D-07:** Không dùng inheritance phức tạp — simple dict merge: global defaults + bot overrides

### Config validation — fail-fast
- **D-08:** Validate khi startup — thiếu `token` hoặc `username` → crash với message rõ ràng, ghi tên bot nào bị lỗi
- **D-09:** Bot `id` phải unique trong YAML — trùng → error
- **D-10:** Token format validate: bắt đầu bằng số + colon (Telegram bot token pattern)
- **D-11:** Secret values (token, api_key) KHÔNG log ra console — redact trong log messages

### Backward compatibility
- **D-12:** Không có `MULTI_BOT_CONFIG` trong `.env` → load Settings từ env vars y như hiện tại (zero change)
- **D-13:** Single-bot mode không cần YAML file — hoàn toàn backward compatible

### Claude's Discretion
- YAML library choice (PyYAML vs ruamel.yaml) — planner decides
- Config file location convention (default `config/bots.yaml` vs custom path)
- Error message localization (English vs Vietnamese)

</decisions>

<canonical_refs>
## Canonical References

**Downstream agents MUST read these before planning or implementing.**

### Config layer
- `src/config/settings.py` — Settings class hiện tại, cần refactor thành factory
- `src/config/loader.py` — load_config() hiện tại, cần mở rộng support multi-bot
- `.planning/REQUIREMENTS-MULTIBOT.md` — CONF-01..04, BACK-01 requirements
- `.planning/ROADMAP.md` — Phase 8 detail, success criteria, 3 plans

### Existing codebase
- `.env.example` — tham chiếu env vars hiện tại, cần thêm MULTI_BOT_CONFIG
- `.planning/PROJECT.md` — Key Decisions section (YAML config > env vars đã quyết định)

No external specs — requirements fully captured in decisions above.

</canonical_refs>

<code_context>
## Existing Code Insights

### Reusable Assets
- `Settings` class (`src/config/settings.py`): Pydantic BaseSettings — có thể clone/copy() để tạo per-bot instances
- `load_config()` (`src/config/loader.py`):已有 env loading + validation framework — mở rộng thêm YAML parsing
- `_apply_environment_overrides()` (`src/config/loader.py`): pattern để merge config sources
- `create_test_config()` (`src/config/loader.py`): pattern cho factory method

### Established Patterns
- Pydantic Settings với `model_config` env file loading — pattern hiện tại cần giữ
- Feature flags trong `src/config/features.py` — pattern cho conditional loading
- Environment configs (`src/config/environments.py`) — pattern cho config overrides

### Integration Points
- `main.py:create_application(config)` — nhận Settings instance, sẽ cần nhận nhiều Settings
- `main.py:load_config()` — entry point cho config loading, sẽ cần mở rộng
- Handler dependencies inject qua `context.bot_data` — sẽ cần per-bot injection

</code_context>

<specifics>
## Specific Ideas

- "`.env` giữ nguyên, YAML chỉ thêm bot credentials — không phá现有 config"
- "Nhiều bot có thể làm chung 1 thư mục — approved_directory là optional per-bot"
- "Fail-fast ở startup — thà crash sớm còn hơn chạy sai silently"

</specifics>

<deferred>
## Deferred Ideas

None — discussion stayed within phase scope.

</deferred>

---

*Phase: 08-multi-bot-config-layer*
*Context gathered: 2026-04-10*
