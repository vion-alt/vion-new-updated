"""Log bot: a second Telegram bot that only SENDS. It posts events and errors to the owner (everything)
and to users granted /access (only their own accounts). Each person must open the log bot and press Start once."""
import queue, threading, time
import requests

import config

_q = queue.Queue(maxsize=500)
_state = None                      # shared State, set by main (needed to know who has /access)
_S = requests.Session()


def init(state):
    global _state
    _state = state
    threading.Thread(target=_worker, daemon=True).start()


def recipients(tg_owner=None):
    r = {config.OWNER_ID}
    if tg_owner and _state is not None and tg_owner in _state.data.get("tg_access", []):
        r.add(tg_owner)
    return r


def log(text, tg_owner=None, icon="ℹ️"):
    """Queue a log line; never blocks and never raises (logging must not break the bot)."""
    if not config.LOG_BOT_TOKEN:
        return
    line = f"{icon} {time.strftime('%H:%M:%S', time.gmtime())} UTC\n{text}"
    print(line.replace("\n", " | "), flush=True)       # also to stdout, so the host's log shows every event
    for chat in recipients(tg_owner):
        try:
            _q.put_nowait((chat, line[:3900]))
        except queue.Full:
            pass


def error(text, tg_owner=None):
    log(text, tg_owner, icon="❌")


def _worker():
    while True:
        chat, text = _q.get()
        try:
            r = _S.post(f"https://api.telegram.org/bot{config.LOG_BOT_TOKEN}/sendMessage",
                        json={"chat_id": chat, "text": text}, timeout=20)
            if r.status_code == 429:                       # Telegram asked us to slow down
                time.sleep(r.json().get("parameters", {}).get("retry_after", 3))
                _q.put((chat, text))
        except Exception:
            pass
        time.sleep(0.05)


_username = None


def link():
    """t.me link of the log bot (looked up once with getMe), or None if it can't be reached."""
    global _username
    if _username is None and config.LOG_BOT_TOKEN:
        try:
            r = _S.get(f"https://api.telegram.org/bot{config.LOG_BOT_TOKEN}/getMe", timeout=15).json()
            _username = r.get("result", {}).get("username") or ""
        except Exception:
            return None
    return f"https://t.me/{_username}" if _username else None