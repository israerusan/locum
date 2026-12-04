"""``locum.bridges.sap`` against a real, logged-on SAP GUI.

Read-only. An idle session on its home screen is borrowed and sent back there. Only
display transactions and selection screens are used (SE16N on T001, the FBL3N selection
screen, SU3 without saving); nothing is posted, saved, exported or executed in the
background, and no session is opened or closed.

Every wrapper of the bridge is driven here through the real COM object graph: session
listing on probe threads, attach filters, text fields, buttons, virtual keys, the status
bar, check boxes, radio buttons, tabs, combo boxes, a classic table control (with a
scroll), an ALV grid, popups, selectors, the policy gate, dry runs and the audit log.
"""

from __future__ import annotations

import pytest

pytestmark = [pytest.mark.acceptance, pytest.mark.sap]

HOME = ("SESSION_MANAGER", "SMEN", "S000")
TABLE = "wnd[0]/usr/tblSAPLSE16NSELFIELDS_TC"
GRID = "wnd[0]/usr/cntlRESULT_LIST/shellcont/shell"


def _home(com) -> None:
    """Back to the menu with the ``/n`` command (raw COM: also the clean-up when a test failed)."""
    try:
        for i in range(com.Children.Count - 1, 0, -1):  # popups left open by a failed test
            com.Children(i).Close()
        com.findById("wnd[0]/tbar[0]/okcd").Text = "/n"
        com.findById("wnd[0]").sendVKey(0)
    except Exception:  # noqa: BLE001 - best effort
        pass


@pytest.fixture(scope="module")
def target():
    """``(connection, session)`` of an idle session on its home screen."""
    pytest.importorskip("win32com.client")
    from locum.bridges import sap
    from locum.errors import LocumError

    try:
        listed = sap.sessions()
    except LocumError as exc:
        pytest.skip(f"no scriptable SAP GUI: {exc}")
    free = [i for i in listed if not i.busy and not i.hung and not i.disabled_by_server and i.transaction in HOME]
    if not free:
        pytest.skip("no idle SAP GUI session on its home screen: "
                    + ("; ".join(f"ses[{i.session}] {i.transaction}" for i in listed) or "none open"))
    return free[0]


@pytest.fixture
def s(target):
    from locum.bridges import sap

    session = sap.attach(connection=target.connection, session=target.session)
    if session.transaction not in HOME:
        pytest.skip(f"the borrowed session is in use now ({session.transaction})")
    try:
        yield session
    finally:
        _home(session.com)


def _se16n_t001(s, max_lines: int = 50):
    s.start_transaction("SE16N")
    s.find("wnd[0]/usr/ctxtGD-TAB").text = "T001"
    s.send_vkey(0)
    s.find("wnd[0]/usr/txtGD-MAX_LINES").text = str(max_lines)


# ---------------------------------------------------------------------- sessions / attach
def test_sessions_and_attach_filters(target):
    from locum.bridges import sap
    from locum.errors import ElementNotFound

    assert target.system and target.user and len(target.client) == 3 and target.description
    # The engine object is the real GuiApplication.
    assert int(sap.engine().Children.Count) >= 1

    session = sap.attach(system=target.system, client=int(target.client), user=target.user.lower(),
                         connection=target.connection, session=target.session)
    info = session.info
    assert info["system"] == target.system and info["client"] == target.client and info["user"] == target.user
    assert info["language"] and info["program"] and isinstance(info["screen_number"], int)
    assert not session.busy and session.wait_ready(1) is session
    assert target.system in repr(session)
    # The SAP Logon description works as `system=` and as a `connection=` glob.
    assert sap.attach(system=target.description, session=target.session).info["system"] == target.system
    assert sap.attach(connection=target.description[:6] + "*", session=target.session).info["user"] == target.user
    # No deadline: sessions read on the calling thread give the same list.
    assert [i.to_dict() for i in sap.sessions(probe_timeout=None)] == [i.to_dict() for i in sap.sessions()]

    with pytest.raises(ElementNotFound, match="Open sessions: con"):
        sap.attach(system="NO_SUCH_SYSTEM")
    with pytest.raises(ElementNotFound):
        sap.attach(connection=target.connection, session=target.session, client="999")


# ---------------------------------------------------------------------- navigation / status bar
def test_start_transaction_status_bar_and_errors(s):
    from locum.bridges import sap
    from locum.errors import ActionTimeout, ElementNotFound

    sb = s.start_transaction("/nSE16N")
    assert isinstance(sb, sap.SapStatusbar) and s.transaction == "SE16N"
    assert s.active_window.title == "General Table Display" and [w.id for w in s.windows()] == ["wnd[0]"]
    assert s.active_window.handle and s.active_window.bounds.width > 100

    # A table that does not exist: an error message in the status bar.
    s.find("wnd[0]/usr/ctxtGD-TAB").text = "ZZ_NO_SUCH_TAB"
    sb = s.send_vkey(0)
    assert sb.message_type == "E" and sb.is_error and sb.text and sb.message_id and sb.message_number
    with pytest.raises(sap.SapError) as ei:
        s.check_status()
    assert ei.value.message_type == "E" and ei.value.text == sb.text
    assert sb.to_dict()["message_type"] == "E"

    # An unknown transaction is an error too, and is not repeated by the swallowed-start check.
    sb = s.start_transaction("ZZNOPE99")
    assert sb.message_type == "E" and "ZZNOPE99" in sb.text

    assert not s.exists("wnd[0]/usr/txtNO_SUCH_FIELD") and s.exists("wnd[0]/sbar")
    with pytest.raises(ElementNotFound, match="NO_SUCH_FIELD"):
        s.find("wnd[0]/usr/txtNO_SUCH_FIELD")
    with pytest.raises(ActionTimeout, match="did not appear"):
        s.find("wnd[1]", timeout=0.5)


def test_start_from_the_menu_reached_with_session_manager(s):
    # The state that swallows a start on a real system: the menu opened as a transaction.
    for tcode in ("FB03", "SE16N"):
        s.start_transaction("SESSION_MANAGER")
        s.start_transaction(tcode)
        assert s.transaction == tcode


# ---------------------------------------------------------------------- fields, buttons, selectors
def test_text_fields_buttons_and_selectors(s):
    from locum.bridges import sap
    from locum.errors import ElementNotFound, NotSupported

    s.start_transaction("SE16N")
    field = s.find("wnd[0]/usr/ctxtGD-TAB")
    assert isinstance(field, sap.SapTextField) and field.type == "GuiCTextField" and field.name == "GD-TAB"
    assert field.label == "Table" and field.changeable and not field.is_password and field.max_length
    assert field.bounds is not None and field.to_dict()["id"] == "wnd[0]/usr/ctxtGD-TAB"
    before = field.text  # SE16N remembers the last table
    with pytest.raises(ValueError, match="MaxLength"):
        field.set_text("X" * (field.max_length + 1))
    assert field.text == before
    field.text = "T001"
    assert field.text == "T001"
    assert s.set_text("wnd[0]/usr/ctxtGD-TAB", "t001").caret_to_end().text.upper() == "T001"
    field.set_focus()

    # The full id works as well as the session-relative one.
    full = str(field.com.Id)
    assert full.startswith("/app/con[") and s.find(full).id == field.id

    described = s.find("wnd[0]/usr/txtGD_TABL_TEXT")
    assert not described.changeable
    with pytest.raises(ElementNotFound, match="not changeable"):
        described.set_text("x")
    with pytest.raises(NotSupported, match="cannot be pressed"):
        s.press("wnd[0]/usr/ctxtGD-TAB")

    # Selectors and the tree over the real screen.
    online = s.find_all('button[name*="Online"]')
    assert [b.id for b in online] == ["wnd[0]/tbar[1]/btn[8]"] and isinstance(online[0], sap.SapButton)
    assert s.find_all('edit[name="Table"]')[0].id == "wnd[0]/usr/ctxtGD-TAB"
    assert [t.id for t in s.find_all("table")] == [TABLE]
    tree = s.tree(max_depth=4)
    assert 'window "General Table Display"' in tree and "wnd[0]/usr/ctxtGD-TAB" in tree
    node = sap.SapNode(field.com, s)
    assert node.role == "edit" and node.value.upper() == "T001" and "editable" in node.states
    assert node.attributes()["sap_type"] == "GuiCTextField" and node.parent.role == "pane"
    assert len(list(sap.iter_tree(s.find("wnd[0]/tbar[1]")))) > 5

    # Enter by toolbar button. T001 has no text table, so "No texts" is display-only here:
    # SAP GUI ignores a write to it without any error, and the bridge refuses instead.
    s.press("wnd[0]/tbar[0]/btn[0]")
    assert s.find("wnd[0]/usr/txtGD_TABL_TEXT").text
    box = s.find("wnd[0]/usr/chkGD-NO_TXT")
    assert isinstance(box, sap.SapCheckBox) and box.label == "No texts"
    if not box.changeable:
        with pytest.raises(ElementNotFound, match="not changeable"):
            box.set_selected(not box.selected)
        assert "disabled" in sap.SapNode(box.com, s).states


