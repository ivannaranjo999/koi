# koi agent image: the unmodified Claude Code CLI plus common toolchains.
# Build with: koi image build
FROM node:22-bookworm-slim

RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      git ca-certificates curl ripgrep jq bash \
      python3 python3-venv python3-pip build-essential \
 && rm -rf /var/lib/apt/lists/*

# Official Claude Code CLI, unmodified.
RUN npm install -g @anthropic-ai/claude-code && npm cache clean --force

# Handy for Python projects (koi itself). Projects can install more in their own steps.
RUN pip3 install --no-cache-dir --break-system-packages pytest PyYAML

# Runs as the host user (docker run --user), with HOME on the run volume.
ENV DISABLE_AUTOUPDATER=1 \
    CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /work/repo
CMD ["bash"]
