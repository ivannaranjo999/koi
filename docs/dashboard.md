# The dashboard and phone access

The local web UI and using koi from your phone.

## Home

Home answers "what do I need to do?".

- **Idea box**: write and press Send (Ctrl+Enter). "Options" holds priority and bug.
- **Needs you**: questions, approvals, stuck tickets, failed deploys and fetches, steps for you, data requests and koi health alerts, each answered in its card. Hidden when empty.
- **Now, Next, Done today**: titles open the ticket; the id is a tooltip. Done work shows its first proof picture.
- **New project**: choose "+ New project…" in the picker. koi asks what to build and proposes a name. For code you already have, run `koi init` in its folder or `koi project add PATH`.

Elsewhere now: the paused digest is `koi digest`, running agents `koi show T-x --full` / `koi job show`, projects `koi project ls`.

## The dashboard

The dashboard has a light and a dark look in pastel koi carp colours: a soft navy pond with coral, gold, cream and jade in dark; off-white paper with a frosted cream top bar in light. Every colour pair meets WCAG AA. It follows your system setting; the round button in the top bar switches it and remembers the choice in the browser. Popups, dialogs, the ticket drawer and the options of every dropdown follow the theme too, so their text stays readable in both looks. The styles live in `src/koi/web/static/css/` (tokens, base, components, views, board and the other per-view files) and are served as one stylesheet at `/koi.css`; motion is pure CSS and switches off when your system asks for reduced motion.

Times use the browser's language and clock, so one format everywhere (a Spanish browser shows 24h, an English one 12h). Times inside sentences (why koi is paused or waiting, queue reasons) also follow the browser's timezone. `koi dash` and `koi up` give the dashboard container the host's timezone (`TZ`) as a fallback for text the server formats itself. Feeds (runs, history) show a relative time such as "5 min. ago"; hover it for the absolute date and time.

`koi up` starts it in Docker on **http://localhost:7777**. The dashboard follows koi: `koi down` stops the container too, and it never restarts by itself at boot (`--restart no`). `koi dash` starts it on its own for a session; `koi dash --local` runs it without Docker. With `koi service` enabled, koi and the dashboard both come back at login. A dashboard open while koi is not running says so in its header (`koi is not running: start it with koi up -d`). Containers from older versions are switched to `--restart no` on the next `koi up` or `koi dash`. It shows:

