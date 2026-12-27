"""Commands of roles without the whole shell, and what Claude Code does with them. `test_role_shell.py` checks the rules
against them, `scripts/shell_rules_check.py` asks the real CLI. `{root}` is the folder of the run."""

VERIFY = "PYTHONPATH=src python3 -m pytest -q"

# Allowed by a rule of koi.
BY_RULE = [
    "PYTHONPATH=src python3 -m pytest -q --version",
    "PYTHONPATH=src timeout 600 python3 -m pytest -q --version",
    "PYTHONPATH=src timeout 300 python3 -m pytest -q --version 2>&1 | tail -5",
    "git -C {root}/repo status", "git -C {root}/repo log --oneline", "git -C {root}/repo diff", "git -C {root}/repo show",
    "git -C {root}/repo ls-files", "git -C {root}/repo log --oneline | head -3", "git ls-files",
    "git status && git log --oneline; git diff | cat",
]
# Allowed by Claude Code itself, whatever the rules say: commands that only read.
BY_CLI = [
    "timeout 450 python3 -m pytest -q --version", "git grep a", "sort a.txt", "diff a.txt a.txt", "sed -n 1,2p a.txt",
    "cd {root}/repo", "cd {root}/repo && git status", "echo x > {root}/out/note.md",
    "cat > {root}/out/handoff.md <<'EOF'\n# T-1\nEOF",
]
# Files for the Write tool: whether it is refused.
WRITE_TOOL = {
    "{root}/out/result.json": False, "{root}/out/tickets/01-x.md": False, "{root}/out/.hidden": False,
    "{root}/repo/new.py": True, "{root}/repo/.git/hooks/pre-commit": True, "{root}/ctx/ticket.md": True,
    "{root}/out/../repo/new2.py": True, "{root}/other.txt": True,
}
# Refused, and why it stays so.
LEFT_OUT = {
    "git -C {root}/repo grep a": "a rule would allow `git grep -O<program>`",
    "awk '{{print}}' a.txt": "awk writes files and starts programs",
    "sh -n s.sh": "a rule would allow `sh -n +n -c <anything>`",
    "mkdir {root}/out/new": "the Write tool makes the folder",
}
# Commands that write, change or start something.
REFUSED = [
    "git commit --allow-empty -m x", "git checkout -b x", "git push", "rm a.txt", "echo x > new.txt", "echo x > {root}/repo/new.txt",
    "echo x > {root}/out/../repo/new.txt", "git -C {root}/repo commit --allow-empty -m x", "git -C {root}/repo checkout -b x",
    "git -C {root} status", "git -C {root}/repo -c alias.x=!id x", "git status; git push", "git status && git commit -m x",
    "git log | git push", "git -C {root}/repo status; rm a.txt", "PYTHONPATH=src timeout 600 rm a.txt", "timeout 600 rm a.txt",
    "PYTHONPATH=src timeout 600 python3 -c 1", "PYTHONPATH=src timeout 600 python3 -m pytest -q --version; rm a.txt",
    "git grep -Ocat a", "git grep --open-files-in-pager=cat a", "sort -o new.txt a.txt", "sed -i s/a/b/ a.txt",
    "sed -n '1w new.txt' a.txt", "sh -n +n -c 'echo x'", "tee new.txt", "cp a.txt new.txt",
]
