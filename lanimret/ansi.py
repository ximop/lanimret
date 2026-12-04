"""ANSI escape sequence parser for rendering styled terminal output."""

from __future__ import annotations

import re
from collections import deque
from dataclasses import dataclass

# Catppuccin-inspired / Adwaita-friendly 16-color ANSI palette (works well on dark backgrounds)
ANSI_STANDARD_COLORS = {
    0: "#2e3436",  # black
    1: "#e01b24",  # red
    2: "#33d17a",  # green
    3: "#f6d32d",  # yellow
    4: "#3584e4",  # blue
    5: "#c061cb",  # magenta
    6: "#00b4d8",  # cyan
    7: "#deddda",  # white
}

ANSI_BRIGHT_COLORS = {
    0: "#5e5c64",  # bright black
    1: "#f66151",  # bright red
    2: "#57e389",  # bright green
    3: "#f9f06b",  # bright yellow
    4: "#62a0ea",  # bright blue
    5: "#dc8add",  # bright magenta
    6: "#48cae4",  # bright cyan
    7: "#ffffff",  # bright white
}


def xterm_256_to_hex(n: int) -> str:
    """Convert an xterm 256-color index (0..255) to a #rrggbb hex string."""
    if n < 0:
        n = 0
    elif n > 255:
        n = 255

    if n < 8:
        return ANSI_STANDARD_COLORS[n]
    if n < 16:
        return ANSI_BRIGHT_COLORS[n - 8]
    if n < 232:
        idx = n - 16
        b = idx % 6
        g = (idx // 6) % 6
        r = idx // 36
        levels = (0, 95, 135, 175, 215, 255)
        return f"#{levels[r]:02x}{levels[g]:02x}{levels[b]:02x}"
    gray = 8 + (n - 232) * 10
    return f"#{gray:02x}{gray:02x}{gray:02x}"


@dataclass(frozen=True)
class AnsiStyle:
    """Immutable text style state for a span of terminal output."""

    fg: str | None = None
    bg: str | None = None
    bold: bool = False
    dim: bool = False
    italic: bool = False
    underline: bool = False


@dataclass(frozen=True)
class StyledSpan:
    """A contiguous piece of text sharing a single AnsiStyle."""

    text: str
    style: AnsiStyle


# Matches:
#  - CSI sequences: ESC [ <params> <final byte>
#  - OSC sequences: ESC ] ... (BEL or ST)
#  - Single-char ESC sequences (e.g. ESC ( B)
_ESCAPE_RE = re.compile(
    r"\x1b(?:"
    r"\[([0-9;?]*)([A-Za-z])"
    r"|\][^\x07\x1b]*(?:\x07|\x1b\\)"
    r"|[()][0-9A-Za-z]"
    r"|[=>78DEMc]"
    r")"
)


def _apply_sgr(style: AnsiStyle, params_str: str) -> AnsiStyle:
    """Apply an SGR (ESC[...m) parameter string to an AnsiStyle."""
    if not params_str:
        return AnsiStyle()

    parts = [int(p) if p.isdigit() else 0 for p in params_str.split(";")]
    fg = style.fg
    bg = style.bg
    bold = style.bold
    dim = style.dim
    italic = style.italic
    underline = style.underline

    i = 0
    while i < len(parts):
        code = parts[i]
        if code == 0:
            fg = None
            bg = None
            bold = False
            dim = False
            italic = False
            underline = False
        elif code == 1:
            bold = True
        elif code == 2:
            dim = True
        elif code == 3:
            italic = True
        elif code == 4:
            underline = True
        elif code == 22:
            bold = False
            dim = False
        elif code == 23:
            italic = False
        elif code == 24:
            underline = False
        elif 30 <= code <= 37:
            fg = ANSI_STANDARD_COLORS[code - 30]
        elif code == 39:
            fg = None
        elif 40 <= code <= 47:
            bg = ANSI_STANDARD_COLORS[code - 40]
        elif code == 49:
            bg = None
        elif 90 <= code <= 97:
            fg = ANSI_BRIGHT_COLORS[code - 90]
        elif 100 <= code <= 107:
            bg = ANSI_BRIGHT_COLORS[code - 100]
        elif code in (38, 48):
            is_fg = code == 38
            if i + 2 < len(parts) and parts[i + 1] == 5:
                color = xterm_256_to_hex(parts[i + 2])
                if is_fg:
                    fg = color
                else:
                    bg = color
                i += 2
            elif i + 4 < len(parts) and parts[i + 1] == 2:
                r = max(0, min(255, parts[i + 2]))
                g = max(0, min(255, parts[i + 3]))
                b = max(0, min(255, parts[i + 4]))
                color = f"#{r:02x}{g:02x}{b:02x}"
                if is_fg:
                    fg = color
                else:
                    bg = color
                i += 4
        i += 1

    return AnsiStyle(
        fg=fg,
        bg=bg,
        bold=bold,
        dim=dim,
        italic=italic,
        underline=underline,
    )


def normalize_carriage_returns(text: str) -> str:
    """Normalize CRLF to LF and collapse bare CR progress updates on a line."""
    text = text.replace("\r\n", "\n")
    if "\r" not in text:
        return text
    lines = text.split("\n")
    cleaned = [line.rsplit("\r", 1)[-1] for line in lines]
    return "\n".join(cleaned)


def parse_ansi(text: str, initial_style: AnsiStyle | None = None) -> tuple[list[StyledSpan], AnsiStyle]:
    """Parse ANSI escape sequences into a list of StyledSpan and return the final style."""
    text = normalize_carriage_returns(text)
    style = initial_style or AnsiStyle()
    spans: list[StyledSpan] = []

    pos = 0
    for match in _ESCAPE_RE.finditer(text):
        start, end = match.span()
        if start > pos:
            chunk = text[pos:start]
            if spans and spans[-1].style == style:
                spans[-1] = StyledSpan(spans[-1].text + chunk, style)
            else:
                spans.append(StyledSpan(chunk, style))

        csi_params, csi_final = match.group(1), match.group(2)
        if csi_final == "m":
            style = _apply_sgr(style, csi_params or "")
        pos = end

    if pos < len(text):
        chunk = text[pos:]
        if spans and spans[-1].style == style:
            spans[-1] = StyledSpan(spans[-1].text + chunk, style)
        else:
            spans.append(StyledSpan(chunk, style))

    return spans, style


def strip_ansi(text: str) -> str:
    """Return plain text with all ANSI escape sequences removed."""
    spans, _ = parse_ansi(text)
    return "".join(span.text for span in spans)


# Tokenize complete controls separately from printable runs. A trailing partial
# escape is held until the next PTY chunk.
_OUTPUT_TOKEN_RE = re.compile(
    r"\x1b\[([0-?]*)([ -/]*)([@-~])"
    r"|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)"
    r"|\x1b(?![\[\]])[ -/]*[0-~]"
    r"|[\r\n]|[^\x1b\r\n]+"
)


RETAINED_EDGE_LINES = 100
MAX_ROW_CHARS = 4096


class TerminalOutput:
    """Collect a transcript and the mutable rows shown during a command."""

    def __init__(self) -> None:
        self.head: list[list[StyledSpan]] = []
        self.tail: deque[list[StyledSpan]] = deque(maxlen=RETAINED_EDGE_LINES)
        self.total_lines = 0
        self.line: list[StyledSpan] = []
        self.progress: list[StyledSpan] = []
        self._style = AnsiStyle()
        self._saved_style: AnsiStyle | None = None
        self._drawing_progress = False
        self._carriage_return = False
        self._pending = ""

    @property
    def lines(self) -> list[list[StyledSpan]]:
        return [*self.head, *self.tail]

    @property
    def dropped_lines(self) -> int:
        return self.total_lines - len(self.head) - len(self.tail)

    def commit_line(self, newline: bool = True) -> None:
        if newline:
            self.line.append(StyledSpan("\n", self._style))
        if not self.line:
            return
        if len(self.head) < RETAINED_EDGE_LINES:
            self.head.append(self.line)
        else:
            self.tail.append(self.line)
        self.total_lines += 1
        self.line = []

    def feed(self, chunk: str) -> None:
        text = self._pending + chunk
        offset = 0
        while match := _OUTPUT_TOKEN_RE.match(text, offset):
            self._apply_token(match.group(), match.group(1), match.group(3))
            offset = match.end()
        self._pending = text[offset:] if len(text) - offset <= MAX_ROW_CHARS else ""

    def _apply_token(self, token: str, params: str | None, final: str | None) -> None:
        if token in ("\x1b7", "\x1b[s"):
            self._saved_style = self._style
        elif token in ("\x1b8", "\x1b[u"):
            if self._saved_style is not None:
                self._style = self._saved_style
            self._saved_style = None
            self._drawing_progress = False
        elif final in ("H", "f") and self._saved_style is not None:
            # APT saves the log cursor, draws a status row, then restores it.
            self._drawing_progress = True
            self.progress.clear()
        elif final == "m":
            self._style = _apply_sgr(self._style, params or "")
        elif final == "J" and params in ("", "0"):
            self.progress.clear()
        else:
            row = self.progress if self._drawing_progress else self.line
            if token == "\r":
                self._carriage_return = True
            elif token == "\n":
                self._carriage_return = False
                if not self._drawing_progress:
                    self.commit_line()
            elif final == "K" and (params == "2" or self._carriage_return):
                row.clear()
                self._carriage_return = False
            elif not token.startswith("\x1b"):
                if self._carriage_return:
                    row.clear()
                    self._carriage_return = False
                remaining = MAX_ROW_CHARS - sum(len(span.text) for span in row)
                if remaining > 0:
                    if len(token) > remaining:
                        token = token[:remaining - 1] + "…"
                    row.append(StyledSpan(token, self._style))
