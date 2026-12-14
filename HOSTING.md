# Hosting

Deploy as a **worker** (no web port). `Dockerfile` and `Procfile` are included.

Attach a persistent volume and set `DATA_DIR` to a path on it, so logins and created accounts survive redeploys.

visihost: choose Python, upload the files, set the start command to `python main.py`, and point `DATA_DIR` at the
persistent storage path they give you.

Railway: new project from repo, add a volume at `/data`, set `DATA_DIR=/data`, deploy.
Render: background worker, disk at `/data`, `DATA_DIR=/data`.
Heroku-style: `heroku ps:scale worker=1`, and set `DATA_DIR` to a mounted path.

Tokens can be set as `BOT_TOKEN`, `LOG_BOT_TOKEN`, `SESSION_BOT_TOKEN`, `OWNER_ID`, `OWNER_USERNAME` env vars instead of editing `config.py`.