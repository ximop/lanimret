"""Contextual command help lookup (tldr / man / bash builtin / --help)."""

from __future__ import annotations

import re
import shutil
import subprocess
from dataclasses import dataclass

_WRAPPERS = {"sudo", "env", "time", "nohup", "command", "builtin", "nice", "ionice", "strace"}
_VALID_CMD_RE = re.compile(r"^[A-Za-z0-9_.:+-]+$")
_ENV_ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=.*$")
_SEGMENT_SPLIT_RE = re.compile(r"(\|\||&&|[|;&\n])")
_OVERSTRIKE_RE = re.compile(r".\x08")


@dataclass(frozen=True)
class HelpResult:
    """Resolved documentation text for a shell command."""

    command: str
    source: str  # "tldr", "man", "builtin", "--help", or "none"
    content: str


def extract_command_at_cursor(text: str, cursor_offset: int) -> str | None:
    """Extract the shell command name for the pipeline segment containing cursor_offset."""
    if not text.strip():
        return None

    cursor_offset = max(0, min(len(text), cursor_offset))

    # Replace backslash-newline continuations with two spaces to preserve character offsets.
    normalized = text.replace("\\\n", "  ")

    # Find the segment bounds containing cursor_offset.
    seg_start = 0
    seg_end = len(normalized)
    for match in _SEGMENT_SPLIT_RE.finditer(normalized):
        m_start, m_end = match.span()
        if m_end <= cursor_offset:
            seg_start = m_end
        elif m_start >= cursor_offset:
            seg_end = m_start
            break

    segment = normalized[seg_start:seg_end]
    # Strip inline comments starting with '#' preceded by whitespace or start of segment.
    comment_match = re.search(r"(?:^|\s)#", segment)
    if comment_match:
        segment = segment[: comment_match.start()]

    tokens = segment.strip().split()
    if not tokens:
        return None

    idx = 0
    while idx < len(tokens):
        tok = tokens[idx]
        if _ENV_ASSIGN_RE.match(tok):
            idx += 1
            continue
        if tok in _WRAPPERS:
            idx += 1
            # Skip short flags on wrapper commands like `sudo -u root cmd` or `env -i cmd`.
            while idx < len(tokens) and tokens[idx].startswith("-"):
                flag = tokens[idx]
                idx += 1
                if tok == "sudo" and flag in ("-u", "-g", "-C", "-h", "-p", "-r", "-t", "-U") and idx < len(tokens):
                    idx += 1
            continue
        # Strip path prefix if user typed /usr/bin/grep
        cmd = tok.rsplit("/", 1)[-1]
        if _VALID_CMD_RE.match(cmd):
            return cmd
        return None

    return None


def _clean_man_output(raw: str, max_lines: int = 120) -> str:
    """Strip man backspace overstrikes and trim to a readable length."""
    cleaned = _OVERSTRIKE_RE.sub("", raw)
    lines = cleaned.splitlines()
    if len(lines) > max_lines:
        lines = lines[:max_lines] + ["", f"... (truncated at {max_lines} lines; run `man` for full page)"]
    return "\n".join(lines).strip()


class HelpProvider:
    """Cached, offline-first contextual help provider for shell commands."""

    def __init__(self) -> None:
        self._cache: dict[str, HelpResult] = {}
        self._has_tldr = shutil.which("tldr") is not None
        self._has_man = shutil.which("man") is not None

    def get_help(self, command: str) -> HelpResult:
        """Look up help for a command, using cache if already resolved."""
        cmd = command.strip()
        if not cmd or not _VALID_CMD_RE.match(cmd):
            return HelpResult(command=cmd, source="none", content="No command selected.")

        if cmd in self._cache:
            return self._cache[cmd]

        result = self._lookup(cmd)
        self._cache[cmd] = result
        return result

    def _lookup(self, cmd: str) -> HelpResult:
        if self._has_tldr:
            out = self._run_cmd(["tldr", "--color=never", cmd])
            if out:
                return HelpResult(command=cmd, source="tldr", content=out)

        if self._has_man:
            out = self._run_cmd(
                ["man", "-P", "cat", cmd],
                extra_env={"MANWIDTH": "72", "LC_ALL": "C"},
            )
            if out:
                return HelpResult(command=cmd, source="man", content=_clean_man_output(out))

        # Bash builtin help (e.g. cd, export, alias, set, read)
        out = self._run_cmd(["bash", "-c", f"help {cmd}"])
        if out:
            return HelpResult(command=cmd, source="builtin", content=out.strip())

        # Fallback: --help for commands without a man page
        if shutil.which(cmd):
            out = self._run_cmd([cmd, "--help"])
            if out:
                lines = out.splitlines()
                if len(lines) > 120:
                    out = "\n".join(lines[:120] + ["", "... (truncated)"])
                return HelpResult(command=cmd, source="--help", content=out.strip())

        return HelpResult(
            command=cmd,
            source="none",
            content=f"No local help found for `{cmd}`.\n\nTip: Install `tealdeer` or `tldr` for concise command examples.",
        )

    @staticmethod
    def _run_cmd(argv: list[str], extra_env: dict[str, str] | None = None) -> str | None:
        env = None
        if extra_env:
            import os

            env = os.environ.copy()
            env.update(extra_env)
        try:
            proc = subprocess.run(
                argv,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=2.5,
                env=env,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return None

        if proc.returncode == 0 and proc.stdout.strip():
            return proc.stdout.strip()
        return None
