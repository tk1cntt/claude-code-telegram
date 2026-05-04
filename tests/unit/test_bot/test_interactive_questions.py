"""Tests for interactive AskUserQuestion PreToolUse hook.

Tests cover:
- make_ask_user_hook factory and hook behavior
- askq_callback handler for inline keyboard interactions
- askq_other_text handler for free-text "Other..." answers
- PendingQuestion registry (register, get, resolve, cancel)
"""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest
from telegram.error import BadRequest

from src.bot.features.interactive_questions import (
    PendingQuestion,
    TelegramContext,
    askq_callback,
    askq_other_text,
    cancel_pending,
    format_question_text,
    get_pending,
    make_ask_user_hook,
    register_pending,
    resolve_pending,
    _pending,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_tg_ctx(user_id: int = 7, chat_id: int = 100, thread_id: int = None):
    """Build a TelegramContext with an AsyncMock bot."""
    bot = AsyncMock()
    sent_msg = MagicMock()
    sent_msg.message_id = 42
    bot.send_message.return_value = sent_msg
    return TelegramContext(bot=bot, chat_id=chat_id, thread_id=thread_id, user_id=user_id)


def _make_update_with_callback(data: str, user_id: int = 7, chat_id: int = 100):
    """Build a minimal Update with a callback_query."""
    update = MagicMock(spec=["callback_query", "message"])
    update.message = None

    query = AsyncMock()
    query.data = data
    query.from_user = MagicMock()
    query.from_user.id = user_id
    query.message = MagicMock()
    query.message.chat = MagicMock()
    query.message.chat.id = chat_id
    update.callback_query = query
    return update


def _make_update_with_text(text: str, user_id: int = 7, chat_id: int = 100):
    """Build a minimal Update with a text message."""
    update = MagicMock(spec=["callback_query", "message"])
    update.callback_query = None

    message = MagicMock()
    message.text = text
    message.from_user = MagicMock()
    message.from_user.id = user_id
    message.chat = MagicMock()
    message.chat.id = chat_id
    update.message = message
    return update


@pytest.fixture(autouse=True)
def clear_pending():
    """Clear the _pending registry before and after each test."""
    _pending.clear()
    yield
    _pending.clear()


# ---------------------------------------------------------------------------
# Registry tests
# ---------------------------------------------------------------------------


class TestPendingRegistry:
    def test_register_and_get(self):
        pq = MagicMock()
        register_pending(1, 2, pq)
        assert get_pending(1, 2) is pq

    def test_resolve_removes_and_sets_result(self):
        loop = asyncio.new_event_loop()
        future = loop.create_future()
        pq = PendingQuestion(
            future=future,
            question_text="Q?",
            options=[],
            multi_select=False,
        )
        register_pending(1, 2, pq)
        resolve_pending(1, 2, "yes")
        assert get_pending(1, 2) is None
        assert future.result() == "yes"
        loop.close()

    def test_cancel_removes_and_cancels(self):
        loop = asyncio.new_event_loop()
        future = loop.create_future()
        pq = PendingQuestion(
            future=future,
            question_text="Q?",
            options=[],
            multi_select=False,
        )
        register_pending(1, 2, pq)
        cancel_pending(1, 2)
        assert get_pending(1, 2) is None
        assert future.cancelled()
        loop.close()

    def test_register_overwrites_existing(self):
        pq1 = MagicMock()
        pq2 = MagicMock()
        register_pending(1, 2, pq1)
        register_pending(1, 2, pq2)
        assert get_pending(1, 2) is pq2


# ---------------------------------------------------------------------------
# format_question_text tests
# ---------------------------------------------------------------------------


class TestFormatQuestionText:
    def test_single_option_no_description(self):
        text = format_question_text("Continue?", [{"label": "Yes"}])
        assert "**Continue?**" in text
        assert "1. Yes" in text

    def test_multiple_options_with_descriptions(self):
        text = format_question_text("Color?", [
            {"label": "Red", "description": "Stop"},
            {"label": "Green", "description": "Go"},
        ])
        assert "1. Red — Stop" in text
        assert "2. Green — Go" in text

    def test_fallback_label_when_missing(self):
        text = format_question_text("Pick?", [{"not_label": "x"}])
        assert "1. Option 1" in text


# ---------------------------------------------------------------------------
# make_ask_user_hook tests
# ---------------------------------------------------------------------------


class TestMakeAskUserHook:
    @pytest.mark.asyncio
    async def test_non_ask_user_question_returns_empty(self):
        tg_ctx = _make_tg_ctx()
        hook = make_ask_user_hook(tg_ctx)
        result = await hook(
            {"tool_name": "Bash", "tool_input": {}},
            tool_use_id="t1",
            context={},
        )
        assert result == {}
        tg_ctx.bot.send_message.assert_not_called()

    @pytest.mark.asyncio
    async def test_sends_keyboard_and_returns_updated_input(self):
        tg_ctx = _make_tg_ctx()
        hook = make_ask_user_hook(tg_ctx)

        tool_input = {
            "questions": [
                {
                    "question": "Continue?",
                    "options": [{"label": "Yes"}, {"label": "No"}],
                    "multiSelect": False,
                }
            ]
        }

        async def resolve_after_delay():
            await asyncio.sleep(0.05)
            pq = get_pending(tg_ctx.user_id, tg_ctx.chat_id)
            assert pq is not None
            resolve_pending(tg_ctx.user_id, tg_ctx.chat_id, "Yes")

        task = asyncio.create_task(resolve_after_delay())
        result = await hook(
            {"tool_name": "AskUserQuestion", "tool_input": tool_input},
            tool_use_id="t2",
            context={},
        )
        await task

        tg_ctx.bot.send_message.assert_called_once()
        call_kwargs = tg_ctx.bot.send_message.call_args.kwargs
        assert call_kwargs["chat_id"] == tg_ctx.chat_id
        assert "reply_markup" in call_kwargs

        assert result == {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "allow",
                "updatedInput": {**tool_input, "answers": {"Continue?": "Yes"}},
            }
        }

    @pytest.mark.asyncio
    async def test_multiple_questions_processed_sequentially(self):
        tg_ctx = _make_tg_ctx()
        hook = make_ask_user_hook(tg_ctx)

        tool_input = {
            "questions": [
                {
                    "question": "First?",
                    "options": [{"label": "A"}],
                    "multiSelect": False,
                },
                {
                    "question": "Second?",
                    "options": [{"label": "B"}],
                    "multiSelect": False,
                },
            ]
        }

        resolve_order = []

        async def resolve_questions():
            for expected_q, answer in [("First?", "A"), ("Second?", "B")]:
                for _ in range(50):
                    pq = get_pending(tg_ctx.user_id, tg_ctx.chat_id)
                    if pq is not None and pq.question_text == expected_q:
                        break
                    await asyncio.sleep(0.02)
                resolve_order.append(expected_q)
                resolve_pending(tg_ctx.user_id, tg_ctx.chat_id, answer)

        task = asyncio.create_task(resolve_questions())
        result = await hook(
            {"tool_name": "AskUserQuestion", "tool_input": tool_input},
            tool_use_id="t3",
            context={},
        )
        await task

        assert resolve_order == ["First?", "Second?"]
        answers = result["hookSpecificOutput"]["updatedInput"]["answers"]
        assert answers == {"First?": "A", "Second?": "B"}
        assert tg_ctx.bot.send_message.call_count == 2

    @pytest.mark.asyncio
    async def test_send_failure_uses_fallback_answer(self):
        tg_ctx = _make_tg_ctx()
        tg_ctx.bot.send_message.side_effect = Exception("network error")
        hook = make_ask_user_hook(tg_ctx)

        tool_input = {
            "questions": [
                {
                    "question": "Fail?",
                    "options": [{"label": "X"}],
                    "multiSelect": False,
                }
            ]
        }

        result = await hook(
            {"tool_name": "AskUserQuestion", "tool_input": tool_input},
            tool_use_id="t4",
            context={},
        )
        assert result == {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "allow",
                "updatedInput": {
                    **tool_input,
                    "answers": {
                        "Fail?": "[Không gửi được câu hỏi tương tác lên Telegram]"
                    },
                },
            }
        }
        assert get_pending(tg_ctx.user_id, tg_ctx.chat_id) is None

    @pytest.mark.asyncio
    async def test_markdown_parse_error_retries_plain_text(self):
        tg_ctx = _make_tg_ctx()
        sent_msg = MagicMock()
        sent_msg.message_id = 99
        tg_ctx.bot.send_message.side_effect = [
            BadRequest("Can't parse entities: bad markdown"),
            sent_msg,
        ]
        hook = make_ask_user_hook(tg_ctx)

        tool_input = {
            "questions": [
                {
                    "question": "Bad * markdown _ question?",
                    "options": [{"label": "Ok"}],
                    "multiSelect": False,
                }
            ]
        }

        async def resolve_after_delay():
            await asyncio.sleep(0.05)
            resolve_pending(tg_ctx.user_id, tg_ctx.chat_id, "Ok")

        task = asyncio.create_task(resolve_after_delay())
        result = await hook(
            {"tool_name": "AskUserQuestion", "tool_input": tool_input},
            tool_use_id="t4a",
            context={},
        )
        await task

        assert tg_ctx.bot.send_message.call_count == 2
        first_kwargs = tg_ctx.bot.send_message.call_args_list[0].kwargs
        second_kwargs = tg_ctx.bot.send_message.call_args_list[1].kwargs
        assert first_kwargs["parse_mode"] == "Markdown"
        assert "parse_mode" not in second_kwargs
        assert result["hookSpecificOutput"]["updatedInput"]["answers"] == {
            "Bad * markdown _ question?": "Ok"
        }

    @pytest.mark.asyncio
    async def test_thread_id_passed_when_set(self):
        tg_ctx = _make_tg_ctx(thread_id=55)
        hook = make_ask_user_hook(tg_ctx)

        tool_input = {
            "questions": [
                {
                    "question": "Thread?",
                    "options": [{"label": "Ok"}],
                    "multiSelect": False,
                }
            ]
        }

        async def resolve_after_delay():
            await asyncio.sleep(0.05)
            resolve_pending(tg_ctx.user_id, tg_ctx.chat_id, "Ok")

        task = asyncio.create_task(resolve_after_delay())
        await hook(
            {"tool_name": "AskUserQuestion", "tool_input": tool_input},
            tool_use_id="t5",
            context={},
        )
        await task

        call_kwargs = tg_ctx.bot.send_message.call_args.kwargs
        assert call_kwargs["message_thread_id"] == 55


