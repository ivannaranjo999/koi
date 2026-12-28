# koi agent image: the unmodified Claude Code CLI plus common toolchains.
# Build with: koi system image build
FROM node:22-bookworm-slim

RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      git ca-certificates curl ripgrep jq bash \
      python3 python3-venv python3-pip build-essential \
 && rm -rf /var/lib/apt/lists/*

# Headless Chromium + the `koi-shot` helper (screenshots / page text of pages served inside the container).
# Skip with: koi system image build --no-browser  (KOI_BROWSER=0). Playwright uses the system Chromium, no browser download.
ARG KOI_BROWSER=1
COPY koi-shot koi_strip.py /tmp/koi-shot/
RUN if [ "$KOI_BROWSER" = "1" ]; then \
      apt-get update \
      && apt-get install -y --no-install-recommends chromium fonts-liberation \
      && rm -rf /var/lib/apt/lists/* \
      && pip3 install --no-cache-dir --break-system-packages playwright \
      && install -D -m 755 -t /usr/local/lib/koi-shot /tmp/koi-shot/koi-shot \
      && install -m 644 -t /usr/local/lib/koi-shot /tmp/koi-shot/koi_strip.py \
      && ln -s ../lib/koi-shot/koi-shot /usr/local/bin/koi-shot; \
    fi \
 && rm -rf /tmp/koi-shot

# Agent CLIs: only the tools listed in KOI_TOOLS (comma-separated: claude, codex, copilot, gemini). Default: claude only.
# Pick with: koi system image build --tools claude,codex
ARG KOI_TOOLS=claude
# Official Claude Code CLI, unmodified, pinned so every install builds the same image.
# Bump with: docker build --build-arg CLAUDE_CODE_VERSION=<version> ... (or edit the default).
ARG CLAUDE_CODE_VERSION=2.1.355
RUN case ",$KOI_TOOLS," in *,claude,*) \
      npm install -g @anthropic-ai/claude-code@${CLAUDE_CODE_VERSION} && npm cache clean --force ;; esac
# OpenAI Codex CLI (only with KOI_TOOLS containing codex). Bump with --build-arg CODEX_VERSION=<version>.
ARG CODEX_VERSION=latest
RUN case ",$KOI_TOOLS," in *,codex,*) \
      npm install -g @openai/codex@${CODEX_VERSION} && npm cache clean --force ;; esac
# GitHub Copilot CLI (only with KOI_TOOLS containing copilot; needs Node 22+). Bump with --build-arg COPILOT_VERSION=<version>.
ARG COPILOT_VERSION=latest
RUN case ",$KOI_TOOLS," in *,copilot,*) \
      npm install -g @github/copilot@${COPILOT_VERSION} && npm cache clean --force ;; esac
# Google Gemini CLI (only with KOI_TOOLS containing gemini). Bump with --build-arg GEMINI_VERSION=<version>.
ARG GEMINI_VERSION=latest
RUN case ",$KOI_TOOLS," in *,gemini,*) \
      npm install -g @google/gemini-cli@${GEMINI_VERSION} && npm cache clean --force ;; esac

# NOTE: `koi system ci-check` (default check when CI is found) runs here as `python3 -m koi.ci_parity`: koi mounts its own package read-only at /opt/koi-src (PYTHONPATH). CI Pythons the image lacks (e.g. 3.13) come from `uv python install` when the network allows; otherwise the check reports "parity not verified" and merge verifies. Extend this image for projects that need more runtimes.
# Handy for Python projects (koi itself); `uv` provides `uvx` for stdio MCP servers (node/npx come with the base image). Projects can install more in their own steps.
RUN pip3 install --no-cache-dir --break-system-packages pytest pytest-xdist PyYAML uv

# Runs as the host user (docker run --user), with HOME on the run volume.
ENV DISABLE_AUTOUPDATER=1 \
    CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /work/repo
CMD ["bash"]
