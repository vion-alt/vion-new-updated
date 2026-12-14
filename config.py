import os

# ---- Credentials (hardcoded as requested; env vars override if set) ----
OWNER_ID = int(os.getenv("OWNER_ID", "8978984075"))
BOT_TOKEN = os.getenv("BOT_TOKEN", "9119853060:AAHFHvznghCj7EykEPt8_8kjOhoSkokgRX8")

# Log bot: a second bot that posts events/errors to the owner and to users with /access
LOG_BOT_TOKEN = os.getenv("LOG_BOT_TOKEN", "9038957271:AAGSZtqBKD0-Kn6MoRgyqqMr2gBbUMCw4Sw")

# Session bot: a third bot that sends each user their own saved Instagram session IDs (create it in BotFather)
SESSION_BOT_TOKEN = os.getenv("SESSION_BOT_TOKEN", "9002223937:AAHj29dyQx6rvLN-qOSo8Yf65yyFbelC4Q4")

# ---- Behaviour ----
AUTODELETE_SECS = 5      # command answers are deleted after this many seconds (not !menu / !ping / !status)
DEFAULT_DELAY = 0.1      # seconds between replies
MIN_DELAY = 0.0
WORKER_GAP = 0.015       # seconds between one worker's start and the next
ACCOUNT_GAP = 0.015      # seconds between hosted accounts when several run the same task / reply to the same message
SEND_WORKERS = 10        # parallel senders for !swipe / !attack (higher = faster, riskier)

# ---- Polling and limits (no auto-sleep: the bot slows down instead of stopping) ----
POLL_INTERVAL = 0.2      # inbox check speed while something is running on that account
POLL_IDLE = 1.0          # inbox check speed while the account is idle (far fewer requests, far fewer blocks)
MAX_BACKOFF = 15.0       # longest pause between inbox checks while Instagram is limiting
SEND_RETRIES = 4         # tries per message, spread over both surfaces, before giving up on that message

# ---- Surface failover ----
# Instagram meters the Android app surface and the web surface separately, so a DM block on one
# usually leaves the other working. On a block the bot switches surface instead of sleeping.
WEB_SURFACE = False     # never switch away from the main (app) connection
WEB_APP_ID = "936619743392459"
WEB_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
          "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
IOS_SURFACE = False      # third fallback: talk as the iPhone app when the web surface is blocked too
IOS_APP_ID = "124024574287414"
IOS_UA = ("Instagram 330.0.0.38.88 (iPhone15,2; iOS 17_5; en_US; en-US; scale=3.00; 1179x2556; 593426788) "
          "AppleWebKit/420+")
WEB_PROBE_SECS = 30      # try the app surface again this often while running on the web surface

# ---- Proxies (optional: leave proxies.txt absent to run from the host IP) ----
PROXY_FILE = os.getenv("PROXY_FILE", os.path.join(os.path.dirname(os.path.abspath(__file__)), "proxies.txt"))

# ---- Account creation (/create, !create) ----
SIGNUP_PASSWORD_LEN = 14     # length of a generated password
SIGNUP_CODE_TIMEOUT = 300    # seconds to wait for the email code before giving up
SIGNUP_ATTEMPTS = 10         # how often the library re-asks for the code
SIGNUP_WAIT_SECONDS = 2      # pause between those re-asks

# Where state/session live. On visihost/Railway/Docker point this at a persistent volume.
DATA_DIR = os.getenv("DATA_DIR", os.path.join(os.path.dirname(os.path.abspath(__file__)), "data"))
os.makedirs(DATA_DIR, exist_ok=True)
STATE_FILE = os.path.join(DATA_DIR, "state.json")
ACCOUNTS_DIR = os.path.join(DATA_DIR, "accounts")
os.makedirs(ACCOUNTS_DIR, exist_ok=True)

# Shown to users whose timed access expired, so they know who to ask. Without it the bot looks the owner up itself.
OWNER_USERNAME = os.getenv("OWNER_USERNAME", "iclvion")