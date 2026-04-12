"""Debug mention filter registration."""
import asyncio
import sys
import os

sys.path.insert(0, os.path.dirname(__file__))

async def main():
    from src.config.loader import load_all_bot_configs
    from pathlib import Path
    from telegram.ext import filters

    global_settings, bot_settings = load_all_bot_configs(
        Path('config/multi-bot.yaml')
    )

    for settings in bot_settings:
        # Create the exact filter each bot registers
        mention_filter = filters.Mention(settings.telegram_bot_username)
        print(f"Bot: {settings.telegram_bot_username}")
        print(f"  Filter object: {mention_filter}")
        print(f"  Filter name: {mention_filter.name}")
        # Access internal mentions
        if hasattr(mention_filter, '_mentions'):
            print(f"  _mentions: {mention_filter._mentions}")
        print()

if __name__ == "__main__":
    asyncio.run(main())