# ---------------------------------------------------------------------- table control + ALV grid
def test_table_control_and_alv_grid(s):
    from locum.bridges import sap
    from locum.errors import ElementNotFound

    _se16n_t001(s)
    table = s.find(TABLE)
    assert isinstance(table, sap.SapTableControl)
    titles = [t for _, t in table.columns]
    assert "Fld name" in titles and "Fr.Value" in titles and table.columns[0][0]
    rows, visible = table.row_count, table.visible_row_count
    assert rows > 1 and 0 < visible <= rows
    assert table.read(1, "Fld name") == "Company Code" and table.read(1, 0) == "Company Code"
    assert table.read(1, "Technical name") == "BUKRS"
    with pytest.raises(ElementNotFound, match="Column"):
        table.read(0, "No such column")
    with pytest.raises(IndexError):
        table.read(rows, 0)

    s.press("wnd[0]/tbar[1]/btn[8]")  # F8 Online
    s.check_status()
    assert s.active_window.title.startswith("T001")
    grid = s.find(GRID)
    assert isinstance(grid, sap.SapGridView) and grid.sub_type == "GridView"
    n = grid.row_count
    assert 1 < n <= 50 and grid.column_count == len(grid.columns) and "BUKRS" in grid.columns
    assert grid.column_title("BUKRS")
    data = grid.rows(["BUKRS", "BUTXT"])
    assert len(data) == n and all(len(r["BUKRS"]) == 4 for r in data)
    assert len({r["BUKRS"] for r in data}) == n  # the key: every row is another company code
    assert grid.rows(limit=2)[1]["BUKRS"] == data[1]["BUKRS"] and set(grid.rows(limit=1)[0]) == set(grid.columns)
    # The last row is outside the first page on any monitor that shows fewer rows.
    assert grid.cell(n - 1, "BUKRS") == data[-1]["BUKRS"] and grid.read(0, "BUTXT") == data[0]["BUTXT"]
    with pytest.raises(IndexError):
        grid.cell(n, "BUKRS")
    with pytest.raises(ElementNotFound):
        grid.cell(0, "NO_SUCH_COLUMN")
    grid.set_current_cell(1, "BUTXT")
    assert int(grid.com.CurrentCellRow) == 1 and str(grid.com.CurrentCellColumn) == "BUTXT"
    grid.select_rows([0, 2])
    assert str(grid.com.SelectedRows) in ("0,2", "0,2,")
    company = data[1]["BUKRS"]

    # Back to the selection screen, filter by that company code in the table control, run again.
    s.send_vkey(3)
    table = s.find(TABLE)
    table.write(1, "Fr.Value", company)
    assert s.find(TABLE).read(1, "Fr.Value") == company
    s.send_vkey(8)
    filtered = s.find(GRID).rows(["BUKRS", "BUTXT"])
    assert filtered == [data[1]]

    # A row below the visible part: the table scrolls (a server round trip) and reads the right row.
    s.send_vkey(3)
    table = s.find(TABLE)
    rows, visible = table.row_count, table.visible_row_count
    names = {}
    if rows > visible:
        far = min(rows - 1, visible + 3)
        names[far] = table.read(far, "Technical name")
        assert table._top() > 0
        table.scroll_to(0)
        assert table._top() == 0 and table.read(1, "Technical name") == "BUKRS"
        # Same row, written after a gated scroll and read back from the rebuilt table.
        if names[far]:
            table.write(far, "Fr.Value", "X")
            assert table.read(far, "Fr.Value") == "X" and table.read(far, "Technical name") == names[far]
            table.write(far, "Fr.Value", "")
    table.write(1, "Fr.Value", "")
    assert s.find(TABLE).read(1, "Fr.Value") == ""


def test_grid_double_click_and_popup_close(s):
    from locum.bridges import sap

    _se16n_t001(s, 5)
    s.send_vkey(8)
    grid = s.find(GRID)
    grid.double_click_cell(0, "BUKRS")
    popup = s.find("wnd[1]", timeout=10)
    assert isinstance(popup, sap.SapWindow) and popup.type == "GuiModalWindow" and popup.title
    assert s.active_window.id == "wnd[1]" and [w.id for w in s.windows()] == ["wnd[0]", "wnd[1]"]
    assert sap.SapNode(popup.com, s).role == "dialog"
    popup.close()
    assert not s.exists("wnd[1]") and s.active_window.id == "wnd[0]"


