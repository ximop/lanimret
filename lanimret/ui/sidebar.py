"""Contextual sidebar: Live Directory Browser + Live Command Help."""

from __future__ import annotations

import os
import shlex
import threading
from typing import Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Pango", "1.0")
from gi.repository import GLib, Gtk, Pango

from lanimret.help_provider import HelpProvider, HelpResult


def _format_size(size_bytes: int) -> str:
    for unit in ("B", "K", "M", "G", "T"):
        if size_bytes < 1024 or unit == "T":
            return f"{size_bytes:.0f}{unit}" if unit == "B" else f"{size_bytes:.1f}{unit}"
        size_bytes /= 1024.0
    return ""


class SidebarWidget(Gtk.Box):
    """Right-hand contextual sidebar with Files and Command Help tabs."""

    def __init__(
        self,
        on_insert_path: Callable[[str], None] | None = None,
        on_cd_directory: Callable[[str], None] | None = None,
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.add_css_class("sidebar-root")
        self.set_size_request(290, -1)

        self._on_insert_path = on_insert_path
        self._on_cd_directory = on_cd_directory
        self._cwd = os.getcwd()
        self._show_hidden = False
        self._help_provider = HelpProvider()
        self._last_help_cmd: str | None = None

        self._stack = Gtk.Stack()
        self._stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self._stack.set_vexpand(True)

        switcher = Gtk.StackSwitcher()
        switcher.set_stack(self._stack)
        switcher.set_halign(Gtk.Align.CENTER)
        self.append(switcher)

        self._build_files_tab()
        self._build_help_tab()

        self.append(self._stack)

    def _build_files_tab(self) -> None:
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)

        toolbar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)

        up_btn = Gtk.Button.new_from_icon_name("go-up-symbolic")
        up_btn.add_css_class("flat")
        up_btn.set_tooltip_text("Go to parent directory (cd ..)")
        up_btn.connect("clicked", lambda _b: self._cd_to(".."))
        toolbar.append(up_btn)

        self._cwd_label = Gtk.Label(label=self._cwd)
        self._cwd_label.set_ellipsize(Pango.EllipsizeMode.START)
        self._cwd_label.set_hexpand(True)
        self._cwd_label.set_xalign(0.0)
        self._cwd_label.add_css_class("dim-label")
        toolbar.append(self._cwd_label)

        hidden_btn = Gtk.ToggleButton()
        hidden_btn.set_icon_name("view-reveal-symbolic")
        hidden_btn.add_css_class("flat")
        hidden_btn.set_tooltip_text("Show hidden files")
        hidden_btn.connect("toggled", self._on_toggle_hidden)
        toolbar.append(hidden_btn)

        refresh_btn = Gtk.Button.new_from_icon_name("view-refresh-symbolic")
        refresh_btn.add_css_class("flat")
        refresh_btn.set_tooltip_text("Refresh directory")
        refresh_btn.connect("clicked", lambda _b: self.refresh_directory())
        toolbar.append(refresh_btn)

        page.append(toolbar)

        hint = Gtk.Label(label="Click to insert name • Double-click folder to cd")
        hint.add_css_class("caption")
        hint.add_css_class("dim-label")
        hint.set_xalign(0.0)
        page.append(hint)

        scrolled = Gtk.ScrolledWindow()
        scrolled.set_vexpand(True)
        scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)

        self._file_list = Gtk.ListBox()
        self._file_list.set_selection_mode(Gtk.SelectionMode.NONE)
        self._file_list.add_css_class("navigation-sidebar")
        scrolled.set_child(self._file_list)
        page.append(scrolled)

        self._stack.add_titled(page, "files", "Files")

    def _build_help_tab(self) -> None:
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)

        search_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        self._help_entry = Gtk.SearchEntry()
        self._help_entry.set_hexpand(True)
        self._help_entry.set_placeholder_text("Look up command (e.g. sed, awk)…")
        self._help_entry.connect("activate", self._on_help_search_activate)
        search_row.append(self._help_entry)
        page.append(search_row)

        meta_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self._help_title = Gtk.Label(label="Move cursor onto a command")
        self._help_title.add_css_class("heading")
        self._help_title.set_xalign(0.0)
        self._help_title.set_hexpand(True)
        meta_row.append(self._help_title)

        self._help_source_badge = Gtk.Label(label="")
        self._help_source_badge.add_css_class("cell-cwd-badge")
        self._help_source_badge.set_visible(False)
        meta_row.append(self._help_source_badge)
        page.append(meta_row)

        scrolled = Gtk.ScrolledWindow()
        scrolled.set_vexpand(True)
        scrolled.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)

        self._help_view = Gtk.TextView()
        self._help_view.add_css_class("sidebar-help-view")
        self._help_view.set_editable(False)
        self._help_view.set_cursor_visible(False)
        self._help_view.set_monospace(True)
        self._help_view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self._help_view.get_buffer().set_text(
            "Type a command in any cell (e.g. grep, sed, tar, awk) and move your cursor "
            "across pipeline stages to see instant offline documentation here."
        )
        scrolled.set_child(self._help_view)
        page.append(scrolled)

        self._stack.add_titled(page, "help", "Help")

    # --- Public API ---

    def set_cwd(self, cwd: str) -> None:
        self._cwd = cwd
        home = os.path.expanduser("~")
        display = "~" + cwd[len(home) :] if cwd.startswith(home) else cwd
        self._cwd_label.set_label(display)
        self._cwd_label.set_tooltip_text(cwd)
        self.refresh_directory()

    def refresh_directory(self) -> None:
        while (child := self._file_list.get_first_child()) is not None:
            self._file_list.remove(child)

        try:
            entries = list(os.scandir(self._cwd))
        except OSError as exc:
            err = Gtk.Label(label=f"Cannot read directory: {exc}")
            err.set_wrap(True)
            self._file_list.append(err)
            return

        if not self._show_hidden:
            entries = [e for e in entries if not e.name.startswith(".")]

        entries.sort(key=lambda e: (not e.is_dir(follow_symlinks=False), e.name.lower()))

        if not entries:
            empty = Gtk.Label(label="(empty directory)")
            empty.add_css_class("dim-label")
            empty.set_margin_top(12)
            self._file_list.append(empty)
            return

        for entry in entries[:300]:
            is_dir = entry.is_dir(follow_symlinks=False)
            row_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            row_box.add_css_class("file-row")

            icon_name = "folder-symbolic" if is_dir else "text-x-generic-symbolic"
            icon = Gtk.Image.new_from_icon_name(icon_name)
            row_box.append(icon)

            name_lbl = Gtk.Label(label=entry.name + ("/" if is_dir else ""))
            name_lbl.set_xalign(0.0)
            name_lbl.set_hexpand(True)
            name_lbl.set_ellipsize(Pango.EllipsizeMode.END)
            row_box.append(name_lbl)

            if not is_dir:
                try:
                    size_str = _format_size(entry.stat(follow_symlinks=False).st_size)
                except OSError:
                    size_str = ""
                size_lbl = Gtk.Label(label=size_str)
                size_lbl.add_css_class("file-size")
                row_box.append(size_lbl)

            row = Gtk.ListBoxRow()
            row.set_child(row_box)

            gesture = Gtk.GestureClick()
            gesture.connect("released", self._on_file_clicked, entry.name, is_dir)
            row.add_controller(gesture)

            self._file_list.append(row)

    def show_help_for_command(self, command: str | None) -> None:
        if not command or command == self._last_help_cmd:
            return
        self._last_help_cmd = command
        self._help_title.set_label(command)
        self._help_source_badge.set_label("loading…")
        self._help_source_badge.set_visible(True)

        def worker(target_cmd: str) -> None:
            result = self._help_provider.get_help(target_cmd)
            GLib.idle_add(self._apply_help_result, result)

        threading.Thread(target=worker, args=(command,), daemon=True).start()

    # --- Internal callbacks ---

    def _apply_help_result(self, result: HelpResult) -> bool:
        if result.command != self._last_help_cmd:
            return False
        self._help_title.set_label(result.command)
        if result.source != "none":
            self._help_source_badge.set_label(result.source)
            self._help_source_badge.set_visible(True)
        else:
            self._help_source_badge.set_visible(False)
        self._help_view.get_buffer().set_text(result.content)
        return False

    def _on_help_search_activate(self, entry: Gtk.SearchEntry) -> None:
        cmd = entry.get_text().strip()
        if cmd:
            self._last_help_cmd = None
            self.show_help_for_command(cmd)

    def _on_toggle_hidden(self, btn: Gtk.ToggleButton) -> None:
        self._show_hidden = btn.get_active()
        self.refresh_directory()

    def _on_file_clicked(
        self,
        _gesture: Gtk.GestureClick,
        n_press: int,
        _x: float,
        _y: float,
        name: str,
        is_dir: bool,
    ) -> None:
        if n_press >= 2 and is_dir:
            self._cd_to(name)
        elif n_press == 1 and self._on_insert_path:
            self._on_insert_path(shlex.quote(name) + " ")

    def _cd_to(self, target: str) -> None:
        if self._on_cd_directory:
            self._on_cd_directory(target)
