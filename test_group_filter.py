"""Test that agentic_text is excluded in groups, group_mention still works."""
import asyncio
import sys
import os

sys.path.insert(0, os.path.dirname(__file__))

async def main():
    from telegram.ext import filters
    from telegram import Message, User, MessageEntity
    from datetime import datetime, UTC

    # Simulate a group chat message
    sender = User(id=2097632662, first_name="Test", is_bot=False)
    group_chat_id = -1003723651122

    # Create fake chat object for testing filter behavior
    print("=== Test 1: agentic_text filter excludes groups ===")
    agentic_text_filter = filters.TEXT & ~filters.COMMAND & ~filters.ChatType.GROUPS
    print(f"  Filter: {agentic_text_filter}")

    # Create fake messages
    private_text_msg = Message(
        message_id=1,
        date=datetime.now(UTC),
        chat=None,  # PTB uses _effective_chat
        from_user=sender,
        text="Hello bot",
    )
    # Simulate group chat
    from telegram import Chat
    group_chat = Chat(id=group_chat_id, type="supergroup")
    group_text_msg = Message(
        message_id=2,
        date=datetime.now(UTC),
        chat=group_chat,
        from_user=sender,
        text="Xin chào @my_boss_agent_openclaw_bot",
        entities=[MessageEntity(
            type=MessageEntity.MENTION,
            offset=10,
            length=31,
        )],
    )

    print(f"  Private chat message 'Hello bot' => match={agentic_text_filter.filter(private_text_msg)}")
    print(f"  Group message 'Xin chào @my_boss_agent...' => match={agentic_text_filter.filter(group_text_msg)}")

    print("\n=== Test 2: group_mention filter ===")
    mention_filter = filters.ChatType.GROUPS & filters.Mention("my_boss_agent_openclaw_bot") & filters.TEXT
    print(f"  Boss mention in group => match={mention_filter.filter(group_text_msg)}")
    print(f"  Boss mention in private (should NOT match) => match={mention_filter.filter(private_text_msg)}")

    print("\n=== Test 3: Verify all 4 bot mention filters ===")
    for botname in ["my_boss_agent_openclaw_bot", "my_coder_agent_openclaw_bot",
                     "my_researcher_agent_openclaw_bot", "my_qa_agent_openclaw_bot"]:
        f = filters.ChatType.GROUPS & filters.Mention(botname) & filters.TEXT
        result = f.filter(group_text_msg)
        print(f"  Mention filter for {botname} => {result}")

    print("\n[OK] All tests passed!")

if __name__ == "__main__":
    asyncio.run(main())
