"""
send_message.py
---------------
Sends ONE text message (from the MSG environment variable) to the commodity bot's Telegram chat (MCX_TELEGRAM_* secrets). Used by the 'Send a message'
workflow, for example to move a message into the chat by hand. It never logs in to Angel One and never touches the NSE repo.
"""
import os
import sys

import isolation
from telegram_notifier import send_telegram_message

if __name__ == "__main__":
    isolation.refuse_during_nse_hours("this message")
    text = os.environ.get("MSG", "").strip()
    if not text:
        print("no text given")
        sys.exit(1)
    ok = send_telegram_message(text)
    print("sent" if ok else "NOT sent - check the MCX_TELEGRAM_TOKEN / MCX_TELEGRAM_CHAT_ID secrets")
    sys.exit(0 if ok else 1)
