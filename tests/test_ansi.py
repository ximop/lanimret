"""Tests for ANSI escape sequence parsing."""

from lanimret.ansi import AnsiStyle, parse_ansi, strip_ansi, xterm_256_to_hex


def test_plain_text():
    spans, style = parse_ansi("hello world\n")
    assert len(spans) == 1
    assert spans[0].text == "hello world\n"
    assert spans[0].style == AnsiStyle()
    assert style == AnsiStyle()


def test_standard_colors_and_bold():
    spans, final = parse_ansi("\x1b[1;31mERROR\x1b[0m: ok")
    assert len(spans) == 2
    assert spans[0].text == "ERROR"
    assert spans[0].style.bold is True
    assert spans[0].style.fg == "#e01b24"
    assert spans[1].text == ": ok"
    assert spans[1].style == AnsiStyle()
    assert final == AnsiStyle()


def test_256_and_truecolor():
    spans, _ = parse_ansi("\x1b[38;5;196mred256\x1b[38;2;10;20;30mrgb\x1b[0m")
    assert spans[0].text == "red256"
    assert spans[0].style.fg == xterm_256_to_hex(196)
    assert spans[1].text == "rgb"
    assert spans[1].style.fg == "#0a141e"


def test_carriage_return_progress_collapse():
    assert strip_ansi("loading 10%\rloading 50%\rloading 100%\r\ndone") == "loading 100%\ndone"


def test_strip_non_sgr_sequences():
    assert strip_ansi("\x1b]0;Window Title\x07\x1b[2Khello") == "hello"
