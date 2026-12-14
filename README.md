# vion's bot - Telegram-controlled Instagram bot

Control an Instagram account from Telegram. Log in by sending your Instagram session ID (the `sessionid` cookie)
to the bot. Password login is currently broken upstream in the Instagram library ("version out of date"). The account stays hosted across restarts.

You can also let the bot create accounts for you (`/create` or `!create`): it asks for name, username, email and
password, Instagram mails a code, you send the code back, and the new account is hosted and its session saved.

Telegram ID and bot token are in `config.py` (env vars `OWNER_ID` / `BOT_TOKEN` override them).

## Using it

1. Start the bot (see below). Open your bot in Telegram, send `/menu`, tap **Login**.
2. Paste your `sessionid` cookie value as one message (it is deleted right after).
3. Use `!menu` in any Instagram DM/group. Commands must be sent from the hosted account itself or from an admin.

Creating accounts: `/create` (guided, 3 questions) or `/create Name | username | email`. Send the
email code when it asks. `/created` lists what you made, `/cancel` stops. From Instagram: `!create name | username | email`.
New accounts are heavily limited by Instagram at first; give them a day before running swipes on them.

Multiple accounts: send `/login` once per account (each with its own session ID). `/accounts` lists them, `/logout @username` removes one, and `/status` and `/ping` cover all of them. Each account answers `!` commands on its own, with its own admin list. Delay and attack texts are shared.

Admins: `/add @name` and `/dis @name` (Telegram, by Telegram username) and `!add @name` / `!dis @name`
(Instagram, by Instagram username). Granting/revoking is owner only. The two lists are separate.

`!swipe` needs you to reply to the target message. `!swipe1`, `!attack`, `!nclock` work in the chat they are sent in.
Save attack texts with `/add attack <text>` (repeat to build the list).

## Limits, and why the bot does not stop any more

Instagram meters the Android app and the web app separately. The bot runs on the Android surface and, when that
one is blocked, switches to the web surface and keeps going; it retries the Android surface every 10 minutes and
switches back when it clears. A `🔀` line shows up in the log bot, `🔀 web surface` in `/status`.

There is no auto-sleep. On a limit the bot keeps the account alive: each message is retried up to 4 times across
both surfaces, and idle accounts drop to one inbox check per second (busy ones stay fast) so far fewer requests
are spent. Only `/cool` still stops an account, and only because you asked it to.

## Proxies (optional)

Not needed to run. If you want them, create `proxies.txt` next to `main.py`, one per line: