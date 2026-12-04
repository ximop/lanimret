"""Main GTK4 / Libadwaita application window for Lanimret."""

from __future__ import annotations

import os
import shlex
import threading
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, GObject, Gtk

from lanimret.recipes import Recipe, RecipeCell, load_recipe_file, save_recipe_file
from lanimret.shell_session import CommandResult, ShellSession
from lanimret.ui.cell_widget import CellWidget
from lanimret.ui.sidebar import SidebarWidget

MAX_PENDING_OUTPUT_CHUNKS = 16


class LanimretWindow(Adw.ApplicationWindow):
    """Notebook-style Linux terminal window."""

    def __init__(self, app: Adw.Application, initial_cwd: str | None = None) -> None:
        super().__init__(application=app)
        self.set_default_size(1160, 760)
        self.set_title("Lanimret")

        self._cells: list[CellWidget] = []
        self._active_cell: CellWidget | None = None
        self._running_cell_by_run_id: dict[str, CellWidget] = {}

        # Thread-safe output batching queue
        self._output_ready = threading.Condition()
        self._closing = False
        self._pending_output: list[tuple[str, str]] = []
        self._flush_scheduled = False

        self._session = ShellSession(
            cwd=initial_cwd or os.getcwd(),
            on_output=self._on_shell_output,
            on_command_finished=self._on_shell_command_finished,
            on_cwd_changed=self._on_shell_cwd_changed,
            on_alt_screen=self._on_shell_alt_screen,
            on_session_closed=self._on_shell_closed,
        )

        self._build_ui()
        self._register_actions()
        self._start_shell()

        # Create initial ready-to-type cell
        first_cell = self.add_cell()
        first_cell.focus_editor()

        self.connect("close-request", self._on_close_request)

    def _build_ui(self) -> None:
        self._toast_overlay = Adw.ToastOverlay()
        self.set_content(self._toast_overlay)

        toolbar_view = Adw.ToolbarView()
        self._toast_overlay.set_child(toolbar_view)

        # HeaderBar
        header = Adw.HeaderBar()
        self._title_widget = Adw.WindowTitle(title="Lanimret", subtitle=self._session.cwd)
        header.set_title_widget(self._title_widget)

        new_cell_btn = Gtk.Button.new_from_icon_name("list-add-symbolic")
        new_cell_btn.set_tooltip_text("New cell (Ctrl+N)")
        new_cell_btn.set_action_name("win.new-cell")
        header.pack_start(new_cell_btn)

        open_btn = Gtk.Button.new_from_icon_name("document-open-symbolic")
        open_btn.set_tooltip_text("Open Markdown recipe (Ctrl+O)")
        open_btn.set_action_name("win.open-recipe")
        header.pack_start(open_btn)

        save_btn = Gtk.Button.new_from_icon_name("document-save-symbolic")
        save_btn.set_tooltip_text("Save session as Markdown recipe (Ctrl+S)")
        save_btn.set_action_name("win.save-recipe")
        header.pack_start(save_btn)

        self._sidebar_toggle = Gtk.ToggleButton()
        self._sidebar_toggle.set_icon_name("sidebar-show-right-symbolic")
        self._sidebar_toggle.set_tooltip_text("Toggle Files & Help sidebar (Ctrl+Shift+H)")
        self._sidebar_toggle.set_active(True)
        header.pack_end(self._sidebar_toggle)

        toolbar_view.add_top_bar(header)

        # Status / warning banner (hidden by default)
        self._banner = Adw.Banner()
        self._banner.set_revealed(False)
        self._banner.connect("button-clicked", self._on_banner_action)
        self._banner_mode: str | None = None
        toolbar_view.add_top_bar(self._banner)

        # Split view: Notebook on left, Contextual Sidebar on right
        self._split_view = Adw.OverlaySplitView()
        self._split_view.set_sidebar_position(Gtk.PackType.END)
        self._split_view.set_show_sidebar(True)
        self._split_view.set_min_sidebar_width(270)
        self._split_view.set_max_sidebar_width(420)
        self._sidebar_toggle.bind_property(
            "active",
            self._split_view,
            "show-sidebar",
            GObject.BindingFlags.BIDIRECTIONAL | GObject.BindingFlags.SYNC_CREATE,
        )

        # Notebook scrollable area
        self._scrolled = Gtk.ScrolledWindow()
        self._scrolled.set_hexpand(True)
        self._scrolled.set_vexpand(True)
        self._scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)

        clamp = Adw.Clamp()
        clamp.set_maximum_size(980)
        clamp.set_tightening_threshold(700)

        notebook_outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        notebook_outer.add_css_class("notebook-container")

        self._cells_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        notebook_outer.append(self._cells_box)

        # Footer add-cell button + shortcut hint
        footer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        footer.set_margin_top(4)

        add_btn = Gtk.Button(label="+ New Cell")
        add_btn.add_css_class("pill")
        add_btn.connect("clicked", lambda _b: self.add_cell(focus=True))
        footer.append(add_btn)

        shortcuts_lbl = Gtk.Label(
            label="Ctrl+Enter: Run in place  •  Shift+Enter: Run & Next  •  Alt+↑/↓: Switch cell"
        )
        shortcuts_lbl.add_css_class("caption")
        shortcuts_lbl.add_css_class("dim-label")
        shortcuts_lbl.set_hexpand(True)
        shortcuts_lbl.set_xalign(1.0)
        footer.append(shortcuts_lbl)

        notebook_outer.append(footer)
        clamp.set_child(notebook_outer)
        self._scrolled.set_child(clamp)
        self._split_view.set_content(self._scrolled)

        # Sidebar
        self._sidebar = SidebarWidget(
            on_insert_path=self._on_sidebar_insert_path,
            on_cd_directory=self._on_sidebar_cd,
        )
        self._split_view.set_sidebar(self._sidebar)

        toolbar_view.set_content(self._split_view)

    def _register_actions(self) -> None:
        actions = [
            ("new-cell", lambda *_: self.add_cell(focus=True)),
            ("save-recipe", lambda *_: self._prompt_save_recipe()),
            ("open-recipe", lambda *_: self._prompt_open_recipe()),
            ("toggle-sidebar", lambda *_: self._sidebar_toggle.set_active(not self._sidebar_toggle.get_active())),
        ]
        for name, callback in actions:
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", callback)
            self.add_action(action)

    def _start_shell(self) -> None:
        try:
            self._session.start()
        except Exception as exc:
            self._show_toast(f"Failed to start bash session: {exc}")
            return
        self._update_cwd_ui(self._session.cwd)

    # --- Cell management ---

    def add_cell(self, initial_command: str = "", focus: bool = False) -> CellWidget:
        cell = CellWidget(
            cell_index=len(self._cells) + 1,
            initial_command=initial_command,
            on_run=self._on_cell_run,
            on_interrupt=self._on_cell_interrupt,
            on_kill=self._on_cell_kill,
            on_delete=self._on_cell_delete,
            on_focus=self._on_cell_focus,
            on_navigate=self._on_cell_navigate,
            on_cursor_command=self._on_cursor_command,
            on_send_stdin=lambda text: self._session.send_input(text),
            input_echo_enabled=lambda: self._session.input_echo_enabled(),
            on_run_interactively=self._on_cell_run_interactively,
        )
        self._cells.append(cell)
        self._cells_box.append(cell)
        if focus:
            cell.focus_editor()
            GLib.idle_add(self._scroll_to_bottom)
        return cell

    def _renumber_cells(self) -> None:
        for idx, cell in enumerate(self._cells, start=1):
            cell.set_cell_index(idx)

    def _scroll_to_bottom(self) -> bool:
        vadj = self._scrolled.get_vadjustment()
        vadj.set_value(vadj.get_upper())
        return False

    # --- Cell callbacks ---

    def _on_cell_focus(self, cell: CellWidget) -> None:
        self._active_cell = cell

    def _on_cell_navigate(self, cell: CellWidget, delta: int) -> None:
        try:
            idx = self._cells.index(cell)
        except ValueError:
            return
        target_idx = max(0, min(len(self._cells) - 1, idx + delta))
        self._cells[target_idx].focus_editor()

    def _on_cell_delete(self, cell: CellWidget) -> None:
        if cell in self._running_cell_by_run_id.values():
            self._show_toast("Stop the running command before deleting this cell.")
            return
        if len(self._cells) == 1:
            cell.set_command("")
            cell.focus_editor()
            return
        idx = self._cells.index(cell)
        self._cells.remove(cell)
        self._cells_box.remove(cell)
        self._renumber_cells()
        next_idx = min(idx, len(self._cells) - 1)
        self._cells[next_idx].focus_editor()

    def _on_cell_run(self, cell: CellWidget, advance: bool) -> None:
        command = cell.get_command()
        if not command.strip():
            return

        if not self._session.is_alive:
            self._show_toast("Shell session exited. Click 'Restart Shell' to continue.")
            return

        if self._session.is_running_command:
            self._show_toast("Another cell is currently running. Stop it or wait for it to finish.")
            return

        cell.mark_running(self._session.cwd, command)
        try:
            run_id = self._session.run_command(command)
        except Exception as exc:
            cell.mark_finished(1, 0.0, self._session.cwd)
            self._show_toast(str(exc))
            return

        self._running_cell_by_run_id[run_id] = cell

        if advance:
            idx = self._cells.index(cell)
            if idx == len(self._cells) - 1:
                self.add_cell(focus=True)
            else:
                self._cells[idx + 1].focus_editor()

    def _on_cell_run_interactively(self, cell: CellWidget) -> None:
        command = cell.get_command()
        if not command.strip():
            return

        try:
            gi.require_version("Vte", "3.91")
            from gi.repository import Vte
        except (ValueError, ImportError):
            self._show_toast("Interactive runs require GTK4 VTE (gir1.2-vte-3.91).")
            return

        terminal = Vte.Terminal()
        scroller = Gtk.ScrolledWindow(child=terminal)
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        window = Gtk.Window(
            title="Interactive terminal",
            transient_for=self,
            destroy_with_parent=True,
            default_width=900,
            default_height=550,
            child=scroller,
        )
        cancellable = Gio.Cancellable()
        window.connect("close-request", lambda _window: cancellable.cancel() or False)

        def spawned(_terminal, _pid, error, _data):
            if error is not None and not cancellable.is_cancelled():
                window.destroy()
                self._show_toast(f"Could not start interactive command: {error.message}")

        def finished(widget, status):
            exit_code = os.waitstatus_to_exitcode(status)
            root = widget.get_root()
            if isinstance(root, Gtk.Window):
                root.set_title(f"Interactive terminal · Exited {exit_code}")
            widget.set_input_enabled(False)

        terminal.connect("child-exited", finished)
        window.present()
        terminal.grab_focus()
        # PyGObject needs a child-setup data slot even with no child-setup callback.
        terminal.spawn_async(
            Vte.PtyFlags.DEFAULT, self._session.cwd, ["bash", "-c", command], None,
            GLib.SpawnFlags.SEARCH_PATH, None, None, -1, cancellable, spawned, None,
        )

    def _on_cell_interrupt(self, _cell: CellWidget) -> None:
        self._session.interrupt()

    def _on_cell_kill(self, cell: CellWidget) -> None:
        for run_id, running_cell in self._running_cell_by_run_id.items():
            if running_cell is cell:
                try:
                    self._session.kill_foreground(run_id)
                except (OSError, RuntimeError) as exc:
                    self._show_toast(f"Could not kill command: {exc}")
                return

    def _on_cursor_command(self, cmd: str | None) -> None:
        self._sidebar.show_help_for_command(cmd)

    # --- Sidebar callbacks ---

    def _on_sidebar_insert_path(self, quoted_name: str) -> None:
        target = self._active_cell or (self._cells[-1] if self._cells else None)
        if target is not None:
            target.insert_text_at_cursor(quoted_name)

    def _on_sidebar_cd(self, directory: str) -> None:
        if not self._session.is_alive or self._session.is_running_command:
            self._show_toast("Cannot change directory while a command is running.")
            return
        cell = self.add_cell(initial_command=f"cd {shlex.quote(directory)}", focus=False)
        self._on_cell_run(cell, advance=True)

    # --- ShellSession callbacks (invoked on background reader thread) ---

    def _on_shell_output(self, run_id: str, chunk: str) -> None:
        with self._output_ready:
            self._output_ready.wait_for(
                lambda: self._closing or len(self._pending_output) < MAX_PENDING_OUTPUT_CHUNKS
            )
            if self._closing:
                return
            self._pending_output.append((run_id, chunk))
            if not self._flush_scheduled:
                self._flush_scheduled = True
                GLib.idle_add(self._flush_pending_output)

    def _flush_pending_output(self) -> bool:
        with self._output_ready:
            batch = self._pending_output
            self._pending_output = []
            self._flush_scheduled = False
            self._output_ready.notify_all()

        # Coalesce adjacent chunks for the same run_id
        merged: list[tuple[str, str]] = []
        for run_id, chunk in batch:
            if merged and merged[-1][0] == run_id:
                merged[-1] = (run_id, merged[-1][1] + chunk)
            else:
                merged.append((run_id, chunk))

        for run_id, chunk in merged:
            cell = self._running_cell_by_run_id.get(run_id)
            if cell is not None:
                cell.append_output(chunk)
        return False

    def _on_shell_command_finished(self, result: CommandResult) -> None:
        GLib.idle_add(self._handle_command_finished_ui, result)

    def _handle_command_finished_ui(self, result: CommandResult) -> bool:
        # Flush any buffered output first so it appears before completion status
        self._flush_pending_output()
        cell = self._running_cell_by_run_id.pop(result.run_id, None)
        if cell is not None:
            cell.mark_finished(result.exit_code, result.duration_s, result.cwd)
        self._update_cwd_ui(result.cwd)
        # Refresh directory pane in case command created/deleted files
        self._sidebar.refresh_directory()
        return False

    def _on_shell_cwd_changed(self, new_cwd: str) -> None:
        GLib.idle_add(self._update_cwd_ui, new_cwd)

    def _update_cwd_ui(self, cwd: str) -> bool:
        home = os.path.expanduser("~")
        display = "~" + cwd[len(home) :] if cwd.startswith(home) else cwd
        self._title_widget.set_subtitle(display)
        self._sidebar.set_cwd(cwd)
        for cell in self._cells:
            cell.update_cwd_drift(cwd)
        return False

    def _on_shell_alt_screen(self, entered: bool) -> None:
        GLib.idle_add(self._handle_alt_screen_ui, entered)

    def _handle_alt_screen_ui(self, entered: bool) -> bool:
        if entered:
            self._banner_mode = "alt_screen"
            self._banner.set_title(
                "Full-screen command detected. Stop it and choose Run interactively from the cell menu."
            )
            self._banner.set_button_label("Interrupt (Ctrl+C)")
            self._banner.set_revealed(True)
        else:
            if self._banner_mode == "alt_screen":
                self._banner.set_revealed(False)
                self._banner_mode = None
        return False

    def _on_shell_closed(self) -> None:
        GLib.idle_add(self._handle_shell_closed_ui)

    def _handle_shell_closed_ui(self) -> bool:
        self._banner_mode = "restart"
        self._banner.set_title("Bash session exited.")
        self._banner.set_button_label("Restart Shell")
        self._banner.set_revealed(True)
        return False

    def _on_banner_action(self, _banner: Adw.Banner) -> None:
        if self._banner_mode == "alt_screen":
            self._session.interrupt()
        elif self._banner_mode == "restart":
            self._banner.set_revealed(False)
            self._banner_mode = None
            self._session.close()
            self._session = ShellSession(
                cwd=self._session.cwd,
                on_output=self._on_shell_output,
                on_command_finished=self._on_shell_command_finished,
                on_cwd_changed=self._on_shell_cwd_changed,
                on_alt_screen=self._on_shell_alt_screen,
                on_session_closed=self._on_shell_closed,
            )
            self._start_shell()
            self._show_toast("Started a fresh bash session.")

    # --- Recipes (Save / Open Markdown) ---

    def _prompt_save_recipe(self) -> None:
        dialog = Gtk.FileDialog()
        dialog.set_title("Save Session as Markdown Recipe")
        dialog.set_initial_name("recipe.md")
        dialog.save(self, None, self._on_save_recipe_response)

    def _on_save_recipe_response(self, dialog: Gtk.FileDialog, result: Gio.AsyncResult) -> None:
        try:
            gfile = dialog.save_finish(result)
        except GLib.Error:
            return
        path = gfile.get_path()
        if not path:
            return
        # Recipes contain editor commands only. Keep stdin and output out of saved files.
        recipe_cells = [
            RecipeCell(command=c.get_command())
            for c in self._cells
            if c.get_command().strip()
        ]
        recipe = Recipe(
            title=Path(path).stem.replace("_", " ").replace("-", " ").title(),
            cells=recipe_cells,
            cwd=self._session.cwd,
        )
        try:
            save_recipe_file(path, recipe)
            self._show_toast(f"Saved recipe to {Path(path).name}")
        except OSError as exc:
            self._show_toast(f"Failed to save recipe: {exc}")

    def _prompt_open_recipe(self) -> None:
        dialog = Gtk.FileDialog()
        dialog.set_title("Open Markdown Recipe")
        md_filter = Gtk.FileFilter()
        md_filter.set_name("Markdown recipes (*.md)")
        md_filter.add_pattern("*.md")
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(md_filter)
        dialog.set_filters(filters)
        dialog.open(self, None, self._on_open_recipe_response)

    def _on_open_recipe_response(self, dialog: Gtk.FileDialog, result: Gio.AsyncResult) -> None:
        try:
            gfile = dialog.open_finish(result)
        except GLib.Error:
            return
        path = gfile.get_path()
        if not path:
            return
        try:
            recipe = load_recipe_file(path)
        except OSError as exc:
            self._show_toast(f"Failed to open recipe: {exc}")
            return

        if not recipe.cells:
            self._show_toast("No shell code blocks found in that Markdown file.")
            return

        # Replace empty single cell if untouched, otherwise append recipe cells
        if len(self._cells) == 1 and not self._cells[0].get_command().strip():
            first = self._cells[0]
            first.set_command(recipe.cells[0].command)
            for rc in recipe.cells[1:]:
                self.add_cell(initial_command=rc.command)
            first.focus_editor()
        else:
            last_added = None
            for rc in recipe.cells:
                last_added = self.add_cell(initial_command=rc.command)
            if last_added is not None:
                last_added.focus_editor()

        self._show_toast(f"Loaded {len(recipe.cells)} cell(s) from {Path(path).name}")

    def _show_toast(self, message: str) -> None:
        toast = Adw.Toast.new(message)
        toast.set_timeout(3)
        self._toast_overlay.add_toast(toast)

    def _on_close_request(self, _window: Gtk.Window) -> bool:
        with self._output_ready:
            self._closing = True
            self._output_ready.notify_all()
        self._session.close()
        return False
