"""One Instagram client that uses both libraries.

instagrapi (synchronous, fast on the hot path) handles sending: messages, reactions, deletes, renames, inbox reads
and raw private requests. aiograpi (async, newer endpoints) handles everything else: login checks, user lookups,
following, signup and so on. Both are given the same session, so they act as the same logged-in device.

The engine is thread based, so aiograpi coroutines run on one background event loop and the calling thread waits
for the result. Errors raised by instagrapi are re-raised as the matching aiograpi exception, so the rest of the
code only ever has to catch one family of exceptions.
"""
import asyncio, copy, inspect, threading

import aiograpi
import aiograpi.exceptions as _aexc
import instagrapi
import instagrapi.exceptions as _iexc

# what instagrapi does (fast path)
FAST = {"private_request", "direct_send", "direct_send_reaction", "direct_message_delete",
        "direct_thread_update_title", "direct_threads", "direct_thread"}

_loop = None
_lock = threading.Lock()


async def _no_delay(*_a, **_k):
    """aiograpi sleeps 0.75-3.75 s before a request sent within 1 s of the previous one. The bot paces itself."""
    return None


def _get_loop():
    global _loop
    with _lock:
        if _loop is None:
            _loop = asyncio.new_event_loop()
            threading.Thread(target=_loop.run_forever, name="aiograpi-loop", daemon=True).start()
        return _loop


def run(coro):
    """Run a coroutine on the aiograpi loop and wait for its result (re-raising its exception)."""
    return asyncio.run_coroutine_threadsafe(coro, _get_loop()).result()


def _translate(e):
    """instagrapi exception -> the aiograpi exception with the same name (same message and response)."""
    if type(e).__module__.startswith("instagrapi"):
        cls = getattr(_aexc, type(e).__name__, None)
        if cls is not None and not isinstance(e, cls):
            try:
                new = cls(*e.args)
            except Exception:
                new = cls(str(e))
            for k, v in vars(e).items():
                try:
                    setattr(new, k, v)
                except Exception:
                    pass
            return new
    return e


class Client:
    def __init__(self, *args, **kwargs):
        a = aiograpi.Client(*args, **kwargs)
        a.small_delay = _no_delay
        a.very_small_delay = _no_delay
        s = instagrapi.Client(*args, **kwargs)
        object.__setattr__(self, "_c", a)      # aiograpi
        object.__setattr__(self, "_s", s)      # instagrapi

    # ---- routing
    def __getattr__(self, name):
        if name in FAST:
            fn = getattr(self._s, name)

            def call(*a, **k):
                try:
                    return fn(*a, **k)
                except Exception as e:
                    t = _translate(e)
                    if t is e:
                        raise
                    raise t from e
            return call
        attr = getattr(self._c, name)
        if inspect.iscoroutinefunction(attr):
            return lambda *a, **k: run(attr(*a, **k))
        return attr

    def __setattr__(self, name, value):
        setattr(self._c, name, value)
        try:
            setattr(self._s, name, value)
        except Exception:
            pass

    # ---- keeping both libraries on the same session
    def load_settings(self, path):
        self._c.load_settings(path)
        self._s.load_settings(path)

    def init(self):
        self._s.settings = copy.deepcopy(self._c.settings)
        self._c.init()
        self._s.init()

    def prime(self):
        """After the sessionid/authorization is set: give both libraries the same cookies and headers."""
        pk = str(self._c.user_id)
        self._c.private.set_cookies({"ds_user_id": pk})
        self._c.private.headers.update(self._c.base_headers)
        self._c.private.headers.update({"Authorization": self._c.authorization})
        self._s.authorization_data = dict(self._c.authorization_data)
        self._s.private.cookies.set("ds_user_id", pk)
        self._s.private.headers.update(self._s.base_headers)
        self._s.private.headers.update({"Authorization": self._s.authorization})
