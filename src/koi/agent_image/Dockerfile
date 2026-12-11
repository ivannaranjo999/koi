# koi agent image: the unmodified Claude Code CLI plus common toolchains.
# Build with: koi image build
FROM node:22-bookworm-slim

RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      git ca-certificates curl ripgrep jq bash \
      python3 python3-venv python3-pip build-essential \
 && rm -rf /var/lib/apt/lists/*

# Official Claude Code CLI, unmodified, pinned so every install builds the same image.
# Bump with: docker build --build-arg CLAUDE_CODE_VERSION=<version> ... (or edit the default).
ARG CLAUDE_CODE_VERSION=2.1.337
RUN npm install -g @anthropic-ai/claude-code@${CLAUDE_CODE_VERSION} && npm cache clean --force

# Handy for Python projects (koi itself); `uv` provides `uvx` for stdio MCP servers (node/npx come with the base image). Projects can install more in their own steps.
RUN pip3 install --no-cache-dir --break-system-packages pytest PyYAML uv

# Runs as the host user (docker run --user), with HOME on the run volume.
ENV DISABLE_AUTOUPDATER=1 \
    CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /work/repo
CMD ["bash"]
