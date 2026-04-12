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
from telegram.ext import ApplicationHandlerStop, ContextTypes

logger = structlog.get_logger()


# ---------------------------------------------------------------------------
# Pending question registry
# ---------------------------------------------------------------------------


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

    bot: Any  # telegram.Bot
    chat_id: int
    user_id: int
    thread_id: Optional[int] = None


_pending: Dict[Tuple[int, int], PendingQuestion] = {}


def register_pending(user_id: int, chat_id: int, pq: PendingQuestion) -> None:
    print(f"=== register_pending: user={user_id} chat={chat_id} question={pq.question_text[:50]!r} ===")
    _pending[(user_id, chat_id)] = pq
    print(f"=== register_pending: keys now={list(_pending.keys())} ===")


def get_pending(user_id: int, chat_id: int) -> Optional[PendingQuestion]:
    print(f"=== get_pending: user={user_id} chat={chat_id} ===")
    return _pending.get((user_id, chat_id))


def resolve_pending(user_id: int, chat_id: int, answer: str) -> None:
    print(f"=== resolve_pending ENTERED: user={user_id} chat={chat_id} answer={answer[:50]} ===")
    logger.info(
        "resolve_pending ENTERED",
        user_id=user_id,
        chat_id=chat_id,
        answer=answer[:100],
        pending_count=len(_pending),
        pending_keys=list(_pending.keys()),
    )
    pq = _pending.pop((user_id, chat_id), None)
    print(f"=== resolve_pending: pq={pq is not None}, keys={list(_pending.keys())} ===")
    if pq is not None and not pq.future.done():
        logger.info(
            "resolve_pending: setting result",
            user_id=user_id,
            chat_id=chat_id,
            answer=answer[:100],
            future_done_before=pq.future.done(),
        )
        pq.future.set_result(answer)
        logger.info(
            "resolve_pending: result set OK",
            user_id=user_id,
            future_done_after=pq.future.done(),
        )
    elif pq is not None:
        logger.warning(
            "resolve_pending: future already done",
            user_id=user_id,
            chat_id=chat_id,
        )
    else:
        logger.warning(
            "resolve_pending: no pending question found",
            user_id=user_id,
            chat_id=chat_id,
        )


def cancel_pending(user_id: int, chat_id: int) -> None:
    pq = _pending.pop((user_id, chat_id), None)
    if pq is not None and not pq.future.done():
        pq.future.cancel()


# ---------------------------------------------------------------------------
# Keyboard builders
# ---------------------------------------------------------------------------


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


# ---------------------------------------------------------------------------
# PreToolUse hook factory
# ---------------------------------------------------------------------------


def make_ask_user_hook(
    tg_ctx: TelegramContext,
) -> Callable[..., Any]:
    """Return an async PreToolUse hook callback that intercepts AskUserQuestion.

    The hook sends inline keyboards to the Telegram chat and awaits
    the user's selection before returning the answers back to Claude.
    """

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

            if multi_select:
                keyboard = build_multi_select_keyboard(options, q_idx, set())
            else:
                keyboard = build_single_select_keyboard(options, q_idx)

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
            try:
                kwargs: Dict[str, Any] = {
                    "chat_id": tg_ctx.chat_id,
                    "text": text,
                    "reply_markup": keyboard,
                    "parse_mode": "Markdown",
                }
                if tg_ctx.thread_id is not None:
                    kwargs["message_thread_id"] = tg_ctx.thread_id
                msg = await tg_ctx.bot.send_message(**kwargs)
                pq.message_id = msg.message_id
            except Exception:
                logger.exception("Failed to send question to Telegram")
                cancel_pending(tg_ctx.user_id, tg_ctx.chat_id)
                return {}

            try:
                print(f"=== HOOK: about to await future, question={q_text!r} ===")
                print(f"=== HOOK: pending keys={list(_pending.keys())} ===")
                answer = await future
                print(f"=== HOOK: future RESOLVED with answer={answer!r} ===")
            except asyncio.CancelledError:
                print(f"=== HOOK: future CANCELLED ===")
                return {}

            answers[q_text] = answer

        return {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "allow",
                "updatedInput": {**tool_input, "answers": answers},
            }
        }

    return hook


# ---------------------------------------------------------------------------
# Telegram callback handler for askq: buttons
# ---------------------------------------------------------------------------


