---
phase: 260427-oil-fix-l-i-typeerror-nonetype-object-is-not
plan: 01
type: execute
wave: 1
depends_on: []
files_modified:
  - src/claude/sdk_integration.py
  - tests/unit/test_claude/test_sdk_integration.py
autonomous: true
requirements:
  - QUICK-FIX-01
must_haves:
  truths:
    - "Khi Claude SDK trả ResultMessage.result là None, bot không crash với TypeError 'NoneType' object is not subscriptable."
    - "Nội dung phản hồi vẫn được lấy từ AssistantMessage khi ResultMessage.result không có giá trị."
    - "Các luồng thành công hiện có tiếp tục ưu tiên ResultMessage.result khi giá trị này có nội dung."
  artifacts:
    - path: "src/claude/sdk_integration.py"
      provides: "Guard xử lý ResultMessage.result None trong ClaudeSDKManager.execute_command/_run_client flow"
      contains: "result_content"
    - path: "tests/unit/test_claude/test_sdk_integration.py"
      provides: "Regression test cho ResultMessage.result=None"
      contains: "test_execute_command_falls_back_to_messages"
  key_links:
    - from: "ClaudeSDKManager.execute_command"
      to: "ResultMessage.result"
      via: "getattr(message, 'result', None) và kiểm tra None trước khi strip/subscript/convert"
      pattern: "result_content is not None"
    - from: "tests/unit/test_claude/test_sdk_integration.py"
      to: "src/claude/sdk_integration.py"
      via: "pytest gọi execute_command với ResultMessage(result=None)"
      pattern: "_make_result_message\(result=None\)"
---

<objective>
Sửa lỗi `TypeError: 'NoneType' object is not subscriptable` khi `ResultMessage.result` từ `claude-agent-sdk` là `None` trong `src/claude/sdk_integration.py`.

Purpose: Bot phải xử lý an toàn các kết quả SDK không có `result`, fallback sang nội dung `AssistantMessage` thay vì crash.
Output: Một regression test và một thay đổi nhỏ trong logic trích xuất nội dung để đảm bảo `None` được xử lý rõ ràng.
</objective>

<execution_context>
@D:/claude-code-telegram/.claude/get-shit-done/workflows/execute-plan.md
@D:/claude-code-telegram/.claude/get-shit-done/templates/summary.md
</execution_context>

<context>
@CLAUDE.md
@src/claude/sdk_integration.py
@tests/unit/test_claude/test_sdk_integration.py

<interfaces>
Các điểm liên quan hiện có:

```python
class ClaudeSDKManager:
    async def execute_command(
        self,
        prompt: str,
        working_directory: Path,
        session_id: Optional[str] = None,
        continue_session: bool = False,
        stream_callback: Optional[Callable[[StreamUpdate], None]] = None,
        interrupt_event: Optional[asyncio.Event] = None,
        images: Optional[List[Dict[str, str]]] = None,
    ) -> ClaudeResponse:
        ...
```

```python
@dataclass
class ClaudeResponse:
    content: str
    session_id: str
    cost: float
    duration_ms: int
    num_turns: int
    is_error: bool = False
    error_type: Optional[str] = None
    tools_used: List[Dict[str, Any]] = field(default_factory=list)
    interrupted: bool = False
```

Test helper hiện có trong `tests/unit/test_claude/test_sdk_integration.py`:

```python
def _make_result_message(**kwargs):
    defaults = {
        "subtype": "success",
        "duration_ms": 1000,
        "duration_api_ms": 800,
        "is_error": False,
        "num_turns": 1,
        "session_id": "test-session",
        "total_cost_usd": 0.05,
        "result": "Success",
    }
    defaults.update(kwargs)
    return ResultMessage(**defaults)
```
</interfaces>
</context>

<tasks>

<task type="auto">
  <name>Task 1: Chạy GitNexus impact analysis trước khi sửa SDK execution path</name>
  <files>src/claude/sdk_integration.py, tests/unit/test_claude/test_sdk_integration.py</files>
  <action>Trước khi chỉnh sửa bất kỳ symbol nào, tuân thủ CLAUDE.md: chạy GitNexus impact analysis cho `ClaudeSDKManager.execute_command` và `_run_client` nếu GitNexus MCP/CLI có sẵn. Báo cáo blast radius trong summary thực thi: direct callers, affected processes, risk level. Nếu impact trả HIGH hoặc CRITICAL, dừng và cảnh báo người dùng trước khi sửa. Nếu công cụ GitNexus không khả dụng trong môi trường executor, ghi rõ lý do trong summary và chỉ tiếp tục vì thay đổi là quick fix có test bao phủ trực tiếp.</action>
  <verify>
    <automated>poetry run pytest tests/unit/test_claude/test_sdk_integration.py::TestClaudeSDKManager::test_execute_command_falls_back_to_messages -q</automated>
  </verify>
  <done>Impact analysis đã được chạy hoặc lý do không chạy được đã được ghi lại; không có cảnh báo HIGH/CRITICAL bị bỏ qua.</done>
</task>

