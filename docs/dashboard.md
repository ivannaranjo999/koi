# The dashboard and phone access

A local web page to send ideas, answer koi and see the results.

## Look

Headings are set in Newsreader, everything else in Schibsted Grotesk. koi serves both fonts itself, so nothing is loaded from
outside; characters they lack (such as "≥" or "✓") come from the system font. The colours are pale water by day and deep
water by night; koi follows the system setting until you press the theme button. The red of the koi marks the current place, urgent
tickets, danger and what needs you. The pairing page looks the same.
A pressed button or card is tinted inside its own shape; tabs and links only change colour.

## Open it

`koi up` starts it in Docker on **http://localhost:7777**, and `koi down` stops it. `koi dash` starts it on its own,
`koi dash --local` without Docker. It works without AI, except the kAI panel.

There are three places, named in the top bar: **Pond** (opens first), **Summary** and **Board**. Old addresses such as
`#/home` open the Pond.

The **top bar** is on every place: the places, the project, one status button,
**Pause**, **Stop** (asks first), **Phone**, **kAI** and light or dark.
With several projects the words say how far a button reaches: **Pause project** (the one in the picker),
**Stop all projects**, and **Stop this project** beside the project's name on the Board.
The koi logo goes to the Pond.

The **status button** says in a few words what koi does now: `2 agents working`, `1 of 2 agents · week pace`,
`Paused until 11:48 · week pace`, `Paused by you · 1 still running`, `No work`, `Waiting`, `usage unknown` or
`Stopped · koi up -d`. A time names its day only when it is not today. The colour of its dot only repeats the words.
Its tooltip says to click; the click opens the **Speed box**: the same words, what koi does without agents (`busy: …`),
both usage bars with both lines, percent, points ahead (+) or behind (-), state and reset time, and under **why** the
table of windows (with **koi starts again**), a sentence only for [what the table cannot show](glance-more.md#the-usage-table), and the
settings with their commands. It opens while koi is stopped too.
The top bar shows no usage bar, on a computer or a phone.

The line at the foot of the page shows the version and **Source and licence**, a link to the source of that version (koi is
AGPL-3.0-only). It is on the pairing page of a new phone too. The Pond page has no foot line. In a changed koi, set
`SOURCE_REPO` in `src/koi/licence.py` to your own source.

Each usage bar has two lines: **koi stops here** (your reserve) and **even pace** (where usage should be now, left out
when koi does not know how much of the window has passed).

On a phone the bar is one slim row that stays on top: the logo, the three places, a status mark with your session and week
usage (tap for the reason) and **⋯**, which opens the rest: the project, usage with short reset times, **Pause**,
**Stop**, **Phone**, **kAI** and light or dark.

On a phone or a touch screen, links, buttons and fields are at least 44 px high to the finger.

### After koi updates

A tab that stays open moves to the new version by itself: it reloads once, about 10 seconds after your last key or click, and
comes back to the same place, project and open ticket. It does not reload while something could be lost or interrupted: text you typed and did not
send, a field you are in, an open dialog or run view, a message you have not closed, paths you are choosing, or the open kAI panel. Then a strip under the
top bar says **koi was updated**, with a **Reload** button (it asks first when typed text would be lost). When you are done, the tab
reloads by itself after all. Each new version gets one automatic reload; if the page is still old after it, only the strip stays.
While koi restarts and does not answer, nothing happens.

## Pond

Only water, one sentence and the idea box. The sentence says what happens ("Two agents are at work. One thing needs you.",
"koi is running merge tests.", "One agent is at work. koi is also running merge tests."; "The pond is quiet." only when
nothing runs at all);
**needs you** opens Summary on *Needs you*. The sentence stands on the water itself, where the light is calm so that it
reads well.

There is one koi for each running agent and a small young one for each work without AI. When an agent ends, its koi swims out on the nearer free side. Agents that ended
while you were not looking at the Pond are simply gone when you come back.

- **Idea box**: write and press **Send** (Ctrl+Enter). *Options* holds the priority and "It is a bug".
- **New project**: the page asks "What do you want to build?" when there is no project; later choose **+ New project…** in
  the project list. koi proposes a name and files your answer as the first idea, and [kAI](kai.md#a-new-project-from-the-dashboard)
  opens to set it up with you. For code you already have, run `koi init` in its folder or `koi create project --repo PATH`.
- **The fish**: one koi for each running agent of all projects. A new agent swims in, an ended one swims out. Each fish has
  a label (title, ticket, role, running time; only ticket and role when room is short; a fish with a warning keeps its `!`).
  The label flows along under its fish, a little behind it, and swims in and out with it. Labels move around each other
  (they may overlap for a moment while two fish pass) and turn short, or full again, only after room has been missing or
  free for some seconds. Under the pointer or with the keyboard focus a label holds still.
  Click it, or reach it with Tab and press Enter, to open the ticket (the run view when the run has no ticket). Moving or
  tapping on the water makes ripples. No fish and no label goes under the sentence or the idea box, also with *Options*
  open; with many agents on a small screen the water grows and the page scrolls.
- **How they swim**: long, calm lines and wide curves over all the free water around the words, now gliding slowly, now a
  little faster. A fish turns away before an edge and bends into a soft C at most. In low water (above or below the words)
  the fish are a bit smaller, so that they can turn there.
- **Young koi**: merge tests, release tests, test sweeps, branch refreshes, command stages and other work without AI of
  all projects each get a young koi, 40% of an agent's length, a little quicker. Tickets that merge together are one fish.
  Its smaller label has the title (or name) and, for example, "merge tests, no AI, 3 min"; a click opens the ticket, or
  Summary when there is none. Work gets its fish only after 10 seconds, so short work does not dart in and out (the sentence
  counts it at once). It is never golden. The number of agents in the top bar stays a number of agents.
- **Colours**: 13 everyday looks, from red and white or black and white to pink, green or violet patches, and a rare golden
  koi (about 1 agent in 40) with small sparks that glint as it swims. The look comes from the run, so an agent keeps it after
  a reload and on every device, and agents at work at the same time differ while there are enough looks. (One exception:
  when two would look alike, the later one takes another look; a reload after the earlier one ended may give it back its
  own.) Colours mean nothing; the label says who it is. With reduced motion the golden koi has no sparks.

The water stands still while another place is open or the browser tab is hidden. With reduced motion it is one still
picture. Without WebGL it is plain water colour with the same fish. A slow device first gets a less sharp picture, then
30 frames a second.

## Summary

"Today so far": everything to read or answer. Each list lies on its own white sheet; only Now, where the koi swim, is on
the open page. A list with nothing in it has no sheet.

- **Needs you** (first): everything that waits for you, answered in its card; hidden when empty. Each card says what it
  blocks, and the cards that block something come first ([what it means](tickets.md#what-waits-for-you-koi-get-todo)).
- **Usage**: session and week as in the speed panel: how much is used, points ahead (+) or behind (-) of the even pace, the
  state and the reset time.
- **Now**: every running agent of all projects with its role, ticket, time, model, cost, what it does, turns, files, tests,
  CPU and memory, plus the work without AI of all projects (checks, merges). An agent that may be stuck has a badge such as
  `! looping`; **why** says what koi saw. A click on the title opens the live feed; **Stop** and **Restart** are the same
  as there.
- **The fish of an agent**: beside each agent in Now swims its own koi from the pond, the same fish with the same movement,
  seen from a camera that follows it: it turns and bends while its middle stays where it is. A click on it opens what a
  click on its label in the pond opens; screen readers skip it (the row's text is the name). Work without AI has its young koi.
  Back on the Pond the fish goes on as it was. It stands still in a hidden tab (no frames) and, in a natural pose, with
  reduced motion. It is the only thing besides the pond that moves.
- **Next, Done today**: click a title to open the ticket. Done work shows its first picture.
- **Released**: the last versions koi published, with their time, automatic and manual alike.

| Card in Needs you | What you do |
|---|---|
| Question | An agent asks something only you can decide. Write your answer and press **Answer**: the ticket goes on with it |
| Your OK | Look at the pictures, then **Approve**, or write what to change and press **Answer** |
| Stuck | **Retry**, with a note if something should change. When a retry alone cannot help, the card shows the command to run |
| Step for you | Do the step, then **Done**. **Apply** writes the setting for you |
| Data | **Allow** or **Skip** a path agents ask for ([data](data.md)) |
| New rule? | **Accept** or **Dismiss** a [house rule](roles.md#house-rules) an agent proposes |
| Failed deploy or fetch | **Try again** or **Fetch again**, or **Dismiss** ([deploys](deploy.md), [fetches](data.md#seeing-and-repeating-a-fetch)) |
| Project tools | Read every step, then **Yes, build**: koi builds them into the agents' image of this project. After a failure the card shows the end of the log and **Try again**. **Dismiss** hides it until the steps change ([project tools](settings.md#project-tools)) |
| Agent tools | An update of the AI tools failed: follow the card, then **Done** |
| Tests on the git host | The tests on GitHub keep failing: open the failed run. koi files a bug and closes the card when they pass; **Dismiss** hides it ([tests on GitHub](merging.md#tests-on-github)) |
| koi health | A problem with koi itself, with its fix |

### AI tool of a new project

The form proposes the tool found on the machine koi runs on, or your setting `new_project_tool`. `local-ai` also asks
for the model and the server address as seen from that machine. The page never asks for a key: run `koi doctor` when the
project is there. While koi is not running the page cannot know the tools and proposes `claude`.

## Board

**Board** shows what koi is doing and why, in three tabs. Columns have no boxes around them: a serif title with its count, and space between them. Cards are flat white sheets, in Done too, where the text is softer. Every tag keeps its word, colour and tooltip, shown as a soft tint. A ticket with an agent on it has a red dot before its number. Nothing on Board, Dependencies or Queue moves.

- **Board**: one column per stage, sorted by priority. *Your OK* (any [approval gate](workflow.md#approval-gates)), *Split*,
  *Needs you* and *Paused* show only with a ticket in them; the other columns always show. A green badge is a running agent, a blue one
  work without AI and its time (`merge tests · no AI · 4 min`); a card that waits says for what (`waiting · paced`,
  `waiting for a free slot`), with the full reason in the ticket view. On a phone you see one stage at a time: swipe, or pick it under *Stage*.
  When the columns do not fit, swipe sideways on the touchpad or use shift+wheel anywhere over the board.
  **Done** holds the finished and the dropped tickets, the last closed first; the number counts both. More load as you
  scroll down, also with the arrow keys, Page Down, End or Tab. A dropped ticket has the tag `dropped` and its reason:
  nothing was built. Open it to put it back. Cards there leave out the stage, and the tags share one row.
  **Split** (`Split · 4 groups waiting`) has one card per split idea: a progress bar with
  `2 of 3 done` and its parts as chips with their stage; a click on a chip opens that ticket. The idea closest to
  finished comes first, `! you: T-75 +1` names the first part that waits for you and counts the others (their chips are
  marked too), and an idea leaves the column with its last part. The parts carry the tag `part of T-73` in the colour of
  their group in every other column.
- **Dependencies**: what must be done first (dropped tickets are left out). The longest chain of open work is marked *critical*.
- **Queue**: what runs, the merge queue, what is next, and what waits, grouped by reason ([the queue](queue.md)).

Bars and short words come first ([what they mean](glance.md)); the table or sentence and the setting are behind **why**.

## Ticket view

Click a title anywhere. You see one sentence on where the ticket is and why it waits, what it needs from you, the proof
(pictures and output the agents left) and the actions, such as Retry, Pause and Mark done. **Details** holds the rest:
the full text, runs, transcripts, handoffs, cost, branch. Escape closes it.

Under Details, **Runs** starts with where the time went: how long the ticket was worked on and how long it waited, then one
row per step with a bar. The steps are the runs (`try 2` when the same role ran before), the merges, and `waiting` where nothing
ran for a minute or more between two steps. A full bar is work, an outlined one a wait; the longest step has the longest bar.
Long waits mean the ticket needed a free slot or an answer, long runs a faster agent. koi does not store the reason of a past
wait, and shows `-` when a time was not stored. `koi describe T-3` prints the same steps.

A ticket an agent works on has a **Watch live** button: the run as plain sentences, newest last, with the phase koi guesses from the latest steps. It needs no AI; `koi logs RUN` shows the same sentences.
For a run in a Docker container the header also shows what the container uses now, e.g. `CPU 103% · 1.2 of 4 GiB`: 100% is one
full core, so more is normal while tests run, and the second memory number is the limit (`runner.memory`). koi asks Docker every
10 seconds or so. Nothing is shown for a local run, after the run, or when the last reading is older than a minute.
A step marked `Not allowed for the reviewer; it goes on another way` is a call the role may not make ([what limited roles may run](roles.md#commands-of-limited-roles)).
Nothing waits for you: nobody can approve a call inside a run, and the agent goes on by itself. `koi logs RUN --raw` keeps the tool's own words.
What the agent thought before a step is one shortened line, `Thinking: ...`; **details** opens the whole thought (up to 4,000 characters; `koi logs RUN --full` prints all of it).

Badges with `!` at the top say that the agent may be stuck. koi finds this without AI, looks every 30 seconds and never stops the agent for it:

| badge | when |
|---|---|
| `Same command 3 times, no edit between: ...` | the same shell command 3 times or more in the last 10 steps, without an edit in between |
| `5 of the last 8 steps failed` | 5 or more of the last 8 finished steps failed |
| `2 tool calls not allowed for the reviewer; it goes on another way` | the agent's tool refused 2 or more calls in this run; they do not count as failed steps |
| `No output for 12 min, still running: pytest -q` | nothing new for 10 minutes; a long test run is the usual harmless reason |
| `No file changed for 21 min` | a role that writes code edited nothing for 20 minutes, unless it commits or writes its handoff |

Set either limit to 0 to turn its warning off. Edits made by a script the agent runs may not be recognized. The owner gets one
message per run and kind of warning, and `koi status` shows a [short word](glance.md#words) after the running
ticket. A badge goes away when its reason ends. Stop the agent with `koi pause T-3`; `limits.run_timeout_min` still ends a run that hangs.

Above the sentences stands what the run did so far, also without AI:

- **Tests:** the results over time, `failing 3 -> 1 -> 0` (the last 8 different ones; `?` = failed without a number).
- **Turns and context:** `23 of 60 turns` and `84k context`, the size of the agent's newest message. Runs started by an older koi show their turns without a limit.
- **Changed files:** newest change first, with the lines added and removed; open one for the last lines of its diff.

What an agent's tool does not report is left out: only Claude tells turns and context, and Codex names changed files without their lines.
The numbers add up every edit, so they can differ from `git diff`. Files changed by a shell command (`sed -i`) or by a helper agent are not listed.

While the agent works, its view has two more buttons, which ask first and keep the work so far:

- **Stop** pauses the ticket, which ends its agent. **Resume** on the ticket goes on from the saved work.
- **Restart** ends the agent and leaves the ticket where it is, so the same stage starts again when a slot is free (in a
  paused project after **Resume**). It counts as no attempt. koi must be running.

They only act on the run you look at: when it has already ended, koi says so and stops nothing. An agent that finishes at
the same moment keeps its result. In the terminal, use `koi pause T-3` and `koi resume T-3`.

**Drop this ticket** says that it will not be done: write why, and for a split ticket choose whether its open parts go too.
**Undrop** puts it back in Ideas ([what dropping does](tickets.md#dropping-a-ticket)).

The full text, handoffs and `.md` proof files are shown formatted (headings, lists, checkboxes, tables, code, links); HTML in agent text stays plain text.

## The kAI panel

**kAI** (or **Ctrl+Shift+K**) opens a terminal with [kAI](kai.md), the assistant for using koi, on the right; on a phone
it covers the page. Drag its left edge, or use the arrow keys on it, to change the width. Closing it only disconnects:
kAI keeps running. Click the path of an agent's screenshot in the chat to see the picture. While kAI starts, the panel says
so; no message pops up over the terminal.

The terminal takes every key while it has the focus; Ctrl+Shift+K leaves it. Firefox may keep that shortcut for itself:
use the buttons there. If kAI cannot start, the panel says why and what to do.

## Settings and reports

Settings and reports are `koi` commands; kAI proposes the same ones when you ask it. Old bookmarks open the Pond or the Board.

| You want | Command |
|---|---|
| Change a setting or secret | `koi get config`, `koi set config KEY VALUE`, `koi set config KEY --default`, `koi edit config` (`--project NAME` or `--global`); secrets with `koi set config KEY --stdin` |
| Skills per role | `koi get skills`, `koi set role ROLE skills=A,B` (`skills=` removes the list) |
| Data agents may use | `koi set config runner.mounts '[{path: /data/shop, mode: snapshot}]'` (the whole list); open requests stay in Needs you and `koi get todo` |
| The workflow | `koi get workflow`, `koi set workflow NAME`, `koi set workflow --from FILE`, `koi edit workflow` (`--move-to STAGE`) |
| Role prompts | `koi get roles`, `koi describe role NAME`, `koi set role`, `koi edit role`, `koi delete role` |
| MCP servers | `koi get mcp`, `koi describe mcp NAME`, `koi create mcp`, `koi set mcp`, `koi edit mcp`, `koi delete mcp`, `koi run mcp`, `koi set workflow --stage ID mcp=A,B` |
| How models do | `koi get models` (`-a` for every table) |
| Runs and their logs | `koi get runs`, `koi logs RUN`, `koi describe cost`; the runs of one ticket are under its Details |
| History | `git log --all` in the project's repository |
| Releases | `koi get release`, `koi create release` |
| Routine jobs | `koi get jobs`, `koi describe job NAME`, `koi run job NAME` |
| Project summary | `koi describe project` |
| Summary of what happened | `koi get digest` |

## Use koi from your phone

The dashboard listens on `127.0.0.1` only unless you opt in:

```sh
koi dash --lan        # sets dashboard_lan on, restarts the container, prints the URL and a pairing code
```

Open the printed `http://<your-ip>:7777/pair` on the phone (same Wi-Fi) and enter the code (valid 5 minutes, one use, wrong guesses are rate-limited). Give the phone a name: it can sign in again by that name. The phone gets a cookie and can then use the whole dashboard. `koi create device` prints a new code (the web UI also shows a QR), `koi get devices` lists paired devices, `koi delete device ID` or `koi delete device --all` signs them out, `koi dash --no-lan` turns it off. A paired device stays signed in for 30 days. `dashboard_lan_bind` picks one private address instead of auto-detecting; `dashboard_lan_hostname` adds a name such as `mypc.local`.

Or use the **Phone** button in the top bar of the computer: it has the LAN switch, **Pair a phone** (code and QR code), and the paired phones with Revoke and Revoke all. koi offers only addresses a phone can reach: Docker and virtual machine networks of the computer are left out.

### When the phone is asked to pair again

Some browsers drop the login although the phone is still paired. You do not need a new pairing: on the pairing page, under **Paired before? Sign in again**, press **Show me a code** (the phone's name is asked when the browser forgot that too). A 6-digit code appears on the computer (the **Phone** button, `koi status`). Type it on the phone within 5 minutes.

The code works only on the phone that asked, once, and dies after 5 wrong tries. The phone stays the same device with the same expiry, and its old login ends. A revoked or expired phone gets no code, and the page does not say so: pair it as a new phone. If a code appears and nobody asked for one, ignore it.

To stay signed in:

| Browser or mode | What happens to the login |
| --- | --- |
| Private tab, any browser | lost when the tab closes |
| Brave with **Forget me when I close this site** (Shields) | lost when the site closes; turn it off for koi's address |
| Clearing history or website data | lost |
| Safari or Chrome, normal tab | kept until the pairing expires |
| iPhone, **Share** → **Add to Home Screen** | koi opens as an app with its own storage: sign in once inside it |

A link to koi on another website opens koi without the cookie (it is `SameSite=Strict`); the pairing page notices the valid login and goes on to the dashboard by itself.

What is exposed: the same dashboard (Pond, Summary, Board, tickets, actions, kAI) on a second port bound only to your private addresses (192.168.x.x, 10.x.x.x, fc00::/7), never `0.0.0.0` or a public IP. Every request for data needs the paired-device cookie (`HttpOnly`, so no script can read it); without it a phone gets only the pairing page, its styles and icons. The local port is unchanged.

**Risk: plain HTTP on Wi-Fi.** The connection is not encrypted. Anyone on the same network who can watch the traffic can steal the cookie and act as you, including starting work that spends your budget. Use it only on a network you trust (not a café or office guest Wi-Fi), and revoke devices you no longer use. Tailscale or self-signed HTTPS are possible future options. `koi doctor` warns while `dashboard_lan` is on.

## Who can open kAI's terminal

[kAI](kai.md)'s terminal can change koi's settings and tickets, so the dashboard server checks every connection:

- **On this computer:** only the dashboard's own page. Another website open in your browser is refused, because the request must come from the page's own address (`Origin`) and carry the page's token.
- **On the local network:** the same, and only from a paired device. While a terminal is open koi checks the device again every 3 seconds, and closes the terminal when the device was revoked or its pairing expired.
- **Nobody else.** No setting opens it further: `dashboard_lan` is off by default and is the only switch. The Wi-Fi risk above applies to the terminal too: what you type and see is not encrypted.

At most 8 terminals can be open at once. Tokens, cookies and terminal content are never logged. `koi dash --local` cannot reach kAI's terminal and says so; use `koi chat`.

## Security

The dashboard listens on this computer only unless you turn on phone access. It refuses requests under any other host name, and every action needs the token of the page.

## What opens over a place

The ticket view, run view, picture viewer, speed panel, Phone dialog, ⋯ sheet and messages share one look: a serif title, a soft backdrop behind the dialogs and the ticket view, and no animation. Under a ticket's title, stage steps show the workflow's stages and where the ticket is (green: done, red: now). On a phone only the current stage is named. A ticket in the backlog, paused or waiting for you has no steps; the sentence below says why.
