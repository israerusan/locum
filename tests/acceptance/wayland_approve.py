"""Answer the compositor's remote-desktop approval dialog through AT-SPI.

A stand-in for the person at the screen, for unattended runs of
``test_wayland_live.py`` (headless compositor, CI). It uses only native AT-SPI
actions, never input: the dialog is what grants input in the first place.

    python wayland_approve.py [TIMEOUT_SECONDS]

* GNOME (xdg-desktop-portal-gnome, *Remote Desktop*): selects every monitor,
  turns *Allow Remote Interaction* on (it is **off** by default; without it the
  session is granted no keyboard and no pointer) and presses *Share*.
* KDE (xdg-desktop-portal-kde): presses the dialog's accept button
  (*Share* / *OK* / *Accept* / *Allow*).

Exit status 0: a dialog was answered; 1: none appeared within the timeout.
"""

from __future__ import annotations

import sys
import time
from typing import Any, Iterator, List

import gi

gi.require_version("Atspi", "2.0")
from gi.repository import Atspi  # noqa: E402

PORTAL_APPS = ("xdg-desktop-portal-gnome", "xdg-desktop-portal-kde")
ACCEPT = ("share", "ok", "accept", "allow")


def walk(node: Any) -> Iterator[Any]:
    yield node
    for i in range(node.get_child_count()):
        child = node.get_child_at_index(i)
        if child is not None:
            yield from walk(child)


def states(node: Any) -> List[str]:
    return [s.value_nick for s in node.get_state_set().get_states()]


def do(node: Any, *names: str) -> bool:
    action = node.get_action_iface()
    if action is None:
        return False
    for i in range(action.get_n_actions()):
        if action.get_action_name(i).lower() in names:
            return bool(action.do_action(i))
    return False


def dialogs() -> List[Any]:
    desktop = Atspi.get_desktop(0)
    out = []
    for i in range(desktop.get_child_count()):
        app = desktop.get_child_at_index(i)
        if app is not None and (app.get_name() or "") in PORTAL_APPS:
            out += [app.get_child_at_index(j) for j in range(app.get_child_count())]
    return [d for d in out if d is not None]


def answer(dialog: Any) -> bool:
    for node in walk(dialog):
        role, st = node.get_role_name(), states(node)
        if role == "toggle button" and "pressed" not in st and "checked" not in st:
            do(node, "click")  # GNOME: a monitor that is not selected yet
        elif role in ("switch", "check box") and "checked" not in st and "interaction" in (node.get_name() or "").lower():
            do(node, "toggle", "click")
    time.sleep(0.5)  # the dialog enables Share once something is selected
    for node in walk(dialog):
        if node.get_role_name() in ("button", "push button") and (node.get_name() or "").replace("&", "").lower() in ACCEPT:
            return do(node, "click", "press")
    return False


def main(timeout: float) -> int:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        for dialog in dialogs():
            if answer(dialog):
                return 0
        time.sleep(0.3)
    return 1


if __name__ == "__main__":
    sys.exit(main(float(sys.argv[1]) if len(sys.argv) > 1 else 60.0))
