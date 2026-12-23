from koi import detect


def test_cpu_default_half_min_one():
    assert detect.verify_cpu_count("", 8) == "4"
    assert detect.verify_cpu_count("", 1) == "1"
    assert detect.verify_cpu_count("3", 8) == "3"


def test_parallel_verify_pytest_with_serial_fallback():
    out = detect.parallel_verify("python3 -m pytest -q", 4)
    assert "import xdist" in out and "pytest -q -n 4" in out and out.endswith("python3 -m pytest -q; fi")
    assert "-n 2" in detect.parallel_verify("pytest", "2")


def test_parallel_verify_leaves_others_alone():
    assert detect.parallel_verify("npm test", 4) == "npm test"
    assert detect.parallel_verify("pytest -n 2 -q", 4) == "pytest -n 2 -q"
    assert detect.parallel_verify("pytest -n4", 4) == "pytest -n4"


def test_related_tests_mapping():
    tests = ["tests/test_engine.py", "tests/test_engine_more.py", "tests/test_board.py", "tests/conftest.py"]
    assert detect.related_tests(["src/koi/engine.py", "README.md"], tests) == [
        "tests/test_engine.py", "tests/test_engine_more.py"]
    assert detect.related_tests(["tests/test_board.py"], tests) == ["tests/test_board.py"]
    assert detect.related_tests(["tests/conftest.py", "docs/x.md"], tests) == []


def test_related_first_composes_and_skips():
    full = detect.parallel_verify("pytest -q", 2)
    out = detect.related_first("pytest -q", ["tests/test_a.py"], full)
    assert out == f"pytest -q tests/test_a.py && {full}"
    assert detect.related_first("pytest -q", [], full) == full
    assert detect.related_first("npm test", ["tests/test_a.py"]) == "npm test"


def test_related_first_is_never_slower_than_it_helps():
    two, full = ["tests/test_a.py", "tests/test_b.py"], detect.parallel_verify("pytest -q", 8)
    out = detect.related_first("pytest -q", two, full, 8)
    assert out == f"{detect.parallel_verify('pytest -q tests/test_a.py tests/test_b.py', 8)} && {full}"
    many = [f"tests/test_{i}.py" for i in range(detect.RELATED_MAX + 1)]
    assert detect.related_first("pytest -q", many, full, 8) == full


def test_related_failure_in_parallel_stops_the_shell_command():
    import subprocess
    cmd = f"{detect.parallel_verify('pytest -q a', 8).replace('pytest -q a', 'false')} && echo full"
    assert subprocess.run(["bash", "-c", cmd], capture_output=True).stdout == b""


def test_env_prefixed_pytest_is_recognised():
    from koi import detect
    cmd = "PYTHONPATH=src python3 -m pytest -q"
    assert detect.is_pytest(cmd) and detect.is_pytest("A=1 B=x/y pytest")
    assert not detect.is_pytest("PYTHONPATH=src make test")
    assert detect.parallel_verify(cmd, 8) == (
        "if python3 -c 'import xdist' 2>/dev/null; then PYTHONPATH=src python3 -m pytest -q -n 8; "
        "else PYTHONPATH=src python3 -m pytest -q; fi")
    assert detect.related_first(cmd, ["tests/test_a.py"]).startswith(
        "PYTHONPATH=src python3 -m pytest -q tests/test_a.py && ")
