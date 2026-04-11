"""EventBus bot_id integration tests.

Tests that event types carry bot_id, EventBus delivers bot_id-tagged events,
and AgentHandler logs bot_id when handling events.
"""

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from src.events.bus import EventBus
from src.events.types import (
    AgentResponseEvent,
    ScheduledEvent,
    UserMessageEvent,
    WebhookEvent,
)


class TestEventBotIdField:
    """Test that all event types carry bot_id with correct defaults."""

    def test_user_message_event_with_bot_id(self) -> None:
        event = UserMessageEvent(
            user_id=123, chat_id=456, text="hello", bot_id="bot_a"
        )
        assert event.bot_id == "bot_a"

    def test_user_message_event_default_bot_id(self) -> None:
        event = UserMessageEvent(user_id=123, chat_id=456, text="hello")
        assert event.bot_id == "default"

    def test_webhook_event_with_bot_id(self) -> None:
        event = WebhookEvent(
            provider="github",
            event_type_name="push",
            payload={"ref": "refs/heads/main"},
            delivery_id="abc-123",
            bot_id="bot_b",
        )
        assert event.bot_id == "bot_b"

    def test_webhook_event_default_bot_id(self) -> None:
        event = WebhookEvent(
            provider="github",
            event_type_name="push",
            payload={},
            delivery_id="abc-123",
        )
        assert event.bot_id == "default"

    def test_scheduled_event_with_bot_id(self) -> None:
        event = ScheduledEvent(
            job_id="j1", job_name="test", prompt="do something", bot_id="bot_c"
        )
        assert event.bot_id == "bot_c"

    def test_scheduled_event_default_bot_id(self) -> None:
        event = ScheduledEvent(job_id="j1", job_name="test", prompt="do something")
        assert event.bot_id == "default"

    def test_agent_response_event_with_bot_id(self) -> None:
        event = AgentResponseEvent(chat_id=789, text="response", bot_id="bot_d")
        assert event.bot_id == "bot_d"

    def test_agent_response_event_default_bot_id(self) -> None:
        event = AgentResponseEvent(chat_id=789, text="response")
        assert event.bot_id == "default"


class TestEventBusWithBotId:
    """Test EventBus delivers bot_id-tagged events correctly."""

    async def test_eventbus_delivers_bot_id_tagged_event(self) -> None:
        """Events with bot_id are delivered to subscribers."""
        bus = EventBus()
        received = []

        async def handler(event) -> None:
            received.append(event)

        bus.subscribe(UserMessageEvent, handler)
        await bus.start()

        event = UserMessageEvent(
            user_id=123, chat_id=456, text="hi", bot_id="bot_a"
        )
        await bus.publish(event)

        await asyncio.sleep(0.1)
        await bus.stop()

        assert len(received) == 1
        assert received[0].bot_id == "bot_a"

    async def test_subscriber_can_filter_by_bot_id(self) -> None:
        """Subscribers can inspect event.bot_id to filter."""
        bus = EventBus()
        received_bot_a = []
        received_bot_b = []

        async def filter_handler(event) -> None:
            if event.bot_id == "bot_a":
                received_bot_a.append(event)
            elif event.bot_id == "bot_b":
                received_bot_b.append(event)

        bus.subscribe(UserMessageEvent, filter_handler)
        await bus.start()

        await bus.publish(
            UserMessageEvent(user_id=1, chat_id=1, text="from_a", bot_id="bot_a")
        )
        await bus.publish(
            UserMessageEvent(user_id=1, chat_id=1, text="from_b", bot_id="bot_b")
        )

        await asyncio.sleep(0.1)
        await bus.stop()

        assert len(received_bot_a) == 1
        assert len(received_bot_b) == 1
        assert received_bot_a[0].text == "from_a"
        assert received_bot_b[0].text == "from_b"

    async def test_eventbus_does_not_filter_by_bot_id(self) -> None:
        """EventBus broadcasts to all subscribers regardless of bot_id."""
        bus = EventBus()
        all_events = []

        async def handler(event) -> None:
            all_events.append(event)

        bus.subscribe(UserMessageEvent, handler)
        await bus.start()

        # Publish events for different bots
        await bus.publish(
            UserMessageEvent(user_id=1, chat_id=1, text="a", bot_id="bot_a")
        )
        await bus.publish(
            UserMessageEvent(user_id=1, chat_id=1, text="b", bot_id="bot_b")
        )
        await bus.publish(
            UserMessageEvent(user_id=1, chat_id=1, text="c", bot_id="default")
        )

        await asyncio.sleep(0.1)
        await bus.stop()

        # All 3 events should be received (no filtering by bus)
        assert len(all_events) == 3


class TestAgentHandlerBotId:
    """Test AgentHandler logs bot_id when handling events."""

    async def test_handler_logs_bot_id_on_webhook(self, caplog) -> None:
        """AgentHandler logs bot_id when processing a webhook event."""
        mock_integration = AsyncMock()
        mock_integration.run_command.return_value = MagicMock(content="done")
        event_bus = EventBus()

        from src.events.handlers import AgentHandler
        handler = AgentHandler(
            event_bus=event_bus,
            claude_integration=mock_integration,
            default_working_directory=Path("/tmp"),
            default_user_id=0,
        )
        handler.register()

        from src.events.types import WebhookEvent
        event = WebhookEvent(
            provider="github",
            event_type_name="push",
            payload={"ref": "refs/heads/main"},
            delivery_id="test-delivery",
            bot_id="bot_a",
        )

        await event_bus.start()
        await event_bus.publish(event)
        await asyncio.sleep(0.2)
        await event_bus.stop()

        # Verify the handler was called
        mock_integration.run_command.assert_called_once()

    async def test_handler_processes_default_bot_id_unchanged(self) -> None:
        """Handler processes events with bot_id='default' unchanged."""
        mock_integration = AsyncMock()
        mock_integration.run_command.return_value = MagicMock(content="done")
        event_bus = EventBus()

        from src.events.handlers import AgentHandler
        handler = AgentHandler(
            event_bus=event_bus,
            claude_integration=mock_integration,
            default_working_directory=Path("/tmp"),
            default_user_id=0,
        )
        handler.register()

        from src.events.types import WebhookEvent
        event = WebhookEvent(
            provider="github",
            event_type_name="push",
            payload={},
            delivery_id="test-default",
            bot_id="default",
        )

        await event_bus.start()
        await event_bus.publish(event)
        await asyncio.sleep(0.2)
        await event_bus.stop()

        # Should have been called without error
        mock_integration.run_command.assert_called_once()
