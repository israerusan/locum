"""Probe window for the live Wayland tests (``test_wayland_live.py``).

A fullscreen GTK 4 window that writes every input event it receives to a JSON
lines file, so a test can compare what locum sent through the portal with what
a real Wayland client got from the compositor. Run as its own process::

    python wayland_probe.py EVENTS.jsonl

The window is fullscreen so that its surface starts at the monitor's origin:
event coordinates are then desktop coordinates on a single monitor
(``LOCUM_PROBE_MONITOR=1`` covers the second monitor instead of the one the
compositor picks; several probes can run at once). It shows

* a magenta rectangle at :data:`MARK` (window coordinates) on a dark background,
  to check that screenshot pixels and pointer coordinates agree;
* an entry, and a button named ``probe button`` that counts its clicks in the
  label next to it (``clicks: N``), for AT-SPI and typing checks.
"""

from __future__ import annotations

import json
import os
import sys
import time

import gi

gi.require_version("Gdk", "4.0")
gi.require_version("Gtk", "4.0")
from gi.repository import Gdk, Gio, GLib, Gtk  # noqa: E402

#: The magenta rectangle: left, top, width, height in window coordinates.
MARK = (600, 500, 100, 60)
MARK_RGB = (255, 0, 255)
BACKGROUND_RGB = (32, 32, 32)
TITLE = "locum wayland probe"


def _mods(state: Gdk.ModifierType) -> list:
    """The modifier keys held when an event was generated."""
    return [name for name, bit in (("shift", Gdk.ModifierType.SHIFT_MASK), ("ctrl", Gdk.ModifierType.CONTROL_MASK),
                                   ("alt", Gdk.ModifierType.ALT_MASK), ("super", Gdk.ModifierType.SUPER_MASK))
            if state & bit]


class Probe(Gtk.Application):
    def __init__(self, log_path: str) -> None:
        super().__init__(application_id="io.github.locum.WaylandProbe", flags=Gio.ApplicationFlags.NON_UNIQUE)
        self._log = open(log_path, "a", encoding="utf-8")
        self._clicks = 0

    def log(self, **event: object) -> None:
        event["t"] = round(time.monotonic(), 4)
        self._log.write(json.dumps(event) + "\n")
        self._log.flush()

    def do_activate(self) -> None:
        win = Gtk.ApplicationWindow(application=self, title=TITLE)
        win.set_decorated(False)

        area = Gtk.DrawingArea(hexpand=True, vexpand=True)
        area.set_draw_func(self._draw)

        self.entry = Gtk.Entry(width_chars=40)
        self.entry.connect("changed", lambda e: self.log(type="text", text=e.get_text()))
        self.label = Gtk.Label(label="clicks: 0")
        button = Gtk.Button(label="probe button")
        button.connect("clicked", self._clicked)
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12, halign=Gtk.Align.START,
                      valign=Gtk.Align.START, margin_start=40, margin_top=40)
        for w in (self.entry, button, self.label):
            row.append(w)

        overlay = Gtk.Overlay(child=area)
        overlay.add_overlay(row)
        win.set_child(overlay)

        # Capture phase: the window sees every event, also those a child widget handles.
        keys = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", self._key, "key_down")
        keys.connect("key-released", self._key, "key_up")
        win.add_controller(keys)
        click = Gtk.GestureClick(button=0, propagation_phase=Gtk.PropagationPhase.CAPTURE)
        click.connect("pressed", self._button, "button_down")
        click.connect("released", self._button, "button_up")
        win.add_controller(click)
        motion = Gtk.EventControllerMotion(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        motion.connect("motion", lambda c, x, y: self.log(type="motion", x=round(x, 2), y=round(y, 2)))
        motion.connect("enter", lambda c, x, y: self.log(type="enter", x=round(x, 2), y=round(y, 2)))
        motion.connect("leave", lambda c: self.log(type="leave"))
        win.add_controller(motion)
        scroll = Gtk.EventControllerScroll(flags=Gtk.EventControllerScrollFlags.BOTH_AXES,
                                           propagation_phase=Gtk.PropagationPhase.CAPTURE)
        scroll.connect("scroll", self._scroll)
        win.add_controller(scroll)

        win.connect("notify::is-active", lambda w, _p: self.log(type="active", active=w.is_active()))
        monitor = os.environ.get("LOCUM_PROBE_MONITOR")  # index of the monitor to cover (default: the compositor's choice)
        if monitor:
            win.fullscreen_on_monitor(Gdk.Display.get_default().get_monitors().get_item(int(monitor)))
        else:
            win.fullscreen()
        win.present()
        GLib.timeout_add(700, self._ready, win)

    def _ready(self, win: Gtk.Window) -> bool:
        self.log(type="ready", width=win.get_width(), height=win.get_height(), fullscreen=win.is_fullscreen(),
                 active=win.is_active(), scale=win.get_scale_factor())
        return False

    def _draw(self, area: Gtk.DrawingArea, cr: object, width: int, height: int) -> None:
        cr.set_source_rgb(*(c / 255 for c in BACKGROUND_RGB))  # type: ignore[attr-defined]
        cr.paint()  # type: ignore[attr-defined]
        cr.set_source_rgb(*(c / 255 for c in MARK_RGB))  # type: ignore[attr-defined]
        cr.rectangle(*MARK)  # type: ignore[attr-defined]
        cr.fill()  # type: ignore[attr-defined]

    def _clicked(self, _button: Gtk.Button) -> None:
        self._clicks += 1
        self.label.set_label(f"clicks: {self._clicks}")
        self.log(type="clicked", count=self._clicks)

    def _key(self, _c: object, keyval: int, _keycode: int, state: Gdk.ModifierType, kind: str) -> bool:
        char = Gdk.keyval_to_unicode(keyval)
        self.log(type=kind, key=Gdk.keyval_name(keyval), char=chr(char) if char >= 32 else "", mods=_mods(state))
        return False

    def _button(self, gesture: Gtk.GestureClick, n_press: int, x: float, y: float, kind: str) -> None:
        self.log(type=kind, button=gesture.get_current_button(), x=round(x, 2), y=round(y, 2), n=n_press,
                 mods=_mods(gesture.get_current_event_state()))

    def _scroll(self, _c: object, dx: float, dy: float) -> bool:
        self.log(type="scroll", dx=dx, dy=dy)
        return False


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: wayland_probe.py EVENTS.jsonl")
    Probe(sys.argv[1]).run(None)
