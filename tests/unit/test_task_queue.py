"""Unit tests for the Boss agent priority task queue."""

import asyncio
from datetime import UTC, datetime, timedelta

import pytest

from src.boss.task_queue import MAX_QUEUE_SIZE, QueuedTask, TaskPriority, TaskQueue


def _make_task(
    task_id: str = "t1",
    priority: TaskPriority = TaskPriority.NORMAL,
    created_at: datetime | None = None,
    description: str = "test task",
) -> QueuedTask:
    """Factory helper for creating test QueuedTask instances."""
    return QueuedTask(
        task_id=task_id,
        type="test",
        description=description,
        skill_required="test_skill",
        priority=priority,
        timeout_seconds=60,
        callback_chat_id=123,
        created_at=created_at or datetime.now(UTC),
    )


# ---------------------------------------------------------------------------
# 1. Empty queue
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_empty_queue() -> None:
    q = TaskQueue()
    assert q.is_empty() is True
    assert q.size() == 0
    result = await q.dequeue()
    assert result is None


# ---------------------------------------------------------------------------
# 2. Enqueue increases size
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_enqueue_increases_size() -> None:
    q = TaskQueue()
    await q.enqueue(_make_task())
    assert q.size() == 1
    assert q.is_empty() is False


# ---------------------------------------------------------------------------
# 3. Priority ordering: HIGH → NORMAL → LOW
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_priority_ordering() -> None:
    q = TaskQueue()
    base = datetime.now(UTC)

    await q.enqueue(
        _make_task(task_id="low-1", priority=TaskPriority.LOW, created_at=base)
    )
    await q.enqueue(
        _make_task(task_id="high-1", priority=TaskPriority.HIGH, created_at=base + timedelta(seconds=1))
    )
    await q.enqueue(
        _make_task(task_id="norm-1", priority=TaskPriority.NORMAL, created_at=base + timedelta(seconds=2))
    )

    t1 = await q.dequeue()
    assert t1 is not None
    assert t1.task_id == "high-1"

    t2 = await q.dequeue()
    assert t2 is not None
    assert t2.task_id == "norm-1"

    t3 = await q.dequeue()
    assert t3 is not None
    assert t3.task_id == "low-1"


# ---------------------------------------------------------------------------
# 4. FIFO within same priority
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_fifo_within_priority() -> None:
    q = TaskQueue()
    base = datetime.now(UTC)

    await q.enqueue(
        _make_task(task_id="first", created_at=base)
    )
    await q.enqueue(
        _make_task(task_id="second", created_at=base + timedelta(milliseconds=10))
    )

    t1 = await q.dequeue()
    assert t1 is not None
    assert t1.task_id == "first"

    t2 = await q.dequeue()
    assert t2 is not None
    assert t2.task_id == "second"


# ---------------------------------------------------------------------------
# 5. Active task tracking
# ---------------------------------------------------------------------------


def test_active_task_tracking() -> None:
    q = TaskQueue()
    assert q.active_count() == 0

    q.mark_active("task-a")
    assert q.active_count() == 1

    q.mark_active("task-b")
    assert q.active_count() == 2

    q.mark_complete("task-a")
    assert q.active_count() == 1  # only task-b still active

    q.mark_failed("task-b")
    assert q.active_count() == 0


# ---------------------------------------------------------------------------
# 6. get_active_tasks returns correct dict
# ---------------------------------------------------------------------------


def test_get_active_tasks() -> None:
    q = TaskQueue()
    q.mark_active("t1")
    q.mark_active("t2")
    q.mark_complete("t1")
    q.mark_failed("t3")

    result = q.get_active_tasks()
    assert result == {"t1": "complete", "t2": "active", "t3": "failed"}


# ---------------------------------------------------------------------------
# 7. wait_for_item blocks until item available
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_wait_for_item_blocks() -> None:
    q = TaskQueue()
    results: list[str] = []

    async def producer() -> None:
        await asyncio.sleep(0.05)
        await q.enqueue(_make_task(task_id="delayed"))
        results.append("produced")

    async def consumer() -> None:
        task = await q.wait_for_item()
        results.append(task.task_id)

    await asyncio.gather(producer(), consumer())
    assert results == ["produced", "delayed"]


# ---------------------------------------------------------------------------
# 8. Description length validation (DoS mitigation)
# ---------------------------------------------------------------------------


def test_description_too_long() -> None:
    with pytest.raises(ValueError, match="too long"):
        _make_task(description="x" * 5000)


# ---------------------------------------------------------------------------
# 9. Bounded queue size
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_bounded_queue() -> None:
    q = TaskQueue(max_size=3)
    await q.enqueue(_make_task(task_id="a"))
    await q.enqueue(_make_task(task_id="b"))
    await q.enqueue(_make_task(task_id="c"))
    assert q.size() == 3

    # Fourth enqueue should block (with timeout to prevent hanging test)
    with pytest.raises(asyncio.TimeoutError):
        await asyncio.wait_for(q.enqueue(_make_task(task_id="d")), timeout=0.2)
