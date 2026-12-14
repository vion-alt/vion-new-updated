import json, os, random, re, shutil, signal, sys, threading, time, traceback
import requests

import config
import logs
import proxies
import sessions
import signup
import engine
from engine import Engine, State, norm, fmt_ms
from menu import MENU

API = f"https://api.telegram.org/bot{config.BOT_TOKEN}/"
S = requests.Session()


def call(method, **p):
    try:
        r = S.post(API + method, json=p, timeout=40)
        return r.json()
    except Exception as e:
        print("telegram error:", e)
        return {}


_reply = threading.local()    # the Telegram command message currently being answered (set in on_message)


def say(chat, text, **kw):
    rid = getattr(_reply, "ids", {}).get(chat)
    if rid and "reply_parameters" not in kw:
        kw["reply_parameters"] = {"message_id": rid, "allow_sending_without_reply": True}
    for i in range(0, len(text), 4000):
        call("sendMessage", chat_id=chat, text=text[i:i + 4000], **kw)


def notify(text):
    say(config.OWNER_ID, text)


def broadcast(text):
    """Send to the owner and to every user who currently has /access."""
    for chat in [config.OWNER_ID] + [t for t in state["tg_access"] if t != config.OWNER_ID]:
        try:
            say(chat, text)
        except Exception:
            pass


def notifier(chat):
    return lambda text: say(chat, text)


state = State()
accounts = {}                 # instagram user id -> Engine (one per hosted account)
awaiting = {}                 # chat_id -> "sid" | "busy" | "create:<field>"
drafts = {}                   # chat_id -> collected /create fields

CREATE_STEPS = [
    ("name", "Send the first and last name for the account."),
    ("username", "Send the username you want (letters, digits, dots, underscores; 3-30 characters)."),
    ("email", "Send the email address for the account. It must not be used on Instagram yet."),
]


def keyboard():
    kb = [row[:] for row in KEYBOARD["inline_keyboard"]]
    url = logs.link()
    if url:
        kb.append([{"text": "📜 Log bot", "url": url}])
    return {"inline_keyboard": kb}


KEYBOARD = {"inline_keyboard": [
    [{"text": "Add account", "callback_data": "login"}, {"text": "Accounts", "callback_data": "accounts"}],
    [{"text": "Status", "callback_data": "status"}, {"text": "Ping", "callback_data": "ping"}],
    [{"text": "Stop all", "callback_data": "stopall"}, {"text": "Attack texts", "callback_data": "attacks"}],
]}


def parse_duration(parts):
    """'7d', '2h', '30m', '1d12h' (several parts allowed) -> seconds, or None if nothing valid."""
    total = 0
    for p in parts:
        for n, u in re.findall(r"(\d+)\s*([dhm])", p.lower()):
            total += int(n) * {"d": 86400, "h": 3600, "m": 60}[u]
    return total or None


