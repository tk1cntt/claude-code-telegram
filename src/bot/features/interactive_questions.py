"""Interactive question routing for AskUserQuestion tool calls.

Intercepts AskUserQuestion via PreToolUse SDK hooks and presents questions
to the user as Telegram inline keyboard buttons. The hook pauses Claude
execution, awaits the user's tap, then returns the answer via ``updatedInput``
so the CLI executes the tool with the user's actual choice.

**Data flow:**
  Claude calls AskUserQuestion(questions=[...])
    → PreToolUse hook intercepts
    → Sends inline keyboard to Telegram
    → Awaits asyncio.Future (Claude is paused)
  User taps button in Telegram
    → askq_callback resolves the Future
    → Hook resumes, returns updatedInput with answers
    → CLI executes AskUserQuestion with real answer
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

import structlog
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.error import BadRequest
from telegram.ext import ApplicationHandlerStop, ContextTypes

logger = structlog.get_logger()


@dataclass
class PendingQuestion:
    """Tracks a question awaiting user answer."""

    future: asyncio.Future[str]
    question_text: str
    options: List[Dict[str, Any]]
    multi_select: bool
    selected: Set[int] = field(default_factory=set)
    message_id: Optional[int] = None
    awaiting_other: bool = False


@dataclass
class TelegramContext:
    """Minimal Telegram context passed to the PreToolUse hook."""

    bot: Any
    chat_id: int
    user_id: int
    thread_id: Optional[int] = None


_pending: Dict[Tuple[int, int], PendingQuestion] = {}


_FALLBACK_ANSWER = "[Không gửi được câu hỏi tương tác lên Telegram]"


def register_pending(user_id: int, chat_id: int, pq: PendingQuestion) -> None:
    _pending[(user_id, chat_id)] = pq


def get_pending(user_id: int, chat_id: int) -> Optional[PendingQuestion]:
    return _pending.get((user_id, chat_id))


def resolve_pending(user_id: int, chat_id: int, answer: str) -> None:
    pq = _pending.pop((user_id, chat_id), None)
    if pq is not None and not pq.future.done():
        pq.future.set_result(answer)


def cancel_pending(user_id: int, chat_id: int) -> None:
    pq = _pending.pop((user_id, chat_id), None)
    if pq is not None and not pq.future.done():
        pq.future.cancel()


def format_question_text(question: str, options: List[Dict[str, Any]]) -> str:
    lines = [f"**{question}**", ""]
    for i, opt in enumerate(options):
        label = opt.get("label", f"Option {i + 1}")
        desc = opt.get("description", "")
        if desc:
            lines.append(f"{i + 1}. {label} — {desc}")
        else:
            lines.append(f"{i + 1}. {label}")
    lines.append("")
    lines.append("_Tap a button to answer._")
    return "\n".join(lines)


def build_single_select_keyboard(
    options: List[Dict[str, Any]], question_idx: int
) -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton(
                text=opt.get("label", f"Option {i + 1}"),
                callback_data=f"askq:{question_idx}:{i}",
            )
        ]
        for i, opt in enumerate(options)
    ]
    rows.append(
        [InlineKeyboardButton(text="Other…", callback_data=f"askq:{question_idx}:other")]
    )
    return InlineKeyboardMarkup(rows)


def build_multi_select_keyboard(
    options: List[Dict[str, Any]],
    question_idx: int,
    selected: Set[int],
) -> InlineKeyboardMarkup:
    rows = []
    for i, opt in enumerate(options):
        label = opt.get("label", f"Option {i + 1}")
        mark = "☑" if i in selected else "☐"
        rows.append(
            [
                InlineKeyboardButton(
                    text=f"{mark} {label}",
                    callback_data=f"askq:{question_idx}:t{i}",
                )
            ]
        )
    rows.append(
        [InlineKeyboardButton(text="Done ✓", callback_data=f"askq:{question_idx}:done")]
    )
    return InlineKeyboardMarkup(rows)


def make_ask_user_hook(tg_ctx: TelegramContext) -> Callable[..., Any]:
    """Return an async PreToolUse hook callback that intercepts AskUserQuestion."""

    async def hook(
        input_data: Dict[str, Any],
        tool_use_id: Optional[str],
        context: Dict[str, Any],
    ) -> Dict[str, Any]:
        tool_name = input_data.get("tool_name", "")
        if tool_name != "AskUserQuestion":
            return {}

        tool_input: Dict[str, Any] = input_data.get("tool_input", {})
        questions: List[Dict[str, Any]] = tool_input.get("questions", [])
        answers: Dict[str, str] = {}

        for q_idx, question in enumerate(questions):
            q_text = question.get("question", "")
            options: List[Dict[str, Any]] = question.get("options", [])
            multi_select: bool = question.get("multiSelect", False)

            keyboard = (
                build_multi_select_keyboard(options, q_idx, set())
                if multi_select
                else build_single_select_keyboard(options, q_idx)
            )

            loop = asyncio.get_running_loop()
            future: asyncio.Future[str] = loop.create_future()
            pq = PendingQuestion(
                future=future,
                question_text=q_text,
                options=options,
                multi_select=multi_select,
            )
            register_pending(tg_ctx.user_id, tg_ctx.chat_id, pq)

            text = format_question_text(q_text, options)
            kwargs: Dict[str, Any] = {
                "chat_id": tg_ctx.chat_id,
                "text": text,
                "reply_markup": keyboard,
                "parse_mode": "Markdown",
            }
            if tg_ctx.thread_id is not None:
                kwargs["message_thread_id"] = tg_ctx.thread_id

            try:
                msg = await tg_ctx.bot.send_message(**kwargs)
                pq.message_id = msg.message_id
            except BadRequest as e:
                if "Can't parse entities" in str(e):
                    logger.warning(
                        "Markdown parse failed for AskUserQuestion, retrying as plain text",
                        error=str(e),
                        question_index=q_idx,
                    )
                    try:
                        plain_kwargs = {
                            k: v for k, v in kwargs.items() if k != "parse_mode"
                        }
                        msg = await tg_ctx.bot.send_message(**plain_kwargs)
                        pq.message_id = msg.message_id
                    except Exception:
                        logger.exception("Failed to send question to Telegram")
                        cancel_pending(tg_ctx.user_id, tg_ctx.chat_id)
                        answers[q_text] = _FALLBACK_ANSWER
                        continue
                else:
                    logger.exception("Failed to send question to Telegram")
                    cancel_pending(tg_ctx.user_id, tg_ctx.chat_id)
                    answers[q_text] = _FALLBACK_ANSWER
                    continue
            except Exception:
                logger.exception("Failed to send question to Telegram")
                cancel_pending(tg_ctx.user_id, tg_ctx.chat_id)
                answers[q_text] = _FALLBACK_ANSWER
                continue

            try:
                answer = await future
            except asyncio.CancelledError:
                answers[q_text] = _FALLBACK_ANSWER
                continue

            answers[q_text] = answer

        return {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "allow",
                "updatedInput": {**tool_input, "answers": answers},
            }
        }

    return hook


async def askq_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle inline keyboard callbacks for interactive questions.

    Matches both our own buttons (``askq:*``) and CLI's built-in
    AskUserQuestion buttons (``ask:*") since we can't hide the latter.
    """
    query = update.callback_query
    if query is None:
        return

    data = query.data or ""
    parts = data.split(":")

    if parts[0] == "askq" and len(parts) == 3:
        _prefix, q_idx_str, action = parts
        q_idx = int(q_idx_str)
        user_id = query.from_user.id if query.from_user else 0
        chat_id = query.message.chat.id if query.message else 0
        pq = get_pending(user_id, chat_id)

        if pq is None:
            await query.answer("Question expired.", show_alert=True)
            return

        if action.isdigit():
            idx = int(action)
            label = pq.options[idx].get("label", f"Option {idx}")
            resolve_pending(user_id, chat_id, label)
            await query.answer()
            try:
                await query.edit_message_text(f"✓ {label}")
            except BadRequest as e:
                if "Message is not modified" not in str(e):
                    raise
            return

        if action.startswith("t") and action[1:].isdigit():
            idx = int(action[1:])
            if idx in pq.selected:
                pq.selected.discard(idx)
            else:
                pq.selected.add(idx)
            keyboard = build_multi_select_keyboard(pq.options, q_idx, pq.selected)
            await query.answer()
            try:
                await query.edit_message_reply_markup(reply_markup=keyboard)
            except BadRequest as e:
                if "Message is not modified" not in str(e):
                    raise
            return

        if action == "done":
            labels = [pq.options[i].get("label", f"Option {i}") for i in sorted(pq.selected)]
            answer = ", ".join(labels)
            resolve_pending(user_id, chat_id, answer)
            await query.answer()
            try:
                await query.edit_message_text(f"✓ {answer}")
            except BadRequest as e:
                if "Message is not modified" not in str(e):
                    raise
            return

        if action == "other":
            pq.awaiting_other = True
            await query.answer()
            try:
                await query.edit_message_text("Type your answer:")
            except BadRequest as e:
                if "Message is not modified" not in str(e):
                    raise
            return

    elif parts[0] == "ask":
        label = ":".join(parts[1:])
        for (uid, cid), pq in list(_pending.items()):
            is_other = label.lower() in (
                "other",
                "other…",
                "other...",
                "khác",
                "tùy chọn khác",
                "nhập khác",
            )
            if is_other:
                pq.awaiting_other = True
                await query.answer()
                try:
                    await query.edit_message_text("Type your answer:")
                except BadRequest as e:
                    if "Message is not modified" not in str(e):
                        raise
                return
            resolve_pending(uid, cid, label)
            break

        await query.answer()
        try:
            await query.edit_message_text(f"✓ {label}")
        except BadRequest as e:
            if "Message is not modified" not in str(e):
                raise
        return


async def askq_other_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle free-text replies for the 'Other...' option."""
    if update.message is None:
        return

    user_id = update.message.from_user.id if update.message.from_user else 0
    chat_id = update.message.chat.id

    pq = get_pending(user_id, chat_id)
    if pq is None or not pq.awaiting_other:
        return

    answer = update.message.text or ""
    resolve_pending(user_id, chat_id, answer)
    raise ApplicationHandlerStop()


async def askq_catch_all(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Catch typed text when there's a pending question (no "Other" clicked)."""
    if update.message is None:
        return

    user_id = update.message.from_user.id if update.message.from_user else 0
    chat_id = update.message.chat.id

    pq = get_pending(user_id, chat_id)
    if pq is None or pq.awaiting_other:
        return

    answer = update.message.text or ""
    resolve_pending(user_id, chat_id, answer)
    raise ApplicationHandlerStop()
