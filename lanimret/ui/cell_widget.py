"""Notebook CellWidget: editable bash command box + replaceable ANSI output box."""

from __future__ import annotations

import os
from typing import Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Pango", "1.0")
from gi.repository import Gdk, GLib, Gtk, Pango

try:
    gi.require_version("GtkSource", "5")
    from gi.repository import GtkSource

    HAS_GTKSOURCE = True
except (ValueError, ImportError):
    GtkSource = None
    HAS_GTKSOURCE = False

from lanimret.ansi import AnsiStyle, TerminalOutput
from lanimret.help_provider import extract_command_at_cursor

PREVIEW_THRESHOLD = 16
PREVIEW_HEAD_LINES = 5
PREVIEW_TAIL_LINES = 5


class CellWidget(Gtk.Box):
    """A single notebook cell with an editable command box and ANSI-rendered output."""

    def __init__(
        self,
        cell_index: int,
        initial_command: str = "",
        on_run: Callable[[CellWidget, bool], None] | None = None,
        on_interrupt: Callable[[CellWidget], None] | None = None,
        on_delete: Callable[[CellWidget], None] | None = None,
        on_focus: Callable[[CellWidget], None] | None = None,
        on_navigate: Callable[[CellWidget, int], None] | None = None,
        on_cursor_command: Callable[[str | None], None] | None = None,
        on_send_stdin: Callable[[str], None] | None = None,
        input_echo_enabled: Callable[[], bool] | None = None,
        on_run_interactively: Callable[[CellWidget], None] | None = None,
        on_kill: Callable[[CellWidget], None] | None = None,
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.add_css_class("cell-card")

        self._cell_index = cell_index
        self._on_run = on_run
        self._on_run_interactively = on_run_interactively
        self._on_interrupt = on_interrupt
        self._on_kill = on_kill
        self._on_delete = on_delete
        self._on_focus = on_focus
        self._on_navigate = on_navigate
        self._on_cursor_command = on_cursor_command
        self._on_send_stdin = on_send_stdin
        self._input_echo_enabled = input_echo_enabled
        self._stdin_echo_timer: int | None = None
        self._focused_hidden_input = False

        self._last_cwd: str | None = None
        self._run_command: str | None = None
        self._is_running = False
        self._output_collapsed = False
        self._output = TerminalOutput()
        self._received_output = False
        self._transient_offset = 0
        self._tag_cache: dict[AnsiStyle, Gtk.TextTag] = {}
        self._displayed_lines = 0
        self._show_full_output = False
        self._cursor_debounce_id: int | None = None

        self._build_header()
        self._build_editor(initial_command)
        self._build_output()
        self._build_stdin_bar()

    def _build_header(self) -> None:
        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        header.add_css_class("cell-header")

        self._index_label = Gtk.Label(label=f"#{self._cell_index}")
        self._index_label.add_css_class("cell-index")
        header.append(self._index_label)

        self._cwd_badge = Gtk.Label(label="")
        self._cwd_badge.add_css_class("cell-cwd-badge")
        self._cwd_badge.set_visible(False)
        self._cwd_badge.set_ellipsize(Pango.EllipsizeMode.START)
        self._cwd_badge.set_max_width_chars(28)
        header.append(self._cwd_badge)

        self._spinner = Gtk.Spinner()
        self._spinner.set_visible(False)
        header.append(self._spinner)

        self._status_badge = Gtk.Label(label="")
        self._status_badge.add_css_class("status-badge")
        self._status_badge.set_visible(False)
        header.append(self._status_badge)

        spacer = Gtk.Box()
        spacer.set_hexpand(True)
        header.append(spacer)

        self._run_btn = Gtk.Button.new_from_icon_name("media-playback-start-symbolic")
        self._run_btn.add_css_class("suggested-action")
        self._run_btn.set_tooltip_text("Run cell (Ctrl+Enter) • Run & Next (Shift+Enter)")
        self._run_btn.connect("clicked", lambda _b: self._trigger_run(advance=False))
        header.append(self._run_btn)

        self._stop_btn = Gtk.Button.new_from_icon_name("media-playback-stop-symbolic")
        self._stop_btn.add_css_class("flat")
        self._stop_btn.add_css_class("destructive-action")
        self._stop_btn.set_tooltip_text("Interrupt command (Ctrl+C)")
        self._stop_btn.set_visible(False)
        self._stop_btn.connect("clicked", lambda _b: self._on_interrupt and self._on_interrupt(self))
        header.append(self._stop_btn)

        self._kill_btn = Gtk.Button(label="Kill")
        self._kill_btn.add_css_class("flat")
        self._kill_btn.add_css_class("destructive-action")
        self._kill_btn.set_tooltip_text("Force-stop the foreground command")
        self._kill_btn.set_visible(False)
        self._kill_btn.connect("clicked", lambda _b: self._on_kill and self._on_kill(self))
        header.append(self._kill_btn)

        self._collapse_btn = Gtk.Button.new_from_icon_name("pan-down-symbolic")
        self._collapse_btn.add_css_class("flat")
        self._collapse_btn.set_tooltip_text("Collapse / expand output")
        self._collapse_btn.set_visible(False)
        self._collapse_btn.connect("clicked", self._on_toggle_collapse)
        header.append(self._collapse_btn)

        if self._on_run_interactively is not None or self._on_delete is not None:
            menu = Gtk.MenuButton(icon_name="view-more-symbolic")
            menu.add_css_class("flat")
            menu.set_tooltip_text("Cell actions")
            popover = Gtk.Popover()
            actions = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            if self._on_run_interactively is not None:
                interactive_btn = Gtk.Button(label="Run interactively")
                interactive_btn.add_css_class("flat")
                interactive_btn.connect(
                    "clicked", self._on_cell_action, popover, self._on_run_interactively
                )
                actions.append(interactive_btn)
            if self._on_delete is not None:
                delete_btn = Gtk.Button(label="Delete cell")
                delete_btn.add_css_class("flat")
                delete_btn.add_css_class("destructive-action")
                delete_btn.connect("clicked", self._on_cell_action, popover, self._on_delete)
                actions.append(delete_btn)
            popover.set_child(actions)
            menu.set_popover(popover)
            header.append(menu)

        self.append(header)

    def _build_editor(self, initial_command: str) -> None:
        if HAS_GTKSOURCE and GtkSource is not None:
            buf = GtkSource.Buffer()
            lang_mgr = GtkSource.LanguageManager.get_default()
            sh_lang = lang_mgr.get_language("sh")
            if sh_lang is not None:
                buf.set_language(sh_lang)
            self._editor = GtkSource.View.new_with_buffer(buf)
            self._editor.set_auto_indent(True)
            self._editor.set_insert_spaces_instead_of_tabs(True)
            self._editor.set_tab_width(2)
        else:
            self._editor = Gtk.TextView()

        self._editor.add_css_class("cell-editor")
        self._editor.set_monospace(True)
        self._editor.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self._editor.set_accepts_tab(True)
        self._editor.set_top_margin(6)
        self._editor.set_bottom_margin(6)
        self._editor.set_left_margin(8)
        self._editor.set_right_margin(8)

        buf = self._editor.get_buffer()
        if initial_command:
            buf.set_text(initial_command)

        buf.connect("notify::cursor-position", self._on_cursor_moved)
        buf.connect("changed", self._on_command_changed)

        key_ctrl = Gtk.EventControllerKey()
        key_ctrl.connect("key-pressed", self._on_editor_key_pressed)
        self._editor.add_controller(key_ctrl)

        focus_ctrl = Gtk.EventControllerFocus()
        focus_ctrl.connect("enter", self._on_editor_focus_in)
        focus_ctrl.connect("leave", self._on_editor_focus_out)
        self._editor.add_controller(focus_ctrl)

        self.append(self._editor)

    def _build_output(self) -> None:
        self._edited_notice = Gtk.Label(xalign=0)
        self._edited_notice.set_wrap(True)
        self._edited_notice.add_css_class("cell-edited-notice")
        self._edited_notice.set_visible(False)
        self.append(self._edited_notice)

        self._output_container = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self._output_container.add_css_class("cell-output-frame")
        self._output_container.set_visible(False)

        self._output_view = Gtk.TextView()
        self._output_view.add_css_class("cell-output")
        self._output_view.set_editable(False)
        self._output_view.set_cursor_visible(False)
        self._output_view.set_monospace(True)
        self._output_view.set_wrap_mode(Gtk.WrapMode.CHAR)
        self._output_view.set_top_margin(4)
        self._output_view.set_bottom_margin(4)
        self._output_view.set_left_margin(6)
        self._output_view.set_right_margin(6)

        self._output_container.append(self._output_view)

        self._truncation_btn = Gtk.Button(label="Show full output")
        self._truncation_btn.add_css_class("flat")
        self._truncation_btn.add_css_class("cell-output-toggle")
        self._truncation_btn.set_halign(Gtk.Align.START)
        self._truncation_btn.set_visible(False)
        self._truncation_btn.connect("clicked", self._toggle_output_preview)
        self._output_container.append(self._truncation_btn)

        self.append(self._output_container)

    def _build_stdin_bar(self) -> None:
        self._stdin_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self._stdin_bar.add_css_class("cell-stdin-bar")
        self._stdin_bar.set_visible(False)

        self._stdin_entry = Gtk.Entry()
        self._stdin_entry.set_hexpand(True)
        self._stdin_entry.set_placeholder_text("Send input line to running command (Enter)…")
        self._stdin_entry.connect("activate", self._on_stdin_submit)
        self._stdin_bar.append(self._stdin_entry)

        send_btn = Gtk.Button(label="Send")
        send_btn.connect("clicked", self._on_stdin_submit)
        self._stdin_bar.append(send_btn)

        self.append(self._stdin_bar)

    # --- Public API ---

    @property
    def last_cwd(self) -> str | None:
        return self._last_cwd

    def set_cell_index(self, index: int) -> None:
        self._cell_index = index
        self._index_label.set_label(f"#{index}")

    def get_command(self) -> str:
        buf = self._editor.get_buffer()
        start = buf.get_start_iter()
        end = buf.get_end_iter()
        return buf.get_text(start, end, False)

    def set_command(self, text: str) -> None:
        self._editor.get_buffer().set_text(text)

    def insert_text_at_cursor(self, text: str) -> None:
        buf = self._editor.get_buffer()
        buf.insert_at_cursor(text)
        self._editor.grab_focus()

    def focus_editor(self) -> None:
        self._editor.grab_focus()

    def get_command_under_cursor(self) -> str | None:
        buf = self._editor.get_buffer()
        text = self.get_command()
        cursor_pos = buf.get_property("cursor-position")
        return extract_command_at_cursor(text, int(cursor_pos))

    def mark_running(self, cwd: str, command: str) -> None:
        self._is_running = True
        self._focused_hidden_input = False
        self._last_cwd = cwd
        self._run_command = command
        self._update_edited_notice()
        self._output = TerminalOutput()
        self._received_output = False
        self._transient_offset = 0
        self._displayed_lines = 0
        self._show_full_output = False
        self._output_collapsed = False

        self._output_view.get_buffer().set_text("")
        self._truncation_btn.set_visible(False)
        self._output_container.set_visible(False)
        self._collapse_btn.set_visible(False)
        self._collapse_btn.set_icon_name("pan-down-symbolic")

        self.add_css_class("cell-running")
        self._run_btn.set_sensitive(False)
        self._stop_btn.set_visible(True)
        self._kill_btn.set_visible(self._on_kill is not None)
        self._spinner.set_visible(True)
        self._spinner.start()

        self._status_badge.remove_css_class("status-ok")
        self._status_badge.remove_css_class("status-err")
        self._status_badge.add_css_class("status-running")
        self._status_badge.set_label("running")
        self._status_badge.set_tooltip_text(None)
        self._status_badge.set_visible(True)

        self._update_cwd_badge(cwd, drifted=False)
        if self._input_echo_enabled is not None:
            self._set_stdin_visibility(False)
            self._stdin_echo_timer = GLib.timeout_add(50, self._refresh_stdin_echo)
        self._stdin_bar.set_visible(True)

    def append_output(self, chunk: str) -> None:
        if not chunk:
            return
        self._received_output = True
        self._output.feed(chunk)

        buf = self._output_view.get_buffer()
        buf.delete(buf.get_iter_at_offset(self._transient_offset), buf.get_end_iter())
        head = self._output.head
        for row in head[self._displayed_lines:]:
            for span in row:
                self._insert_output_text(span.text, span.style)
        self._displayed_lines = len(head)
        self._transient_offset = buf.get_char_count()

        tail = list(self._output.tail)
        shown_tail = tail[-PREVIEW_TAIL_LINES:]
        hidden = len(tail) - len(shown_tail)
        if hidden or self._output.dropped_lines:
            self._insert_output_gap(hidden)
        for row in [*shown_tail, self._output.line]:
            for span in row:
                self._insert_output_text(span.text, span.style)
        if self._output.progress:
            if self._output.line:
                self._insert_output_text("\n", AnsiStyle())
            for span in self._output.progress:
                self._insert_output_text(span.text, span.style)

        # Lay out the prompt before transferring focus to the input field.
        if not self._output_collapsed:
            self._output_container.set_visible(True)
        self._collapse_btn.set_visible(True)
        if self._is_running:
            self._refresh_stdin_echo()

    def mark_finished(self, exit_code: int, duration_s: float, current_cwd: str) -> None:
        self._is_running = False
        self._update_edited_notice()
        self.remove_css_class("cell-running")
        self._run_btn.set_sensitive(True)
        self._stop_btn.set_visible(False)
        self._kill_btn.set_visible(False)
        self._spinner.stop()
        self._spinner.set_visible(False)
        self._stdin_bar.set_visible(False)
        if self._stdin_echo_timer is not None:
            GLib.source_remove(self._stdin_echo_timer)
            self._stdin_echo_timer = None
        self._stdin_entry.set_text("")

        self._status_badge.remove_css_class("status-running")
        self._status_badge.remove_css_class("status-ok")
        self._status_badge.remove_css_class("status-err")

        dur_str = f"{duration_s:.2f}s" if duration_s >= 0.01 else f"{duration_s * 1000:.0f}ms"
        if exit_code == 0:
            self._status_badge.add_css_class("status-ok")
            self._status_badge.set_label("✓")
        else:
            self._status_badge.add_css_class("status-err")
            self._status_badge.set_label(f"Exited {exit_code}")
        self._status_badge.set_tooltip_text(f"Exit code {exit_code} · {dur_str}")
        self._status_badge.set_visible(True)

        self._output.commit_line(newline=False)
        self._render_finished_output()
        self.update_cwd_drift(current_cwd)

    def update_cwd_drift(self, current_cwd: str) -> None:
        if self._last_cwd is None:
            return
        drifted = os.path.realpath(self._last_cwd) != os.path.realpath(current_cwd)
        self._update_cwd_badge(self._last_cwd, drifted=drifted)

    # --- Internal helpers ---

    def _update_cwd_badge(self, cwd: str, drifted: bool) -> None:
        home = os.path.expanduser("~")
        display = "~" + cwd[len(home) :] if cwd.startswith(home) else cwd
        if drifted:
            self._cwd_badge.add_css_class("cwd-drifted")
            self._cwd_badge.set_label(f"ran in {display}")
            self._cwd_badge.set_tooltip_text(
                f"This cell last ran in {cwd}. Re-running it will execute in the shell's current directory."
            )
        else:
            self._cwd_badge.remove_css_class("cwd-drifted")
            self._cwd_badge.set_label(display)
            self._cwd_badge.set_tooltip_text(cwd)
        self._cwd_badge.set_visible(True)

    def _get_or_create_tag(self, style: AnsiStyle) -> Gtk.TextTag | None:
        if style == AnsiStyle():
            return None
        tag = self._tag_cache.get(style)
        if tag is not None:
            return tag

        buf = self._output_view.get_buffer()
        tag = buf.create_tag(None)
        if style.fg:
            tag.set_property("foreground", style.fg)
        if style.bg:
            tag.set_property("background", style.bg)
        if style.bold:
            tag.set_property("weight", Pango.Weight.BOLD)
        if style.dim:
            tag.set_property("foreground-rgba", Gdk.RGBA(0.65, 0.67, 0.72, 0.7))
        if style.italic:
            tag.set_property("style", Pango.Style.ITALIC)
        if style.underline:
            tag.set_property("underline", Pango.Underline.SINGLE)

        self._tag_cache[style] = tag
        return tag

    def _insert_output_text(self, text: str, style: AnsiStyle) -> None:
        if not text:
            return
        buf = self._output_view.get_buffer()
        end = buf.get_end_iter()
        tag = self._get_or_create_tag(style)
        if tag is not None:
            buf.insert_with_tags(end, text, tag)
        else:
            buf.insert(end, text)

    def _toggle_output_preview(self, _button: Gtk.Button) -> None:
        self._show_full_output = not self._show_full_output
        self._render_finished_output()

    def _render_finished_output(self) -> None:
        lines = self._output.lines
        line_count = len(lines)
        has_preview = line_count > PREVIEW_THRESHOLD

        self._truncation_btn.set_sensitive(True)
        self._truncation_btn.set_visible(has_preview)
        self._truncation_btn.set_label(
            "Show preview" if self._show_full_output else
            f"Show {line_count} retained lines" if self._output.dropped_lines else
            f"Show all {line_count} lines"
        )

        self._output_view.get_buffer().set_text("")
        if has_preview and not self._show_full_output:
            hidden_count = line_count - PREVIEW_HEAD_LINES - PREVIEW_TAIL_LINES
            for row in lines[:PREVIEW_HEAD_LINES]:
                for span in row:
                    self._insert_output_text(span.text, span.style)
            self._insert_output_gap(hidden_count)
            lines = lines[-PREVIEW_TAIL_LINES:]

        for index, row in enumerate(lines):
            if self._show_full_output and index == len(self._output.head) and self._output.dropped_lines:
                self._insert_output_gap(0)
            for span in row:
                self._insert_output_text(span.text, span.style)

    def _insert_output_gap(self, hidden: int) -> None:
        dropped = self._output.dropped_lines
        parts = []
        if hidden:
            parts.append(f"{hidden} lines hidden")
        if dropped:
            suffix = "line" if dropped == 1 else "lines"
            parts.append(f"{dropped} {suffix} discarded")
        self._insert_output_text(f"… {', '.join(parts)} …\n", AnsiStyle())

    def _trigger_run(self, advance: bool) -> None:
        if not self._is_running and self._on_run:
            self._on_run(self, advance)

    def _on_cell_action(
        self, _button: Gtk.Button, popover: Gtk.Popover, action: Callable[[CellWidget], None]
    ) -> None:
        popover.popdown()
        action(self)

    def _on_toggle_collapse(self, _btn: Gtk.Button) -> None:
        self._output_collapsed = not self._output_collapsed
        self._output_container.set_visible(not self._output_collapsed)
        self._collapse_btn.set_icon_name(
            "pan-end-symbolic" if self._output_collapsed else "pan-down-symbolic"
        )

    def _set_stdin_visibility(self, visible: bool) -> None:
        if visible and not self._stdin_entry.get_visibility():
            # Never reveal or send a draft typed while terminal echo was off.
            self._stdin_entry.set_text("")
        self._stdin_entry.set_visibility(visible)
        self._stdin_entry.set_input_purpose(
            Gtk.InputPurpose.FREE_FORM if visible else Gtk.InputPurpose.PASSWORD
        )
        self._stdin_entry.set_placeholder_text(
            "Send input line to running command (Enter)…" if visible
            else "Hidden input (Enter to send)…"
        )

    def _refresh_stdin_echo(self) -> bool:
        if self._input_echo_enabled is not None:
            visible = self._input_echo_enabled()
            if visible != self._stdin_entry.get_visibility():
                self._set_stdin_visibility(visible)
            status = "running" if visible else "Waiting for input"
            if self._status_badge.get_label() != status:
                self._status_badge.set_label(status)
            if visible:
                self._focused_hidden_input = False
            elif (
                self._received_output
                and not self._focused_hidden_input
                and self._editor.has_focus()
            ):
                self._focused_hidden_input = self._stdin_entry.grab_focus()
        return self._is_running

    def _on_stdin_submit(self, _widget: Gtk.Widget) -> None:
        if not self._is_running:
            return
        had_hidden_input = (
            not self._stdin_entry.get_visibility() and bool(self._stdin_entry.get_text())
        )
        self._refresh_stdin_echo()
        if had_hidden_input and self._stdin_entry.get_visibility():
            return
        text = self._stdin_entry.get_text()
        self._stdin_entry.set_text("")
        if self._on_send_stdin:
            self._on_send_stdin(text + "\n")

    def _on_editor_focus_in(self, _ctrl: Gtk.EventControllerFocus) -> None:
        self.add_css_class("cell-focused")
        if self._on_focus:
            self._on_focus(self)
        self._schedule_cursor_command_update()

    def _on_editor_focus_out(self, _ctrl: Gtk.EventControllerFocus) -> None:
        self.remove_css_class("cell-focused")

    def _on_cursor_moved(self, *_args) -> None:
        self._schedule_cursor_command_update()

    def _on_command_changed(self, _buffer: Gtk.TextBuffer) -> None:
        self._update_edited_notice()
        self._schedule_cursor_command_update()

    def _update_edited_notice(self) -> None:
        edited = self._run_command is not None and self.get_command() != self._run_command
        if edited:
            self._edited_notice.set_label(
                "Command edited · running earlier version"
                if self._is_running
                else "Command edited · showing previous run"
            )
        self._edited_notice.set_visible(edited)

    def _schedule_cursor_command_update(self) -> None:
        if self._cursor_debounce_id is not None:
            GLib.source_remove(self._cursor_debounce_id)
        self._cursor_debounce_id = GLib.timeout_add(160, self._emit_cursor_command)

    def _emit_cursor_command(self) -> bool:
        self._cursor_debounce_id = None
        if self._on_cursor_command:
            self._on_cursor_command(self.get_command_under_cursor())
        return False

    def _on_editor_key_pressed(
        self,
        _ctrl: Gtk.EventControllerKey,
        keyval: int,
        _keycode: int,
        state: Gdk.ModifierType,
    ) -> bool:
        ctrl = bool(state & Gdk.ModifierType.CONTROL_MASK)
        shift = bool(state & Gdk.ModifierType.SHIFT_MASK)
        alt = bool(state & Gdk.ModifierType.ALT_MASK)

        if keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            if ctrl:
                self._trigger_run(advance=False)
                return True
            if shift:
                self._trigger_run(advance=True)
                return True

        if alt and keyval == Gdk.KEY_Up:
            if self._on_navigate:
                self._on_navigate(self, -1)
            return True

        if alt and keyval == Gdk.KEY_Down:
            if self._on_navigate:
                self._on_navigate(self, 1)
            return True

        return False
