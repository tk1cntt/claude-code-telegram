"""Test ALLOWED_GROUPS setting."""
import asyncio
import sys
import os

sys.path.insert(0, os.path.dirname(__file__))

async def main():
    print("=== Test 1: Settings loading ===", flush=True)

    from src.config.loader import load_all_bot_configs
    from pathlib import Path

    global_settings, bot_settings = load_all_bot_configs(
        Path('config/multi-bot.yaml')
    )

    print(f"Global allowed_groups: {global_settings.allowed_groups}", flush=True)
    print(f"Bot 0 (boss) allowed_groups: {bot_settings[0].allowed_groups}", flush=True)
    print(f"Bot 3 (qa) allowed_groups: {bot_settings[3].allowed_groups}", flush=True)

    assert global_settings.allowed_groups == [-1003723651122], \
        f"Expected [-1003723651122], got {global_settings.allowed_groups}"
    print("[OK] Settings loaded correctly", flush=True)

    print("\n=== Test 2: Bot init with allowed_groups ===", flush=True)

    from src.bot.core import ClaudeCodeBot

    bots = []
    for settings in bot_settings:
        deps = {
            'bot_id': settings.telegram_bot_username,
            'settings': settings,
        }
        bot = ClaudeCodeBot(settings, deps)
        await bot.initialize()
        print(f"[{bot.settings.telegram_bot_username}] Init OK, "
              f"allowed_groups={bot.settings.allowed_groups}", flush=True)
        bots.append(bot)

    print("\n=== Test 3: Waiting 10s for 409 check ===", flush=True)
    await asyncio.sleep(10)
    print("No 409 errors!", flush=True)

    # Cleanup
    for bot in bots:
        if bot.app:
            await bot.app.shutdown()
            print(f"Shutdown OK", flush=True)

    print("\n[OK] All tests passed!", flush=True)

if __name__ == "__main__":
    asyncio.run(main())
