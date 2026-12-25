#!/usr/bin/env bash
# Start of the koi-kai container: the guard, then Claude Code in the tmux session `kai`.
#   session.sh        the container's main process; ends (and so does the container) with the guard or tmux
#                     (with the terminal server, term.py, next to it, started again when it crashes)
#   session.sh chat   what the tmux window runs: Claude Code; after /exit it starts again when kAI is opened
#   session.sh chat PROMPT   the same in a window of its own, starting a new chat with PROMPT (`koi init`)
set -u
KAI="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# -P: never import from the working folder, which kAI can write to
PYTHON=(env "PYTHONPATH=$KAI/../.." python3 -P -m)
GUARD=("${PYTHON[@]}" koi.kai.guard)

# The image turns this on for the agents. A person chats here: it would switch off /buddy, /feedback and more. Any value
# counts as on, so it has to go. Updates stay off (DISABLE_AUTOUPDATER): koi picks Claude Code's version.
unset CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC

# Claude Code keeps the chats of a folder in ~/.claude/projects/<path with every other character as ->.
has_chat() {
  compgen -G "$HOME/.claude/projects/$(pwd -P | sed 's/[^A-Za-z0-9]/-/g')/*.jsonl" >/dev/null
}

# A login the human made in kAI (`/login`, or the first start without a token) comes before the token koi passes in, which
# Claude Code would prefer. Without that login (never made, or after /logout) the token is used.
run_claude() {
  if grep -qs '"claudeAiOauth"' "$HOME/.claude/.credentials.json"; then
    env -u CLAUDE_CODE_OAUTH_TOKEN claude "$@"
  else
    claude "$@"
  fi
}

# After /exit: send every terminal back to where it came from (a shell, or the dashboard, which closes its panel), and
# return when somebody opens kAI again and sees this window.
left() {
  tmux detach-client -s "=kai" 2>/dev/null
  for _ in {1..30}; do [ -n "$(tmux list-clients -t "=kai" 2>/dev/null)" ] || break; sleep 0.1; done
  until [ "$(tmux display-message -p -t "$TMUX_PANE" '#{&&:#{window_active},#{session_attached}}' 2>/dev/null)" = 1 ]; do
    sleep 0.3
  done
}

chat() {
  local first="${1:-}" args code started quick skip=0
  trap : INT  # Ctrl-C belongs to Claude Code; it must not end this loop
  while true; do
    args=(--model "$KOI_KAI_MODEL")
    if [ -n "$first" ]; then args+=("$first")
    elif [ "$skip" = 0 ] && has_chat; then args+=(--continue); fi
    started=$SECONDS
    run_claude "${args[@]}"
    code=$?
    quick=0
    if [ "$code" != 0 ] && [ $((SECONDS - started)) -lt 5 ]; then quick=1; fi
    # a chat that cannot be continued fails at once: start a new one next time instead of failing forever
    skip=0
    if [ "$quick" = 1 ] && [ "${args[-1]}" = --continue ]; then skip=1; fi
    if [ "$quick" = 0 ]; then first=""; fi  # Claude Code that failed at once never saw the prompt: keep it
    if [ "$code" = 0 ] && [ -n "${TMUX_PANE:-}" ]; then left; continue; fi  # /exit
    printf '\nPress Enter to start kAI again '
    read -r || sleep 1
  done
}

watch_tmux() {
  while tmux has-session -t "=kai" 2>/dev/null; do sleep 2; done
  echo "koi-kai: the tmux session ended" >&2
}

# Never returns: a broken terminal server must not end the container, and with it the chat.
serve_terminal() {
  local pid=
  trap 'kill $pid 2>/dev/null; exit' TERM
  while true; do
    "${PYTHON[@]}" koi.kai.term &
    pid=$!
    wait "$pid"
    echo "koi-kai: the terminal server ended (code $?), starting it again" >&2
    sleep 1
  done
}

if [ "${1:-}" = chat ]; then
  chat "${2:-}"
  exit
fi

"${GUARD[@]}" --once || exit 1
trap 'kill $(jobs -p) 2>/dev/null' EXIT
"${GUARD[@]}" &
tmux -f "$KAI/tmux.conf" new-session -d -s kai -n kAI -x 200 -y 50 bash "$KAI/session.sh" chat || exit 1
serve_terminal &
watch_tmux &
wait -n
exit 1