# ---------------------------------------------------------------------- radio buttons, tabs, combo boxes
def test_radio_buttons_on_a_selection_screen(s):
    from locum.bridges import sap

    s.start_transaction("FBL3N")
    if s.transaction != "FBL3N":
        pytest.skip(f"FBL3N is not available here: {s.statusbar.text}")
    radios = s.find_all("radiobutton")
    assert len(radios) >= 2 and all(isinstance(r, sap.SapRadioButton) for r in radios)
    on = [r for r in radios if r.selected]
    assert len(on) >= 1
    other = next(r for r in radios if not r.selected)
    other.select()
    assert s.find(other.id).selected and not s.find(on[0].id).selected
    assert "checked" in sap.SapNode(s.find(other.id).com, s).states
    s.find(on[0].id).select()
    assert s.find(on[0].id).selected
    boxes = s.find_all("checkbox")
    assert boxes and all(isinstance(b, sap.SapCheckBox) and b.label for b in boxes)
    # A check box round trip on the selection screen (restored; the report is never run).
    box = next(b for b in boxes if b.changeable)
    was = box.selected
    box.set_selected(not was)
    assert s.find(box.id).selected is (not was)
    box.selected = was
    assert s.find(box.id).selected is was
    (box.check().uncheck() if not was else box.uncheck().check())
    assert s.find(box.id).selected is was


def test_tabs_and_combo_boxes_without_saving(s):
    from locum.bridges import sap

    s.start_transaction("SU3")
    if s.transaction != "SU3":
        pytest.skip(f"SU3 is not available here: {s.statusbar.text}")
    tabs = s.find_all("tab")
    assert len(tabs) >= 2 and all(isinstance(t, sap.SapTab) and t.label for t in tabs)
    tabs[1].select()
    combos = [c for c in s.find_all("combobox") if tabs[1].id in c.id and c.changeable]
    assert combos, "no combo box on the second SU3 tab"
    combo = combos[-1]
    assert isinstance(combo, sap.SapComboBox)
    entries, key = combo.entries, combo.key
    assert len(entries) >= 2 and key in [k for k, _ in entries] and combo.value == dict(entries)[key]
    with pytest.raises(ValueError, match="not an entry"):
        combo.set_key("~no~")
    other = next(k for k, _ in entries if k != key and k.strip())
    combo.key = other
    again = s.find(combo.id)
    assert again.key == other and again.value == dict(entries)[other]
    again.set_key(key)  # restored; nothing is saved, and the fixture leaves with /n
    assert s.find(combo.id).key == key
    s.find(tabs[0].id).select()
    assert not s.exists(combo.id) or s.find(tabs[0].id).id == tabs[0].id


# ---------------------------------------------------------------------- policy, dry run, audit
def test_policy_dry_run_confirmation_and_audit(target):
    from locum.bridges import sap
    from locum.errors import PolicyViolation
    from locum.llm.safety import AuditLog, Policy

    probe = sap.attach(connection=target.connection, session=target.session)
    if probe.transaction not in HOME:
        pytest.skip("the borrowed session is in use now")
    try:
        # Dry run: nothing reaches SAP.
        audit = AuditLog()
        dry = sap.attach(connection=target.connection, session=target.session, policy=Policy(dry_run=True),
                         audit=audit)
        dry.start_transaction("SE16N")
        assert dry.transaction in HOME
        events = audit.read()
        assert events[-1]["status"] == "dry_run" and events[-1]["bridge"] == "sap"
        assert events[-1]["tool"] == "sap_start_transaction" and events[-1]["args"] == {"tcode": "SE16N"}

        # A policy with a confirmation callback: Ctrl+S (vkey 11) is asked for and declined.
        asked = []
        audit = AuditLog()
        gated = sap.attach(connection=target.connection, session=target.session, policy=Policy(),
                           confirm=lambda description, details: asked.append(description) or False, audit=audit)
        gated.start_transaction("SE16N")
        assert gated.transaction == "SE16N"
        gated.find("wnd[0]/usr/ctxtGD-TAB").text = "T001"
        with pytest.raises(PolicyViolation):
            gated.send_vkey(11)
        assert asked and "ctrl+s" in asked[-1]
        log = audit.read()
        assert [e["status"] for e in log] == ["allowed", "allowed", "blocked"]
        assert log[1]["tool"] == "set_value" and log[1]["args"]["text"] == "T001"
        assert log[0]["description"] == "start transaction SE16N"
        # The window title and the application reached the policy context.
        allow = Policy(allow=[{"window": "General Table Display", "tools": ["set_value"]}], confirm_patterns=())
        narrow = sap.attach(connection=target.connection, session=target.session, policy=allow)
        narrow.find("wnd[0]/usr/ctxtGD-TAB").text = "T005"
        assert narrow.find("wnd[0]/usr/ctxtGD-TAB").text == "T005"
        with pytest.raises(PolicyViolation, match="no allow rule"):
            narrow.send_vkey(0)
    finally:
        _home(probe.com)
