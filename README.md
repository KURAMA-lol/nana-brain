# Nana brain

Nana's always-on brain. Run it on a server and she keeps working when your phone is off, locked, or has no internet.
Python 3.8+, standard library only. No pip install.

What it does:
- **Answers Telegram** by itself (fast chat first, tools only when the message needs them).
- **Runs scheduled tasks**, keeps her memory in notes, and writes code and files in a workspace folder.
- **Uses your apps** through Composio (find, connect, disconnect, run).
- **Uses the AI providers from your Nana app.** The app can send them here (you switch it on), so there is nothing to type twice. Providers are tried in priority order with fallback; ones tagged `fast` answer quick chat.
- **Has a dashboard.** Open the server address in a browser, enter the token. Autonomy, goals, chat, tasks, notes, workspace files, providers, activity, and Allow/Deny for anything she is waiting on.

## Put it on Altare from GitHub
1. In the Altare console make a Python server and connect this repo (`KURAMA-lol/nana-brain`).
2. Start command: `python3 brain_server.py` (or `python3 main.py`). If Altare gives a port, set `PORT` to it.
3. Add environment variables (below), start it, copy the public address (for example `1.2.3.4:25565`).
4. In Nana > Settings > Connected Apps > Brain server enter the address and the token, then turn on "Share my AI providers with the server" and Save.
5. Open the address in a browser for the dashboard. In the app, the Brain card has an "Open dashboard" button.
6. Message your Telegram bot. First time: send `/claim <BRAIN_TOKEN>` (or set `TELEGRAM_OWNER`), then delete that message.
When the server says it has its own brain, the phone stops answering Telegram by itself, so the two never fight over the bot.

## Environment variables
| Name | What |
|---|---|
| `BRAIN_TOKEN` | Required. A long random secret (12+ characters). The phone and the dashboard use it. |
| `TELEGRAM_BOT_TOKEN` | The bot from @BotFather. |
| `TELEGRAM_OWNER` | Your Telegram chat id. Or use `/claim`. |
| `COMPOSIO_API_KEY`, `COMPOSIO_USER_ID` | Apps through Composio (user id default `nana`). |
| `LLM_API_KEY`, `LLM_MODEL`, `LLM_TYPE`, `LLM_BASE_URL` | Optional. One provider set on the server itself (`LLM_TYPE` is `openai`, `anthropic` or `gemini`). Not needed when the app shares its providers. |
| `TZ_OFFSET_MIN` | Your time zone in minutes from UTC. Default 330 (India). |
| `OWNER_NAME`, `WORKDIR`, `HEARTBEAT_MIN`, `PORT`, `HOST`, `DATA_FILE` | Optional. |

Keys are never in this repo. Set them in the server's environment.

## Providers from the app
The app sends your enabled OpenAI-style, Anthropic and Gemini providers (name, address, key, model, priority, tags). On-device and custom URL providers are skipped. The server keeps them in its data file (`brain.json`) and never shows the keys in the dashboard or API. Turn the toggle off in the app, or `DELETE /v1/providers`, to remove them.
**The address is plain HTTP unless Altare gives you HTTPS.** Keys travel across the internet unencrypted when the app syncs them. Turn sharing on only if you accept that, or set the `LLM_*` variables on the server instead.

## How she behaves
- **Approval.** By default every action that changes something (write a file, run code or a command, a Composio action that is not a read, disconnect an app) asks you with Allow and Deny, in Telegram or the dashboard. No answer in 5 minutes means no. Reading, notes, tasks and web pages never ask.
- **Autonomy, only when you allow.** `/autonomy on 2h` (or the dashboard) lets her act without asking for that time, max 24 hours. Off at once with `/autonomy off`. While it is on and you have set goals (`/goals ...`), she checks them every `HEARTBEAT_MIN` minutes (default 30) and messages you only if she did something. Outside that window she never starts anything on her own.
- **Tasks.** "Every morning 8 send me a summary" runs here and the result comes to Telegram.
- **Memory.** A note called `memory` is shown to her every time. `/forget` clears chat history, notes stay.
- **Workspace.** Her files and code live in `WORKDIR` (default `workspace`). File tools cannot leave it. Shell and Python run there with a 60 second limit and without the server's secrets in their environment.
- **Her voice.** The app sends your Nana persona, so she sounds the same.

Telegram commands: `/status`, `/autonomy on 2h|off`, `/goals <text>|clear`, `/tasks`, `/forget`, `/help`.

## Limits
- Phone-only things (screen control, opening apps, the browser) stay in the app.
- This is not a sandbox. A command you approve, or any command in autonomy mode, runs as the server user. Read the approval text before you tap Allow and keep autonomy windows short.
- The data file holds your provider keys in plain text. Only the token protects the API and the dashboard.
- Text from web pages, emails and app results is treated as data, but no model is immune to prompt injection.
- If Altare wipes the disk on restart, notes, tasks and synced providers go with it. Point `DATA_FILE` and `WORKDIR` at a persistent folder if it offers one.

