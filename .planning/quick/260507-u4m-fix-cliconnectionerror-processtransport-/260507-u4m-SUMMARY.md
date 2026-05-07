# Quick Task 260507-u4m: Fix CLIConnectionError ProcessTransport

## Summary

Fixed `CLIConnectionError: ProcessTransport is not ready for writing` error that occurred when CLI process dies while `client.query("continue")` is called in the message receiving loop.

## Root Cause

When `ResultMessage` returns no text, the code sends "continue" to the CLI. If the CLI process has died/crashed during the streaming phase, the subprocess transport is no longer ready for writing, causing `CLIConnectionError` to propagate up unhandled.

## Change Made

**File:** `src/claude/sdk_integration.py` (line ~794)

Wrapped `await client.query("continue")` in try-except to catch `CLIConnectionError`:

```python
try:
    await client.query("continue")
except CLIConnectionError as exc:
    logger.warning(
        "CLI process died during continue request, breaking loop",
        error=str(exc),
        messages_collected=len(messages),
    )
    break
continue
```

## Verification

- ✅ Syntax check passed
- ✅ 50/53 SDK integration tests pass (3 pre-existing failures unrelated to this change)
- ✅ `grep -n "CLIConnectionError" sdk_integration.py` shows handling at line 796

## Impact

- No more "Task exception was never retrieved" warnings
- Loop breaks gracefully when CLI dies during continue
- Messages collected before CLI death are preserved