async def askq_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle inline keyboard callbacks for interactive questions (askq:* pattern).

    Also catches CLI's built-in AskUserQuestion button callbacks (ask:*)
    since we can't hide them.
    """
    query = update.callback_query
    if query is None:
        return

    data = query.data or ""
    parts = data.split(":")

    # Handle our own buttons (askq:*) or CLI's built-in ones (ask:*)
    if parts[0] == "askq" and len(parts) == 3:
        _prefix, q_idx_str, action = parts
        q_idx = int(q_idx_str)
        user_id = query.from_user.id if query.from_user else 0
        chat_id = query.message.chat.id if query.message else 0
        pq = get_pending(user_id, chat_id)
        print(f"=== CALLBACK: get_pending, idx={q_idx}, label={pq.question_text if pq else 'N/A'}")

        if pq is None:
            await query.answer("Question expired.", show_alert=True)
            return

        # Single select: action is a digit
        if action.isdigit():
            idx = int(action)
            label = pq.options[idx].get("label", f"Option {idx}")
            print(f"=== CALLBACK: single select, idx={idx}, label={label!r}")
            print(f"=== CALLBACK: user_id={user_id}, chat_id={chat_id}")
            print(f"=== CALLBACK: pending keys BEFORE resolve={list(_pending.keys())} ===")
            try:
                resolve_pending(user_id, chat_id, label)
            except Exception as e:
                print(f"=== CALLBACK: resolve_pending EXCEPTION: {e}")
                import traceback
                traceback.print_exc()
            print(f"=== CALLBACK: pending keys AFTER resolve={list(_pending.keys())} ===")
            await query.answer()
            await query.edit_message_text(f"✓ {label}")
            return
        else:
            print(f"=== CALLBACK: non-digit action={action!r} ===")

        # Multi-select toggle: action starts with "t"
        if action.startswith("t") and action[1:].isdigit():
            idx = int(action[1:])
            if idx in pq.selected:
                pq.selected.discard(idx)
            else:
                pq.selected.add(idx)
#            print(f"=== CALLBACK: build_multi_select_keyboard ===")
            keyboard = build_multi_select_keyboard(pq.options, q_idx, pq.selected)
#            print(f"=== CALLBACK: keyboard ===")
            await query.answer()
#            print(f"=== CALLBACK: answer ===")
            await query.edit_message_reply_markup(reply_markup=keyboard)
#            print(f"=== CALLBACK: edit_message_reply_markup ===")
            return

        # Multi-select done
        if action == "done":
            labels = [
                pq.options[i].get("label", f"Option {i}")
                for i in sorted(pq.selected)
            ]
            answer = ", ".join(labels)
            resolve_pending(user_id, chat_id, answer)
            await query.answer()
            await query.edit_message_text(f"✓ {answer}")
            return

        # Other: free-text input requested
        if action == "other":
            pq.awaiting_other = True
            await query.answer()
            await query.edit_message_text("Type your answer:")
            return

    elif parts[0] == "ask":
        # CLI's built-in AskUserQuestion button.
        # Callback format: "ask:<full_option_label>"
        label = ":".join(parts[1:])
        print(f"=== CALLBACK: CLI button clicked, label={label!r}, all_parts={parts}")

        # Find any pending question
        for (uid, cid), pq in list(_pending.items()):
            print(f"=== CALLBACK: resolving for user={uid} chat={cid}, awaiting_other={pq.awaiting_other}")

            # Check if user clicked "Other" or similar free-text option
            is_other = label.lower() in ("other", "other…", "other...", "khác", "tùy chọn khác", "nhập khác")
            if is_other:
                print(f"=== CALLBACK: 'Other' clicked — setting awaiting_other")
                pq.awaiting_other = True
                await query.answer()
                await query.edit_message_text("Type your answer:")
                return

            print(f"=== CALLBACK: resolving with label={label!r}")
            resolve_pending(uid, cid, label)
            break

        await query.answer()
        await query.edit_message_text(f"✓ {label}")
        return

    # Catch-all for debugging
    print(f"=== CALLBACK: UNMATCHED callback data: {data!r}, parts={parts} ===")
    await query.answer("Not a question button.")


async def askq_other_text(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    """Handle free-text replies for the 'Other...' option.

    Raises ``ApplicationHandlerStop`` if the message was consumed (pending
    question resolved), which prevents further handler groups (e.g. the
    agentic_text handler at group 10) from processing this message.
    If no pending "Other" question exists, returns normally so the message
    falls through to the next handler group.
    """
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


async def askq_catch_all(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    """Catch typed text when there's a pending question (no "Other" clicked).

    Runs at group 1 (before askq_other_text at group 5 and agentic_text at
    group 10). If there's a pending question for this user, treat the typed
    text as the answer and stop further processing.
    """
    if update.message is None:
        return

    user_id = update.message.from_user.id if update.message.from_user else 0
    chat_id = update.message.chat.id

    pq = get_pending(user_id, chat_id)
    if pq is None:
        return

    # Don't steal the message if user already clicked "Other..." — let
    # askq_other_text handle it.
    if pq.awaiting_other:
        return

    answer = update.message.text or ""
    logger.info(
        "askq_catch_all: typed text used as answer",
        user_id=user_id,
        answer=answer[:100],
    )
    resolve_pending(user_id, chat_id, answer)
    raise ApplicationHandlerStop()
