"""Tests for ANSI escape sequence parsing."""

from lanimret.ansi import AnsiStyle, TerminalOutput, parse_ansi, strip_ansi, xterm_256_to_hex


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


def test_apt_progress_redraw_keeps_package_log():
    output = TerminalOutput()
    output.feed("Unpacking package\r\n\x1b7\x1b[30;")
    output.feed("0f\x1b[42mProgress: [ 20%]\x1b8")
    assert output.progress[0].text == "Progress: [ 20%]"
    assert output.progress[0].style.bg == "#33d17a"

    output.feed("Setting up package\r\n\x1b7\x1b[30;0fProgress: [ 90%]\x1b8")
    assert output.progress[0].text == "Progress: [ 90%]"
    output.feed("\x1b[JDone\r\n")
    assert not output.progress
    assert ["".join(span.text for span in row) for row in output.lines] == [
        "Unpacking package\n", "Setting up package\n", "Done\n"
    ]


def test_streaming_carriage_return_replaces_current_line():
    output = TerminalOutput()
    output.feed("loading 10%\r")
    assert output.line[0].text == "loading 10%"
    output.feed("\x1b[")
    output.feed("Kloading 50%\r")
    output.feed("\ndone")
    assert "".join(span.text for span in output.lines[0]) == "loading 50%\n"
    assert output.line[0].text == "done"


def test_terminal_output_retains_first_and_last_hundred_lines():
    output = TerminalOutput()
    for number in range(1, 2001):
        output.feed(f"line {number}\r\n")
    output.feed("last line")
    output.commit_line(newline=False)

    assert len(output.lines) == 200
    assert output.dropped_lines == 1801
    assert output.head[0][0].text == "line 1"
    assert output.head[-1][0].text == "line 100"
    assert output.tail[0][0].text == "line 1902"
    assert output.tail[-1][0].text == "last line"
