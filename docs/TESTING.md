# Testing desktop apps with locum

locum ships two things for tests:

* a **pytest plugin** (registered automatically when locum is installed) with
  `locum_desktop` and `locum_app` fixtures, a `--locum-backend` switch (use `mock`
  on CI) and a trace saved for every failing test;
* **traces** (`locum.trace`): a step-by-step record of everything a `Desktop`
  did -- method, arguments, resolved target, result or error, log notes and
  screenshots -- saved as one self-contained HTML page.

## The pytest plugin

```python
# test_calculator.py
def test_seven_plus_one(locum_app):
    calc = locum_app("calc.exe", window="Calculator", timeout=15)
    for name in ("Seven", "Plus", "One", "Equals"):
        calc.find(f'button "{name}"').click()
    assert "8" in calc.find("#CalculatorResults").name
```

```
pytest                                  # the platform's backend, a trace for each failure
pytest --locum-backend mock             # in-memory virtual desktop (CI, no display needed)
pytest --locum-trace on                 # save a trace for every test that uses `locum_desktop`
pytest --locum-trace off                # no tracing at all
pytest --locum-trace-dir build/traces   # where traces go (default: .locum-traces)
pytest --locum-screenshots all          # a screenshot after every step (default: errors only)
pytest --locum-aliases                  # also provide the fixtures as `desktop` and `app`
```

### Fixtures

| Fixture | What it gives you |
| --- | --- |
| `locum_desktop` | A fresh `Desktop` per test on the selected backend. Real backends run with the screen-corner fail-safe **on**; `mock` gets a new `MockBackend` per test (`desktop.backend`) and no fail-safe. Closed after the test (held keys/buttons released). |
| `locum_app` | A factory: `locum_app(command, window=None, *, timeout=None, **launch_kw)` launches through `locum_desktop.launch(command, wait_window=window)` and returns the new `Window` (`window=None`: any window that appears after the launch). At teardown it closes the windows **it** returned that are still open -- nothing else. |
| `locum_tracer` | The `Tracer` recording this test's `locum_desktop` (`None` with `--locum-trace off`), e.g. to assert on steps or save extra copies. |

The names are prefixed because the plugin is active in **every** project that
has locum installed. A plugin fixture called `app` would collide with the `app`
fixture of Flask, FastAPI or pytest-flask suites, and which one a test received
would depend on the order the plugins were registered in. With the `locum_`
prefix, locum never takes a name another plugin or your `conftest.py` uses. A
fixture with the same name in your `conftest.py` or test module still overrides
the plugin's (standard pytest rules).

**Short names (opt-in).** `--locum-aliases`, or `locum_fixture_aliases = true`
in the ini file, also provides the fixtures as `desktop` and `app`. Turn this on
only in suites where nothing else defines those names:

```toml
[tool.pytest.ini_options]
locum_fixture_aliases = true
```

**Upgrading.** Older versions named the fixtures `desktop` and `app`. Rename the
test parameters, or turn on the aliases.

### Options

Each option also has an ini key, so a project can set defaults in `pytest.ini`
/ `pyproject.toml` (`[tool.pytest.ini_options]`):

| Command line | ini key | Default |
| --- | --- | --- |
| `--locum-backend NAME` | `locum_backend` | `$LOCUM_BACKEND`, else the ini key, else the platform's backend |
| `--locum-trace {off,on,failed}` | `locum_trace` | `failed` |
| `--locum-trace-dir DIR` | `locum_trace_dir` | `.locum-traces` (relative to where pytest was started) |
| `--locum-screenshots {errors,all,none}` | `locum_screenshots` | `errors` |
| `--locum-aliases` | `locum_fixture_aliases` | `false` |

```toml
[tool.pytest.ini_options]
locum_trace = "failed"
locum_trace_dir = "build/locum-traces"
```

On CI, `LOCUM_BACKEND=mock pytest` (or `--locum-backend mock`) runs everything
against the in-memory desktop.