# ---------------------------------------------------------------------------
# askq_callback tests
# ---------------------------------------------------------------------------


class TestAskqCallback:
    @pytest.mark.asyncio
    async def test_single_select_resolves_with_label(self):
        loop = asyncio.get_event_loop()
        future = loop.create_future()
        pq = PendingQuestion(
            future=future,
            question_text="Pick one",
            options=[{"label": "Alpha"}, {"label": "Beta"}],
            multi_select=False,
        )
        register_pending(user_id=7, chat_id=100, pq=pq)

        update = _make_update_with_callback("askq:0:1", user_id=7, chat_id=100)
        await askq_callback(update, MagicMock())

        assert future.done()
        assert future.result() == "Beta"
        update.callback_query.answer.assert_awaited_once()
        update.callback_query.edit_message_text.assert_awaited_once_with("✓ Beta")

    @pytest.mark.asyncio
    async def test_multi_select_toggle_updates_selected(self):
        loop = asyncio.get_event_loop()
        future = loop.create_future()
        pq = PendingQuestion(
            future=future,
            question_text="Pick many",
            options=[{"label": "A"}, {"label": "B"}, {"label": "C"}],
            multi_select=True,
        )
        register_pending(user_id=7, chat_id=100, pq=pq)

        # Toggle index 1
        update = _make_update_with_callback("askq:0:t1", user_id=7, chat_id=100)
        await askq_callback(update, MagicMock())

        assert 1 in pq.selected
        assert not future.done()
        update.callback_query.edit_message_reply_markup.assert_awaited_once()

        # Toggle index 1 again to deselect
        update2 = _make_update_with_callback("askq:0:t1", user_id=7, chat_id=100)
        await askq_callback(update2, MagicMock())

        assert 1 not in pq.selected

    @pytest.mark.asyncio
    async def test_multi_select_done_resolves_with_joined_labels(self):
        loop = asyncio.get_event_loop()
        future = loop.create_future()
        pq = PendingQuestion(
            future=future,
            question_text="Pick many",
            options=[{"label": "X"}, {"label": "Y"}, {"label": "Z"}],
            multi_select=True,
            selected={0, 2},
        )
        register_pending(user_id=7, chat_id=100, pq=pq)

        update = _make_update_with_callback("askq:0:done", user_id=7, chat_id=100)
        await askq_callback(update, MagicMock())

        assert future.done()
        assert future.result() == "X, Z"
        update.callback_query.edit_message_text.assert_awaited_once_with("✓ X, Z")

    @pytest.mark.asyncio
    async def test_other_sets_awaiting_other(self):
        loop = asyncio.get_event_loop()
        future = loop.create_future()
        pq = PendingQuestion(
            future=future,
            question_text="Pick one",
            options=[{"label": "A"}],
            multi_select=False,
        )
        register_pending(user_id=7, chat_id=100, pq=pq)

        update = _make_update_with_callback("askq:0:other", user_id=7, chat_id=100)
        await askq_callback(update, MagicMock())

        assert pq.awaiting_other is True
        assert not future.done()
        update.callback_query.edit_message_text.assert_awaited_once_with(
            "Type your answer:"
        )

    @pytest.mark.asyncio
    async def test_expired_question_shows_alert(self):
        update = _make_update_with_callback("askq:0:0", user_id=7, chat_id=100)
        await askq_callback(update, MagicMock())

        update.callback_query.answer.assert_awaited_once_with(
            "Question expired.", show_alert=True
        )


