"""The failing tests koi finds in the output of the common test tools."""

import pytest

from koi import failed_tests, sweep

PYTEST = """FAILED tests/test_a.py::test_x[a b] - assert 1 == 2
ERROR tests/test_a.py::test_y - fixture 'z' not found
ERROR tests/test_b.py - ImportError: no module
2 failed, 9 passed in 3.10s
"""
UNITTEST = """F.
======================================================================
FAIL: test_x (tests.test_a.Foo.test_x)
----------------------------------------------------------------------
AssertionError: 1 != 2
======================================================================
ERROR: test_y (tests.test_a.Foo) (i=1)
----------------------------------------------------------------------
Ran 3 tests in 0.001s
"""
MAVEN = """[ERROR] Tests run: 3, Failures: 2, Errors: 0, Skipped: 0, Time elapsed: 0.05 s <<< FAILURE! -- in shop.CartTest
[ERROR] shop.CartTest.adds(int)[1] -- Time elapsed: 0.01 s <<< FAILURE!
[ERROR] pays(shop.CartTest)  Time elapsed: 0.012 sec  <<< ERROR!
"""
JUNIT = """Failures (1):
  JUnit Jupiter:CartTest:adds()
    MethodSource [className = 'shop.CartTest', methodName = 'adds', methodParameterTypes = '']
"""
GRADLE = """> Task :app:compileJava
> Task :app:test FAILED

CartTest > adds() FAILED
    org.opentest4j.AssertionFailedError at CartTest.java:9

> Task :lib:compileTestJava FAILED
"""
PHPUNIT = """There was 1 error:

1) Shop\\CartTest::pays
Error: Call to undefined function

--

There was 1 failure:

1) Shop\\CartTest::adds with data set #0 (1, 2)
Failed asserting that 3 matches 2.

--

There was 1 risky test:

1) Shop\\CartTest::nothing
"""
GO = """--- FAIL: TestAdd (0.00s)
    --- FAIL: TestAdd/zero (0.00s)
FAIL
FAIL\tshop/cart\t0.002s
ok  \tshop/ok\t0.001s
--- FAIL: TestAdd (0.01s)
FAIL\tshop/other\t0.003s
FAIL\tshop/broken [build failed]
"""
JEST = """PASS src/ok.test.js
FAIL src/cart.test.js (5.2 s)
  ● Console
  ● cart › adds two

    expect(received).toBe(expected)
FAIL src/broken.test.ts
  ● Test suite failed to run
Summary of all failing tests
FAIL src/cart.test.js
  ● cart › adds two (again)
"""
VITEST = " FAIL  src/cart.test.ts > cart > adds two\nAssertionError: expected 1 to be 2\n FAIL  src/bad.test.ts [ src/bad.test.ts ]\n"
TAP = """TAP version 13
    ok 1 - one
    not ok 2 - two
not ok 1 - cart
not ok 2 - later # TODO not written
not ok 3 - same
not ok 4 - same # time=3ms
ok 5 - fine
"""


@pytest.mark.parametrize("output, want", [
    (PYTEST, ["tests/test_a.py::test_x[a b]", "tests/test_a.py::test_y", "tests/test_b.py"]),
    (UNITTEST, ["test_x (tests.test_a.Foo.test_x)", "test_y (tests.test_a.Foo) (i=1)"]),
    (MAVEN, ["shop.CartTest.adds(int)[1]", "pays(shop.CartTest)"]),
    (JUNIT, ["shop.CartTest.adds()"]),
    ("1) adds(shop.CartTest)\njava.lang.AssertionError\n", ["adds(shop.CartTest)"]),
    (GRADLE, [":app:test CartTest > adds()", "task :lib:compileTestJava"]),
    (PHPUNIT, ["Shop\\CartTest::pays", "Shop\\CartTest::adds with data set #0 (1, 2)"]),
    (GO, ["shop/cart.TestAdd", "shop/cart.TestAdd/zero", "shop/other.TestAdd", "shop/broken"]),
    (JEST, ["src/cart.test.js › cart › adds two", "src/broken.test.ts › Test suite failed to run"]),
    (VITEST, ["src/cart.test.ts > cart > adds two", "src/bad.test.ts"]),
    (TAP, ["cart > two", "cart", "same", "same (2)"]),
    ("make: *** [Makefile:3: test] Error 1\n", []),
])
def test_the_names_each_tool_prints(output, want):
    assert failed_tests.names(output) == want
    coloured = "".join(f"\x1b[31m{line}\x1b[0m\r\n" for line in output.splitlines())
    assert failed_tests.names(coloured) == want


def test_a_sweep_reads_pytest_as_before_and_names_the_tests_of_other_tools():
    assert sweep.parse_failures(PYTEST) == ["tests/test_a.py::test_x[a b]", "tests/test_a.py::test_y"]
    assert sweep.parse_failures("ERROR tests/test_b.py - ImportError\n--- FAIL: TestAdd (0.0s)\n") != []
    assert sweep.parse_failures(GO)[0] == "shop/cart.TestAdd"
    assert sweep.parse_failures("boom") == [sweep.SUITE]


def test_failure_lines_without_what_differs_from_run_to_run():
    one = "2026-12-30T10:11:12Z ERROR at 0x7f3a in /tmp/ab12/x.c:14: `y` undeclared (3 ms)\nall is well\n"
    two = "2026-12-31T01:02:03.5Z ERROR at 0x11 in /tmp/zz/x.c:15: `y` undeclared (12 ms)\n"
    assert failed_tests.lines(one) == failed_tests.lines(two) != {}
    assert failed_tests.lines(one) != failed_tests.lines(two.replace("`y`", "`z`"))
    assert failed_tests.total("Tests: 3 failed, 2 passed\nErrors: 4") == 7


@pytest.mark.parametrize("output, want", [
    ("!!!! stopping after 1 failures !!!!", True),
    ("!!!! Interrupted: 1 error during collection !!!!", True),
    ("!!!! xdist.dsession.Interrupted: stopping after 1 failures !!!!", True),
    ("!!!! Interrupted: session stopped !!!!", True),
    ("panic: runtime error: index out of range", True),
    ("[INFO] shop-web ........................ SKIPPED", True),
    ("Tests run: 3, Failures: 1, Skipped: 1", False),
    (PYTEST, False),
])
def test_output_that_shows_an_early_stop(output, want):
    assert failed_tests.stopped_early(output) is want