### Traces of failing tests

With the default `--locum-trace failed`, every test that uses `locum_desktop` is
traced and, when it fails (in setup, the test itself or teardown), the trace is
saved as `<trace dir>/<test id>.html` (characters other than letters, digits,
`.`, `_`, `-` become `_`). The failure report says where:

```
------------------------------- locum trace -------------------------------
trace saved: /work/.locum-traces/tests_test_invoice.py_test_submit.html
```

and the path is added to the test's `user_properties` as `locum_trace`, which
`--junitxml` writes as a `<property>` (CI systems can attach it as an artifact).
Tests that pass leave nothing behind.

**Screenshots.** Every step is recorded, but screenshots are taken only when they
are needed. This is the default, `--locum-screenshots errors`: one screenshot at
the step that failed, plus a final "Screen at failure" screenshot when the test
fails (this also covers an `assert` in the test that no step raised). A screenshot
captures the whole desktop and takes about as long as one
`desktop.screenshot()`. Taking one after every step of every test would slow the
suite down, and would put whatever else was on screen into every trace.
`--locum-screenshots all` adds a screenshot after every step, when you need the
full film strip. `none` takes no screenshots (steps are still recorded). Use
`--locum-trace off` to turn tracing off entirely.

### Testing against the mock backend

The mock backend is a full virtual desktop: windows, widgets, an
accessibility tree, a rendered screen. Build the scene through
`locum_desktop.backend`:

```python
def test_submit_invoice(locum_desktop):
    win = locum_desktop.backend.add_window("Invoice", (100, 100, 500, 400), app="erp")
    win.add_edit("Customer", (20, 50, 250, 28))
    sent = []
    win.add_button("Submit", (20, 340, 80, 30), on_click=lambda w: sent.append(True))

    locum_desktop.find('edit "Customer"').type("ACME")
    locum_desktop.click('button "Submit"')
    assert sent == [True]
```

