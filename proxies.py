"""Optional proxy pool.

If proxies.txt exists next to main.py (one proxy URL per line, # for comments) each hosted account is
given its own line, round-robin, and keeps it in creds.json. Both surfaces use it. Without the file
every account runs straight from the host IP, which is fine for a handful of accounts."""
import threading
import time

import config

_LOCK = threading.Lock()
_lines = None
_next = 0
_failed = {}                 # proxy -> time it was marked failed
COOLDOWN = 300              # seconds a failed proxy is skipped


def _load():
    global _lines
    if _lines is None:
        try:
            with open(config.PROXY_FILE) as f:
                _lines = [x.strip() for x in f if x.strip() and not x.strip().startswith("#")]
        except Exception:
            _lines = []
    return _lines


def count():
    return len(_load())


def mark_failed(proxy):
    """Call when a proxy times out or answers 403/429; it is skipped for COOLDOWN seconds."""
    if proxy:
        with _LOCK:
            _failed[proxy] = time.time()


def is_failed(proxy):
    t = _failed.get(proxy)
    return t is not None and time.time() - t < COOLDOWN


def pick():
    """Next healthy proxy in the list (failed ones are skipped for the cooldown), or None when there is no list.
    If every proxy is cooling down, the next one is used anyway."""
    global _next
    lines = _load()
    if not lines:
        return None
    with _LOCK:
        for _ in range(len(lines)):
            p = lines[_next % len(lines)]
            _next += 1
            if not is_failed(p):
                return p
        p = lines[_next % len(lines)]
        _next += 1
    return p
