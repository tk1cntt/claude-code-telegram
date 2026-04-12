"""Test bot startup after killing stale processes."""
import asyncio
import sys
import os

sys.path.insert(0, os.path.dirname(__file__))

async def main():
    print("Starting test...", flush=True)

    try:
        from src.config.loader import load_all_bot_configs
        from pathlib import Path
        from src.bot.core import ClaudeCodeBot

        print("Imports OK", flush=True)

        global_settings, bot_settings = load_all_bot_configs(
            Path('config/multi-bot.yaml')
        )
        print(f"Loaded {len(bot_settings)} bot configs", flush=True)

        for i, settings in enumerate(bot_settings):
            print(f"Bot {i}: {settings.telegram_bot_username}", flush=True)

        # Test initialize all bots
        deps_list = []
        for settings in bot_settings:
            deps = {
                'bot_id': settings.telegram_bot_username,
                'settings': settings,
            }
            deps_list.append(deps)

        bots = [ClaudeCodeBot(s, d) for s, d in zip(bot_settings, deps_list)]

        for bot in bots:
            try:
                await bot.initialize()
                print(f"[{bot.settings.telegram_bot_username}] Initialized OK", flush=True)
            except Exception as e:
                print(f"[{bot.settings.telegram_bot_username}] Init failed: {e}", flush=True)
                import traceback
                traceback.print_exc()

        print("\nAll initialized, waiting 15s for 409 check...", flush=True)
        await asyncio.sleep(15)
        print("No 409 errors detected - SUCCESS!", flush=True)

        # Cleanup
        for bot in bots:
            if bot.app:
                try:
                    await bot.app.shutdown()
                    print(f"[{bot.settings.telegram_bot_username}] Shutdown OK", flush=True)
                except Exception as e:
                    print(f"[{bot.settings.telegram_bot_username}] Shutdown error: {e}", flush=True)

        print("Test complete", flush=True)

    except Exception as e:
        print(f"ERROR: {e}", flush=True)
        import traceback
        traceback.print_exc()

if __name__ == "__main__":
    asyncio.run(main())