# ---------------------------------------------------------------------------
# askq_other_text tests
# ---------------------------------------------------------------------------


class TestAskqOtherText:
    @pytest.mark.asyncio
    async def test_raises_handler_stop_when_awaiting_other(self):
        from telegram.ext import ApplicationHandlerStop

        loop = asyncio.get_event_loop()
        future = loop.create_future()
        pq = PendingQuestion(
            future=future,
            question_text="Pick",
            options=[{"label": "A"}],
            multi_select=False,
            awaiting_other=True,
        )
        register_pending(user_id=7, chat_id=100, pq=pq)

        update = _make_update_with_text("custom answer", user_id=7, chat_id=100)

        with pytest.raises(ApplicationHandlerStop):
            await askq_other_text(update, MagicMock())

        assert future.done()
        assert future.result() == "custom answer"

    @pytest.mark.asyncio
    async def test_no_op_when_no_pending(self):
        """When no pending question exists, the handler returns without raising."""
        update = _make_update_with_text("hello", user_id=7, chat_id=100)
        # Should return normally (not raise ApplicationHandlerStop)
        await askq_other_text(update, MagicMock())

    @pytest.mark.asyncio
    async def test_no_op_when_not_awaiting_other(self):
        """When pending question exists but awaiting_other is False, returns normally."""
        loop = asyncio.get_event_loop()
        future = loop.create_future()
        pq = PendingQuestion(
            future=future,
            question_text="Pick",
            options=[{"label": "A"}],
            multi_select=False,
            awaiting_other=False,
        )
        register_pending(user_id=7, chat_id=100, pq=pq)

        update = _make_update_with_text("hello", user_id=7, chat_id=100)
        # Should return normally (not raise ApplicationHandlerStop)
        await askq_other_text(update, MagicMock())

        assert not future.done()
