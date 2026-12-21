#!/bin/sh
# koi installer. Idempotent: running it again upgrades koi in place.
#   curl -fsSL https://raw.githubusercontent.com/ivannaranjo999/koi/main/install.sh | sh
# Environment overrides:
#   KOI_HOME       data directory (default ~/.koi)
#   KOI_REPO       git url to install from (default https://github.com/ivannaranjo999/koi)
#   KOI_VERSION    release to install, e.g. 0.3.0 (default: latest vX.Y.Z tag, else main)
#   KOI_INSTALLER  uv | pipx | venv (default: the first one found, venv as the fallback)
# No sudo, no secrets.
set -eu

KOI_HOME="${KOI_HOME:-$HOME/.koi}"
KOI_REPO="${KOI_REPO:-https://github.com/ivannaranjo999/koi}"
KOI_VERSION="${KOI_VERSION:-}"
KOI_INSTALLER="${KOI_INSTALLER:-}"
BIN_DIR="$HOME/.local/bin"

say() { printf '%s\n' "$*"; }
warn() { printf 'warning: %s\n' "$*" >&2; }
die() { printf 'error: %s\n' "$*" >&2; exit 1; }
have() { command -v "$1" >/dev/null 2>&1; }

# ---- checks
have python3 || die "python3 not found. koi needs Python 3.11 or newer."
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' </dev/null \
  || die "koi needs Python 3.11 or newer (found $(python3 -c 'import sys; print("%d.%d" % sys.version_info[:2])' </dev/null 2>/dev/null || echo unknown))."
have git || die "git not found. Install git and run this again."
DOCKER=0
if have docker && docker info >/dev/null 2>&1 </dev/null; then
  DOCKER=1
else
  warn "docker is not available: skipping the agent image (run 'koi system image build' once Docker works)."
fi

case "$KOI_INSTALLER" in
  "") if have uv; then KOI_INSTALLER=uv; elif have pipx; then KOI_INSTALLER=pipx; else KOI_INSTALLER=venv; fi ;;
  uv|pipx) have "$KOI_INSTALLER" || die "KOI_INSTALLER=$KOI_INSTALLER but $KOI_INSTALLER is not installed." ;;
  venv) ;;
  *) die "KOI_INSTALLER must be uv, pipx or venv (got '$KOI_INSTALLER')." ;;
esac

# ---- version
if [ -n "$KOI_VERSION" ]; then
  REF="v${KOI_VERSION#v}"
else
  REF=$(git ls-remote --tags --refs "$KOI_REPO" </dev/null 2>/dev/null \
    | sed 's|.*refs/tags/||' | grep -E '^v[0-9]+\.[0-9]+\.[0-9]+$' | sort -V | tail -n 1 || true)
  if [ -z "$REF" ]; then
    REF=main
    say "No release tags found: installing from the main branch."
  fi
fi
SPEC="git+$KOI_REPO@$REF"

# ---- install
mkdir -p "$KOI_HOME/state"
say "Installing koi $REF with $KOI_INSTALLER ..."
case "$KOI_INSTALLER" in
  uv) uv tool install --force "$SPEC" </dev/null ;;
  pipx) pipx install --force "$SPEC" </dev/null ;;
  venv)
    python3 -m venv "$KOI_HOME/venv" </dev/null
    "$KOI_HOME/venv/bin/pip" install --upgrade "$SPEC" </dev/null
    mkdir -p "$BIN_DIR"
    ln -sf "$KOI_HOME/venv/bin/koi" "$BIN_DIR/koi"
    ;;
esac

if [ -x "$BIN_DIR/koi" ]; then
  KOI_BIN="$BIN_DIR/koi"
elif have koi; then
  KOI_BIN=$(command -v koi)
else
  die "koi was installed but the koi command was not found. Add $BIN_DIR to PATH and run: koi doctor"
fi

# ---- record how koi was installed (read by `koi update` and `koi uninstall`)
printf '{"method": "%s", "source": "%s", "version": "%s", "bin": "%s", "installed": "%s"}\n' \
  "$KOI_INSTALLER" "$KOI_REPO" "$REF" "$KOI_BIN" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" > "$KOI_HOME/state/install.json"

# ---- PATH
case ":$PATH:" in
  *":$BIN_DIR:"*) KOI=koi ;;
  *)
    KOI="$KOI_BIN"
    warn "$BIN_DIR is not on your PATH. Add this to your shell profile:"
    say "  export PATH=\"\$HOME/.local/bin:\$PATH\""
    ;;
esac

# ---- first checks
if [ "$DOCKER" = 1 ]; then
  "$KOI_BIN" image build </dev/null || warn "the agent image build failed; run '$KOI image build' later."
fi
"$KOI_BIN" doctor </dev/null || true

cat <<EOT

koi $REF is installed. Next:
  $KOI project new my-app --idea "what you want built"     # or: $KOI project add ~/Code/your-repo
  $KOI up -d                                                # starts the team and the dashboard
  open http://localhost:7777                                # the dashboard
Update later with '$KOI update'; remove with '$KOI uninstall'. Your data lives in $KOI_HOME.
EOT