To test code that uses `locum_app(...)` on the mock backend, make `launch` open a
window (the mock's own `launch` only records the command):

```python
import pytest

@pytest.fixture
def fake_calc(locum_desktop):
    be = locum_desktop.backend
    be.launch = lambda command, **kw: be.add_window("Calculator", (200, 200, 320, 480), app="calc")
    return be

def test_opens(fake_calc, locum_app):
    assert locum_app("calc.exe", window="Calculator").title == "Calculator"
```

## Traces in scripts

```python
from locum import Desktop
from locum.trace import Tracer, trace

d = Desktop()

# 1. Explicit: record, then save.
with Tracer(d) as t:
    d.window("Invoice").activate()
    d.click('button "OK"')
t.save_html("trace.html")       # or t.save_json("trace.json")

# 2. Saved on exit -- also when the block raises.
with trace(d, "traces/login.html", screenshots="errors"):
    d.find('edit "User"').type("ada")
    d.click('button "Sign in"')
```

`Tracer(desktop, *, screenshots=True, before=False, max_width=1280, quality=80,
redact=(), log_level=logging.INFO, title=None)`:

* `screenshots` -- `True` (after every step), `"errors"` (only after a failed
  step) or `False`. `before=True` adds one before each step too. Screenshots are
  downscaled to `max_width` and embedded as JPEG.
* `redact` -- strings that must never appear in the trace.
* `log_level` -- `locum.*` log records at this level or above are attached to the
  step that was running (self-healed selectors from `locum.heal` are marked
  "healed" in the timeline); records outside any step are listed separately.

What gets recorded: every public action and lookup of that `Desktop` instance
(`click`, `double_click`, `right_click`, `move`, `drag`, `scroll`, `type`,
`press`, `hotkey`, `find`, `find_all`, `exists`, `wait` -- including
`state="gone"` --, `window`, `launch`, `locate`, `wait_image`, `find_text`, ...;
see `locum.trace.DESKTOP_METHODS`), and the actions of the elements and windows
those lookups return (`d.find(...).click()`, `win.close()`...). Internal calls
(`click` resolving its selector with `find`) are not separate steps; they fill
in the step's target: the selector, the element's description, its bounds and
the clicked point.

Each step has: index, start time, duration, method, arguments, target, result
or error (type, message, traceback), annotations and screenshots. `t.steps` is
a list of `TraceStep`; `t.to_dict()` / `t.save_json()` give the same data as
JSON (`screenshots=False` leaves the images out).

The tracer wraps the methods on the instance only (the `Desktop` class is not
touched) and `stop()` -- or leaving the `with` block -- restores them exactly.
One tracer at a time per desktop.

### The HTML page

One file, no external assets: inline CSS/JS, screenshots as base64, every piece
of user content HTML-escaped. The left column is the timeline (green = passed,
red = failed, a "healed" chip where a selector was self-healed); clicking a step
(or using the arrow keys) shows its screenshot large with the target's bounds
outlined and the clicked point marked, plus selector, element, arguments,
result or error and annotations. The first failed step is selected on open.
Without JavaScript all steps are shown one after another.

### Secrets

These are recorded as `***`, and are also scrubbed from error and log messages:

* text typed into a password field (`d.type(...)` while one has focus,
  `element.type(...)` / `element.set_text(...)` on one);
* text put on the clipboard (`clipboard_set`), and text read from it
  (`clipboard_get` -- the clipboard often holds a password copied from a
  password manager);
* text that a call on a password field returns, and the text value of a
  `wait_until` predicate. `d.wait_until(lambda: field.value)` returns the field's
  content, so it is never written to the trace.

A password field's value never appears in element descriptions. Screenshots show
the screen as it is. Password fields show bullets, but any other sensitive data
on screen is captured. Use `screenshots="errors"` (the plugin's default) or
`False` where that matters, and `redact=[...]` for known strings in text.

Screenshots are of the **whole screen**, so a trace of a test run on your own
desktop also contains every other window that was visible (a terminal, mail,
a browser). This is why the plugin only takes screenshots on failure by default.
Keep the trace directory out of version control (`.locum-traces/` in
`.gitignore`), and run UI tests on a dedicated machine or VM, or with
`--locum-screenshots none` / `--locum-trace off`, when that matters.

## Acceptance scenarios (real applications)

The unit suite runs against the mock desktop, and CI's real-desktop jobs only
drive windows locum opens itself. Before relying on unattended runs against
your own applications, run the acceptance scenarios in `tests/acceptance/` on
the machine that will do the work. They are opt-in and skipped by default:

```powershell
pip install pytest pywin32 psutil
$env:LOCUM_ACCEPTANCE = "1"
python -m pytest tests/acceptance -m "acceptance and not sap" -rs     # Excel dialogs
$env:LOCUM_ACCEPTANCE_SAP = "1"
python -m pytest tests/acceptance -m sap -rs                          # SAP GUI: export + the SAP bridge
```

| Scenario | What it proves |
|---|---|
| `test_save_changes_prompt_dont_save` | Excel's *Save changes?* prompt on closing a dirty workbook is found among that Excel's windows and answered *Don't Save* by native invoke; the file on disk is unchanged. |
| `test_overwrite_prompt_yes` | *A file named ... already exists. Replace it?* on `SaveAs` is answered *Yes*; the new content is on disk. |
| `test_save_as_dialog_exact_file_name` | The common *Save As* dialog's file name is entered with `set_text(native=True, verify="exact")` (`last_verification.verified`) and *Save* invoked; Excel receives exactly that path. |
| `test_se16n_export_to_local_file` | An idle SAP GUI session on its home screen runs SE16N on `T001`, exports it as a local unconverted file (ALV `&PC`, so no Excel opens), and locum answers any *SAP GUI Security* prompt with *Allow*; the file has a header and rows; the session is sent back to its home screen. |
| `test_sap_bridge_live.py` (9 tests) | `locum.bridges.sap` on a real SAP GUI, read-only: sessions and attach filters, `start_transaction` (also from the menu state that swallows a start), status-bar errors as `SapError`, text fields, buttons, virtual keys, check boxes, radio buttons, tabs and combo boxes (FBL3N selection screen, SU3 without saving), the SE16N table control (read, write, scroll) and its ALV grid on `T001`, a popup, selectors, and the policy gate with a dry run and the audit log. Tests for a transaction you are not authorized for skip. |

Safety rules the scenarios follow:

* **Private Excel only.** A child process starts its own instance with
  `DispatchEx` and always quits it; dialogs are looked up only among windows
  of *that* process id. Workbooks open in your own Excel are never touched.
* **No input.** Buttons are pressed with accessibility-native invoke and text
  is entered with native set-value. The Excel tests fail if anything would
  move the mouse or press a key, so they run while you keep working (but
  Excel windows do appear on screen for a few seconds each).
* **Local files.** Everything is written to a pytest temp directory, never a
  synced folder.
* **SAP is read-only and borrowed.** A session is used only if it is idle and
  on its home screen, probed with a deadline (a frozen session is skipped, not
  waited on); no session is opened, closed or killed; the scenario skips when
  none is free.
* **No popup watchdog.** Stop any tool that auto-answers Excel/SAP dialogs
  while the scenarios run, or it will race them.

CI: the `acceptance-self-hosted` job runs them on demand (`workflow_dispatch`)
on a self-hosted Windows runner labelled `excel` that is logged in to an
interactive desktop; register the runner yourself. Hosted runners have neither
Excel nor SAP GUI.

## Wayland on a real compositor

The Wayland backend's unit tests run against a fake D-Bus portal
(`tests/test_wayland_backend.py`). `tests/acceptance/test_wayland_live.py` runs
the real thing: locum talks to the session's xdg-desktop-portal, the compositor
injects the input, and a probe window (`tests/acceptance/wayland_probe.py`, a
fullscreen GTK 4 Wayland client) writes down every event it receives. A test
passes only when the client got what locum sent. Screenshots are compared with
a rectangle of known colour and position that the probe draws.

Run it inside the session you want to check (GNOME or KDE):

```bash
pip install -e .[wayland,dev]        # plus PyGObject with GTK 4, wl-clipboard
LOCUM_TEST_WAYLAND=1 python -m pytest tests/acceptance/test_wayland_live.py -v
```

It takes over the pointer and the keyboard for about fifteen seconds and opens
one fullscreen window. The approval dialog appears once. On GNOME, select the
monitor, turn *Allow Remote Interaction* **on** (it is off by default; without
it the session gets no keyboard and no pointer) and press *Share*. GNOME Shell
also asks once whether apps may take screenshots.

To run it without touching the desktop you are sitting at, use a headless
compositor: `tools/wayland_headless.sh gnome` or `tools/wayland_headless.sh kde`
start GNOME Shell (`--headless --virtual-monitor`) or KWin (`--virtual`) with
its own D-Bus session, accessibility bus, PipeWire and portal, and run the
suite in it. `LOCUM_HEADLESS_MONITOR`, `LOCUM_HEADLESS_SCALE` and
`LOCUM_HEADLESS_LAYOUT` choose the monitor. There,
`tests/acceptance/wayland_approve.py` answers the approval dialog through AT-SPI
actions in place of a person.

| Tests | What they prove |
|---|---|
| session | the portal grants keyboard and pointer and reports the monitor; the motion scale of every stream is known |
| screenshots (3) | the image has the layout's size; the probe's rectangle is where it is drawn, to the pixel; a region is cropped in the same coordinates; the portal's file is deleted |
| pointer (8) | a click lands on the pixel asked for, corners included; a move outside the monitors is clamped; left, middle and right arrive as themselves; wheel notches scroll in the documented direction; a drag keeps the button down |
| keyboard (22) | every printable ASCII character reaches a focused entry; an uppercase letter is sent with Shift and Shift is released; 16 named keys arrive as the right key; `ctrl+A` arrives as Ctrl+a; a click right after Shift, Ctrl or Alt is a modified click; `release_all` releases what is held |
| `Desktop` and AT-SPI (7) | the window is listed and active; a button is pressed with its native action, without the mouse; `Element.type` and `set_text` read the text back; `Desktop.type` types, and pastes characters the layout lacks; the clipboard round-trips |
| restore token | a second session starts without a dialog and its input works |

### What was run

42 tests passed in each of these, on Arch Linux with Python 3.14,
xdg-desktop-portal 1.22.1 and PipeWire 1.6, on headless sessions:

| Compositor | Portal backend | Monitor |
|---|---|---|
| GNOME Shell 51.1 (mutter) | xdg-desktop-portal-gnome 51.0 | 1280x800 at scale 1 |
| | | 2560x1600 at scale 2 (logical layout mode) |
| | | 1920x1200 at scale 1.5 |
| | | 2560x1600 at scale 2, physical layout mode |
| KWin 6.8.1 | xdg-desktop-portal-kde 6.8.1 | 1280x800 at scale 1 |
| | | 1280x800 logical at scale 2 |

Checked by hand in addition, on GNOME with two monitors (1280x800 and
1024x768): the two streams and their positions, a screenshot spanning both, and
clicks on both monitors, including moves along the top bar from one monitor to
the other.

Not checked, so do not assume it:

* **A person at a physical screen.** Every run was headless, with virtual
  monitors and no physical keyboard or mouse, and the approval dialog was
  answered through AT-SPI. The compositors, portals and Wayland client were the
  real ones; the hardware was not.
* Other versions of GNOME, KDE and xdg-desktop-portal.
* KDE with several monitors, GNOME with monitors of different scales, rotated
  monitors.
* Keyboard layouts other than US.
* Compositors without a RemoteDesktop portal have no input at all
  (xdg-desktop-portal-hyprland, -wlr). Screenshots, AT-SPI and native element
  actions were checked by hand on Hyprland 0.56.

### What the real compositors showed

None of these could be seen against the fake portal. The first four are fixed
in the backend; the last four are how the desktops behave.

* **GNOME, scaled monitor: most of the screen could not be reached.** Mutter
  divides a stream position by the monitor's scale, and xdg-desktop-portal
  rejects a position outside the stream's logical size (`Invalid position`),
  so an absolute move reached only the top-left 1/scale of each axis. The rest
  is now reached with an absolute move followed by a relative one, which mutter
  applies 1:1 in this mode.
* **GNOME: a modifier pressed just before a click arrived after it.** Mutter
  delivers a keysym a few milliseconds later than a pointer event sent right
  after it; with no pause, a button reached the application before Shift 15
  times out of 15. A pointer event now waits 30 ms after the last key event.
* **GNOME, several monitors: the top bar's barrier stopped the pointer.**
  Mutter applies GNOME Shell's pointer barriers to an absolute move as to a
  mouse, so a move along the top of one monitor into the next ended at the
  edge, and the move after it was wrong too. A move to another monitor now goes
  through the centre of both.
* **A portal that did not answer was reported as a portal without input.**
  While GNOME Shell's screenshot prompt is open, xdg-desktop-portal answers
  nothing; the timeout was read as "no RemoteDesktop interface" and remembered.
  It now raises an error that says to look for a prompt.
* GNOME's approval dialog has *Allow Remote Interaction* off by default.
* A headless GNOME session has no keyboard and no pointer on its seat until
  the first virtual event arrives, and applications miss that event. The suite
  sends one of each before it measures anything. A machine with a keyboard and
  a mouse attached is not affected.
* A key press for a character the keyboard layout lacks is dropped by the
  compositor without an error (mutter logs a warning). `Desktop.type` and
  `Element.type` paste such characters.
* KDE's portal saves each screenshot in the Pictures folder and fails with a
  bare error when that folder does not exist. locum's error now names the
  folder.
