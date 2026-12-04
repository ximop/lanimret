"""Persistent Bash PTY session with OSC 133 command boundary tracking."""

from __future__ import annotations

import codecs
import fcntl
import os
import pty
import re
import select
import shlex
import signal
import struct
import tempfile
import termios
import threading
import time
from dataclasses import dataclass
from typing import Callable

# OSC 133 markers emitted by our bash init script:
#   ESC ] 133 ; A ; READY ; <pwd> BEL
#   ESC ] 133 ; C ; <run_id> BEL
#   ESC ] 133 ; D ; <run_id> ; <exit_code> ; <pwd> BEL
_OSC_133_RE = re.compile(r"\x1b\]133;([^\x07]*)\x07")
_ALT_SCREEN_ENTER = "\x1b[?1049h"
_ALT_SCREEN_EXIT = "\x1b[?1049l"

_RCFILE_TEMPLATE = r'''
if [ "{load_user_rc}" = "1" ] && [ -f "$HOME/.bashrc" ]; then
    source "$HOME/.bashrc" >/dev/null 2>&1 || true
fi

shopt -s expand_aliases 2>/dev/null || true
export TERM="xterm-256color"
export COLORTERM="truecolor"
# The notebook scrolls and previews APT output itself.
export APT_PAGER=cat
export PS1=""
export PS2=""
export PS3=""
export PS4=""
unset PROMPT_COMMAND

__lanimret_active_id=""

__lanimret_prompt_fallback() {{
    if [ -n "$__lanimret_active_id" ]; then
        local __interrupted_id="$__lanimret_active_id"
        __lanimret_active_id=""
        stty -echo 2>/dev/null || true
        printf '\033]133;D;%s;130;%s\007' "$__interrupted_id" "$PWD"
    fi
}}

PROMPT_COMMAND="__lanimret_prompt_fallback"

__lanimret_run() {{
    local __cmd_file="$1"
    __lanimret_active_id="$2"
    printf '\033]133;C;%s\007' "$__lanimret_active_id"
    stty echo 2>/dev/null || true
    source "$__cmd_file"
    local __rc=$?
    stty -echo 2>/dev/null || true
    local __done_id="$__lanimret_active_id"
    __lanimret_active_id=""
    printf '\033]133;D;%s;%d;%s\007' "$__done_id" "$__rc" "$PWD"
}}

stty -echo 2>/dev/null || true
printf '\033]133;A;READY;%s\007' "$PWD"
'''


@dataclass
class CommandResult:
    """Final status of a completed command execution."""

    run_id: str
    exit_code: int
    cwd: str
    duration_s: float


