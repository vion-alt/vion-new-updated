"""Instagram web surface client.

Instagram keeps a separate action budget per surface and per app id. A 1404006 DM block on the
Android surface (i.instagram.com, app id 1217981644879628) normally leaves the web surface
(www.instagram.com, app id 936619743392459) working, and the same sessionid authenticates both.
The engine swaps to this transport on a block so the account keeps working instead of sleeping.

Method names and signatures mirror the aiograpi calls the engine already makes, so the caller
does not care which surface it is on."""
import json, random, string
from types import SimpleNamespace

import requests
from aiograpi.exceptions import (ClientForbiddenError, ClientThrottledError, FeedbackRequired,
                                   LoginRequired, PleaseWaitFewMinutes, RateLimitError)
from aiograpi.extractors import extract_direct_thread as _extract_direct_thread

# The library drops each message's "action_log" (the "X changed the group photo" text), so keep it here,
# keyed by message id, before the library parses the thread. Used by !nopfp.
ACTION_DESC = {}


def extract_direct_thread(data):
    try:
        for it in data.get("items", []):
            al = it.get("action_log")
            if al:
                ACTION_DESC[str(it.get("item_id"))] = (al.get("description") if isinstance(al, dict) else str(al)) or ""
        while len(ACTION_DESC) > 3000:
            ACTION_DESC.pop(next(iter(ACTION_DESC)))
    except Exception:
        pass
    return _extract_direct_thread(data)

import config

BLOCK = (ClientForbiddenError, FeedbackRequired, RateLimitError, PleaseWaitFewMinutes, ClientThrottledError)


