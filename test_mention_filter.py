"""Test that each bot has its own unique Mention filter."""
import asyncio
import sys
import os

sys.path.insert(0, os.path.dirname(__file__))

async def main():
    from src.config.loader import load_all_bot_configs
    from pathlib import Path
    from telegram.ext import MessageHandler
    from telegram import filters

    global_settings, bot_settings = load_all_bot_configs(
        Path('config/multi-bot.yaml')
    )

    for settings in bot_settings:
        # Simulate the exact filter used in register_handlers
        mention_filter = filters.Mention(settings.telegram_bot_username)
        print(f"Bot: {settings.telegram_bot_username}")
        print(f"  Filter: {mention_filter}")

        # Check what Mention filter actually matches
        # filters.Mention creates a filter that checks if the bot was mentioned
        # in the message entities (MessageEntity.MENTION or MessageEntity.TEXT_MENTION)
        # Let's check how it works
        print()

if __name__ == "__main__":
    asyncio.run(main())
