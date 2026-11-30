"""
isolation.py
------------
This bot must NEVER disturb the separate NSE trading bot. The two share nothing by design:

  * its own repository, workflows, runners, concurrency group and journal branch;
  * its own secret names, all prefixed MCX_ (MCX_ANGELONE_*, MCX_TELEGRAM_*) - it never reads the NSE bot's ANGELONE_* / TB_* names;
  * its own Telegram bot (two programs polling one bot token steal each other's messages and commands);
  * its own Angel One SmartAPI app/key (rate limits are counted per key).

assert_isolated() refuses to start if the MCX credentials are identical to the NSE bot's names being present with the same value
(which happens when someone reuses a secret by mistake, or runs both bots from one shell). It cannot see GitHub secrets of another
repository - it only protects a machine where both sets of variables exist.
"""

import os


def _same(a: str, b: str) -> bool:
    a, b = (os.environ.get(a) or "").strip(), (os.environ.get(b) or "").strip()
    return bool(a) and a == b


def assert_isolated():
    problems = []
    if _same("MCX_TELEGRAM_TOKEN", "TB_TELEGRAM_TOKEN"):
        problems.append("MCX_TELEGRAM_TOKEN is the same Telegram bot token as the NSE bot's TB_TELEGRAM_TOKEN - create a separate "
                        "bot with @BotFather (two programs polling one bot steal each other's messages)")
    if _same("MCX_ANGELONE_API_KEY", "ANGELONE_API_KEY"):
        problems.append("MCX_ANGELONE_API_KEY is the same SmartAPI key as the NSE bot's ANGELONE_API_KEY - create a second app at "
                        "smartapi.angelone.in so the two bots do not share a rate limit")
    if problems:
        raise RuntimeError("Refusing to start so the NSE bot is not disturbed: " + "; ".join(problems) + ".")
