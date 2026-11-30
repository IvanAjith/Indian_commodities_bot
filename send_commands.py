"""
send_commands.py
----------------
Sends the commodity bot's command list to your Telegram chat as ONE message you can pin (long-press the message -> Pin). Run it from
GitHub: Actions -> "Send commands message" -> Run workflow. It uses this repo's MCX_TELEGRAM_* secrets, so nothing secret is needed on
your PC, and it never touches the NSE repo or logs in to Angel One.

    python send_commands.py          # needs MCX_TELEGRAM_TOKEN and MCX_TELEGRAM_CHAT_ID in the environment
"""

import sys

import isolation
from telegram_notifier import commands_help_text, send_telegram_message

if __name__ == "__main__":
    isolation.refuse_during_nse_hours("this message")
    ok = send_telegram_message(commands_help_text())
    print("sent" if ok else "NOT sent - check the MCX_TELEGRAM_TOKEN / MCX_TELEGRAM_CHAT_ID secrets")
    sys.exit(0 if ok else 1)