<task type="auto" tdd="true">
  <name>Task 2: Thêm hoặc củng cố regression test cho ResultMessage.result None</name>
  <files>tests/unit/test_claude/test_sdk_integration.py</files>
  <behavior>
    - Khi mock SDK yield `AssistantMessage("Extracted from messages")` rồi `ResultMessage(result=None)`, `execute_command()` trả `ClaudeResponse.content == "Extracted from messages"`.
    - Khi `ResultMessage.result` có chuỗi, test hiện có `test_execute_command_uses_result_content` vẫn chứng minh chuỗi đó được ưu tiên hơn AssistantMessage.
    - Test không phụ thuộc network hoặc Claude CLI thật; tiếp tục dùng `_mock_client_factory` và patch `ClaudeSDKClient` hiện có.
  </behavior>
  <action>Kiểm tra test hiện có `test_execute_command_falls_back_to_messages`. Nếu test đã tái hiện đúng case `result=None`, chạy test trước để xác nhận RED/GREEN hiện trạng. Nếu chưa tái hiện TypeError cụ thể, chỉnh test tối thiểu để fail trên lỗi hiện tại và pass sau fix. Không thêm abstraction mới, không đổi fixture không liên quan.</action>
  <verify>
    <automated>poetry run pytest tests/unit/test_claude/test_sdk_integration.py::TestClaudeSDKManager::test_execute_command_falls_back_to_messages tests/unit/test_claude/test_sdk_integration.py::TestClaudeSDKManager::test_execute_command_uses_result_content -q</automated>
  </verify>
  <done>Regression test bao phủ `ResultMessage(result=None)` và test ưu tiên `ResultMessage.result` có nội dung vẫn pass.</done>
</task>

<task type="auto" tdd="true">
  <name>Task 3: Sửa logic trích xuất content để không subscript/strip trên None</name>
  <files>src/claude/sdk_integration.py, tests/unit/test_claude/test_sdk_integration.py</files>
  <behavior>
    - `result_content is not None` thì convert sang string và strip để giữ hành vi cũ với result hợp lệ.
    - `result_content is None` thì fallback sang các `TextBlock` từ `AssistantMessage`.
    - Nếu fallback không có content nhưng có tools_used thì giữ `TASK_COMPLETED_MSG` hiện có.
  </behavior>
  <action>Sửa tối thiểu trong `ClaudeSDKManager.execute_command` quanh đoạn trích xuất `ResultMessage.result` và tạo `content`. Không thay đổi retry, streaming, session_id, tool tracking hoặc error handling. Tránh xử lý kiểu 'truthy' làm mất kết quả hợp lệ như chuỗi rỗng nếu hành vi hiện tại đang cố ý convert result non-None. Sau khi sửa code, chạy GitNexus detect changes theo CLAUDE.md để xác nhận phạm vi thay đổi chỉ ở symbol/file dự kiến.</action>
  <verify>
    <automated>poetry run pytest tests/unit/test_claude/test_sdk_integration.py -q</automated>
    <automated>poetry run mypy src/claude/sdk_integration.py</automated>
  </verify>
  <done>`execute_command()` không còn crash khi `ResultMessage.result` là `None`; fallback content đúng; unit tests SDK integration và mypy cho file sửa đổi pass.</done>
</task>

</tasks>

<threat_model>
## Trust Boundaries

| Boundary | Description |
|----------|-------------|
| Claude SDK -> bot process | Dữ liệu từ SDK/CLI được parse thành Message object và có thể thiếu field hoặc có field None. |
| Bot process -> Telegram response storage/delivery | `ClaudeResponse.content` được lưu và gửi về Telegram; không được crash vì dữ liệu SDK thiếu result. |

## STRIDE Threat Register

| Threat ID | Category | Component | Disposition | Mitigation Plan |
|-----------|----------|-----------|-------------|-----------------|
| T-260427-oil-01 | D | `ClaudeSDKManager.execute_command` | mitigate | Guard `ResultMessage.result is None` và fallback sang AssistantMessage để tránh denial-of-service do crash request. |
| T-260427-oil-02 | I | `ClaudeResponse.content` | accept | Fix không mở rộng dữ liệu được hiển thị; chỉ dùng nội dung AssistantMessage đã được flow hiện có xử lý. |
</threat_model>

<verification>
Chạy theo thứ tự:
1. `poetry run pytest tests/unit/test_claude/test_sdk_integration.py::TestClaudeSDKManager::test_execute_command_falls_back_to_messages tests/unit/test_claude/test_sdk_integration.py::TestClaudeSDKManager::test_execute_command_uses_result_content -q`
2. `poetry run pytest tests/unit/test_claude/test_sdk_integration.py -q`
3. `poetry run mypy src/claude/sdk_integration.py`
4. GitNexus detect changes trước khi commit nếu có commit: xác nhận chỉ ảnh hưởng `src/claude/sdk_integration.py` và test liên quan.
</verification>

<success_criteria>
- Không còn TypeError khi `ResultMessage.result` là `None`.
- `execute_command()` fallback sang AssistantMessage content trong case result None.
- Hành vi ưu tiên ResultMessage.result khi có nội dung vẫn giữ nguyên.
- Thay đổi surgical: chỉ chạm `src/claude/sdk_integration.py` và test SDK integration nếu cần.
- GitNexus impact/detect-changes requirement trong CLAUDE.md được thực hiện hoặc lý do không khả dụng được ghi trong summary.
</success_criteria>

<output>
After completion, create `.planning/quick/260427-oil-fix-l-i-typeerror-nonetype-object-is-not/260427-oil-SUMMARY.md`
</output>