## API
Header on every call except the dashboard page: `Authorization: Bearer <BRAIN_TOKEN>`
- `GET /` dashboard page
- `GET /v1/ping`, `GET /v1/dash`
- `GET /v1/kv?prefix=`, `GET|PUT|DELETE /v1/kv/<key>` (PUT `{"value":"text"}`)
- `GET /v1/tasks`, `POST /v1/tasks` (`{"prompt","at"(epoch ms)|"minutes","repeat":"daily|weekly"}`), `DELETE /v1/tasks/<id>`
- `POST /v1/chat` (`{"text"}`), `POST /v1/autonomy` (`{"minutes"}`), `POST /v1/goals` (`{"goals"}`), `POST /v1/forget`, `POST /v1/approvals/<id>` (`{"ok":true}`)
- `GET /v1/files?path=`, `GET /v1/files/read?path=`
- `PUT /v1/providers` (`{"providers":[...]}`), `GET|DELETE /v1/providers`
- `GET /v1/tasks/due`, `POST /v1/tasks/<id>/done` (store-only mode, used by older app versions)


## Composio CLI, Telegram Bot API and full allowance

- Composio now runs through its command line tool, no REST key. Nana installs it herself (`composio_install`), then logs in with `composio_cli args='login --no-wait'` (she sends you the link). For unattended use set `COMPOSIO_USER_API_KEY` in the environment. She learns the commands from `--help`; none are hard-coded.
- `telegram_api` calls any Bot API method. She reads https://core.telegram.org/bots/api herself to find methods. `getUpdates`, webhook methods, `logOut` and `close` are blocked because they would break her own connection.
- `/freedom on|off` (default on): with it on she uses tools without Allow / Deny cards. Still blocked: the server data file, paths outside the workspace, non-public web addresses. Acting on her own without being asked still needs `/autonomy on`.

## Background processes

Nana can keep things running on the server: `proc_start name command` (a bot, a web service, a long script), `proc_list`, `proc_logs`, `proc_stop`. Crashed ones restart (up to 5 times with a growing wait), and anything set to autostart comes back after a server restart. Logs live in `workspace/.procs/`. At most 6 run at once, with a clean environment (no provider keys or tokens). Only the server's one public port is reachable from outside. The dashboard has a Background processes card with Logs and Stop.

## Several hosts as one brain, her own code, secrets

- **Peers.** Run this repo on more than one host (Altare, Render, any machine with Python). Give every host the same `BRAIN_TOKEN` and `TELEGRAM_BOT_TOKEN`, a different `BRAIN_NAME`, a `BRAIN_PRIORITY` (lower number wins, for example Altare 1, Render 2), its own `BRAIN_URL`, and `BRAIN_PEERS` (the other addresses, comma separated). Nana can also add peers herself with `peer_add`. The healthiest node with the lowest priority is the leader: only it talks on Telegram, runs tasks and answers the app. The leader copies notes, tasks and settings to the others every minute. If the leader fails twice in a row (about 40 s) the next node takes over and tells you on Telegram. When the first node comes back, even with a wiped disk, it pulls the newest state from the current leader and takes over again. `/peers` shows the state.
- **Backup.** With `GITHUB_TOKEN` (or a vault secret of that name) and a private repo (`BACKUP_REPO=owner/name`, or ask her to run `backup_setup`), the leader writes `state.json` there every 30 min, and a fresh node with no peers restores from it at start.
- **Secrets vault.** `vault_set NAME value` keeps a token. She uses it as `{{vault:NAME}}` in `http_request` and `shell_run` and never sees the value; output is scrubbed. Any server environment variable with TOKEN, KEY or SECRET in its name works the same way and is hidden from her shell and code. Sending a secret to a host that is not trusted always asks you, even with `/freedom on` or autonomy. Trusted by default: GitHub, Render, Vercel and Telegram APIs and your peers; add others with `/trust host`.
- **Her own code.** `src_read` shows the running source, `repo_read` / `repo_write` read and commit to GitHub (Python is syntax-checked first), `code_check` tests a snippet. A host that auto-deploys from the repo redeploys on her commit. Vault secrets are copied to peers only over https.
- **Limits.** Vercel runs short serverless functions, so it cannot host the always-on brain (it fits a status page or a watcher). Free Render sleeps when idle. She can only work in accounts and with tokens you give her; she cannot sign up for a host or pay. Up to about a minute of changes can be lost if the leader dies right after a write.

## Doing things for real (v3)

- Everything except pure small talk goes through the tool loop. If she says "done" without having called a tool, a check sends her back to actually do it, and "I can't" before trying is blocked the same way.
- `say`: she texts you on her own, one or several messages. `job_start`: a background agent job that works many steps by itself, reports with `say`, survives restarts (`/jobs` lists them).
- `tool_create`: she writes new tools (Python) for herself; they persist and move with backups. `src_patch` + `self_restart` edit her running code, `lesson_save` is her self-learning memory (also saved automatically after multi-step runs).
- `web_download` fetches files; `telegram_api` accepts nested `file:` uploads (for example `setMyProfilePhoto` with `{"type":"static","photo":"file:p.jpg"}`).
- `/secret NAME value` in Telegram saves a token in her vault and deletes your message; she uses it as `{{vault:NAME}}` (GitHub, Render, Vercel, anything) with no Composio needed.