class ShellSession:
    """Manages a persistent interactive Bash process inside a real PTY.

    Commands are executed via `source` on a temporary script file so multi-line
    pipelines, quotes, heredocs, `cd`, `export`, and aliases all work cleanly
    in the live shell without echo or PS2 noise.
    """

    def __init__(
        self,
        cwd: str | None = None,
        load_user_rc: bool = True,
        on_output: Callable[[str, str], None] | None = None,
        on_command_finished: Callable[[CommandResult], None] | None = None,
        on_cwd_changed: Callable[[str], None] | None = None,
        on_alt_screen: Callable[[bool], None] | None = None,
        on_session_closed: Callable[[], None] | None = None,
    ) -> None:
        self._initial_cwd = cwd or os.getcwd()
        self._cwd = self._initial_cwd
        self._load_user_rc = load_user_rc

        self.on_output = on_output
        self.on_command_finished = on_command_finished
        self.on_cwd_changed = on_cwd_changed
        self.on_alt_screen = on_alt_screen
        self.on_session_closed = on_session_closed

        self._master_fd: int | None = None
        self._child_pid: int | None = None
        self._reader_thread: threading.Thread | None = None
        self._stop_event = threading.Event()
        self._ready_event = threading.Event()

        self._lock = threading.Lock()
        self._run_counter = 0
        self._active_run_id: str | None = None
        self._active_start_time: float = 0.0
        self._active_cmd_file: str | None = None
        self._in_command_output = False
        self._in_alt_screen = False
        self._temp_dir = tempfile.mkdtemp(prefix="lanimret_")
        self._rcfile_path: str | None = None

    @property
    def cwd(self) -> str:
        with self._lock:
            return self._cwd

    @property
    def is_running_command(self) -> bool:
        with self._lock:
            return self._active_run_id is not None

    @property
    def is_alive(self) -> bool:
        return self._child_pid is not None and self._master_fd is not None and not self._stop_event.is_set()

    def start(self, timeout: float = 5.0) -> None:
        """Spawn the persistent bash PTY and wait until it signals ready."""
        if self._child_pid is not None:
            return

        self._stop_event.clear()
        self._ready_event.clear()

        rc_content = _RCFILE_TEMPLATE.format(load_user_rc="1" if self._load_user_rc else "0")
        self._rcfile_path = os.path.join(self._temp_dir, "init.bashrc")
        with open(self._rcfile_path, "w", encoding="utf-8") as f:
            f.write(rc_content)

        master_fd, slave_fd = pty.openpty()
        self._set_winsize(master_fd, rows=30, cols=100)

        pid = os.fork()
        if pid == 0:
            # Child process
            try:
                os.setsid()
                fcntl.ioctl(slave_fd, termios.TIOCSCTTY, 0)
                os.dup2(slave_fd, 0)
                os.dup2(slave_fd, 1)
                os.dup2(slave_fd, 2)
                if slave_fd > 2:
                    os.close(slave_fd)
                os.close(master_fd)

                if os.path.isdir(self._initial_cwd):
                    os.chdir(self._initial_cwd)

                env = os.environ.copy()
                env["TERM"] = "xterm-256color"
                env["COLORTERM"] = "truecolor"
                env["HISTCONTROL"] = "ignorespace"
                os.execvpe("bash", ["bash", "--rcfile", self._rcfile_path, "-i"], env)
            except BaseException:
                os._exit(127)

        # Parent process
        os.close(slave_fd)
        self._master_fd = master_fd
        self._child_pid = pid

        self._reader_thread = threading.Thread(
            target=self._reader_loop,
            name="lanimret-pty-reader",
            daemon=True,
        )
        self._reader_thread.start()

        if not self._ready_event.wait(timeout=timeout):
            self.close()
            raise TimeoutError("Timed out waiting for bash PTY session to initialize.")

    def run_command(self, command: str) -> str:
        """Execute a command string in the persistent bash session.

        Returns the assigned run_id. Raises RuntimeError if a command is already running
        or the session is not alive.
        """
        if not self.is_alive or self._master_fd is None:
            raise RuntimeError("Shell session is not running.")

        with self._lock:
            if self._active_run_id is not None:
                raise RuntimeError("A command is already running in this session.")
            self._run_counter += 1
            run_id = str(self._run_counter)
            self._active_run_id = run_id
            self._active_start_time = time.monotonic()
            self._in_command_output = False

            cmd_file = os.path.join(self._temp_dir, f"cmd_{run_id}.sh")
            with open(cmd_file, "w", encoding="utf-8") as f:
                f.write(command)
                if not command.endswith("\n"):
                    f.write("\n")
            self._active_cmd_file = cmd_file

        # Leading space keeps it out of bash history when HISTCONTROL=ignorespace.
        dispatch = f" __lanimret_run {shlex.quote(cmd_file)} {shlex.quote(run_id)}\n"
        os.write(self._master_fd, dispatch.encode("utf-8"))
        return run_id

    def input_echo_enabled(self) -> bool:
        """Return whether the PTY currently echoes input."""
        fd = self._master_fd
        if fd is None:
            return False
        try:
            return bool(termios.tcgetattr(fd)[3] & termios.ECHO)
        except (OSError, termios.error):
            return False

    def send_input(self, data: str) -> None:
        """Send raw input (e.g., interactive stdin line) to the running PTY."""
        if self._master_fd is not None and not self._stop_event.is_set():
            os.write(self._master_fd, data.encode("utf-8"))

    def interrupt(self) -> None:
        """Send Ctrl+C (ETX) to interrupt the currently running foreground command."""
        if self._master_fd is not None and not self._stop_event.is_set():
            try:
                os.write(self._master_fd, b"\x03")
            except OSError:
                pass

    def kill_foreground(self, run_id: str) -> None:
        """Force-stop this run's foreground process group without killing Bash."""
        with self._lock:
            fd = self._master_fd
            if fd is None or self._active_run_id != run_id or self._stop_event.is_set():
                return
            group = os.tcgetpgrp(fd)
            if group <= 0 or group == self._child_pid:
                raise RuntimeError("No separate foreground process to kill.")
            try:
                os.killpg(group, signal.SIGKILL)
            except ProcessLookupError:
                # The command exited before the signal could be delivered.
                pass

    def resize(self, rows: int, cols: int) -> None:
        """Update PTY window dimensions."""
        if self._master_fd is not None:
            self._set_winsize(self._master_fd, rows=max(5, rows), cols=max(20, cols))

    def close(self) -> None:
        """Terminate the bash process and clean up temporary files."""
        self._stop_event.set()
        if self._master_fd is not None:
            try:
                os.close(self._master_fd)
            except OSError:
                pass
            self._master_fd = None

        if self._child_pid is not None:
            pid = self._child_pid
            self._child_pid = None
            try:
                os.killpg(os.getpgid(pid), signal.SIGHUP)
            except OSError:
                try:
                    os.kill(pid, signal.SIGTERM)
                except OSError:
                    pass
            try:
                os.waitpid(pid, os.WNOHANG)
            except ChildProcessError:
                pass

        if self._reader_thread is not None and self._reader_thread.is_alive():
            self._reader_thread.join(timeout=1.0)
        self._reader_thread = None

        # Clean up temp dir
        try:
            for name in os.listdir(self._temp_dir):
                try:
                    os.remove(os.path.join(self._temp_dir, name))
                except OSError:
                    pass
            os.rmdir(self._temp_dir)
        except OSError:
            pass

    @staticmethod
    def _set_winsize(fd: int, rows: int, cols: int) -> None:
        try:
            winsize = struct.pack("HHHH", rows, cols, 0, 0)
            fcntl.ioctl(fd, termios.TIOCSWINSZ, winsize)
        except OSError:
            pass

    def _reader_loop(self) -> None:
        decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        pending = ""

        while not self._stop_event.is_set():
            fd = self._master_fd
            if fd is None:
                break
            try:
                rlist, _, _ = select.select([fd], [], [], 0.1)
            except (OSError, ValueError):
                break
            if not rlist:
                continue
            try:
                raw = os.read(fd, 65536)
            except OSError:
                break
            if not raw:
                break

            text = decoder.decode(raw, final=False)
            if not text:
                continue
            pending = self._process_stream(pending + text)

        # Flush remaining text if any
        if pending and self._in_command_output and self._active_run_id:
            self._emit_output(self._active_run_id, pending)

        # If a command was running when the shell exited (e.g. user ran `exit`), finish it
        with self._lock:
            active_id = self._active_run_id
            start_time = self._active_start_time
            cwd = self._cwd
            self._active_run_id = None
            self._in_command_output = False

        if active_id is not None and self.on_command_finished:
            self.on_command_finished(
                CommandResult(
                    run_id=active_id,
                    exit_code=0,
                    cwd=cwd,
                    duration_s=max(0.0, time.monotonic() - start_time),
                )
            )

        if not self._stop_event.is_set() and self.on_session_closed:
            self.on_session_closed()

    def _process_stream(self, data: str) -> str:
        """Extract OSC 133 markers and emit command output; return trailing partial marker."""
        pos = 0
        for match in _OSC_133_RE.finditer(data):
            start, end = match.span()
            if start > pos:
                self._handle_chunk(data[pos:start])
            self._handle_osc_133(match.group(1))
            pos = end

        remainder = data[pos:]
        # Hold back a potentially incomplete OSC 133 sequence at the end of the chunk
        esc_idx = remainder.rfind("\x1b")
        if esc_idx != -1:
            tail = remainder[esc_idx:]
            if tail == "\x1b" or tail.startswith("\x1b]"):
                if esc_idx > 0:
                    self._handle_chunk(remainder[:esc_idx])
                return tail

        if remainder:
            self._handle_chunk(remainder)
        return ""

    def _handle_chunk(self, chunk: str) -> None:
        if not chunk:
            return

        if _ALT_SCREEN_ENTER in chunk and not self._in_alt_screen:
            self._in_alt_screen = True
            if self.on_alt_screen:
                self.on_alt_screen(True)
        if _ALT_SCREEN_EXIT in chunk and self._in_alt_screen:
            self._in_alt_screen = False
            if self.on_alt_screen:
                self.on_alt_screen(False)

        with self._lock:
            in_output = self._in_command_output
            run_id = self._active_run_id

        if in_output and run_id is not None:
            self._emit_output(run_id, chunk)

    def _emit_output(self, run_id: str, text: str) -> None:
        if self.on_output:
            self.on_output(run_id, text)

    def _handle_osc_133(self, payload: str) -> None:
        parts = payload.split(";", 3)
        if not parts:
            return
        code = parts[0]

        if code == "A" and len(parts) >= 3 and parts[1] == "READY":
            new_cwd = parts[2]
            with self._lock:
                self._cwd = new_cwd
            self._ready_event.set()
            if self.on_cwd_changed:
                self.on_cwd_changed(new_cwd)

        elif code == "C" and len(parts) >= 2:
            run_id = parts[1]
            with self._lock:
                if self._active_run_id == run_id:
                    self._in_command_output = True

        elif code == "D" and len(parts) >= 4:
            run_id = parts[1]
            try:
                exit_code = int(parts[2])
            except ValueError:
                exit_code = 1
            new_cwd = parts[3]

            with self._lock:
                if self._active_run_id != run_id:
                    return
                duration_s = max(0.0, time.monotonic() - self._active_start_time)
                prev_cwd = self._cwd
                self._cwd = new_cwd
                self._active_run_id = None
                self._in_command_output = False
                cmd_file = self._active_cmd_file
                self._active_cmd_file = None

            if cmd_file:
                try:
                    os.remove(cmd_file)
                except OSError:
                    pass

            if new_cwd != prev_cwd and self.on_cwd_changed:
                self.on_cwd_changed(new_cwd)

            if self.on_command_finished:
                self.on_command_finished(
                    CommandResult(
                        run_id=run_id,
                        exit_code=exit_code,
                        cwd=new_cwd,
                        duration_s=duration_s,
                    )
                )
