#!/usr/bin/env bash
# Start of the koi-kai container: the guard, then Claude Code in the tmux session `kai`.
#   session.sh        the container's main process; ends (and so does the container) with the guard or tmux
#                     (with the terminal server, term.py, next to it, started again when it crashes)
#   session.sh chat   what the tmux window runs: Claude Code, again after each exit
set -u
KAI="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# -P: never import from the working folder, which kAI can write to
PYTHON=(env "PYTHONPATH=$KAI/../.." python3 -P -m)
GUARD=("${PYTHON[@]}" koi.kai.guard)

# Claude Code keeps the chats of a folder in ~/.claude/projects/<path with every other character as ->.
has_chat() {
  compgen -G "$HOME/.claude/projects/$(pwd -P | sed 's/[^A-Za-z0-9]/-/g')/*.jsonl" >/dev/null
}

chat() {
  local args code started skip=0
  trap : INT  # Ctrl-C belongs to Claude Code; it must not end this loop
  while true; do
    args=(--model "$KOI_KAI_MODEL")
    if [ "$skip" = 0 ] && has_chat; then args+=(--continue); fi
    skip=0
    started=$SECONDS
    claude "${args[@]}"
    code=$?
    # a chat that cannot be continued fails at once: start a new one next time instead of failing forever
    if [ "$code" != 0 ] && [ "${#args[@]}" = 3 ] && [ $((SECONDS - started)) -lt 5 ]; then skip=1; fi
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
  chat
  exit
fi

"${GUARD[@]}" --once || exit 1
trap 'kill $(jobs -p) 2>/dev/null' EXIT
"${GUARD[@]}" &
tmux -f "$KAI/tmux.conf" new-session -d -s kai -x 200 -y 50 bash "$KAI/session.sh" chat || exit 1
serve_terminal &
watch_tmux &
wait -n
exit 1
