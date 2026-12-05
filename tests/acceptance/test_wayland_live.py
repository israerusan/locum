"""The Wayland backend on a real compositor (opt-in: ``LOCUM_TEST_WAYLAND=1``).

Everything else about the Wayland backend is tested against a fake D-Bus portal
(``tests/test_wayland_backend.py``). These tests run the real thing: locum talks
to the session's xdg-desktop-portal, the compositor injects the input, and a
probe window (``wayland_probe.py``, a real Wayland client) records what arrives.
A test passes only when the client received what locum sent.

Run them inside the Wayland session to test (GNOME or KDE; the portal must offer
``RemoteDesktop``)::

    LOCUM_TEST_WAYLAND=1 python -m pytest tests/acceptance/test_wayland_live.py -v

They take over the pointer and keyboard for about fifteen seconds, and open one
fullscreen window. The compositor's approval dialog appears once: select the
monitor, allow remote interaction and share. ``LOCUM_TEST_WAYLAND_APPROVE=atspi``
answers it through AT-SPI instead (``wayland_approve.py``), for a headless
compositor. See docs/TESTING.md, "Wayland on a real compositor".
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import warnings
from typing import Any, Callable, Dict, List, Optional

import pytest

pytestmark = [
    pytest.mark.wayland,
    pytest.mark.skipif(os.environ.get("LOCUM_TEST_WAYLAND") != "1",
                       reason="drives a real Wayland session through xdg-desktop-portal: set LOCUM_TEST_WAYLAND=1 "
                              "(it shows the remote-desktop approval dialog and takes over pointer and keyboard)"),
]

HERE = os.path.dirname(os.path.abspath(__file__))
MARK = (600, 500, 100, 60)  # wayland_probe.MARK: the magenta rectangle, window coordinates
MAGENTA, BACKGROUND = (255, 0, 255), (32, 32, 32)
ENTRY_POINT = (120, 58)  # inside the probe's entry
TITLE = "locum wayland probe"

Event = Dict[str, Any]


def close_to(a: tuple, b: tuple, tolerance: int = 6) -> bool:
    return all(abs(x - y) <= tolerance for x, y in zip(a, b))


class Probe:
    """The probe window's process and the events it has recorded."""

    def __init__(self, log_path: str) -> None:
        self.log_path = log_path
        #: Desktop pixels per window pixel. 1 when the compositor's layout is logical; the
        #: monitor's scale when it is physical (GNOME's "physical" layout mode on HiDPI).
        self.k = 1.0
        open(log_path, "w").close()
        self.proc = subprocess.Popen([sys.executable, os.path.join(HERE, "wayland_probe.py"), log_path],
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def events(self) -> List[Event]:
        out = []
        with open(self.log_path, "r", encoding="utf-8") as fh:
            for line in fh:
                try:
                    out.append(json.loads(line))
                except ValueError:  # a line still being written
                    break
        return out

    def position(self) -> int:
        return len(self.events())

    def wait(self, since: int, done: Callable[[List[Event]], bool], timeout: float = 5.0) -> List[Event]:
        """Events recorded after ``since``, once ``done(events)`` holds (or at the timeout)."""
        deadline = time.monotonic() + timeout
        while True:
            events = self.events()[since:]
            if done(events) or time.monotonic() >= deadline:
                return events
            time.sleep(0.05)

    def of(self, since: int, *kinds: str, count: int = 1, timeout: float = 5.0) -> List[Event]:
        """The events of the given kinds recorded after ``since`` (waits for ``count`` of them)."""
        pick = lambda evs: [e for e in evs if e["type"] in kinds]  # noqa: E731
        return pick(self.wait(since, lambda evs: len(pick(evs)) >= count, timeout))

    def quiet(self, since: int, *kinds: str, settle: float = 0.6) -> List[Event]:
        """The events of the given kinds recorded after ``since``, after waiting ``settle`` seconds."""
        time.sleep(settle)
        return [e for e in self.events()[since:] if e["type"] in kinds]

    def desktop(self, x: float, y: float) -> tuple:
        """Window coordinates -> desktop coordinates (the window is fullscreen at the origin)."""
        return int(round(x * self.k)), int(round(y * self.k))

    def landed(self, event: Event, x: float, y: float) -> bool:
        """Whether a pointer event arrived at desktop position ``(x, y)`` (within a pixel)."""
        return abs(event["x"] * self.k - x) <= max(1.0, self.k) and abs(event["y"] * self.k - y) <= max(1.0, self.k)

    def text(self) -> str:
        texts = [e["text"] for e in self.events() if e["type"] == "text"]
        return texts[-1] if texts else ""

    def is_active(self) -> bool:
        active = [e["active"] for e in self.events() if e["type"] in ("active", "ready")]
        return bool(active and active[-1])

    def close(self) -> None:
        self.proc.terminate()
        try:
            self.proc.wait(5)
        except subprocess.TimeoutExpired:
            self.proc.kill()


@pytest.fixture(scope="module")
def state_path(tmp_path_factory: Any) -> str:
    return str(tmp_path_factory.mktemp("wayland") / "portal.json")


def start_backend(state_path: Optional[str], approve: bool) -> Any:
    from locum.backends.wayland import WaylandBackend

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        be = WaylandBackend(state_path=state_path, approval_timeout=120.0)
    approver = None
    if approve and os.environ.get("LOCUM_TEST_WAYLAND_APPROVE") == "atspi":
        approver = subprocess.Popen([sys.executable, os.path.join(HERE, "wayland_approve.py"), "60"])
    try:
        be.start_session()
    except BaseException:
        be.close()
        raise
    finally:
        if approver is not None:
            approver.terminate()
            approver.wait(5)
    return be


@pytest.fixture(scope="module")
def backend(state_path: str) -> Any:
    be = start_backend(state_path, approve=True)
    yield be
    be.close()


@pytest.fixture(scope="module")
def probe(backend: Any, tmp_path_factory: Any) -> Any:
    p = Probe(str(tmp_path_factory.mktemp("probe") / "events.jsonl"))
    try:
        ready = p.of(0, "ready", timeout=20)
        assert ready, "the probe window did not open (is PyGObject with GTK 4 installed?)"
        assert ready[0]["fullscreen"], "the probe window is not fullscreen: its coordinates are not desktop coordinates"
        # A compositor without physical input devices (headless) adds the pointer and the
        # keyboard to the seat only when the first virtual event arrives, and clients miss
        # that event. Send one of each before measuring anything.
        monitor = backend.monitors()[0].rect
        p.k = monitor.width / ready[0]["width"]
        assert abs(p.k - monitor.height / ready[0]["height"]) < 0.01, "the probe window does not cover the monitor"
        c = monitor.center
        backend.mouse_move(c.x + 1, c.y)
        backend.key_down("shift")
        backend.key_up("shift")
        time.sleep(0.5)
        backend.mouse_move(c.x, c.y)
        for _ in range(3):  # a click activates the window if the compositor did not focus it
            if p.is_active():
                break
            backend.mouse_down()
            backend.mouse_up()
            time.sleep(0.7)
        assert p.is_active(), "the probe window did not get keyboard focus"
        yield p
    finally:
        p.close()


@pytest.fixture
def entry(backend: Any, probe: Probe) -> Probe:
    """The probe with its entry focused and empty."""
    backend.mouse_move(*probe.desktop(*ENTRY_POINT))
    backend.mouse_down()
    backend.mouse_up()
    if probe.text():
        since = probe.position()
        for key in ("ctrl", "a"):
            backend.key_down(key)
        for key in ("a", "ctrl"):
            backend.key_up(key)
        backend.key_down("backspace")
        backend.key_up("backspace")
        probe.wait(since, lambda evs: any(e["type"] == "text" and e["text"] == "" for e in evs))
    time.sleep(0.2)
    assert probe.text() == ""
    return probe


def tap(backend: Any, *keys: str) -> None:
    for key in keys:
        backend.key_down(key)
        backend.key_up(key)


# ===================================================================== session
def test_the_session_grants_keyboard_pointer_and_a_monitor(backend: Any) -> None:
    from locum.backends.base import CAP_KEYBOARD, CAP_MOUSE, CAP_SCREENSHOT
    from locum.backends.wayland import _portal as P

    assert backend.session_handle
    assert backend._devices & P.DEVICE_KEYBOARD and backend._devices & P.DEVICE_POINTER
    monitors = backend.monitors()
    assert monitors and monitors[0].rect.width > 0 and monitors[0].rect.height > 0
    assert {CAP_KEYBOARD, CAP_MOUSE, CAP_SCREENSHOT} <= backend.capabilities
    assert all(scale for scale in backend._motion_scales().values()), "a stream's motion scale is unknown"


# ================================================================== screenshot
def test_a_screenshot_has_the_logical_layout_and_the_real_pixels(backend: Any, probe: Probe) -> None:
    layout = backend.virtual_screen()
    img = backend.screenshot()
    assert img.size == (layout.width, layout.height)
    left, top, width, height = MARK
    assert close_to(img.getpixel(probe.desktop(left + width // 2, top + height // 2)), MAGENTA)
    for inside in ((left + 2, top + 2), (left + width - 3, top + height - 3)):
        assert close_to(img.getpixel(probe.desktop(*inside)), MAGENTA), f"{inside} should be inside the rectangle"
    for outside in ((left - 3, top + 2), (left + 2, top - 3), (left + width + 2, top + height + 2)):
        assert close_to(img.getpixel(probe.desktop(*outside)), BACKGROUND), f"{outside} should be outside the rectangle"


def test_a_screenshot_region_is_cropped_in_logical_coordinates(backend: Any, probe: Probe) -> None:
    from locum.types import Rect

    left, top = probe.desktop(MARK[0] + 4, MARK[1] + 4)
    right, bottom = probe.desktop(MARK[0] + MARK[2] - 4, MARK[1] + MARK[3] - 4)
    img = backend.screenshot(Rect(left, top, right - left, bottom - top))
    assert img.size == (right - left, bottom - top)
    colors = img.getcolors(maxcolors=4096)
    assert colors and all(close_to(color, MAGENTA) for _n, color in colors)


def test_the_portal_screenshot_file_is_not_left_behind(backend: Any, probe: Probe) -> None:
    from locum.backends.wayland.backend import _xdg_pictures_dir

    def files() -> set:
        return {os.path.join(d, f) for d, _dirs, names in os.walk(_xdg_pictures_dir()) for f in names}

    before = files()
    backend.screenshot()
    assert files() == before


# ===================================================================== pointer
def test_an_absolute_move_lands_on_the_pixel_asked_for(backend: Any, probe: Probe) -> None:
    r = backend.monitors()[0].rect
    points = [probe.desktop(MARK[0] + 50, MARK[1] + 30), (r.left + 3, r.bottom - 4), (r.right - 1, r.bottom - 1),
              (r.right - 4, r.top + 200), tuple(r.center)]
    for x, y in points:
        since = probe.position()
        backend.mouse_move(x, y)
        backend.mouse_down()
        backend.mouse_up()
        down = probe.of(since, "button_down")
        assert down, f"no click arrived for ({x}, {y})"
        assert probe.landed(down[0], x, y), f"asked for ({x}, {y}), got {down[0]} (x{probe.k:g})"
        assert backend.mouse_position() == (x, y)


def test_a_move_outside_the_monitors_is_clamped_to_the_edge(backend: Any, probe: Probe) -> None:
    r = backend.monitors()[0].rect
    since = probe.position()
    backend.mouse_move(r.right + 500, r.bottom + 500)
    backend.mouse_down()
    backend.mouse_up()
    down = probe.of(since, "button_down")
    assert down and probe.landed(down[0], r.right - 1, r.bottom - 1)
    assert backend.mouse_position() == (r.right - 1, r.bottom - 1)


@pytest.mark.parametrize("button, gtk_button", [("left", 1), ("middle", 2), ("right", 3)])
def test_each_mouse_button_arrives_as_itself(backend: Any, probe: Probe, button: str, gtk_button: int) -> None:
    backend.mouse_move(*probe.desktop(300, 400))
    since = probe.position()
    backend.mouse_down(button)
    backend.mouse_up(button)
    events = probe.of(since, "button_down", "button_up", count=2)
    assert [(e["type"], e["button"]) for e in events] == [("button_down", gtk_button), ("button_up", gtk_button)]


def test_wheel_notches_scroll_in_the_documented_direction(backend: Any, probe: Probe) -> None:
    backend.mouse_move(*probe.desktop(300, 400))
    # locum: dy > 0 scrolls up, dx > 0 scrolls right. GTK: dy < 0 is up, dx > 0 is right.
    for args, expected in (({"dy": 1}, (0.0, -1.0)), ({"dy": -1}, (0.0, 1.0)),
                           ({"dx": 1}, (1.0, 0.0)), ({"dx": -1}, (-1.0, 0.0))):
        since = probe.position()
        backend.scroll(**args)
        events = probe.of(since, "scroll")
        assert events, f"no scroll event for {args}"
        assert (events[0]["dx"], events[0]["dy"]) == expected, f"scroll({args}) arrived as {events[0]}"


def test_a_drag_keeps_the_button_down_while_the_pointer_moves(backend: Any, probe: Probe) -> None:
    since = probe.position()
    backend.mouse_move(*probe.desktop(200, 300))
    probe.of(since, "motion")  # arrived: it is not part of the drag
    since = probe.position()
    backend.mouse_down()
    for x in (240, 280, 320):
        backend.mouse_move(*probe.desktop(x, 330))
        time.sleep(0.05)
    backend.mouse_up()
    events = probe.of(since, "button_up", timeout=5) and probe.events()[since:]
    kinds = [e["type"] for e in events if e["type"] in ("button_down", "motion", "button_up")]
    assert kinds[0] == "button_down" and kinds[-1] == "button_up" and kinds.count("motion") >= 3
    up = [e for e in events if e["type"] == "button_up"][0]
    assert probe.landed(up, *probe.desktop(320, 330))


# ==================================================================== keyboard
def test_typed_keys_reach_the_focused_entry(backend: Any, entry: Probe) -> None:
    text = "Hello, World! 0123456789 (a+b)*c=d; x<y>z? [ok] {ok} 'q' \"q\" a_b-c/d\\e|f ~`@#$%^&"
    for ch in text:
        tap(backend, ch)
    entry.wait(0, lambda _evs: entry.text() == text, timeout=10)
    assert entry.text() == text


def test_an_uppercase_letter_is_sent_with_shift_and_released(backend: Any, entry: Probe) -> None:
    since = entry.position()
    tap(backend, "Q")
    tap(backend, "q")
    entry.wait(since, lambda _evs: entry.text() == "Qq")
    assert entry.text() == "Qq"
    downs = [(e["key"], e["mods"]) for e in entry.events()[since:] if e["type"] == "key_down" and e["char"]]
    assert downs == [("Q", ["shift"]), ("q", [])]  # Shift did not stay down


@pytest.mark.parametrize("key, gdk_name", [
    ("enter", "Return"), ("tab", "Tab"), ("escape", "Escape"), ("backspace", "BackSpace"), ("delete", "Delete"),
    ("left", "Left"), ("right", "Right"), ("up", "Up"), ("down", "Down"), ("home", "Home"), ("end", "End"),
    ("pageup", "Page_Up"), ("pagedown", "Page_Down"), ("f5", "F5"), ("f12", "F12"), ("space", "space"),
])
def test_named_keys_arrive_as_the_right_key(backend: Any, probe: Probe, key: str, gdk_name: str) -> None:
    since = probe.position()
    tap(backend, key)
    events = probe.of(since, "key_down", "key_up", count=2)
    assert [(e["type"], e["key"]) for e in events] == [("key_down", gdk_name), ("key_up", gdk_name)]


def test_a_shortcut_letter_is_not_shifted(backend: Any, probe: Probe) -> None:
    # ctrl+A must arrive as Ctrl+a: an uppercase keysym would make the compositor add Shift.
    since = probe.position()
    backend.key_down("ctrl")
    backend.key_down("A")
    backend.key_up("A")
    backend.key_up("ctrl")
    downs = [e for e in probe.of(since, "key_down", count=2) if e["key"].lower() == "a"]
    assert downs and downs[0]["key"] == "a" and downs[0]["mods"] == ["ctrl"]
    ups = probe.of(since, "key_up", count=2)
    assert [e["key"] for e in ups][-1] == "Control_L"


@pytest.mark.parametrize("modifier", ["shift", "ctrl", "alt"])
def test_a_click_right_after_a_modifier_is_a_modified_click(backend: Any, probe: Probe, modifier: str) -> None:
    # Mutter delivers a keysym a few milliseconds later than a button sent right after it;
    # the backend waits KEY_SETTLE so that the modifier is down when the button arrives.
    backend.mouse_move(*probe.desktop(300, 400))
    for _ in range(5):
        since = probe.position()
        backend.key_down(modifier)
        backend.mouse_down()
        backend.mouse_up()
        backend.key_up(modifier)
        events = probe.of(since, "key_down", "button_down", "button_up", "key_up", count=4)
        assert [e["type"] for e in events] == ["key_down", "button_down", "button_up", "key_up"]
        assert events[1]["mods"] == [modifier] and events[2]["mods"] == [modifier]


def test_release_all_lets_go_of_held_keys_and_buttons(backend: Any, probe: Probe) -> None:
    backend.mouse_move(*probe.desktop(300, 400))
    since = probe.position()
    backend.key_down("shift")
    backend.mouse_down()
    backend.release_all()
    events = probe.of(since, "key_down", "key_up", "button_down", "button_up", count=4)
    assert [e["type"] for e in events] == ["key_down", "button_down", "button_up", "key_up"]
    since = probe.position()
    tap(backend, "a")
    assert probe.of(since, "key_down")[0]["mods"] == []  # nothing is still held


# ============================================================ Desktop + AT-SPI
@pytest.fixture(scope="module")
def desktop(backend: Any, probe: Probe) -> Any:
    from locum.desktop import Desktop

    return Desktop(backend, failsafe=False, default_timeout=10)


def test_the_probe_window_is_listed_and_active(backend: Any, probe: Probe) -> None:
    windows = [w for w in backend.list_windows() if w.title == TITLE]
    assert len(windows) == 1 and windows[0].is_active
    assert backend.foreground_handle() == windows[0].handle


def test_a_button_is_pressed_with_its_native_action(desktop: Any, probe: Probe) -> None:
    since = probe.position()
    window = desktop.window(TITLE)
    window.find('button "probe button"').click()
    assert probe.of(since, "clicked"), "the button was not pressed"
    assert not probe.of(since, "button_down", count=0), "a native action must not move or press the mouse"
    count = probe.of(since, "clicked")[0]["count"]
    assert window.find(f'text "clicks: {count}"').name == f"clicks: {count}"


def test_element_type_types_and_reads_the_text_back(desktop: Any, entry: Probe) -> None:
    edit = desktop.window(TITLE).find("edit")
    edit.type("Typed 123")
    assert edit.last_verification.status == "verified"
    assert entry.text() == "Typed 123"


def test_set_text_replaces_the_text_and_verifies_it(desktop: Any, entry: Probe) -> None:
    edit = desktop.window(TITLE).find("edit")
    edit.set_text("first")
    edit.set_text("Second value 42")
    assert edit.last_verification.status == "verified"
    assert entry.text() == "Second value 42"


def test_desktop_type_goes_to_the_focused_entry(desktop: Any, entry: Probe) -> None:
    desktop.type("plain typing")
    entry.wait(0, lambda _evs: entry.text() == "plain typing")
    assert entry.text() == "plain typing"


def test_desktop_type_enters_characters_the_layout_lacks(desktop: Any, backend: Any, entry: Probe) -> None:
    from locum.backends.base import CAP_CLIPBOARD

    if CAP_CLIPBOARD not in backend.capabilities:
        pytest.skip("wl-clipboard is not installed")
    text = "na\u00efve caf\u00e9, 5 \u20ac"  # the compositor drops a key press for a character the layout lacks
    desktop.type(text)
    entry.wait(0, lambda _evs: entry.text() == text)
    assert entry.text() == text


def test_the_clipboard_round_trips_and_pastes(desktop: Any, backend: Any, entry: Probe) -> None:
    from locum.backends.base import CAP_CLIPBOARD

    if CAP_CLIPBOARD not in backend.capabilities:
        pytest.skip("wl-clipboard is not installed")
    text = "clipboard: café € 42"  # characters the layout may lack: only a paste can enter them
    backend.set_clipboard(text)
    assert backend.get_clipboard() == text
    desktop.hotkey("ctrl", "v")
    entry.wait(0, lambda _evs: entry.text() == text)
    assert entry.text() == text


# ================================================================ restore token
def test_a_second_session_is_restored_without_asking_again(backend: Any, probe: Probe, state_path: str) -> None:
    from locum.backends.wayland import _portal as P

    if backend._version(P.REMOTE_DESKTOP) < 2:
        pytest.skip("this portal has no restore tokens (RemoteDesktop version 1)")
    assert P.TokenStore(state_path).load(), "the first session stored no restore token"
    started = time.monotonic()
    second = start_backend(state_path, approve=False)  # nobody answers a dialog: it must not appear
    try:
        assert time.monotonic() - started < 15
        assert second._devices == backend._devices and second.monitors() == backend.monitors()
        since = probe.position()
        second.mouse_move(*probe.desktop(310, 410))
        second.mouse_down()
        second.mouse_up()
        down = probe.of(since, "button_down")
        assert down and probe.landed(down[0], *probe.desktop(310, 410))
    finally:
        second.close()
