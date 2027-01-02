"""The CPU and memory limit of a container, made visible inside it: `docker --cpus` limits CPU time only, so `nproc`
and `os.cpu_count()` still show every core of the computer and tools start far too many processes."""

from __future__ import annotations

import math

# What common tools read to choose how many processes or threads to start. `nproc` also obeys OMP_NUM_THREADS.
# MAKEFLAGS is left out on purpose: it would make a plain `make` run in parallel, which not every Makefile can.
VARIABLES = ("PYTEST_XDIST_AUTO_NUM_WORKERS", "PYTHON_CPU_COUNT", "OMP_NUM_THREADS", "GOMAXPROCS",
             "CARGO_BUILD_JOBS", "RAYON_NUM_THREADS", "CMAKE_BUILD_PARALLEL_LEVEL")


def cpu_count(cpus: str) -> int | None:
    """`runner.cpus` (a `docker --cpus` value) as a whole number of processes; None without a readable limit."""
    try:
        value = float(cpus)
    except ValueError:
        return None
    return max(1, math.ceil(value)) if 0 < value < math.inf else None


def exports(cpus: str) -> str:
    """Shell lines for the start of a container's script. A variable that is set already (by the project's image or a
    profile) keeps its value, and one set later (the test command, the app) replaces koi's."""
    n = cpu_count(cpus)
    if n is None:
        return ""
    return "".join(f'export {name}="${{{name}:-{n}}}"\n' for name in VARIABLES)


def prompt_line(runner) -> str:
    """The sentence an agent is told about its container (`runner` = the project's RunnerConfig); "" when there is
    nothing to tell."""
    if runner.kind != "docker":
        return ""
    n = cpu_count(runner.cpus)
    parts = [f"{runner.cpus} CPU{'' if runner.cpus == '1' else 's'}"] if n is not None else []
    if runner.memory:
        parts.append(f"{runner.memory} of memory")
    if not parts:
        return ""
    line = f"This container may use at most {' and '.join(parts)}."
    if n is not None:
        line += (f" `nproc`, `os.cpu_count()` and the like can show every core of the computer: start no more than "
                 f"{n} parallel process{'' if n == 1 else 'es'}.")
    return line
