"""Automatic Instagram account creation.

Collects the details, lets Instagram mail a confirmation code, creates the account, then hands the
fresh sessionid back to the caller (which hosts it and stores it in the vault). Shared by the
Telegram /create command and the Instagram !create command."""
import datetime, json, os, random, re, string, threading, time

from igcompat import Client
from aiograpi.exceptions import (AgeEligibilityError, CaptchaChallengeRequired, ChallengeRequired,
                                   ClientError, ClientThrottledError, EmailInvalidError,
                                   EmailNotAvailableError, EmailVerificationSendError, RateLimitError,
                                   SignupSpamError, TwoFactorRequired, PleaseWaitFewMinutes)

import config
import logs
import proxies

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$")
USER_RE = re.compile(r"^[a-z0-9._]{3,30}$")
USAGE = "usage: name | username | email"
CODE_RE = re.compile(r"^[\d\s-]{6,9}$")


def looks_like_code(text):
    """True only for a 6-digit email code (spaces/dashes allowed). Any other chat message is not the code."""
    t = (text or "").strip()
    return bool(CODE_RE.match(t)) and len(re.sub(r"\D", "", t)) == 6

_LOCK = threading.Lock()
_JOBS = {}                       # key -> Job (one per chat / per Instagram chat+person)


# ------------------------------------------------------------ validation
def clean_username(u):
    return (u or "").strip().lstrip("@").lower()


def name_error(n):
    return "" if (n or "").strip() else "the name can't be empty"


def username_error(u):
    u = clean_username(u)
    if not u:
        return "give a username"
    if not 3 <= len(u) <= 30:
        return "the username must be 3-30 characters"
    if not USER_RE.match(u):
        return "only letters, digits, dots and underscores"
    if u[0] in "._" or u[-1] in "._":
        return "it can't start or end with a dot or underscore"
    if ".." in u:
        return "no two dots in a row"
    return ""


def email_error(e):
    e = (e or "").strip()
    if not EMAIL_RE.match(e):
        return "that doesn't look like an email address"
    return ""


def password_error(p):
    p = p or ""
    if len(p) < 8:
        return "the password needs at least 8 characters"
    if not re.search(r"[A-Za-z]", p) or not re.search(r"[0-9]", p):
        return "the password needs letters and digits"
    return ""


def gen_password(n=None):
    n = n or config.SIGNUP_PASSWORD_LEN
    alphabet = string.ascii_letters + string.digits
    while True:
        p = "".join(random.choice(alphabet) for _ in range(n))
        if re.search(r"[a-z]", p) and re.search(r"[A-Z]", p) and re.search(r"[0-9]", p):
            return p


def gen_dob():
    """A plausible adult birthday: Instagram asks for one and rejects children."""
    today = datetime.date.today()
    return today.year - random.randint(19, 31), random.randint(1, 12), random.randint(1, 28)


def parse_line(text):
    """'name | username | email' -> dict (a 4th part is ignored: the password is always generated). Raises ValueError with the usage line."""
    parts = [p.strip() for p in (text or "").split("|")]
    if len(parts) < 3:
        raise ValueError(USAGE)
    return {"name": parts[0], "username": parts[1], "email": parts[2], "password": ""}


# ------------------------------------------------------------ job registry
class Job:
    def __init__(self, key, full_name, username, email, password, notify, tg_owner):
        self.key = key
        self.full_name = full_name
        self.username = username
        self.email = email
        self.password = password
        self.notify = notify          # notify(text) -> the Telegram chat that started it
        self.tg_owner = tg_owner
        self.code = None
        self.event = threading.Event()
        self.state = "starting"       # starting | code | done | failed
        self.cancelled = False
        self.started = time.time()
        self.on_done = None

    def wait_code(self):
        """Called from inside the library's polling loop: block until the user sends the code."""
        deadline = time.time() + config.SIGNUP_CODE_TIMEOUT
        while time.time() < deadline:
            if self.event.wait(1):
                return self.code or ""
            if self.cancelled:
                return ""
        return ""


def pending(key):
    with _LOCK:
        return _JOBS.get(key)


def _drop(key):
    with _LOCK:
        _JOBS.pop(key, None)


def deliver_code(key, code):
    """Feed the code from the chat into the running job. False if nothing is waiting for it."""
    job = pending(key)
    if not job or job.state != "code":
        return False
    if not looks_like_code(code):
        return False
    job.code = re.sub(r"\D", "", code)
    job.event.set()
    return True


def cancel(job):
    job.cancelled = True
    job.event.set()


# ------------------------------------------------------------ storage of created accounts
_FILE = os.path.join(config.DATA_DIR, "created.json")


def _load_created():
    try:
        return json.load(open(_FILE))
    except Exception:
        return {}


def save_created(tg_owner, username, password, email):
    try:
        d = _load_created()
        d.setdefault(str(tg_owner), {})[username.lower()] = {
            "password": password, "email": email, "ts": int(time.time())}
        tmp = _FILE + ".tmp"
        with open(tmp, "w") as f:
            json.dump(d, f, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, _FILE)
    except Exception:
        pass


def created(tg_owner):
    return _load_created().get(str(tg_owner), {})


