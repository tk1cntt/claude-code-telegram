"""Test mention filter matching behavior."""
import asyncio
import sys
import os

sys.path.insert(0, os.path.dirname(__file__))

async def main():
    from telegram.ext import filters
    from telegram import Message, User, MessageEntity
    from datetime import datetime, UTC

    botnames = [
        "my_boss_agent_openclaw_bot",
        "my_coder_agent_openclaw_bot",
        "my_researcher_agent_openclaw_bot",
        "my_qa_agent_openclaw_bot",
    ]

    # Simulate: user sends "Xin chào @my_boss_agent_openclaw_bot" in a group
    text = "Xin chào @my_boss_agent_openclaw_bot"

    # Create message entities like Telegram would send
    mention_start = text.index("@")  # position of @
    mention_len = len("@my_boss_agent_openclaw_bot")
    entities = [
        MessageEntity(
            type=MessageEntity.MENTION,
            offset=mention_start,
            length=mention_len,
        )
    ]

    # Create a fake message object
    sender = User(id=2097632662, first_name="Test", is_bot=False)
    bot_user = User(id=1, first_name="Bot", is_bot=True)

    fake_msg = Message(
        message_id=1,
        date=datetime.now(UTC),
        chat=None,  # Not needed for entity parsing
        from_user=sender,
        text=text,
        entities=entities,
    )

    # Manually set _bot for parse_entities (needed for entity parsing)
    # Actually, parse_entities needs a _bot or it won't work with TEXT_MENTION
    # But for MENTION entities, it just returns the text at the entity offset

    print(f"Message text: {text}")
    print(f"Entities: {entities}")
    print()

    for botname in botnames:
        mention_filter = filters.Mention(botname)
        result = mention_filter.filter(fake_msg)
        status = "MATCH" if result else "SKIP"
        print(f"  Filter for @{botname} => {status}")

if __name__ == "__main__":
    asyncio.run(main())
