"""The names of failing tests in the output of a test command (pure, no AI): pytest, unittest, JUnit and Maven, Gradle,
PHPUnit, Go, Jest and Vitest, TAP. When a tool names none, `lines` gives its failure lines in a form that can be compared."""

from __future__ import annotations

import re
from collections import Counter
from typing import Iterator

_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_PYTEST = re.compile(r"^(?:FAILED|ERROR)\s+(\S+?::\S.*?)(?:\s+-\s.*)?$", re.M)
_PYTEST_FILE = re.compile(r"^ERROR (\S+\.py)(?:\s+-\s.*)?$", re.M)  # it could not be imported: none of its tests ran
_UNITTEST = re.compile(r"^={20,}\n(?:FAIL|ERROR): (.+)$", re.M)
_SUREFIRE = re.compile(r"(?:\[ERROR\]\s+)?(\S.*?)(?:\s+--)?$")  # the part before `Time elapsed:`
_JUNIT_CONSOLE = re.compile(r"MethodSource \[className = '([^']+)', methodName = '([^']+)', methodParameterTypes = '([^']*)'\]")
_NUMBERED = re.compile(r"^\d+\) (\S.*)$")
_JUNIT4 = re.compile(r"\S+\([\w.$]+\)$")
_PHPUNIT = re.compile(r"[\w\\]+::\w+")
_PHPUNIT_HEAD = re.compile(r"^There (?:was|were) \d+ (?:PHPUnit )?(?:test runner )?(\w+)")
_GRADLE_TASK = re.compile(r"^> Task (\S+)( FAILED)?")
_GRADLE = re.compile(r"^(\S.*? > .+?) FAILED$")
_GO = re.compile(r"^\s*--- FAIL: (\S+)")
_GO_PACKAGE = re.compile(r"^(FAIL|ok  )\t(\S+)")
_JS_FILE = re.compile(r"^\s*(PASS|FAIL)\s+(?:\S+\s+)??(\S+\.[cm]?[jt]sx?)(?: > (.+))?(?:\s.*)?$")
_JEST = re.compile(r"^\s+● (.+)$")
_JEST_AGAIN = "Summary of all failing tests"  # Jest repeats every failure below it when there are many test files
_TAP = re.compile(r"^(\s*)(not ok|ok)\b(?:\s+\d+)?(?:\s+-)?\s*(.*)$")


def clean(output: str) -> str:
    """Without terminal colours and with plain line ends."""
    return _ANSI.sub("", output).replace("\r\n", "\n")


def _unique(names) -> list[str]:
    return list(dict.fromkeys(names))


def pytest_ids(output: str) -> list[str]:
    """Test ids from pytest `-q` lines `FAILED path::name - ...`."""
    return _unique(m.group(1).strip() for m in _PYTEST.finditer(output))


def pytest_names(output: str) -> list[str]:
    """`pytest_ids` and the test files pytest could not import; both can be given to pytest again."""
    return pytest_ids(output) + _unique(_PYTEST_FILE.findall(output))


def _surefire(lines: list[str]) -> Iterator[str]:
    """Maven: `[ERROR] shop.CartTest.adds -- Time elapsed: 0.01 s <<< FAILURE!`; the line of the whole class is left out."""
    for line in lines:
        before, found, after = line.partition("Time elapsed:")
        if found and ("<<< FAILURE!" in after or "<<< ERROR!" in after) and "Tests run:" not in before:
            if m := _SUREFIRE.match(before.strip()):
                yield m.group(1)


def _numbered(lines: list[str]) -> Iterator[str]:
    """`1) name` of PHPUnit (only its errors and failures, not its warnings or skipped tests) and JUnit 4."""
    section = ""
    for line in lines:
        if head := _PHPUNIT_HEAD.match(line):
            section = head.group(1)
        elif m := _NUMBERED.match(line):
            name = m.group(1).strip()
            if _JUNIT4.fullmatch(name) or (_PHPUNIT.match(name) and section.startswith(("error", "failure"))):
                yield name


def _gradle(lines: list[str]) -> Iterator[str]:
    """Tests with their task; a failed task without a failed test (it does not compile) by its own name."""
    task, failed, named = "", [], set()
    for line in lines:
        if m := _GRADLE_TASK.match(line):
            task = m.group(1)
            if m.group(2):
                failed.append(task)
        elif line.endswith(" FAILED") and (m := _GRADLE.match(line)):
            named.add(task)
            yield f"{task} {m.group(1)}".strip()
    yield from (f"task {t}" for t in failed if t not in named)


def _go(lines: list[str]) -> Iterator[str]:
    """Go names the package after its tests: two packages may have a test of the same name."""
    tests: list[str] = []
    for line in lines:
        if m := _GO.match(line):
            tests.append(m.group(1))
        elif m := _GO_PACKAGE.match(line):
            if m.group(1) == "FAIL":  # without a test: it does not build, or it crashed
                yield from (f"{m.group(2)}.{t}" for t in tests) if tests else (m.group(2),)
            tests = []
    yield from tests