- **Top bar**: project picker, one short status (agents and why, see *Bars and short words*; click for details), usage, pause/resume of the picked project, **Stop all** (asks first), **Phone**, **Board**, **kAI** and light/dark. None of these needs AI. On a phone it wraps onto a few rows.
- **Home and Board** are the only places (the koi logo goes Home) and use the whole width; side columns drop below the content on narrow windows. Bookmarks like `#/board/queue` work. The address of a [removed page](#where-the-old-pages-went) or an unknown one opens Home, and an unknown Board tab opens the Board.

- **Ideas:** send an idea from Home to the project in the top bar, or create a new project from an idea (**+ New project…** in the picker), which also opens [kAI's setup chat](kai.md#a-new-project-from-the-dashboard). The priority selector under *Options* (1 urgent, 2 high, 3 normal (default), 4 low, 5 someday) matches the CLI. The API takes `priority` 1-5 (anything else is a 400); the old `urgent: true` flag still means priority 1.
- **Board** per project. The board fits the window: its columns share the width (only the board scrolls sideways), and a column with many tickets scrolls inside itself, the page does not. While koi works on a ticket without AI, its card has a blue badge such as `check · no AI` or `merging · no AI`; a running agent has the green one ([kinds](queue.md#what-runs-now-t-441)). Open any ticket for its plan, handoffs, runs and cost, and to retry, pause or mark it done. A card leads with the title, then one line on why it waits (your answer or OK, the merge queue, split progress, or the queue's reason), then id, stage and the smaller tags. Board cards show each ticket's priority (`P1`–`P5`) and each column is sorted by priority, 1 first, then by ticket number (Done keeps newest first); the drawer shows the priority too and changes it for backlog and planned tickets (`POST /api/projects/{p}/tickets/{id}/priority`). The pull request is a link only when its address is `http://` or `https://`; any other value is shown as plain text.
- **Queue tab:** why tickets run or wait: the agents with a short word (the sentences under **why**), a pipeline strip with gate words, RUNNING NOW (agents, and checks, merges, command stages, deploys and jobs marked `no AI`), MERGE QUEUE (tickets in line for the full check and the merge, in order, with their stage and what each waits for), NEXT UP and WAITING grouped by reason (click a row for the ordering rule and who it lost to). The four lists sit side by side on wide windows and stack on narrow ones; long text wraps. Home lists what runs now and the next 3. Data: `GET /api/queue`; see [docs/queue.md](docs/queue.md).
- **Dependencies tab:** the ticket dependency graph as one column per level (first = must be done first; levels wrap onto a new row when the window is narrow) with the **critical path** (longest chain of open work) marked *critical* and an effort total for estimates (small=1, medium=2, large=4, unknown=2, done=0). Cards show the open tickets they need; cycles and unknown dependency ids are flagged. The data is `deps` in `GET /api/projects/{p}` (`koi/depgraph.py`).
- **Test sweeps:** the dashboard no longer shows them. The read-only `GET /api/sweeps` still returns `{sweeps: [{project, branch, ts, sha, ok, failing, flaky, duration_s, trend}]}` (empty list when none).
- **Human actions:** an agent can list things only a person can do in `result.json` as `human_actions: [{what, why, how, blocking, setting?}]` (`blocking` defaults to false; malformed items are ignored). koi stores them in the ticket's front matter (ids `A1`, `A2`, …), logs them and notifies once per new action. An action that matches an open one on the same ticket is merged into it instead of getting a new id: the texts are similar (lowercased, punctuation dropped, word-set Jaccard ≥ 0.6) and the `setting` is equal (or both absent). The action gets `roles` (every role that asked; `role` stays the first one), `blocking` is ORed, the log says `A1 also needed by tester` and nothing is notified again. A resolved action never matches. Tickets without `roles` load unchanged. They appear under "Needs you" in `koi status`, in the ticket JSON and in the read-only `GET /api/actions`. Home shows each open action as a card in **Needs you**: blocking actions first (tagged *work waits*), with what, the ticket title as a link, why, the how in monospace with a Copy button, and a **Done** button (`POST /api/actions/<ticket>/<id>/resolve` with `{"project": "<name>"}` and the page token). A blocking action open when the ticket would become `done` (a split parent closing, merge) puts it in `needs_human` instead (`return_to: done`; the work stays merged). An action with a `setting` {scope, name, key, value} (for example `git.work_branch = koi/dev` for a project) also gets an **Apply key = value** button on its card (`POST /api/actions/<ticket>/<id>/apply`, same body) when the setting is valid; it writes only that key through the settings layer and resolves the action. `koi todo apply T-012 A1` does the same after a confirmation (`--yes` skips); invalid or secret settings are refused and the action stays open. Only these human paths apply, never agents or the coordinator. `koi todo` lists open actions; `koi todo done T-012 A1` resolves one, and resolving the last blocking one finishes the ticket. Every role's prompt asks for this, and the planner plans steps outside the repo (settings, accounts, publishing) as human actions instead of coding tickets; a settings change is a `setting` action.
- **Followups:** the last AI stage of the workflow may add `followups: [{title, why, where, kind: bug|quality, severity: high|medium|low}]` to `result.json` for real problems in the project's code outside its ticket. koi drops malformed entries (max 5 per run, lengths clipped) and files each as a `koi-autogenerated: ` idea (source `followup`, linked to the run; deduped by title + where; priority: bug+high 2, other bug 3, quality 4 or 5, never 1) when `auto_ideas` is enabled. Errors are only logged; followups never change or bounce the current ticket.
- **Planner questions:** every open question of the planner ([kinds and rules](workflow.md#planner-questions-and-assumptions)) is a card in **Needs you**, and in the count next to the title. Questions that hold a ticket come first and say *waits for you since …*; the others say *goes on with the default*. The text box starts with the proposed answer: change it and press **Answer** (or Enter), or press **Use default**. A yes/no question has two buttons instead, with the proposed one marked *(default)*. What you type stays while the page refreshes. The ticket view shows the same rows under "What it needs from me", and the board card of a held ticket says *waits for your answer since …*. An answer cannot be changed afterwards. Questions of paused tickets show only in the ticket view. API: `GET /api/questions`; with the page token `POST /api/questions/<ticket>/<id>/answer` with `{"project": "<name>", "answer": "…"}` or `{"project": "<name>", "use_default": true}` (400 for an unknown or already answered question, an empty answer, or a default that does not exist).
- **Data for agents:** open data questions (`docs/data.md`) are data cards in Needs you; nothing waits for them. A request shows the path, its size, the ticket and role that asked and why; **Allow** adds it to `runner.mounts`, **Skip** means koi never asks for it again. koi's own proposal (`A1`) opens into a list of paths: untick what agents must not get, then Allow. To change the list later use `koi config set runner.mounts` or `koi config edit` ([data](data.md)). Secret paths, the repo itself and koi's folder are refused with the reason. The dashboard container cannot see your files, so it checks names only: sizes come from koi, and what is inside a folder (or behind a link) is checked before each run and by `koi doctor`. API: `GET /api/data?project=<name>`; with the page token `POST /api/data/<name>/allow` (`{"id", "paths"?}`), `.../skip` (`{"id"}`) and `.../mounts` (`{"mounts": [path or {"path", "mode"}], "was"?}`; with `was`, the list you started from, a save on top of a newer change is refused with 409).
- **Proposed house rules:** a [house rule](roles.md#house-rules) an agent proposes is a **NEW RULE?** row in Needs you with its text, the reason and who asked. **Accept** adds it to the project's rules, **Dismiss** means koi never asks for that name again; nothing waits for it.
- **Ticket view:** opening a ticket shows its title, a short description, one sentence on where it is and why it waits, then what it needs from you (your OK, the planner's questions or an answer box), the proof and the actions. The action that fits the state comes first; **Mark done** asks first. A done ticket offers only Retry and Mark as bug, and priority shows only for backlog and planned tickets. Everything else (full text, status tags, decisions, runs with transcript and screenshots, handoffs, cost, branch and pull request, merge conflicts, shared files, warnings, ids) is behind **Details**, built when you open it. A ticket file koi cannot read shows the error and its fix in the same sheet. Escape closes the view and focus returns to the title that opened it; on a phone it fills the screen.
- **Markdown reader:** the ticket's full text, handoffs and `.md` proof files are shown formatted: headings, lists, checkboxes, tables, quotes, code blocks and links. The short description, reasons and questions show bold, code and links too. The text comes from agents, so HTML in it stays plain text, only `http(s)` addresses become links, and an image becomes a link, so the page loads nothing from outside. A proof file shows its first 60 lines; **open** gives the original file.
- **Blocked tickets:** a ticket waiting for you (`needs_human`) is a row in **Needs you** with the reason or the agent's questions: write your answer and press **Answer**, or **Retry** after a failure (the note is optional). When a retry alone would stop at the same point, the row shows the command to run instead. A ticket held only by a planner question or a blocking action shows as that row instead. On the board it is tagged *waiting for you*. Opening it shows the reason in the sentence under the title and a **Needs your decision** panel with the agent's questions, an answer box and **Send answer & continue**. The answer is logged on the ticket as `human note: …` and the ticket resumes from the status it was blocked in. **Mark done** (under Actions) closes it without an answer. When the planner's own questions hold the ticket, the panel shows those (see Planner questions) instead of the free answer box.
- **Disk usage** of `~/.koi` (all of koi's files) is shown in the top bar next to the usage meters, refreshed every 10 minutes (the server walks the folder at most that often; symlinks are not followed; `overview` returns it as `disk`).
- **Run screenshots:** images an agent leaves in `out/shots/` (png, jpg, webp; at most 20) show as small thumbnails under "Screenshots" in a run's transcript view (Details, then **transcript**) and open full size in a new tab; the section is hidden when there are none (`GET /api/projects/{p}/runs/{id}/shots` lists names, `.../shots/{file}` serves one; plain file names only).
- **Proof:** the ticket view has a "Proof" section with what the agents left after running the change: per run (newest first, older ones folded under *Earlier proof*), image thumbnails that open full size, the first 60 lines of each text file with an **open** link, or the reason there is no proof. Board cards show a `proof` badge, or `no proof` with the reason as its tooltip (`GET /api/projects/{p}/tickets/{id}/proof` lists the runs, `.../proof/{file}` serves one; only plain file names of allowed types inside that ticket's proof folder, never symlinks).
- **Works without the repo:** the dashboard never requires the project's git repository. In Docker (which mounts only `~/.koi`) ticket details still load; shared-file hints ("shares … with T-xxx") then use plain string overlap instead of the repo's `merge=union` attributes, and anything that cannot be read appears as a `warnings` line under Details in the ticket view (`GET /api/projects/{p}/tickets/{id}` always has a `warnings` list).
- **Speed sentence** (T-299, T-377): whenever koi runs fewer agents than `max_parallel`, one short headline, `<what>. <when it ends>.` (at most about 80 characters, no nested parentheses), names the one thing that stops or slows koi: `Paused: week usage over 90%. Resuming Tue 19:00.`, `1 of 2 agents: week usage ahead of pace. Full speed when it catches up.`, `1 of 2 agents: 4 tickets wait for files in use.`, `3 of 5 agents: role limits, 5 tickets wait.` or `Paused by you.`. With several causes it names the one that ends last. At full speed it reads `Full speed: 2 of 2 agents.` (never empty); `No ready work` appears only when no ticket is ready. The wording lives in `src/koi/reason.py`, and `koi status`, `koi ls --queue`, `/api/queue`, `/api/overview` (`speed.text`), the dashboard's **why** parts and tooltips, and Telegram `/status` use it. `koi status` with several projects prints it once, after the projects, as `All projects: …`.
  - **Details:** `speed.detail` is the long sentence with the numbers, the other window (`also …`), the way back and the setting. It is the tooltip of the Board header line and the top-bar pill (`■□ 1/2 · week pace`); a click or tap opens a panel with a bar per window and, under **why**, the sentence, the windows (used, time passed, points ahead, bands, reset) and, for each setting that changes it, the `koi config set …` command with a **Copy** button (`billing.pace`, `billing.pace_week_full`/`_slow`, `billing.max_parallel`, …). `koi usage` shows the percentages and reset times too.
  - **Agent counts** cover the whole of koi: every project's `max_parallel` summed (projects on one subscription share its `max_parallel`), capped by `max_agents_total`. A limit on one project or one shared budget only takes that scope's slots away, so with two projects where one is paused by its API budget and the other runs 2 of 2, the detail reads `2 of 4 agents (limit 2)`, not `Pausing`; `max_agents_total` caps only the whole-koi number, so with a total of 3 it reads `2 of 3 agents (limit 2)`.
  - **API:** `/api/overview` carries it as `speed` (`cause`, `text`, `detail`, `short`, `paused`, `windows`, `settings`); an old `state.json` without `windows`/`cause` still renders.
- **Gate wording** (long form, for `koi why`): `/api/overview` `gate_line` and the pacing decision record follow what runs now (the gate only limits new starts, running agents are never killed): `Slowed to A of M agents: …`, `Slowing down: R agents running, no new agent starts until N finish (limit now A of M: …)`, `Pausing: the R running agents finish, then koi waits until <time>` or `Paused: …`. R counts the agents running across all projects when they share the subscription budget; an API-budget project counts its own. `gate_line` and `gate_info` are empty at full capacity or when `state.json` has no `gate_info`.
- **MCP API** (no page uses it any more; same page token and Host/device checks as every action; add `?project=NAME` or `"project"` in the body for a project's servers, otherwise machine-wide): `GET /api/mcp` lists servers (secret variables only as `{name, set}`; never a value) and, for a project, its stages with their assignments (`{server, allow, deny}`); `POST /api/mcp` creates (`name` plus the `koi mcp` fields), `PUT /api/mcp/<name>` edits the given fields, `POST /api/mcp/<name>/enable|disable`, `DELETE /api/mcp/<name>` (409 while a stage uses it), `PUT /api/mcp/assign` with `{project, stage, servers: [name | {server, allow, deny}], approve}` sets a stage's servers. Secret values go in `"secrets": {VAR: value}` (only variables the server declares in `secret_env` / `secret_headers`), are written to the .env file (mode 600) and never returned or echoed in errors. Assigning a `writes_outside_repo` server to a stage not yet approved is refused with 403 unless the body has `"approve": true`; `approved_stages` cannot be set directly. Validation errors from the MCP registry return 400 with the message. `GET /api/mcp/health?project=NAME` returns `{servers: {name: {colour, status, latency_ms, tools, checked_at, error_kind, error, hint, requested}}}` (never env or header values); `POST /api/mcp/<name>/test` with `{project}` queues a probe for the engine (404 for an unknown name).
- **Stage names** are one set everywhere (board, `koi status`, `koi workflow show`): Ideas (`backlog`, waiting for the planner), Ready (`planned`, waiting for a free agent slot), Building, Review, Testing, Your OK (`approve`, only in workflows with an [approval gate](workflow.md#approval-gates)), Merging (`ready_to_merge`), Done (merged); side lanes Needs you and Paused. A ticket the planner splits is `split` (lane **Split**, shown only when used) and is never scheduled: `koi status`, the board card and the drawer show `split → T-122, T-123 (1 of 2 done)`, and koi moves it to `done`, once, when every child is `done` or `dropped` (a child in `needs_human` keeps it open). Parents already `done` from older splits stay as they are. Ids and existing `workflow:` configs and ticket files are unchanged. `GET /api/projects/{p}/workflow` also returns `label`/`description` per stage, shows Merging as automatic ("Merging into <work_branch>") when `git.auto_merge` is on and as human ("waiting for you to merge the PR") when off (display only, never saved), `side_lanes`, `legend`, and `release` (`enabled` when work and release branch differ, `unreleased` done ticket ids, `next_check`).
- **Usage meters** for your Claude session and week, with the reserve line koi won't cross.
- **Stop all** and per-project pause, resume and stop.

It listens on localhost only (unless you opt in, see below) and needs the page's token for every action.

## Where the old pages went

The pages for settings and reports are gone. Each action is a `koi` command; [kAI](kai.md) proposes the same commands
when you ask it.

| Old page | Command |
|---|---|
| Settings | `koi config ls`, `get`, `set`, `unset`, `edit` (`--project NAME` or `--global`); secrets with `koi config set KEY --stdin` |
| Settings: skills | `koi skill ls`, `koi skill assign ROLE NAME…` (`--clear`) |
| Settings: data for agents | `koi config set runner.mounts '[{path: /data/shop, mode: snapshot}]'` (the whole list); open requests stay in Needs you and `koi todo` |
| Workflow | `koi workflow show`, `set --from FILE`, `edit`, `preset NAME` (`--move-to STAGE`) |
| Workflow: role prompts | `koi role ls`, `show`, `set`, `edit`, `diff`, `reset` |
| MCP | `koi mcp ls`, `add`, `edit`, `rm`, `enable`, `disable`, `assign`, `test`, `status` |
| Models | `koi models` (`-a` for rows without judged runs) |
| Runs | `koi logs --list`, `koi logs RUN`, `koi cost --overhead`; the runs of one ticket are under its Details |
| History | `git log --all` in the project's repository |
| Release | `koi show release`, `koi release` |
| Maintenance | `koi job ls`, `show NAME`, `run NAME` |
| Project summary | `koi show summary` |

The API endpoints of these pages still answer for now.

## AI tool of a new project

The *New project* form on Home has an **AI tool** list: `claude`, `codex` or
`local-ai`. The setting `new_project_tool` is chosen when you set it, else the tool found on the machine koi runs on,
`claude` first. The running koi looks for the tools at start and every 5 minutes and writes them to `state.json`
(`ai_tools`), so this also works from the Docker container. When koi is not running or is an older version that does not
report them, the list shows every tool with `claude` chosen; restart an older koi before you choose another tool, because
it ignores the choice.

`local-ai` also asks for the model (required) and the server address as seen from the machine koi runs on; both start
with your machine-wide `local.model` and `local.base_url`. The dashboard never asks for a key or a login: when the
project is there, run `koi doctor` to check its tool.

**API:** `GET /api/overview` has `ai_tools` (`detected`, null when unknown; `choices`; `default`; `local`).
`POST /api/projects` takes `tool`, `local_model`, `local_url` and, for a new project, `setup: true` (needs `idea`; opens kAI's setup chat); it returns `request`, the name of its later result in `requests` of `GET /api/overview`; a wrong value is a 400 and nothing is created. Without
`tool` koi takes the default of its machine.

## Use koi from your phone

The dashboard listens on `127.0.0.1` only unless you opt in:

```sh
koi dash --lan        # sets dashboard_lan on, restarts the container, prints the URL and a pairing code
```

Open the printed `http://<your-ip>:7777/pair` on the phone (same Wi-Fi) and enter the code (valid 5 minutes, one use, wrong guesses are rate-limited). The phone gets a cookie and can then use the whole dashboard. `koi dash pair` prints a new code (the web UI also shows a QR), `koi dash devices` lists paired devices, `koi dash revoke ID` or `koi dash revoke --all` signs them out, `koi dash --no-lan` turns it off. A paired device stays signed in `dashboard_device_days` days (default 30). `dashboard_lan_bind` picks one private address instead of auto-detecting; `dashboard_lan_hostname` adds a name such as `mypc.local`.

On the computer, the **Phone** button in the top bar shows `on` while the LAN is on and opens a dialog (Escape closes it): the LAN switch, **Pair a phone** (a code that expires after 5 minutes, a QR code of the pairing address, the QR is drawn in the browser), and the paired phones with Revoke and Revoke all. On a phone the board shows one stage at a time (swipe sideways, or pick a stage in the Stage selector), cards show the stage name and a blocked marker, the drawer is full screen, and buttons are at least 44 px.

What is exposed: the same dashboard (Home, Board, tickets, actions, kAI) on a second port bound only to your private addresses (192.168.x.x, 10.x.x.x, fc00::/7), never `0.0.0.0` or a public IP. Every request needs the paired-device cookie; the local port is unchanged.

**Risk: plain HTTP on Wi-Fi.** The connection is not encrypted. Anyone on the same network who can watch the traffic can steal the cookie and act as you, including starting work that spends your budget. Use it only on a network you trust (not a café or office guest Wi-Fi), and revoke devices you no longer use. Tailscale or self-signed HTTPS are possible future options. `koi doctor` warns while `dashboard_lan` is on.

## Who can open kAI's terminal

[kAI](kai.md)'s terminal can change koi's settings and tickets, so the dashboard server checks every connection:

- **On this computer:** only the dashboard's own page. Another website open in your browser is refused, because the request must come from the page's own address (`Origin`) and carry the page's token.
- **On the local network:** the same, and only from a paired device. While a terminal is open koi checks the device again every 3 seconds, and closes the terminal when the device was revoked or its pairing expired.
- **Nobody else.** No setting opens it further: `dashboard_lan` is off by default and is the only switch. The Wi-Fi risk above applies to the terminal too: what you type and see is not encrypted.

At most 8 terminals can be open at once. Tokens, cookies and terminal content are never logged. `koi dash --local` cannot reach kAI's terminal and says so; use `koi chat`.

## Times in API texts

Sentences from the API, `state.json` and `--json` output carry UTC timestamps (`2026-12-22T20:23+00:00`). The page formats them in the viewer's timezone, so the queue and the banner agree even when the container runs in UTC. The CLI and Telegram show the host's local time.

## The kAI panel

The **kAI** button in the header (or **Ctrl+Shift+K**) opens and closes a terminal with kAI, the assistant for
using koi ([kai.md](kai.md)), on the right of every page. On a wide screen the page gets narrower; drag the
panel's left edge (or focus it and use the arrow keys) to change the width. On a phone it covers the page.
The width and whether it is open are remembered in the browser, so a reload reattaches to the same session.
Closing the panel only disconnects: kAI keeps running.

Pictures: a terminal cannot draw them, so click (or tap) the path of an agent's screenshot, for example
`state/projects/shop/runs/00012-T-003-uiux/out/shots/home.png`. It opens over the page; the arrow keys show the other
pictures of that run, Escape goes back to the chat. Pictures from other folders stay text.

While the terminal has the focus it gets every key, also Escape and Tab; Ctrl+Shift+K closes the panel and
puts the focus back on the button. Firefox uses Ctrl+Shift+K for its web console and may
keep it; there, use the **kAI** button and the panel's close button. Until the terminal is ready the panel says why (starting, stopped, error,
unavailable) and what to do. A lost connection is retried with growing pauses.

The terminal (xterm.js) and its fonts (JetBrains Mono and Nerd Font symbols) are served by the dashboard itself
from `/vendor/`, only once the panel is first opened (a reload with the panel open loads them again at once);
nothing comes from another host.

## Your OK and failed deploys

**Needs you** (and the ticket view) shows each ticket that waits for your OK: since when, the screenshots of its latest
run (click one for the full image), the checklist, **Approve**, and a text field with **Answer** to say what to change
(Ctrl/Cmd+Enter sends it; an empty answer is refused). koi moves the ticket a few seconds later. On the board such a
card is tagged "waits for your OK".

A failed deploy is in the same list with the environment, project, commit or tag, result and the end of the log.
**Try again** asks for confirmation and queues one deploy (the row shows "queued" until koi starts it). **Dismiss**
removes the row without deploying. Both work when the dashboard runs in Docker without your repositories. The count
next to "Needs you" and in the browser tab includes these rows.

A failed fetch of [data on another machine](data.md#seeing-and-repeating-a-fetch) is a **fetch failed** row with the
source, the reason, which copy agents keep using and the end of the log. **Fetch again** queues one fetch for the running
koi (nothing runs in the dashboard's container); **Dismiss** removes the row until a later fetch fails. `koi job ls` shows when
each source was last fetched. `GET /api/gates` returns `gates`, `holds` (tickets handed to
you, see Blocked tickets) and `deploys`; `needs_you` in `GET /api/overview` is the count per project. A failed update of
the agent tools is a row too (**Mark done** dismisses it).

## Bars and short words

The Speed panel, the line on speed, the health alerts and the Queue tab use the look of [glance](glance.md): a bar
with its number and a short word first; the sentences, bands and settings behind a closed **why**.

- **Top bar**: `■□ 1/2 · session pace`, or `‖ paused · by you` (with `until …` when koi knows when it ends). It opens
  the Speed panel; the full sentence is its tooltip.
- **Board header line**: the bar of the usage window that holds koi back, or what still runs after you paused. It is
  hidden at full speed.
- **Speed panel**: one row per usage window (bar, used, pace, word, reset); **why** holds the sentences, the time
  passed, the bands and the settings.
- **Health alerts**: one line each; open a line for the full text and the fix.
- **Queue**: the reason that holds all of koi once at the top, a short word on each row; open **why** or a row for
  the full sentence, the setting and when it starts.

What you opened stays open while the page refreshes.