class WebClient:
    KIND = "web"
    BASE = "https://www.instagram.com/api/v1/"

    def __init__(self, sessionid, user_id, app_id=None, proxy=None):
        self.sid = sessionid
        self.user_id = str(user_id)
        self.csrf = "".join(random.choice(string.ascii_letters + string.digits) for _ in range(32))
        self.s = requests.Session()
        if proxy:
            self.s.proxies = {"http": proxy, "https": proxy}
        self.s.cookies.set("sessionid", sessionid, domain=".instagram.com")
        self.s.cookies.set("ds_user_id", self.user_id, domain=".instagram.com")
        self.s.cookies.set("csrftoken", self.csrf, domain=".instagram.com")
        self.s.headers.update({
            "User-Agent": config.WEB_UA,
            "X-IG-App-ID": app_id or config.WEB_APP_ID,
            "X-CSRFToken": self.csrf,
            "X-Requested-With": "XMLHttpRequest",
            "Origin": "https://www.instagram.com",
            "Referer": "https://www.instagram.com/direct/inbox/",
            "Accept": "*/*",
            "Accept-Language": "en-US,en;q=0.9",
        })

    # ---------------------------------------------------------- transport
    def private_request(self, endpoint, data=None, params=None, with_signature=False, headers=None, **kw):
        url = self.BASE + endpoint.lstrip("/")
        try:
            if data is None:
                r = self.s.get(url, params=params or {}, headers=headers, timeout=30)
            else:
                body = dict(data)
                body.setdefault("_csrftoken", self.csrf)
                r = self.s.post(url, data=body, params=params or {}, headers=headers, timeout=30)
        except requests.RequestException as e:
            raise ClientForbiddenError(f"web request failed: {e}")
        return self._handle(r)

    @staticmethod
    def _handle(r):
        if r.status_code == 429:
            raise RateLimitError("web surface rate limited")
        try:
            j = r.json()
        except ValueError:
            if r.status_code >= 400:
                raise ClientForbiddenError(f"web http {r.status_code}")
            return {}
        msg = str(j.get("message", "")).lower()
        if msg == "login_required" or j.get("require_login"):
            raise LoginRequired("the session is no longer valid")
        if j.get("spam") or msg in ("feedback_required", "throttled") or "wait a few minutes" in msg:
            raise FeedbackRequired(str(j.get("message") or j.get("feedback_title") or "blocked"))
        if r.status_code == 403:
            raise ClientForbiddenError(str(j.get("message") or "web http 403"))
        return j

    # ---------------------------------------------------------- direct
    def inbox(self, limit=4, msgs=5):
        j = self.private_request("direct_v2/inbox/", params={
            "visual_message_return_type": "unseen", "thread_message_limit": msgs,
            "persistentBadging": "true", "limit": limit, "is_prefetching": "false",
            "fetch_reason": "initial_snapshot", "include_old_mrs": "false",
            "no_pending_badge": "true", "push_disabled": "true"})
        return [extract_direct_thread(t) for t in j.get("inbox", {}).get("threads", [])]

    def direct_thread(self, thread_id, amount=20):
        j = self.private_request(f"direct_v2/threads/{thread_id}/", params={
            "visual_message_return_type": "unseen", "thread_message_limit": amount,
            "persistentBadging": "true", "limit": 20, "is_prefetching": "false",
            "fetch_reason": "initial_snapshot", "include_old_mrs": "false",
            "no_pending_badge": "true", "push_disabled": "true"})
        return extract_direct_thread(j.get("thread", {}))

    def direct_messages(self, thread_id, amount=40):
        return self.direct_thread(thread_id, amount).messages

    def direct_send(self, text, thread_ids, reply_to_message=None):
        data = {"text": text, "thread_ids": json.dumps([str(t) for t in thread_ids]),
                "_uuid": self.user_id}
        if reply_to_message is not None:
            rid = getattr(reply_to_message, "id", reply_to_message)
            data["reply_to_message_id"] = str(rid)
            cc = getattr(reply_to_message, "client_context", None)
            if cc:
                data["client_context"] = cc
        j = self.private_request("direct_v2/threads/broadcast/text/", data=data)
        payload = j.get("payload") or {}
        return SimpleNamespace(id=payload.get("item_id"), timestamp=payload.get("timestamp"))

    def direct_send_reaction(self, thread_id, message_id, emoji):
        return self.private_request("direct_v2/threads/broadcast/reaction/", data={
            "action": "send_item", "thread_id": str(thread_id), "reaction_type": "like",
            "reaction_emoji": emoji, "item_id": str(message_id), "_uuid": self.user_id})

    def direct_message_delete(self, thread_id, message_id):
        return self.private_request("direct_v2/threads/broadcast/delete_item/", data={
            "action": "send_item", "thread_id": str(thread_id), "item_id": str(message_id),
            "_uuid": self.user_id})

    def direct_thread_update_title(self, thread_id, title):
        return self.private_request(f"direct_v2/threads/{thread_id}/update_title/", data={
            "use_unified_inbox": "true", "thread_title": title, "_uuid": self.user_id})

    def direct_thread_update_image(self, thread_id, upload_id):
        return self.private_request(f"direct_v2/threads/{thread_id}/update_thread_image/", data={
            "upload_id": str(upload_id), "_uuid": self.user_id})

    # ---------------------------------------------------------- users
    def user_id_from_username(self, username):
        j = self.private_request(f"users/web_profile_info/?username={username.lstrip('@')}")
        return str(j["data"]["user"]["id"])

    def user_follow(self, pk):
        j = self.private_request(f"friendships/create/{pk}/", data={"_uuid": self.user_id})
        return j.get("status") == "ok"

    def ping(self):
        import time
        t = time.perf_counter()
        # get_presence is not served on the web surface; a 1-thread inbox request is, and it is what polling uses
        self.private_request("direct_v2/inbox/", params={
            "visual_message_return_type": "unseen", "thread_message_limit": 1, "persistentBadging": "true",
            "limit": 1, "is_prefetching": "false", "fetch_reason": "initial_snapshot",
            "include_old_mrs": "false", "no_pending_badge": "true", "push_disabled": "true"})
        return round((time.perf_counter() - t) * 1000)


class IosClient(WebClient):
    """Third surface: the same endpoints as the web client, but identifying as the Instagram iPhone app.
    Instagram meters each app identity separately, so it can still work when the Android app and the web
    are both blocked. It is a best-effort fallback and could not be tested against a blocked account."""
    BASE = "https://i.instagram.com/api/v1/"
    KIND = "ios"

    def __init__(self, sessionid, user_id, proxy=None):
        super().__init__(sessionid, user_id, app_id=config.IOS_APP_ID, proxy=proxy)
        for h in ("Origin", "Referer", "X-Requested-With"):
            self.s.headers.pop(h, None)
        self.s.headers.update({"User-Agent": config.IOS_UA, "X-IG-App-ID": config.IOS_APP_ID,
                               "Accept-Language": "en-US", "X-IG-Connection-Type": "WiFi"})
