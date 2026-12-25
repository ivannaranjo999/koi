# Local AI: run agents on your own hardware

`local-ai` runs koi's agents on a model on your own machine or network. It costs nothing per run and uses no Claude
subscription. The Codex CLI is the agent loop; the model answers through any OpenAI-compatible server, such as Ollama.

**What to expect.** Models that fit on a normal computer are much weaker than Claude at changes across several files and
at using tools; many small ones cannot finish a ticket at all. Use them for small tickets and as a fallback while Claude
is paused, not for sensitive work. koi never falls back for `risk: sensitive` tickets, but as the main `tool` or a
stage's tool local-ai gets every ticket, so choose that with care.

## 1. Install Ollama and a model
```sh
curl -fsSL https://ollama.com/install.sh | sh    # Linux; on macOS: brew install ollama, or the app from ollama.com
ollama pull qwen2.5-coder:14b                    # suggested start
```
Pick the size by memory (graphics memory, or shared memory on a Mac; without either, runs are very slow):

| memory | model |
| --- | --- |
| 16 GB | `qwen2.5-coder:7b` |
| 32 GB | `qwen2.5-coder:14b` |
| 64 GB or more | `qwen2.5-coder:32b` |

Any other model with tool support works too. Agents read a lot of text: when Ollama's context window is too small, it
silently drops the start of the prompt. Raise it with `OLLAMA_CONTEXT_LENGTH=32768` (or more, if memory allows) in the
environment of the Ollama server.

## 2. Tell koi
For a new project, in its repository (the [first run](getting-started.md#first-run-claude-codex-copilot-gemini-or-your-own-model) next to
Claude, Codex, Copilot and Gemini):
```sh
koi init --tool local-ai --local-model qwen2.5-coder:14b    # --local-url for a server at another address
```
For an existing project:
```sh
koi config set local.model qwen2.5-coder:14b
```
or in the project's settings file (`koi config edit`):
```yaml
local:
  base_url: http://localhost:11434/v1   # as seen from this machine; this is Ollama's default
  model: qwen2.5-coder:14b              # required
  wire_api: responses                   # responses | chat (only old Codex versions)
```
The server must offer `/v1/responses` (recent Ollama versions do), because current Codex CLI versions refuse `chat`.

With the Docker runner the agent image needs the Codex CLI: `koi system image build` adds it once a project uses
`local-ai`.

## 3. Choose where it runs
- **While Claude is paused** (the safest start):
  ```yaml
  fallback_tool: local-ai
  fallback_stages: [in_progress]      # required: ids of the stages that may fall back (in_progress = Building); empty = none
  fallback_max_complexity: small      # only small tickets (the default)
  ```
- **Chosen stages:** `koi workflow edit --stage ID --tool local-ai`.
- **Everything:** `koi config set tool local-ai`.

Limit the runs per day, fallback runs included, with `tool_limits: {local-ai: {runs_per_day: 20}}`.

## 4. Check it
`koi doctor` checks the server of every project that uses `local-ai`; other projects get no extra lines.

| check | what it does | when it fails |
| --- | --- | --- |
| `local AI endpoint` | asks `base_url` for its models | start the server (`ollama serve`) or fix `local.base_url` |
| `local AI model` | looks for `local.model` in that list | `ollama pull <model>`, or use a listed name |
| `local AI from containers` | Docker runner: asks again from inside the agent image | see the next section |
| `local AI prompt` | sends a tiny prompt, up to 60 s because the model may have to load | use a smaller model, or update a server that does not offer `/v1/responses` |

These are warnings; they never make `koi doctor` fail. NEXT STEPS of `koi init` names the server and the model when the
server does not answer or lacks the model. What does fail for a project whose `tool` is `local-ai`: no `codex` CLI. koi's own hourly health scan runs the first three only, so it never
loads a model. A working prompt does not prove that the model is good enough, only that it answers.

## Docker on Linux
Agent containers reach your machine as `host.docker.internal`; koi rewrites `localhost` in `base_url` for them. Docker
Desktop (macOS, Windows) needs nothing else. On Linux, Ollama listens only on 127.0.0.1, which containers cannot reach:

```sh
sudo systemctl edit ollama       # add the two lines below, then save
#   [Service]
#   Environment="OLLAMA_HOST=0.0.0.0"
sudo systemctl restart ollama
```
**This opens Ollama, which has no password, to your whole network.** Close port 11434 to other machines in your firewall
but allow it from Docker's networks, or bind only to Docker's gateway with `OLLAMA_HOST=172.17.0.1` (find it with
`ip addr show docker0`) and set `local.base_url` to `http://172.17.0.1:11434/v1`. If the check still fails after the
restart, a firewall is probably blocking the containers.

## Other servers
Any server with an OpenAI-compatible `/v1` address works; set `local.base_url` and use a model name from its list.

| server | `local.base_url` |
| --- | --- |
| LM Studio (start its local server) | `http://localhost:1234/v1` |
| llama.cpp (`llama-server -m model.gguf --jinja --port 8080`) | `http://localhost:8080/v1` |
| vLLM (`vllm serve MODEL`) | `http://localhost:8000/v1` |

If the server asks for a key, put `KOI_LOCAL_API_KEY=...` in `~/.koi/config/secrets.env`
(or run `koi config set KOI_LOCAL_API_KEY --stdin --global`). koi sends it only when it is
set and never shows it.

How the executor works inside: [Executors](executors.md#local-ai).
