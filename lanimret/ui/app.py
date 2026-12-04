"""Adw.Application entry point for Lanimret."""

from __future__ import annotations

from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, Gtk

from lanimret.ui.window import LanimretWindow


class LanimretApp(Adw.Application):
    """GTK4 / Libadwaita application for Lanimret."""

    def __init__(self, initial_cwd: str | None = None) -> None:
        super().__init__(
            application_id="io.github.lanimret.App",
            flags=Gio.ApplicationFlags.DEFAULT_FLAGS,
        )
        self._initial_cwd = initial_cwd
        self._css_loaded = False

    def do_startup(self) -> None:
        Adw.Application.do_startup(self)
        self._load_css()
        self.set_accels_for_action("win.new-cell", ["<Primary>n"])
        self.set_accels_for_action("win.save-recipe", ["<Primary>s"])
        self.set_accels_for_action("win.open-recipe", ["<Primary>o"])
        self.set_accels_for_action("win.toggle-sidebar", ["<Primary><Shift>h"])

    def do_activate(self) -> None:
        win = self.props.active_window
        if not win:
            win = LanimretWindow(self, initial_cwd=self._initial_cwd)
        win.present()

    def _load_css(self) -> None:
        if self._css_loaded:
            return
        css_path = Path(__file__).with_name("style.css")
        if not css_path.exists():
            return
        provider = Gtk.CssProvider()
        provider.load_from_path(str(css_path))
        display = Gdk.Display.get_default()
        if display is not None:
            Gtk.StyleContext.add_provider_for_display(
                display,
                provider,
                Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
            )
        self._css_loaded = True
