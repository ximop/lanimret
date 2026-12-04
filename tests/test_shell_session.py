"""Tests for the persistent Bash PTY ShellSession."""

from __future__ import annotations

import os
import threading

from lanimret.ansi import strip_ansi
from lanimret.shell_session import CommandResult, ShellSession


def _run_and_wait(session: ShellSession, cmd: str, timeout: float = 5.0) -> tuple[str, CommandResult]:
    chunks: list[str] = []
    done = threading.Event()
    result_box: list[CommandResult] = []

    def on_out(_run_id: str, text: str) -> None:
        chunks.append(text)

    def on_done(res: CommandResult) -> None:
        result_box.append(res)
        done.set()

    session.on_output = on_out
    session.on_command_finished = on_done
    session.run_command(cmd)
    assert done.wait(timeout=timeout), f"Command timed out: {cmd}"
    return strip_ansi("".join(chunks)), result_box[0]


def test_persistent_state_and_multiline_pipeline(tmp_path):
    session = ShellSession(cwd=str(tmp_path), load_user_rc=False)
    session.start()
    try:
        sub = tmp_path / "subdir"
        sub.mkdir()

        out, res = _run_and_wait(session, "export MY_VAR=hello_lanimret\ncd subdir")
        assert res.exit_code == 0
        assert os.path.realpath(res.cwd) == os.path.realpath(str(sub))

        out, res = _run_and_wait(
            session,
            'printf "b\\na\\nb\\n" \\\n  | sort \\\n  | uniq -c\necho "$MY_VAR"',
        )
        assert res.exit_code == 0
        assert "2 b" in out
        assert "1 a" in out
        assert "hello_lanimret" in out
    finally:
        session.close()


def test_nonzero_exit_code(tmp_path):
    session = ShellSession(cwd=str(tmp_path), load_user_rc=False)
    session.start()
    try:
        _, res = _run_and_wait(session, "false")
        assert res.exit_code == 1
    finally:
        session.close()


def test_interrupt_running_command(tmp_path):
    session = ShellSession(cwd=str(tmp_path), load_user_rc=False)
    session.start()
    try:
        done = threading.Event()
        result_box: list[CommandResult] = []
        started = threading.Event()

        def on_out(_run_id: str, text: str) -> None:
            if "STARTED" in text:
                started.set()

        def on_done(res: CommandResult) -> None:
            result_box.append(res)
            done.set()

        session.on_output = on_out
        session.on_command_finished = on_done
        session.run_command("echo STARTED; sleep 30")
        assert started.wait(timeout=3.0)
        session.interrupt()
        assert done.wait(timeout=4.0), "Interrupted command did not finish cleanly"
        assert result_box[0].exit_code != 0

        # Session must remain usable after Ctrl+C
        out, res = _run_and_wait(session, "echo STILL_ALIVE")
        assert res.exit_code == 0
        assert "STILL_ALIVE" in out
    finally:
        session.close()
