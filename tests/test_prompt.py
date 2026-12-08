import pytest

from koi import prompt


def feed(*answers):
    it = iter(answers)
    return lambda p: next(it)


def test_ask():
    assert prompt.ask("Q", "d", feed("")) == "d"
    assert prompt.ask("Q", "d", feed(" x ")) == "x"
    assert prompt.ask("Q", "", feed("")) == ""


def test_multiline():
    assert prompt.ask_multiline("D", feed("a", "b", "")) == "a\nb"
    assert prompt.ask_multiline("D", feed("")) == ""


def test_confirm_reasks():
    assert prompt.confirm("Q", True, feed("")) is True
    assert prompt.confirm("Q", False, feed("")) is False
    assert prompt.confirm("Q", False, feed("maybe", "YES")) is True
    assert prompt.confirm("Q", True, feed("n")) is False


def test_choose(capsys):
    assert prompt.choose("P", ["a", "b"], input_fn=feed("x", "0", "3", "2")) == 1
    assert prompt.choose("P", ["a", "b"], default=0, input_fn=feed("")) == 0
    assert "1) a" in capsys.readouterr().out
    with pytest.raises(ValueError):
        prompt.choose("P", [])


@pytest.mark.parametrize("exc", [EOFError, KeyboardInterrupt])
def test_cancel_exit_130(exc, capsys):
    def boom(p):
        raise exc

    for fn in (lambda: prompt.ask("Q", "", boom), lambda: prompt.confirm("Q", False, boom),
               lambda: prompt.choose("P", ["a"], input_fn=boom), lambda: prompt.ask_multiline("D", boom)):
        with pytest.raises(SystemExit) as e:
            fn()
        assert e.value.code == 130
    assert "cancelled" in capsys.readouterr().err


def test_interactive(monkeypatch):
    class A:
        no_input = True

    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    assert prompt.interactive(None) and not prompt.interactive(A())
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    assert not prompt.interactive(None)
