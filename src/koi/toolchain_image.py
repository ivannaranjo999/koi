"""Which language versions the agent image has: one throwaway container per image, its answer cached."""
from __future__ import annotations

import re
import subprocess

from koi.toolchain_spec import NAMES, Version

# one line per program: "language<TAB>first lines of its version output"
_PROBE = r'''say() { l=$1; shift; o=$("$@" 2>&1) && printf '%s\t%s\n' "$l" "$(printf '%s' "$o" | head -n 3 | tr '\n' ' ')"; }
for b in python python2 python3 /usr/bin/python[23].[0-9]* /usr/local/bin/python[23].[0-9]*; do
  case $b in *-config) ;; *) say python "$b" --version ;; esac; done
for b in java /usr/lib/jvm/*/bin/java /usr/lib/jvm/*/jre/bin/java /opt/java/*/bin/java; do say java "$b" -version; done
for b in php /usr/bin/php[0-9]* /usr/local/bin/php[0-9]*; do say php "$b" -v; done
say ruby ruby --version
say node node --version
say go go version
say uv uv --version
true'''
_PATTERNS = {"python": r"Python (\d+(?:\.\d+)+)", "java": r'version "(\d+(?:\.\d+)*)', "php": r"PHP (\d+(?:\.\d+)+)",
             "ruby": r"ruby (\d+(?:\.\d+)+)", "node": r"v(\d+(?:\.\d+)+)", "go": r"go(\d+(?:\.\d+)+)"}
UV_PYTHONS = [(3, minor, 99) for minor in range(7, 15)]  # what `uv` downloads on first use
_CACHE: dict[str, dict[str, list[Version]]] = {}  # image id -> versions


def parse(output: str) -> dict[str, list[Version]]:
    have: dict[str, list[Version]] = {lang: [] for lang in NAMES}
    uv = False
    for line in output.splitlines():
        lang, _, text = line.partition("\t")
        uv = uv or lang == "uv"
        m = re.search(_PATTERNS[lang], text) if lang in _PATTERNS else None
        if not m:
            continue
        version = tuple(int(p) for p in m[1].split("."))
        if lang == "java" and version[0] == 1 and len(version) > 1:
            version = version[1:]  # "1.8.0" is Java 8
        have[lang].append(version)
    if uv:
        have["python"] += UV_PYTHONS
    return have


def installed(image: str, run=None) -> dict[str, list[Version]] | None:
    """The versions in `image`; None without Docker or without the image (never pulls one). Never raises."""
    run = run or subprocess.run
    try:
        p = run(["docker", "image", "inspect", "-f", "{{ .Id }}", image], capture_output=True, text=True, timeout=20)
        if p.returncode != 0:
            return None
        image_id = (p.stdout or "").strip()
        if image_id not in _CACHE:
            p = run(["docker", "run", "--rm", "--network", "none", "--entrypoint", "sh", image, "-c", _PROBE],
                    capture_output=True, text=True, timeout=60)
            if p.returncode != 0:
                return None
            _CACHE[image_id] = parse(p.stdout or "")
        return _CACHE[image_id]
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