def fmt_duration(sec):
    d, r = divmod(int(sec), 86400)
    h, r = divmod(r, 3600)
    out = [f"{d}d" if d else "", f"{h}h" if h else "", f"{r // 60}m" if r // 60 else ""]
    return " ".join(x for x in out if x) or "under 1m"


def owner_contact():
    if config.OWNER_USERNAME:
        return "@" + config.OWNER_USERNAME.lstrip("@")
    r = call("getChat", chat_id=config.OWNER_ID)
    un = (r.get("result") or {}).get("username")
    return f"@{un}" if un else f"the owner (tg://user?id={config.OWNER_ID})"


def expire_access(tid):
    """Timed access ran out: remove access, put their accounts into deep sleep, tell them how to renew."""
    exp = dict(state.data.get("access_exp", {}))
    exp.pop(str(tid), None)
    state["access_exp"] = exp
    state["tg_access"] = [t for t in state["tg_access"] if t != tid]
    for e in [e for e in accounts.values() if e.tg_owner == tid]:
        e.set_deep_cool(True)
    logs.log(f"access expired for {tid}", icon="⏳")
    say(tid, f"⏳ Your access to this bot has expired. Your accounts are paused. Message {owner_contact()} to renew it.")
    say(config.OWNER_ID, f"⏳ Access expired for {tid}. Renew with /access {tid} <time>.")


def expiry_watcher():
    while True:
        time.sleep(30)
        try:
            now = time.time()
            for k, t in list(state.data.get("access_exp", {}).items()):
                if t <= now:
                    expire_access(int(k))
        except Exception:
            traceback.print_exc()


def allowed(user):
    uid = user.get("id")
    if uid == config.OWNER_ID:
        return True
    if uid in state["tg_access"]:                 # granted with /access <userid> [time]
        t = state.data.get("access_exp", {}).get(str(uid))
        if t is not None and t <= time.time():
            return False
        return True
    return bool(user.get("username")) and norm(user.get("username")) in [norm(a) for a in state["tg_admins"]]


def mine(uid):
    """Engines this Telegram user controls: the owner sees all, everyone else only the accounts they added."""
    if uid == config.OWNER_ID:
        return list(accounts.values())
    return [e for e in accounts.values() if e.tg_owner == uid]


START = time.time()


def tg_ping():
    t = time.perf_counter()
    r = call("getMe")
    return round((time.perf_counter() - t) * 1000) if r.get("ok") else None


def status(uid):
    es = mine(uid)
    results = {}

    def one(e):
        try:
            results[id(e)] = e.ping()
        except Exception as ex:
            results[id(e)] = None
            why[id(e)] = f"{type(ex).__name__}: {str(ex)[:80]}"
    why = {}
    threads = [threading.Thread(target=one, args=(e,), daemon=True) for e in es]
    for t in threads:
        t.start()
    tg = tg_ping()
    for t in threads:
        t.join(15)
    up = int(time.time() - START)
    h, r = divmod(up, 3600)
    out = (f"『 📊 𝗦𝗧𝗔𝗧𝗨𝗦 』\n━━━━━━━━━━━━\n"
           f"➤ ✈️ Telegram: {fmt_ms(tg)}\n"
           f"    ⏱ Uptime {h}h {r // 60}m · Delay {state['delay']}s · Admins {len(state['tg_admins'])}\n"
           f"➤ Hosted accounts: {len(es)}")
    for e in es:
        out += "\n" + e.status_text(ms=results.get(id(e)))
    if not es:
        out += "\n➤ 📡 No Instagram account hosted. Use /login."
    return out


def ping_text(uid):
    es = mine(uid)
    results = {}

    def one(e):                       # every account is measured at the same time, not one after another
        try:
            results[id(e)] = e.ping()
        except Exception as ex:
            results[id(e)] = None
            why[id(e)] = f"{type(ex).__name__}: {str(ex)[:80]}"
    why = {}
    threads = [threading.Thread(target=one, args=(e,), daemon=True) for e in es]
    for t in threads:
        t.start()
    tg = tg_ping()
    for t in threads:
        t.join(15)
    out = f"『 🏓 𝗣𝗢𝗡𝗚 』\n━━━━━━━━━━━━\n➤ ✈️ Telegram: {fmt_ms(tg)}"
    for e in es:
        out += f"\n➤ 📡 @{e.username}: {fmt_ms(results.get(id(e)))}" + (f" ({why[id(e)]})" if id(e) in why else "")
    if not es:
        out += "\n➤ 📡 No Instagram account hosted. Use /login."
    return out


def accounts_text(uid):
    es = mine(uid)
    if not es:
        return "No Instagram accounts hosted. Use /login to add one."
    return "Hosted accounts:\n" + "\n".join(f"{i}. @{e.username}" for i, e in enumerate(es, 1))


def find(name, uid):
    n = norm(name)
    for e in mine(uid):
        if norm(e.username) == n:
            return e


def stop_all(uid):
    return sum(e.stopall() for e in mine(uid))


def start_login(chat):
    awaiting[chat] = "sid"
    say(chat, "Send the Instagram session ID (the sessionid cookie value) of the account to add, "
              "in one message.\nI'll delete the message right after reading it.")


def drop_account(eng):
    for k, v in list(accounts.items()):
        if v is eng:
            accounts.pop(k, None)


def do_session(chat, uid, sid):
    say(chat, "Logging in with the session ...")
    try:
        eng = Engine(notifier(chat), state)
        eng.tg_owner = uid
        eng.proxy = proxies.pick()
        try:
            eng.login_session(sid)
        except Exception:
            if not eng.proxy:
                raise
            say(chat, "That proxy failed, trying without it ...")
            eng.proxy = None
            eng.login_session(sid)
        old = accounts.get(eng.owner_pk)
        if old and old.tg_owner != uid and uid != config.OWNER_ID:
            eng.logout()
            return say(chat, "That Instagram account is already hosted by someone else.")
        if old:                                   # same account added again: replace it
            old.stopall()
            old.poll_gen += 1
        eng.on_dead = drop_account
        accounts[eng.owner_pk] = eng
        sessions.save(uid, eng.username, sid.strip().strip('"\''))
        eng.log("logged in and hosted", "✅")
        url = sessions.link()
        say(chat, f"Logged in. @{eng.username} is now hosted and will stay hosted across restarts.\n"
                  f"Hosted accounts: {len(mine(uid))}"
                  + (f"\n🔐 Session saved. Open {url} and press Start to get it there; re-host later with /host @{eng.username}."
                     if url else ""))
    except Exception as e:
        logs.error(f"login failed (user {uid}): {e}", uid)
        say(chat, f"Session login failed: {e}")
    finally:
        awaiting.pop(chat, None)


def host_created(tg_owner, username, sid, password=None):
    """Host a freshly created account from its sessionid (used by /create and !create)."""
    eng = Engine(notifier(tg_owner), state)
    eng.tg_owner = tg_owner
    eng.proxy = proxies.pick()
    try:
        eng.login_session(sid)
    except Exception:
        if not eng.proxy:
            raise
        eng.proxy = None
        eng.login_session(sid)
    old = accounts.get(eng.owner_pk)
    if old:
        old.stopall()
        old.poll_gen += 1
    eng.on_dead = drop_account
    accounts[eng.owner_pk] = eng
    sessions.save(tg_owner, eng.username, sid, password)
    eng.log("created, hosted, session saved", "✅")
    return eng


def logout(chat, uid, name):
    if not name and len(mine(uid)) == 1:
        eng = mine(uid)[0]
    elif not name:
        return say(chat, "Several accounts are hosted. Use /logout @username\n\n" + accounts_text(uid))
    else:
        eng = find(name, uid)
    if not eng:
        return say(chat, "No hosted account with that username.\n\n" + accounts_text(uid))
    name = eng.username
    eng.log("logged out and removed", "👋")
    drop_account(eng)           # remove from the list first (logout() clears owner_pk)
    eng.logout()
    say(chat, f"@{name} logged out and removed.")


def grant_access(tid, seconds=None):
    if tid == config.OWNER_ID:
        return "That is the owner; it already has full access."
    exp = dict(state.data.get("access_exp", {}))
    if seconds:
        exp[str(tid)] = time.time() + seconds
    else:
        exp.pop(str(tid), None)
    state["access_exp"] = exp
    until = f" for {fmt_duration(seconds)}" if seconds else ""
    if tid in state["tg_access"]:
        for e in [e for e in accounts.values() if e.tg_owner == tid]:
            e.set_deep_cool(False)
        say(tid, f"Your access was updated{until or ' (no time limit)'}.")
        return f"{tid} access updated{until or ' (no time limit)'}."
    state["tg_access"] = state["tg_access"] + [tid]
    for e in [e for e in accounts.values() if e.tg_owner == tid]:
        e.set_deep_cool(False)
    logs.log(f"access granted to {tid}", icon="🔑")
    url = logs.link()
    say(tid, f"You now have access to this bot{until}. Send /menu, then /login to host your Instagram account."
        + (f"\n\n📜 Open the log bot and press Start to get your logs and errors: {url}" if url else ""))
    return f"Access granted to {tid}{until}. They must open this bot and send /start once."


def revoke_access(tid):
    if tid not in state["tg_access"]:
        return f"{tid} has no access."
    state["tg_access"] = [t for t in state["tg_access"] if t != tid]
    exp = dict(state.data.get("access_exp", {}))
    exp.pop(str(tid), None)
    state["access_exp"] = exp
    logs.log(f"access removed from {tid}", icon="🔒")
    sessions.forget_all(tid)
    gone = [e for e in accounts.values() if e.tg_owner == tid]
    for e in gone:
        drop_account(e)
        e.logout()
    say(tid, "Your access to this bot was removed.")
    return f"Access removed from {tid}. Logged out and removed {len(gone)} of their account(s)."


# ------------------------------------------------------------ account creation
def cancel_create(chat):
    awaiting.pop(chat, None)
    drafts.pop(chat, None)
    job = signup.pending(f"tg:{chat}")
    if job:
        signup.cancel(job)
    say(chat, "Creation cancelled.")


def start_create(chat, uid, args):
    if signup.pending(f"tg:{chat}"):
        return say(chat, "A creation is already running here. /cancel stops it.")
    if args:
        try:
            fields = signup.parse_line(" ".join(args))
        except ValueError as e:
            return say(chat, str(e))
        return begin_create(chat, uid, fields)
    drafts[chat] = {}
    awaiting[chat] = "create:name"
    say(chat, "Creating an Instagram account: 3 quick questions (the password is generated for you), /cancel stops it.\n\n" + CREATE_STEPS[0][1])


def begin_create(chat, uid, fields):
    try:
        job = signup.start(f"tg:{chat}", fields, notifier(chat), uid)
    except ValueError as e:
        awaiting[chat] = "create:name"
        drafts[chat] = {}
        return say(chat, f"{e}\n\n" + CREATE_STEPS[0][1])
    job.on_done = lambda username, sid, j: on_created(username, sid, job)
    say(chat, f"Creating @{job.username} ... the password will be shown here when it is done.")


def on_created(username, sid, job):
    try:
        host_created(job.tg_owner, username, sid, job.password)
        url = sessions.link()
        say(job.tg_owner, f"✅ @{username} is created and hosted."
                          + (f"\n🔐 Session saved; open {url} and press Start to get it there." if url else ""))
    except Exception as e:
        logs.error(f"created @{username} but hosting failed: {e}", job.tg_owner)
        say(job.tg_owner, f"⚠️ @{username} was created but hosting failed: {e}\n"
                          f"The session was saved. Try /host @{username}.")


def created_text(uid):
    c = signup.created(uid)
    if not c:
        return "No accounts created here yet. Use /create."
    lines = []
    for i, (name, info) in enumerate(sorted(c.items()), 1):
        lines.append(f"{i}. @{name}\n    📧 {info.get('email', '?')}\n    🔑 {info.get('password', '?')}")
    return "Accounts created with /create:\n" + "\n".join(lines)


def parse_attack_list(body):
    """'1. text' lines -> list of texts. Numbers are optional; an unnumbered line after a numbered one continues it."""
    num = re.compile(r"^\s*\d+\s*[.)\-:]\s*(.*)$")
    lines = [l.rstrip() for l in body.splitlines() if l.strip()]
    if not any(num.match(l) for l in lines):
        return [l.strip() for l in lines]
    items = []
    for l in lines:
        mm = num.match(l)
        if mm:
            items.append(mm.group(1).strip())
        elif items:
            items[-1] += "\n" + l.strip()
        else:
            items.append(l.strip())
    return [i for i in items if i]


def add_attack_list(chat, body):
    items = parse_attack_list(body)
    if not items:
        return say(chat, "No texts found. Send them like:\n1. first text\n2. second text")
    start = len(state["attacks"])
    state["attacks"] = state["attacks"] + items
    say(chat, f"Saved {len(items)} attack text(s) as #{start + 1} to #{start + len(items)}. See /attacks.")


def handle_command(chat, user, text):
    parts = text.split()
    cmd = parts[0][1:].split("@")[0].lower()
    args = parts[1:]
    uid = user.get("id")
    is_owner = uid == config.OWNER_ID
    if cmd == "startbot" or (cmd == "stopbot" and args):
        accs = mine(uid)
        e = find(args[0], uid) if args else (accs[0] if len(accs) == 1 else None)
        if not e:
            return say(chat, f"usage: /{cmd} @username (see /accounts)" if args or len(accs) != 1
                       else "No hosted account with that username. See /accounts.")
        if cmd == "stopbot":
            n = e.pause()
            say(chat, f"⏸ @{e.username} paused: {n} task(s) remembered. /startbot @{e.username} runs them again." if n
                else f"@{e.username}: nothing running.")
        else:
            n = e.resume()
            say(chat, f"▶️ @{e.username} resumed {n} task(s)." if n else
                f"@{e.username}: nothing paused." + (" It is in deep sleep." if e.deep_cooled else ""))
    elif cmd in ("start", "menu"):
        surl = sessions.link() if cmd == "start" else None
        say(chat, MENU + (f"\n\n🔐 Session bot: {surl}\nOpen it and press Start once. Your hosted accounts' session IDs are sent "
                         f"there (only yours), and you can re-host them with /host @username." if surl else ""),
            reply_markup=keyboard())
    elif cmd in ("login", "session"):
        start_login(chat)
    elif cmd == "create":
        start_create(chat, uid, args)
    elif cmd == "cancel":
        cancel_create(chat)
    elif cmd == "created":
        say(chat, created_text(uid))
    elif cmd == "accounts":
        say(chat, accounts_text(uid))
    elif cmd == "logout":
        logout(chat, uid, args[0] if args else "")
    elif cmd == "status":
        say(chat, status(uid))
    elif cmd == "ping":
        say(chat, ping_text(uid))
    elif cmd == "pfp":
        uname = (args[0] if args else "").lstrip("@")
        if not uname:
            return say(chat, "usage: /pfp @username")
        live = [e for e in mine(uid) if e.cl and not e.deep_cooled]
        if not live:
            return say(chat, "No active hosted account to look it up with. See /accounts.")

        def run_pfp():
            try:
                live[0].send_pfp_telegram(uname, chat)
            except Exception as ex:
                say(chat, f"Could not get @{uname}'s pfp: {type(ex).__name__}: {str(ex)[:120]}")
        threading.Thread(target=run_pfp, daemon=True).start()
    elif cmd == "follow":
        uname = (args[0] if args else "").lstrip("@")
        only = (args[1] if len(args) > 1 else "").lstrip("@")
        if not uname:
            return say(chat, "usage: /follow <username>  or  /follow <username> @bot")
        group = [e for e in list(accounts.values()) if e.cl and not e.deep_cooled]      # global: every hosted account, whoever hosted it
        if only:
            group = [e for e in group if norm(e.username) == norm(only)]
            if not group:
                return say(chat, f"No active hosted account @{only}. See /accounts.")
        if not group:
            return say(chat, "No active hosted accounts.")
        say(chat, f"Following @{uname} with {len(group)} account(s)...")

        def run_f():
            ok, bad = [], []
            for i, e in enumerate(group):
                if i:
                    time.sleep(random.uniform(3, 6))
                try:
                    e.follow_user(uname)
                    ok.append("@" + e.username)
                except Exception as ex:
                    bad.append(f"@{e.username} ({type(ex).__name__}: {str(ex)[:80]})")
            say(chat, "Followed: " + (", ".join(ok) or "none") + ("\nFailed: " + "; ".join(bad) if bad else ""))
        threading.Thread(target=run_f, daemon=True).start()
    elif cmd in ("cool", "dcool"):
        if not args:
            return say(chat, f"usage: /{cmd} @username")
        e = find(args[0], uid)
        if not e:
            return say(chat, "No hosted account with that username. See /accounts.")
        if cmd == "cool":
            e.set_deep_cool(True)
            say(chat, f"🧊 @{e.username} is in deep sleep: everything stopped, no polling, nothing sent, until you run /dcool @{e.username}.")
        else:
            e.set_deep_cool(False)
            say(chat, f"✅ @{e.username} is awake again. Start your tasks again.")
    elif cmd == "stopall":
        say(chat, f"Stopped everything ({stop_all(uid)}).")
    elif cmd == "logs":
        url = logs.link()
        say(chat, f"📜 Log bot: {url}\nOpen it and press Start once. You'll get events and errors for your accounts there."
            if url else "The log bot is not available right now.")
    elif cmd in ("restart", "stopbot"):
        if not is_owner:
            return say(chat, "Only the owner can restart or stop the bot.")
        if cmd == "restart":
            restart_bot()
        else:
            ack_current()           # so a platform that restarts the program doesn't stop it again
            go_offline()
    elif cmd in ("access", "daccess"):
        if not is_owner:
            return say(chat, "Only the owner can grant or remove access.")
        if not args or not args[0].isdigit():
            return say(chat, f"usage: /{cmd} <telegram userid>" + (" [time e.g. 30m, 2h, 7d, 1d12h]" if cmd == "access" else ""))
        if cmd == "daccess":
            return say(chat, revoke_access(int(args[0])))
        secs = parse_duration(args[1:])
        if len(args) > 1 and not secs:
            return say(chat, "Couldn't read that time. Use e.g. 30m, 2h, 7d or 1d12h.")
        say(chat, grant_access(int(args[0]), secs))
    elif cmd == "saved":
        n = sessions.names(uid)
        say(chat, ("Saved sessions (re-host with /host @username):\n" + "\n".join("@" + x for x in n)) if n
            else "No saved sessions yet. They are saved when you /login.")
    elif cmd == "host":
        if not args:
            return say(chat, "usage: /host @username (see /saved)")
        sid = sessions.get(uid, args[0])
        if not sid:
            return say(chat, "No saved session for that username under your account. See /saved.")
        awaiting[chat] = "busy"
        threading.Thread(target=do_session, args=(chat, uid, sid), daemon=True).start()
    elif cmd == "forget":
        if not args:
            return say(chat, "usage: /forget @username")
        say(chat, "Deleted the saved session." if sessions.forget(uid, args[0]) else "No saved session for that username.")
    elif cmd == "setworkers":
        say(chat, engine.apply_workers(state, args[0] if args else ""))
    elif cmd == "setdelay":
        say(chat, state.set_delay(args[0] if args else ""))
    elif cmd == "attacks":
        a = state["attacks"]
        say(chat, "\n".join(f"{i+1}. {t}" for i, t in enumerate(a)) or "No attack texts saved.")
    elif cmd == "delattack":
        a = list(state["attacks"])
        if args[:1] == ["all"]:
            state["attacks"] = []
            return say(chat, f"Deleted all {len(a)} attack text(s).")
        if not args or not args[0].isdigit():
            return say(chat, "usage: /delattack <number> or /delattack all (see the numbers in /attacks)")
        n = int(args[0])
        if not 1 <= n <= len(a):
            return say(chat, f"No attack text #{n}. You have {len(a)}.")
        gone = a.pop(n - 1)
        state["attacks"] = a
        say(chat, f"Deleted attack text #{n}: {gone[:200]}\nThe rest were renumbered, check /attacks.")
    elif cmd == "clear" and args[:1] == ["attacks"]:
        state["attacks"] = []
        say(chat, "Attack texts cleared.")
    elif cmd in ("add", "dis"):
        if args[:2] == ["attack", "list"] and cmd == "add":
            body = text.split(None, 3)[3] if len(text.split(None, 3)) > 3 else ""
            if not body.strip():
                awaiting[chat] = "attacklist"
                return say(chat, "Send the attack texts now, one per line:\n1. first text\n2. second text\n...\n(/cancel to abort)")
            return add_attack_list(chat, body)
        if args[:1] == ["attack"] and cmd == "add":
            t = text.split(None, 2)[2] if len(parts) > 2 else ""
            if not t:
                return say(chat, "usage: /add attack <text>")
            state["attacks"] = state["attacks"] + [t]
            say(chat, f"Saved attack text #{len(state['attacks'])}.")
        elif args and args[0].startswith("@"):
            es = mine(uid)
            # Instagram username: may run ! commands on every account you host, now and any you host later
            res = state.set_admin(f"ig_admins_tg:{uid}", args[0], cmd == "add")
            if res.startswith("give a real"):
                return say(chat, res)
            for e in es:
                state.set_admin(f"ig_admins:{e.owner_pk}", args[0], cmd == "add")
            say(chat, f"@{args[0].lstrip('@')} is {'now' if cmd == 'add' else 'no longer'} an Instagram admin on "
                      f"{len(es)} hosted account(s)" + (": " + ", ".join("@" + e.username for e in es) if es else "")
                      + ", and on every account you host later.")
        else:
            say(chat, f"usage: /{cmd} @username" + ("  or  /add attack <text>  or  /add attack list" if cmd == "add" else ""))
    else:
        say(chat, "Unknown command. Try /menu")


def on_create_step(chat, uid, text):
    """One answer of the guided /create conversation."""
    field = awaiting.get(chat, "").split(":", 1)[1]
    value = text.strip()
    if field == "password" and value.lower() in ("/auto", "auto"):
        value = ""
    checks = {"name": signup.name_error, "username": signup.username_error,
              "email": signup.email_error, "password": signup.password_error}
    err = checks[field](value)
    if err:
        return say(chat, f"{err}\nTry again, or /cancel.")
    drafts.setdefault(chat, {})[field] = value
    names = [f for f, _ in CREATE_STEPS]
    idx = names.index(field)
    if idx + 1 < len(CREATE_STEPS):
        nxt, prompt = CREATE_STEPS[idx + 1]
        awaiting[chat] = f"create:{nxt}"
        return say(chat, prompt)
    fields = drafts.pop(chat, {})
    awaiting.pop(chat, None)
    begin_create(chat, uid, fields)


def on_message(msg):
    chat, user, text = msg["chat"]["id"], msg.get("from", {}), msg.get("text", "")
    if not allowed(user) or not text:
        return
    st = awaiting.get(chat) or ""
    cj = signup.pending(f"tg:{chat}")
    if cj and cj.state == "code" and signup.looks_like_code(text):      # the 6-digit email code
        if signup.deliver_code(f"tg:{chat}", text):
            return say(chat, "Code received, finishing the account ...")
    if st.startswith("create:") and text:
        if text.lower() == "/cancel":
            return cancel_create(chat)
        if not text.startswith("/") or text.lower() == "/auto":
            return on_create_step(chat, user.get("id"), text)
    if st == "attacklist":
        awaiting.pop(chat, None)
        if text.lower().startswith("/cancel"):
            return say(chat, "Cancelled.")
        if not text.startswith("/"):
            return add_attack_list(chat, text)
    if st == "sid" and not text.startswith("/"):
        call("deleteMessage", chat_id=chat, message_id=msg["message_id"])
        awaiting[chat] = "busy"
        threading.Thread(target=do_session, args=(chat, user.get("id"), text.strip()), daemon=True).start()
        return
    if text.startswith("/"):
        _reply.ids = {chat: msg["message_id"]}      # answers to this command quote the command message
        try:
            handle_command(chat, user, text)
        finally:
            _reply.ids = {}


def on_callback(cb):
    chat, user, d = cb["message"]["chat"]["id"], cb["from"], cb["data"]
    call("answerCallbackQuery", callback_query_id=cb["id"])
    if not allowed(user):
        return
    if d == "login":
        start_login(chat)
    elif d == "accounts":
        say(chat, accounts_text(user["id"]))
    elif d == "status":
        say(chat, status(user["id"]))
    elif d == "ping":
        say(chat, ping_text(user["id"]))
    elif d == "stopall":
        say(chat, f"Stopped everything ({stop_all(user['id'])}).")
    elif d == "attacks":
        handle_command(chat, user, "/attacks")


def restore_accounts():
    # migrate the old single-account files, if any
    old = os.path.join(config.DATA_DIR, "creds.json")
    if os.path.exists(old):
        try:
            sid = json.load(open(old)).get("sessionid", "")
            pk = re.match(r"^\d+", sid).group()
            dst = os.path.join(config.ACCOUNTS_DIR, pk)
            os.makedirs(dst, exist_ok=True)
            shutil.move(old, os.path.join(dst, "creds.json"))
            s = os.path.join(config.DATA_DIR, "session.json")
            if os.path.exists(s):
                shutil.move(s, os.path.join(dst, "session.json"))
        except Exception:
            traceback.print_exc()
    names = []
    for d in sorted(os.listdir(config.ACCOUNTS_DIR)):
        path = os.path.join(config.ACCOUNTS_DIR, d)
        if not os.path.exists(os.path.join(path, "creds.json")):
            continue
        try:
            eng = Engine(notify, state)
            eng.restore(path)
            eng._notify = notifier(eng.tg_owner)
            eng.on_dead = drop_account
            accounts[eng.owner_pk] = eng
            names.append("@" + eng.username)
        except Exception as e:
            if "not valid" in str(e):       # session dead: delete it instead of keeping a ghost
                shutil.rmtree(path, ignore_errors=True)
            logs.error(f"could not restore account {d}: {e}", None)
            notify(f"Could not restore account {d}: {e}\nUse /login to add it again.")
    hosting = "\n➤ 📡 Hosting " + ", ".join(names) if names else "\n➤ 📡 No accounts yet. Send /login"
    notify("『 🟢 𝗢𝗡𝗟𝗜𝗡𝗘 』\n━━━━━━━━━━━━\n➤ ✈️ Bot is up and running" + hosting)


def go_offline(signum=None, frame=None):
    """Runs on a normal stop (Ctrl+C, redeploy, `kill`): tell the owner, then exit."""
    try:
        broadcast("『 🔴 𝗢𝗙𝗙𝗟𝗜𝗡𝗘 』\n━━━━━━━━━━━━\n➤ ✈️ Bot stopped\n➤ 📡 Hosted accounts are paused until it starts again")
    finally:
        os._exit(0)


NEXT_OFFSET = None             # update id after the one being handled right now


def ack_current():
    """Tell Telegram the current update (e.g. /restart) is done. Without this, the restarted process asks
    for updates again, receives /restart a second time and restarts forever."""
    if NEXT_OFFSET is not None:
        call("getUpdates", offset=NEXT_OFFSET, timeout=0)


def restart_bot():
    """Start the whole program again in the same process slot (it announces 🟢 ONLINE when it is back)."""
    ack_current()
    notify("🔄 Restarting ...")
    os.execv(sys.executable, [sys.executable] + sys.argv)


def check_bot_tokens():
    """Startup health check: call getMe on each Telegram bot token and log a warning for any that fail."""
    import requests
    ok = True
    for name, tok in (("BOT_TOKEN", config.BOT_TOKEN), ("LOG_BOT_TOKEN", config.LOG_BOT_TOKEN),
                      ("SESSION_BOT_TOKEN", config.SESSION_BOT_TOKEN)):
        if not tok:
            print(f"[token check] {name}: not set", flush=True)
            continue
        try:
            r = requests.get(f"https://api.telegram.org/bot{tok}/getMe", timeout=15).json()
            if r.get("ok"):
                print(f"[token check] {name}: OK (@{r['result'].get('username')})", flush=True)
                continue
            why = r.get("description", "rejected")
        except Exception as ex:
            why = f"{type(ex).__name__}: {ex}"
        ok = False
        print(f"[token check] {name}: FAILED ({why})", flush=True)
        logs.log(f"{name} failed the getMe check: {why}", icon="⚠️")
    return ok


def main():
    signal.signal(signal.SIGTERM, go_offline)
    signal.signal(signal.SIGINT, go_offline)
    engine.HOST_CREATED = host_created
    call("setMyCommands", commands=[
        {"command": c, "description": d} for c, d in [
            ("menu", "Show all commands"), ("login", "Add an Instagram account"), ("create", "Create a new Instagram account"),
            ("cancel", "Cancel a running /create"), ("created", "Accounts you created, with passwords"),
            ("accounts", "List hosted accounts"), ("logout", "Remove an account"),
            ("status", "Show status"), ("pfp", "Send a profile picture: /pfp @username"), ("ping", "pong! + ping"), ("setdelay", "Set reply delay"),
            ("add", "Add attack text / admin"), ("dis", "Remove admin"), ("logs", "Link to the log bot"), ("restart", "Restart the bot (owner)"), ("stopbot", "Pause an account: /stopbot @username (alone: stop the bot, owner)"), ("access", "Give a userid access (owner)"), ("daccess", "Remove a userid's access (owner)"), ("stopall", "Stop everything"), ("startbot", "Resume an account's paused tasks: /startbot @username")]])
    logs.init(state)
    check_bot_tokens()
    restore_accounts()
    threading.Thread(target=expiry_watcher, daemon=True).start()
    logs.log("bot started", icon="🟢")
    broadcast("『 🟢 𝗢𝗡𝗟𝗜𝗡𝗘 』\n━━━━━━━━━━━━\n➤ ✅ Bot is running\n➤ 📡 Hosted accounts are active")
    offset = None
    print("Telegram bot running.")
    while True:
        r = call("getUpdates", offset=offset, timeout=30, allowed_updates=["message", "callback_query"])
        for u in r.get("result", []):
            offset = u["update_id"] + 1
            global NEXT_OFFSET
            NEXT_OFFSET = offset
            try:
                if "message" in u:
                    on_message(u["message"])
                elif "callback_query" in u:
                    on_callback(u["callback_query"])
            except Exception as ex:
                traceback.print_exc()
                logs.error(f"telegram handler error: {type(ex).__name__}: {ex}")
        if not r.get("ok", True) or "result" not in r:
            time.sleep(2)


if __name__ == "__main__":
    main()