def _js(lines: list[str]) -> Iterator[str]:
    """Jest: `FAIL file`, then `● suite › test`. Vitest: `FAIL file > suite > test`."""
    file, named = "", True
    for line in lines:
        if _JEST_AGAIN in line:
            break
        if m := _JS_FILE.match(line):
            if not named:
                yield file
            failed = m.group(1) == "FAIL"
            file, named = m.group(2) if failed else "", True
            if failed and m.group(3):
                yield f"{file} > {m.group(3).strip()}"
                file = ""
            elif failed:
                named = False
        elif file and (m := _JEST.match(line)) and m.group(1).strip() != "Console":
            named = True
            yield f"{file} › {m.group(1).strip()}"
    if not named:
        yield file


def _tap(lines: list[str]) -> list[str]:
    """A nested test is printed before the test it belongs to, so this reads backwards. The same name twice counts twice."""
    found, above = [], []
    for line in reversed(lines):
        if not (m := _TAP.match(line)):
            continue
        indent, state = len(m.group(1).expandtabs(4)), m.group(2)
        text, _, note = m.group(3).partition(" # ")
        while above and above[-1][0] >= indent:
            above.pop()
        above.append((indent, text.strip() or "test without a name"))
        if state == "not ok" and not note.strip().upper().startswith(("TODO", "SKIP")):
            found.append(" > ".join(name for _, name in above))
    seen: Counter[str] = Counter()
    out = []
    for name in reversed(found):
        seen[name] += 1
        out.append(name if seen[name] == 1 else f"{name} ({seen[name]})")
    return out


def names(output: str) -> list[str]:
    """Every failing test any of the known tools names, each once: a command may run several tools."""
    text = clean(output)
    rows = text.split("\n")
    return _unique([
        *pytest_names(text),
        *(m.group(1).strip() for m in _UNITTEST.finditer(text)),
        *(f"{cls}.{name}({args})" for cls, name, args in _JUNIT_CONSOLE.findall(text)),
        *_surefire(rows), *_numbered(rows), *_gradle(rows), *_go(rows), *_js(rows), *_tap(rows)])


# ------------------------------------------------------------------ output that names no test
_FAILURE = re.compile(r"\b(?:errors?|fail(?:ed|ures?|ing|s)?|fatal|panic(?:ked)?|traceback|undefined|cannot|not found|"
                      r"denied|segmentation fault|aborted|killed|assert\w*|\w*(?:error|exception|failure))\b|[✗✘✖×]", re.I)
_COUNT = re.compile(r"\b(\d+) (?:\w+ )?(?:errors?|fail(?:ed|ures?|ing|s)?)\b|\b(?:errors?|fail(?:ed|ures?|ing|s)?)\s*[:=]\s*(\d+)",
                    re.I)
_NOISE = (
    (re.compile(r"(?:/private)?(?:/tmp|/var/tmp|/var/folders)/[^\s:'\")]+"), "<tmp>"),
    (re.compile(r"\d{4}-\d\d-\d\d(?:[T ][\d:.,]+)?(?:Z|[+-]\d\d:?\d\d)?"), "<time>"),
    (re.compile(r"\b0x[0-9a-fA-F]+\b"), "<address>"),
    (re.compile(r"\b(?=[0-9a-f-]*\d)[0-9a-f][0-9a-f-]{6,}\b"), "<id>"),
    (re.compile(r"(?<![A-Za-z_])\d+(?:[.,:]\d+)*"), "#"),
)


def lines(output: str) -> dict[str, int]:
    """The failure lines without what differs from run to run (numbers, times, addresses, temporary paths) and how
    often each one is there."""
    found: Counter[str] = Counter()
    for row in clean(output).split("\n"):
        if _FAILURE.search(row):
            for pattern, word in _NOISE:
                row = pattern.sub(word, row)
            found[" ".join(row.split())[:300]] += 1
    return dict(found)


def total(output: str) -> int:
    """The sum of every number of failures the output states (`3 failed`, `Errors: 2`)."""
    return sum(int(a or b) for a, b in _COUNT.findall(clean(output)))


# ------------------------------------------------------------------ did it run everything
_STOPPED = re.compile(r"stopping after \d+ failures|Interrupted: \d+ error"  # pytest
                      r"|^panic: "  # Go: the other tests of the package did not run
                      r"|^\[INFO\] .*\.{3,} SKIPPED"  # Maven: the modules after the one that failed
                      r"|^Bail out!", re.M)  # TAP


def stopped_early(output: str) -> bool:
    """Whether the output shows that tests did not run because of an earlier failure."""
    return bool(_STOPPED.search(clean(output)))