# ------------------------------------------------------------ the work
def start(key, fields, notify, tg_owner):
    """Validate, register and start a creation in the background. Returns the Job, raises ValueError."""
    username = clean_username(fields.get("username"))
    email = (fields.get("email") or "").strip().lower()
    name = (fields.get("name") or "").strip()
    password = gen_password()   # always generated
    for check, val in ((name_error, name), (username_error, username),
                       (email_error, email), (password_error, password)):
        msg = check(val)
        if msg:
            raise ValueError(msg)
    job = Job(key, name, username, email, password, notify, tg_owner)
    with _LOCK:
        _JOBS[key] = job
    threading.Thread(target=_run, args=(job,), daemon=True).start()
    return job


def _attempt(job, caa, proxy=None):
    """One creation attempt. caa=True uses the current flow, False the legacy one. proxy: optional URL."""
    cl = Client()
    if proxy:
        cl.set_proxy(proxy)
    cl.challenge_code_handler = lambda _u, _c: job.wait_code()
    check = cl.check_email(job.email)
    if isinstance(check, dict):
        if not check.get("valid", True):
            raise EmailInvalidError(check.get("error_title") or "email not valid")
        if not check.get("available", True):
            raise EmailNotAvailableError(check.get("feedback_message") or "email already used")
    y, m, d = gen_dob()
    if caa:
        user = cl.signup_caa_email(job.username, job.password, job.email, job.full_name, y, m, d,
                                   attempts=config.SIGNUP_ATTEMPTS, wait_seconds=config.SIGNUP_WAIT_SECONDS)
    else:
        user = cl.signup(job.username, job.password, job.email, full_name=job.full_name,
                         year=y, month=m, day=d)
    sid = cl.sessionid or cl.private.cookies_dict().get("sessionid")
    if not sid:
        raise ClientError("Instagram created the account but returned no sessionid")
    return getattr(user, "username", None) or job.username, sid


FATAL = (PleaseWaitFewMinutes, ClientThrottledError, RateLimitError, EmailInvalidError, EmailNotAvailableError, AgeEligibilityError, SignupSpamError,
         TwoFactorRequired, CaptchaChallengeRequired, ChallengeRequired)


def _friendly(e):
    if isinstance(e, EmailInvalidError):
        return "Instagram says that email is not valid."
    if isinstance(e, EmailNotAvailableError):
        return "That email is already used on Instagram."
    if isinstance(e, EmailVerificationSendError):
        return "Instagram could not send the email code. Try another email address."
    if isinstance(e, AgeEligibilityError):
        return "Instagram rejected the birthday."
    if isinstance(e, SignupSpamError):
        return "Instagram flagged this as spam. Wait a while and retry, ideally on another IP."
    if isinstance(e, PleaseWaitFewMinutes):
        return ("Instagram says: please wait a few minutes. This server's IP is being limited for signups, "
                "so no email code was sent. Wait 30-60 min, or use a different IP (proxies.txt) or another email.")
    if isinstance(e, (ClientThrottledError, RateLimitError)):
        return "Instagram is rate limiting. Wait a few minutes and try again."
    if isinstance(e, CaptchaChallengeRequired):
        return "Instagram wants a captcha. Try again in a bit."
    if isinstance(e, ChallengeRequired):
        return "Instagram asked for a challenge. Retry, or create this one by hand."
    if isinstance(e, TwoFactorRequired):
        return "Instagram asked for a 2FA code."
    return f"{type(e).__name__}: {str(e)[:200]}"


def _run(job):
    try:
        job.notify(f"🚀 Creating @{job.username} ...")
        job.state = "code"
        job.notify(f"📧 A confirmation code is being sent to {job.email}. Send it here as soon as it arrives.")
        # "please wait" / rate limit is tied to the IP: with proxies.txt, retry on the next proxy (each
        # one a different IP), then once more without proxy. Without proxies.txt there is only the host IP.
        routes = [proxies.pick() for _ in range(min(proxies.count(), 5))] or [None]
        username = sid = None
        for n, proxy in enumerate(routes):
            try:
                try:
                    username, sid = _attempt(job, caa=True, proxy=proxy)
                except (PleaseWaitFewMinutes, ClientThrottledError, RateLimitError):
                    raise
                except FATAL:
                    raise
                except Exception as first:
                    if job.cancelled:
                        raise
                    logs.log(f"create: CAA signup failed for @{job.username} ({type(first).__name__}), "
                             f"retrying the legacy flow", job.tg_owner, "⚠️")
                    job.event.clear()
                    job.code = None
                    username, sid = _attempt(job, caa=False, proxy=proxy)
                break
            except (PleaseWaitFewMinutes, ClientThrottledError, RateLimitError):
                if job.cancelled or n == len(routes) - 1:
                    raise
                logs.log(f"create: @{job.username} limited on this IP, trying the next proxy "
                         f"({n + 2}/{len(routes)})", job.tg_owner, "🔀")
                job.event.clear()
                job.code = None
        job.state = "done"
        logs.log(f"created @{username} for {job.tg_owner}", job.tg_owner, "✅")
        job.notify(f"✅ Created @{username}.\n👤 {job.full_name}\n📧 {job.email}\n🔑 {job.password}")
        save_created(job.tg_owner, username, job.password, job.email)
        if job.on_done:
            job.on_done(username, sid, job)
    except Exception as e:
        job.state = "failed"
        logs.error(f"create failed for @{job.username}: {type(e).__name__}: {str(e)[:300]}", job.tg_owner)
        job.notify(f"❌ Creating @{job.username} failed.\n{_friendly(e)}")
    finally:
        job.event.set()
        _drop(job.key)