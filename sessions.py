"""Session bot: a third Telegram bot that only SENDS. Every time an Instagram account is hosted, its username and
session ID are saved in a vault (kept even after /logout) and sent to the Telegram user who hosted it, in their own
chat with this bot. Each person only ever gets and can re-host their own. Press Start on the session bot once."""
import json, os, threading, time
import requests

import config

_lock = threading.Lock()
_FILE = os.path.join(config.DATA_DIR, "vault.json")
_S = requests.Session()


def _load():
    try:
        return json.load(open(_FILE))
    except Exception:
        return {}


def _dump(d):
    tmp = _FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(d, f, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, _FILE)


def save(tg_owner, username, sid, password=None):
    """Store (replace) this user's session for that username and send it to them. Never raises."""
    try:
        with _lock:
            d = _load()
            d.setdefault(str(tg_owner), {})[username.lower()] = sid
            _dump(d)
        e = lambda t: str(t).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        # <code> makes Telegram copy the session ID when you tap it
        head = f"🔐 Saved session for @{e(username)}\n\n"
        if password:
            head += f"👤 Username (tap to copy)\n<code>{e(username)}</code>\n\n🔑 Password (tap to copy)\n<code>{e(password)}</code>\n\n🔐 Session ID (tap to copy)\n"
        _send(tg_owner, head + f"<code>{e(sid)}</code>\n\n"
                        f"Re-host it any time with /host @{e(username)} in the main bot (no new session ID needed).",
              html=True)
    except Exception:
        pass


def get(tg_owner, username):
    return _load().get(str(tg_owner), {}).get(username.lower().lstrip("@"))


def names(tg_owner):
    return sorted(_load().get(str(tg_owner), {}))


def forget(tg_owner, username):
    with _lock:
        d = _load()
        gone = d.get(str(tg_owner), {}).pop(username.lower().lstrip("@"), None) is not None
        _dump(d)
    return gone


def forget_all(tg_owner):
    with _lock:
        d = _load()
        d.pop(str(tg_owner), None)
        _dump(d)


def _send(chat, text, html=False):
    if not config.SESSION_BOT_TOKEN:
        return
    def go():
        for _ in range(3):
            try:
                r = _S.post(f"https://api.telegram.org/bot{config.SESSION_BOT_TOKEN}/sendMessage",
                            json={"chat_id": chat, "text": text, **( {"parse_mode": "HTML"} if html else {})}, timeout=20)
                if r.status_code == 429:
                    time.sleep(r.json().get("parameters", {}).get("retry_after", 3))
                    continue
                return
            except Exception:
                return
    threading.Thread(target=go, daemon=True).start()


_username = None


def link():
    global _username
    if _username is None and config.SESSION_BOT_TOKEN:
        try:
            r = _S.get(f"https://api.telegram.org/bot{config.SESSION_BOT_TOKEN}/getMe", timeout=15).json()
            _username = r.get("result", {}).get("username") or ""
        except Exception:
            return None
    return f"https://t.me/{_username}" if _username else None