"""Client-side state and Broadcast handling of the Parameter Manager GUI
(plan task 5.1), its tabs, tints and gutter bands (plan task 5.2), its
Lock column, lock toggle, context menu and arm strip (plan task 5.3), its
Locks panel (plan task 5.4), and its Types tab (plan task 5.5).

The GUI keeps the Parameter Manager's Types and Locks in a ``PMState``
(``ParameterManagerGui.state``), filled from the Parameter Manager on
construction and on every refresh, and kept current by the
``pm-lock-update`` and ``pm-type-update`` Broadcasts the model routes to it.
A second Client's changes must reach that state and the tree's value
widgets without any polling, so every cross-client assertion waits with
``qtbot.waitUntil``. The 5.2 tests cover the tab widget around the
existing view, the pure ``compute_claims`` function and the tint palette
without a Server, and the tints and gutter bands a second Client's Type
edits produce live. The 5.3 tests cover the pure Lock helpers, the arm
strip and the read-only rendering without a Server, and the arm-via-context-menu
flow, the toggle, the refused cycle, the Follower repaint on a second
Client's Target update, and the model reload path live. The 5.4 tests cover
the pure Locks-panel row model without a Server, the toolbar action and
splitter, and the panel's rows, remove and lock-all actions, value editor
and "Lock selection to…" flow live. The 5.5 tests cover the pure Types-pane
helpers (the entries rows, the client-side Instance matching, the "also"
Types and the Type Lock arm ranking) without a Server, the model's
parameter-creation branch (the 5.1 TEST_AUDIT trap, fixed in plan task 5.5
by Marcos's decision as an exception to plan rule 6), and the Types tab's
three panes live: a Type and an Instance created through the widgets with
the Server state checked, entry and Nested Type edits, the Type Lock
toggle and its re-target through the arm strip, Show, "also" and the
error notes.

With the creation branch fixed, parameters may be created while the GUI
is open, so the 5.5 tests drive everything through the widgets — and the
Globals-default Type Lock, whose declaration creates the
``_globals.<type>.<path>`` parameter, is testable live too. The 5.6 tests
cover the delete-Target confirmation (Cancel leaves the Server untouched,
Ok removes the Target and drops the Locks, a parameter without Followers
goes without a dialog), the three Lock shortcut REGISTRY entries and
their keys (Ctrl+L arm, Ctrl+U unlock, Ctrl+Shift+Y tab switch), the
lock/unlock icons in the compiled resources, and the 5.6 polish: a
parameter-update for an unknown row recomputes the tints, stale notes are
reset on success, and with no Type selected the Types tab strips are
disabled and the pane labels carry no trailing space.

The Types tab editing tests cover the additions on top of 5.6. Without a
Server: the Remove type button showing only while a Type is selected,
the entries pane's columns (parameter, unit, default, global, locked to
global), the editable unit of own entries, the global value editor every
own entry carries (the Type Lock's Target, or ``_globals.<type>.<path>``
while unlocked) and the default editor, both with the parameter rows'
set button that turns orange on an edit, keeps the edit through rebuilds
and incoming values, and commits on Return or the button; the instance
rows' delete button next to Show; and the removed Type Lock re-target.
Live: removing a Type or an entry also removes its Globals parameters,
unlocking the Instance parameters locked to them while the Instances
keep their parameters; a unit edit keeps the Instances recognised; the
instance delete button asks first, removes the whole Instance with one
proxy refresh and names a refused removal; the GUI creates the Globals
parameter of every entry; the global and default editors set the Server;
and a burst of structural Broadcasts recomputes the tints once.
"""

import importlib
import os
from pathlib import Path

import pytest
from qcodes.instrument import InstrumentBase

from instrumentserver import QtCore, QtGui, QtWidgets
from instrumentserver.blueprints import (
    PARAMETER_CALL,
    PARAMETER_CREATION,
    PARAMETER_DELETION,
    PARAMETER_UPDATE,
    PM_LOCK_UPDATE,
    PM_TYPE_UPDATE,
    ParameterBroadcastBluePrint,
    PMLockBluePrint,
    PMTypeBluePrint,
)
from instrumentserver.client.proxy import Client
from instrumentserver.gui.base_instrument import InstrumentSortFilterProxyModel
from instrumentserver.gui.instruments import ItemParameters, ModelParameters
from instrumentserver.gui.parameter_manager.logic import (
    GUTTER_COLUMN,
    GUTTER_ROLE,
    GUTTER_WIDTH,
    LOCK_COLUMN,
    LOCK_COLUMN_WIDTH,
    TINT_COLOURS,
    TINT_COLOURS_DARK,
    Claim,
    PMState,
    TypePalette,
    also_types,
    build_lock_rows,
    compute_claims,
    followers_reaching,
    instances_of_type,
    is_dark_theme,
    lock_column_text,
    lock_root,
    parse_default_text,
    rank_lock_targets,
    relative_path,
    tint_colours,
    type_entry_rows,
)
from instrumentserver.gui.parameter_manager.panels import (
    LOCK_PANEL_NOTE,
    LOCK_ROW_ROLE,
    GutterDelegate,
    LockArmStrip,
    TypesPane,
)
from instrumentserver.gui.parameter_manager.widget import (
    ModelParameterManager,
    ParameterManagerGui,
    ParameterManagerTreeView,
)
from instrumentserver.gui.parameters import ParameterWidget, SetButton
from instrumentserver.gui.shortcuts import KeyboardShortcutManager
from instrumentserver.helpers import nestedAttributeFromString

PM_NAME = "parameter_manager"
PM_CLASS = "instrumentserver.params.ParameterManager"
BROADCAST_TIMEOUT = 5000


@pytest.fixture(scope="module", autouse=True)
def pm_working_directory(tmp_path_factory):
    """Run the module in its own working directory.

    The Parameter Manager keeps its profile files in the working directory
    of the process it lives in, and the GUI's profile selection needs at
    least one profile to exist (``switch_to_profile`` raises otherwise).
    The module's Server and its Parameter Manager live in the pytest
    process, so switching the directory for the module gives them a
    private, throwaway profile directory instead of the repository.
    """
    workdir = tmp_path_factory.mktemp("pm_gui_profiles")
    previous = os.getcwd()
    os.chdir(workdir)
    yield workdir
    os.chdir(previous)


@pytest.fixture(scope="module")
def pm(start_server, server_port):
    """The module's Parameter Manager Proxy Instrument, with one profile on
    disk so the GUI's profile combo has an entry to switch to."""
    cli = Client(port=server_port)
    manager = cli.find_or_create_instrument(PM_NAME, PM_CLASS)
    manager.toFile()
    manager.refresh_profiles()
    yield manager
    cli.disconnect()


@pytest.fixture(autouse=True)
def clean_parameter_manager(pm):
    """Leave the shared Parameter Manager without Locks, parameters or
    Types before and after every test."""

    def clean():
        for follower in list(pm.list_locks()):
            pm.remove_lock(follower)
        for path in list(pm.list()):
            pm.remove_parameter(path)
        remaining = list(pm.list_types())
        while remaining:
            for name in remaining:
                try:
                    pm.remove_type(name)
                except Exception:
                    # still nested in another Type; goes on a later pass
                    # (the Proxy re-raises the Server's ValueError as a
                    # plain Exception)
                    pass
            remaining = list(pm.list_types())

    clean()
    yield
    clean()


@pytest.fixture()
def second_client(start_server, server_port):
    """A second Client on the same Server, acting on the GUI's Parameter
    Manager from the outside."""
    cli = Client(port=server_port)
    yield cli
    cli.disconnect()


def _second_parameter_manager(second_client):
    """The second Client's Proxy Instrument of the same Parameter Manager."""
    return second_client.find_or_create_instrument(PM_NAME, PM_CLASS)


def _make_gui(qtbot, pm, server_port):
    """Build the Parameter Manager GUI on the module's Parameter Manager,
    listening for Broadcasts on the Server's broadcast port."""
    gui = ParameterManagerGui(pm, sub_host="localhost", sub_port=server_port + 1)
    qtbot.addWidget(gui)
    return gui


def _wait_until_broadcasts_arrive(qtbot, gui, second_pm):
    """Make sure the GUI's listener receives Broadcasts before the real
    assertions run.

    A zmq SUB socket drops everything published before its subscription
    has reached the Server's PUB socket (the slow joiner), so the first
    Broadcast after the GUI is built can be lost. Probe with throwaway
    Types until one is observed; every later Broadcast then arrives.
    """
    qtbot.waitUntil(lambda: gui.model.subClient.connected, timeout=BROADCAST_TIMEOUT)
    for attempt in range(3):
        name = f"gui_probe_type_{attempt}"
        second_pm.add_type(name)
        try:
            qtbot.waitUntil(lambda: name in gui.state.types, timeout=BROADCAST_TIMEOUT)
        except Exception:
            continue  # the probe Broadcast was lost to the slow joiner
        second_pm.remove_type(name)
        qtbot.waitUntil(lambda: name not in gui.state.types, timeout=BROADCAST_TIMEOUT)
        return
    raise AssertionError(
        "the GUI's listener received no Broadcast; cannot test live updates"
    )


def test_pm_state_helpers_work_without_a_server():
    """PMState fills from a local Parameter Manager and applies the
    Broadcast payloads, with no Server involved."""
    from instrumentserver.params import ParameterManager

    manager = ParameterManager("pm_state_local")
    manager.add_parameter("q01.x", initial_value=1.0, unit="Hz")
    manager.add_parameter("q02.x", initial_value=2.0, unit="Hz")
    manager.lock("q02.x", "q01.x")
    manager.add_type("qubit")
    manager.add_type_parameter("qubit", "IF", default=1.0, unit="Hz")

    state = PMState()
    assert state.types == {}
    assert state.locks == {}

    state.refresh(manager)
    assert isinstance(state.types["qubit"], PMTypeBluePrint)
    assert state.locks["q02.x"] == PMLockBluePrint(
        target="pm_state_local.q01.x", locked=True
    )

    # a pm-lock-update payload replaces the entry; None (the Lock was
    # removed) drops it, and dropping an absent entry is not an error
    state.apply_lock(
        "q02.x", PMLockBluePrint(target="pm_state_local.q01.x", locked=False)
    )
    assert state.locks["q02.x"].locked is False
    state.apply_lock("q02.x", None)
    assert "q02.x" not in state.locks
    state.apply_lock("gone.x", None)

    # same for a Type
    state.apply_type("qubit", None)
    assert "qubit" not in state.types
    state.apply_type("gone", None)


class _StubParamWidget:
    """Stands in for a ParameterWidget's inner widget of a kind that has no
    ``setValue`` (e.g. the QLineEdit of a string parameter or a read-only
    QLabel): only the ParameterWidget's ``_setMethod`` reaches it."""

    def __init__(self):
        self.set_via_set_method = []

    def _setMethod(self, value):
        self.set_via_set_method.append(value)


class _StubDelegateWidget:
    """Stands in for the delegate's ParameterWidget."""

    def __init__(self):
        self.paramWidget = _StubParamWidget()
        self.set_via_set_method = []

    def _setMethod(self, value):
        self.set_via_set_method.append(value)


def test_on_item_new_value_uses_the_parameter_widget_set_method(qtbot):
    """D24 item three: ``ParameterManagerTreeView.onItemNewValue`` delivers
    the value through the widget's ``_setMethod``, which every
    ParameterWidget kind has — not through ``paramWidget.setValue``, which
    only the input widgets have. The stub's paramWidget deliberately has no
    ``setValue``, so the old code would raise AttributeError here."""
    stub_instrument = InstrumentBase("pm_tree_stub")
    model = ModelParameterManager(stub_instrument, "parameters", ItemParameters)
    view = ParameterManagerTreeView(InstrumentSortFilterProxyModel(model))
    qtbot.addWidget(view)

    widget = _StubDelegateWidget()
    assert not hasattr(widget.paramWidget, "setValue")
    view.delegate.parameters["stub.x"] = widget
    try:
        view.onItemNewValue("stub.x", 42)
    finally:
        model.stopListener()

    assert widget.set_via_set_method == [42]


def _pm_broadcasts(instrument_name):
    """A ``pm-lock-update`` and a ``pm-type-update`` Broadcast about
    ``instrument_name``, both reporting a removal."""
    return [
        ParameterBroadcastBluePrint(
            name=f"{instrument_name}.q01.IF", action=PM_LOCK_UPDATE, value=None
        ),
        ParameterBroadcastBluePrint(
            name=f"{instrument_name}.qubit", action=PM_TYPE_UPDATE, value=None
        ),
    ]


def test_generic_model_ignores_the_parameter_manager_broadcasts(qtbot):
    """The generic ``ModelParameters`` has no Lock or Type signals: an
    instrument window opened on a Parameter Manager without the
    Parameter Manager GUI receives ``pm-lock-update`` and
    ``pm-type-update`` Broadcasts and leaves its rows alone."""
    stub_instrument = InstrumentBase("pm_generic_stub")
    model = ModelParameters(stub_instrument, "parameters", ItemParameters)
    try:
        assert not hasattr(model, "lockChanged")
        assert not hasattr(model, "typeChanged")
        rows_before = model.rowCount()
        for bp in _pm_broadcasts(stub_instrument.name):
            model.updateParameter(bp)
        assert model.rowCount() == rows_before
    finally:
        model.stopListener()


def test_parameter_manager_model_routes_the_parameter_manager_broadcasts(qtbot):
    """``ModelParameterManager`` emits ``lockChanged`` with the Follower's
    path and ``typeChanged`` with the Type's name, both relative to the
    instrument, and adds no row for either."""
    stub_instrument = InstrumentBase("pm_model_stub")
    model = ModelParameterManager(stub_instrument, "parameters", ItemParameters)
    locks, types = [], []
    model.lockChanged.connect(lambda path, lock: locks.append((path, lock)))
    model.typeChanged.connect(lambda name, bp: types.append((name, bp)))
    try:
        rows_before = model.rowCount()
        for bp in _pm_broadcasts(stub_instrument.name):
            model.updateParameter(bp)
        assert locks == [("q01.IF", None)]
        assert types == [("qubit", None)]
        assert model.rowCount() == rows_before
    finally:
        model.stopListener()


def test_state_on_construction_holds_types_and_locks_created_before(
    qtbot, pm, server_port
):
    """Types and Locks that exist before the GUI is built are in
    gui.state after the constructor ran."""
    pm.add_parameter("cq01.x", initial_value=1.0, unit="Hz")
    pm.add_parameter("cq02.x", initial_value=2.0, unit="Hz")
    pm.lock("cq02.x", "cq01.x")
    pm.add_type("cqubit")
    pm.add_type_parameter("cqubit", "IF", default=3.0, unit="Hz")

    gui = _make_gui(qtbot, pm, server_port)
    try:
        qtbot.waitUntil(
            lambda: isinstance(gui.state.types.get("cqubit"), PMTypeBluePrint),
            timeout=BROADCAST_TIMEOUT,
        )
        qtbot.waitUntil(
            lambda: (
                gui.state.locks.get("cq02.x")
                == PMLockBluePrint(target=f"{PM_NAME}.cq01.x", locked=True)
            ),
            timeout=BROADCAST_TIMEOUT,
        )
        assert gui.state.types["cqubit"].parameters["IF"] == {
            "default": 3.0,
            "unit": "Hz",
            "target": None,
        }
    finally:
        gui.model.stopListener()


def test_lock_broadcasts_from_a_second_client_update_the_state(
    qtbot, pm, second_client, server_port
):
    """A second Client's lock, unlock and remove_lock reach gui.state
    through the pm-lock-update Broadcasts."""
    second_pm = _second_parameter_manager(second_client)
    second_pm.add_parameter("q01.x", initial_value=10.0, unit="Hz")
    second_pm.add_parameter("q02.x", initial_value=20.0, unit="Hz")

    gui = _make_gui(qtbot, pm, server_port)
    try:
        _wait_until_broadcasts_arrive(qtbot, gui, second_pm)

        second_pm.lock("q02.x", "q01.x")
        qtbot.waitUntil(
            lambda: (
                gui.state.locks.get("q02.x")
                == PMLockBluePrint(target=f"{PM_NAME}.q01.x", locked=True)
            ),
            timeout=BROADCAST_TIMEOUT,
        )

        second_pm.unlock("q02.x")
        qtbot.waitUntil(
            lambda: (
                gui.state.locks.get("q02.x")
                == PMLockBluePrint(target=f"{PM_NAME}.q01.x", locked=False)
            ),
            timeout=BROADCAST_TIMEOUT,
        )

        second_pm.remove_lock("q02.x")
        qtbot.waitUntil(
            lambda: "q02.x" not in gui.state.locks,
            timeout=BROADCAST_TIMEOUT,
        )
    finally:
        gui.model.stopListener()


def test_type_broadcasts_from_a_second_client_update_the_state(
    qtbot, pm, second_client, server_port
):
    """A second Client's add_type, add_type_parameter and remove_type
    reach gui.state through the pm-type-update Broadcasts."""
    second_pm = _second_parameter_manager(second_client)

    gui = _make_gui(qtbot, pm, server_port)
    try:
        _wait_until_broadcasts_arrive(qtbot, gui, second_pm)

        second_pm.add_type("qubit")
        qtbot.waitUntil(
            lambda: isinstance(gui.state.types.get("qubit"), PMTypeBluePrint),
            timeout=BROADCAST_TIMEOUT,
        )

        second_pm.add_type_parameter("qubit", "IF", unit="Hz")
        qtbot.waitUntil(
            lambda: (
                gui.state.types.get("qubit") is not None
                and "IF" in gui.state.types["qubit"].parameters
            ),
            timeout=BROADCAST_TIMEOUT,
        )
        assert gui.state.types["qubit"].parameters["IF"] == {
            "default": None,
            "unit": "Hz",
            "target": None,
        }

        second_pm.remove_type("qubit")
        qtbot.waitUntil(
            lambda: "qubit" not in gui.state.types,
            timeout=BROADCAST_TIMEOUT,
        )
    finally:
        gui.model.stopListener()


def test_load_profile_refreshes_the_state_without_broadcasts(
    qtbot, pm, second_client, server_port
):
    """loadProfile re-reads the Types and Locks from the Parameter Manager
    even while the listener is stopped, so no Broadcast can fill the
    state: a Type the second Client created before the load must be in
    gui.state afterwards."""
    second_pm = _second_parameter_manager(second_client)

    gui = _make_gui(qtbot, pm, server_port)
    try:
        gui.model.stopListener()
        second_pm.add_type("pt")
        assert "pt" not in gui.state.types  # no listener, no Broadcast

        gui.loadProfile()
        assert "pt" in gui.state.types
    finally:
        gui.model.stopListener()


def test_type_lock_from_a_second_client_updates_types_and_locks(
    qtbot, pm, second_client, server_port
):
    """A second Client's lock_type_parameter puts the entry's Target into
    gui.state.types and the Instances' Locks into gui.state.locks."""
    second_pm = _second_parameter_manager(second_client)
    second_pm.add_parameter("dq01.IF", initial_value=1.0, unit="Hz")
    second_pm.add_parameter("dq02.IF", initial_value=2.0, unit="Hz")
    # a root-level parameter: the root is never an Instance, so targeting
    # it cannot self-lock an Instance parameter
    second_pm.add_parameter("tshared", initial_value=0.0, unit="Hz")
    second_pm.add_type("dqubit")
    second_pm.add_type_parameter("dqubit", "IF", default=1.0, unit="Hz")

    gui = _make_gui(qtbot, pm, server_port)
    try:
        _wait_until_broadcasts_arrive(qtbot, gui, second_pm)

        # an explicit Target, so no Globals parameter is created and no
        # parameter-creation Broadcast hits the model's creation branch
        second_pm.lock_type_parameter("dqubit", "IF", target="tshared")

        qtbot.waitUntil(
            lambda: (
                gui.state.types.get("dqubit") is not None
                and gui.state.types["dqubit"].parameters["IF"]["target"]
                == f"{PM_NAME}.tshared"
            ),
            timeout=BROADCAST_TIMEOUT,
        )
        for follower in ("dq01.IF", "dq02.IF"):
            qtbot.waitUntil(
                lambda follower=follower: (
                    gui.state.locks.get(follower)
                    == PMLockBluePrint(target=f"{PM_NAME}.tshared", locked=True)
                ),
                timeout=BROADCAST_TIMEOUT,
            )
    finally:
        gui.model.stopListener()


def test_a_second_clients_set_reaches_the_tree_widget(
    qtbot, pm, second_client, server_port
):
    """A value the second Client sets on a parameter shown in the tree
    ends up in the row's widget (D24: onItemNewValue uses
    widget._setMethod)."""
    pm.add_parameter("sq01.x", initial_value=1.0, unit="Hz")
    pm.update()  # the GUI's tree is built from the proxy's blueprint

    gui = _make_gui(qtbot, pm, server_port)
    try:
        second_pm = _second_parameter_manager(second_client)
        _wait_until_broadcasts_arrive(qtbot, gui, second_pm)

        widget = gui.view.delegate.parameters["sq01.x"]
        line_edit = widget.paramWidget.input
        assert line_edit.text() == "1.0"

        second_pm.sq01.x.set(42)
        qtbot.waitUntil(lambda: line_edit.text() == "42", timeout=BROADCAST_TIMEOUT)
    finally:
        gui.model.stopListener()


def test_refresh_all_refills_the_state_from_the_server(
    qtbot, pm, second_client, server_port
):
    """refreshAll() re-reads every Type and Lock, so the state catches up
    with changes made while the listener was not running."""
    second_pm = _second_parameter_manager(second_client)
    second_pm.add_parameter("rq01.x", initial_value=1.0, unit="Hz")
    second_pm.add_parameter("rq02.x", initial_value=2.0, unit="Hz")

    gui = _make_gui(qtbot, pm, server_port)
    try:
        # no live updates: the Lock must reach the state through the GUI's
        # own refresh
        gui.model.stopListener()
        second_pm.lock("rq02.x", "rq01.x")
        assert "rq02.x" not in gui.state.locks

        gui.refreshAll()
        assert gui.state.locks == second_pm.list_locks()
        assert gui.state.locks["rq02.x"] == PMLockBluePrint(
            target=f"{PM_NAME}.rq01.x", locked=True
        )
    finally:
        gui.model.stopListener()


# ---------------------------------------------------------------------------
# plan task 5.2: tabs, tints and gutter bands
# ---------------------------------------------------------------------------


def _type_blueprint(
    name, entries, nested=None, registry=None, defaults=None, targets=None
):
    """A ``PMTypeBluePrint`` whose effective set is expanded the way
    ``params.py`` expands it: the Type's own entries carry itself as
    ``from_type``, and every Nested Type's effective set is mounted under
    the submodule that requires it, keeping the defining Type."""
    nested = dict(nested or {})
    defaults = defaults or {}
    targets = targets or {}
    effective = {
        path: {"unit": unit, "from_type": name} for path, unit in entries.items()
    }
    for submodule, nested_name in nested.items():
        for path, spec in registry[nested_name].effective.items():
            effective[f"{submodule}.{path}"] = dict(spec)
    return PMTypeBluePrint(
        name=name,
        parameters={
            path: {
                "default": defaults.get(path),
                "unit": unit,
                "target": targets.get(path),
            }
            for path, unit in entries.items()
        },
        nested=nested,
        effective=effective,
    )


def test_old_gui_instruments_path_still_serves_the_moved_names():
    """Station configs name the widget by its dotted path, which the Server
    resolves with ``import_module`` and ``getattr``. The path from before
    the Parameter Manager GUI moved to ``gui.parameter_manager`` keeps
    resolving to the same objects; other names still fail."""
    old = importlib.import_module("instrumentserver.gui.instruments")
    new = importlib.import_module("instrumentserver.gui.parameter_manager")
    assert getattr(old, "ParameterManagerGui") is new.ParameterManagerGui
    assert getattr(old, "PMState") is new.PMState
    with pytest.raises(AttributeError):
        getattr(old, "TypesPane")


def test_compute_claims_requires_every_path_with_the_declared_unit():
    """A submodule is an Instance only when it carries every effective path
    of the Type with the unit the Type declares (D12)."""
    qubit = _type_blueprint("qubit", {"IF": "Hz", "bw": "Hz"})

    # both paths, both units: q01 matches and claims its rows
    claims = compute_claims({"qubit": qubit}, {"q01.IF": "Hz", "q01.bw": "Hz"})
    assert claims["q01.IF"] == Claim(type="qubit", instance="q01", stack=["qubit"])
    assert claims["q01.bw"] == Claim(type="qubit", instance="q01", stack=["qubit"])
    assert claims["q01"] == Claim(type="qubit", instance="q01", stack=["qubit"])

    # one path missing: no Instance, nothing claimed
    assert compute_claims({"qubit": qubit}, {"q01.IF": "Hz"}) == {}

    # a wrong unit excludes the submodule just the same
    assert compute_claims({"qubit": qubit}, {"q01.IF": "Hz", "q01.bw": "V"}) == {}
    assert compute_claims({"qubit": qubit}, {"q01.IF": "V", "q01.bw": "Hz"}) == {}


def test_compute_claims_never_matches_globals_at_any_depth():
    """The Globals submodule and everything under it are excluded from
    matching (D12), wherever ``_globals`` appears in the tree."""
    qubit = _type_blueprint("qubit", {"IF": "Hz"})
    claims = compute_claims(
        {"qubit": qubit},
        {
            "q01.IF": "Hz",
            "_globals.qubit.IF": "Hz",
            "q01._globals.IF": "Hz",
        },
    )
    assert set(claims) == {"q01", "q01.IF"}


def test_compute_claims_never_matches_the_root():
    """The root of the Parameter Manager is never an Instance (D12): a
    parameter at the root carries the shape, but claims nothing."""
    qubit = _type_blueprint("qubit", {"IF": "Hz"})
    claims = compute_claims({"qubit": qubit}, {"IF": "Hz", "q01.IF": "Hz"})
    assert set(claims) == {"q01", "q01.IF"}


def test_compute_claims_of_an_empty_type():
    """An empty Type has no Instances (D12) and claims nothing."""
    qubit = _type_blueprint("qubit", {})
    assert compute_claims({"qubit": qubit}, {"q01.IF": "Hz"}) == {}


def test_compute_claims_innermost_nested_type_wins():
    """A Nested Type claims the rows it defines at and below its submodule
    (the mock's owner credit): ``readout`` claims ``q01.readout.bw`` with
    the ``qubit`` behind it in the stack."""
    readout = _type_blueprint("readout", {"bw": "Hz"})
    qubit = _type_blueprint(
        "qubit",
        {"IF": "Hz"},
        nested={"readout": "readout"},
        registry={"readout": readout},
    )
    claims = compute_claims(
        {"readout": readout, "qubit": qubit},
        {"q01.IF": "Hz", "q01.readout.bw": "Hz"},
    )
    assert claims["q01.IF"] == Claim(type="qubit", instance="q01", stack=["qubit"])
    assert claims["q01.readout.bw"] == Claim(
        type="readout", instance="q01.readout", stack=["qubit", "readout"]
    )
    # the Instance row of the Nested Type is claimed by it as well
    assert claims["q01.readout"] == Claim(
        type="readout", instance="q01.readout", stack=["qubit", "readout"]
    )
    # the outer Instance row stays with the outer Type
    assert claims["q01"] == Claim(type="qubit", instance="q01", stack=["qubit"])


def test_compute_claims_of_a_nested_type_nested_two_levels_deep():
    """A Nested Type's own Nested Type extends the submodule chain (the
    mock's ``at``): ``pulse_window`` claims at ``q01.readout.pw``."""
    pulse_window = _type_blueprint("pulse_window", {"win": "s"})
    readout = _type_blueprint(
        "readout",
        {"bw": "Hz"},
        nested={"pw": "pulse_window"},
        registry={"pulse_window": pulse_window},
    )
    qubit = _type_blueprint(
        "qubit",
        {"IF": "Hz"},
        nested={"readout": "readout"},
        registry={"readout": readout},
    )
    claims = compute_claims(
        {"pulse_window": pulse_window, "readout": readout, "qubit": qubit},
        {"q01.IF": "Hz", "q01.readout.bw": "Hz", "q01.readout.pw.win": "s"},
    )
    assert claims["q01.readout.pw.win"] == Claim(
        type="pulse_window",
        instance="q01.readout.pw",
        stack=["qubit", "readout", "pulse_window"],
    )
    # the Nested Type's submodule row carries the same claim
    assert claims["q01.readout.pw"] == Claim(
        type="pulse_window",
        instance="q01.readout.pw",
        stack=["qubit", "readout", "pulse_window"],
    )
    assert claims["q01.readout.bw"].type == "readout"
    assert claims["q01.IF"].type == "qubit"


def test_compute_claims_larger_effective_set_wins():
    """Two non-nested Types covering the same rows: the larger effective
    set claims them, both carry the row in the stack."""
    big = _type_blueprint("big", {"a": "Hz", "b": "Hz"})
    small = _type_blueprint("small", {"a": "Hz"})
    claims = compute_claims(
        {"big": big, "small": small}, {"q01.a": "Hz", "q01.b": "Hz"}
    )
    assert claims["q01.a"] == Claim(type="big", instance="q01", stack=["big", "small"])
    assert claims["q01.b"] == Claim(type="big", instance="q01", stack=["big"])
    assert claims["q01"] == Claim(type="big", instance="q01", stack=["big", "small"])


def test_compute_claims_breaks_ties_by_type_name():
    """Two Types with the same Instance and the same effective set size:
    the Type name decides, for determinism."""
    aaa = _type_blueprint("aaa", {"x": "Hz"})
    zzz = _type_blueprint("zzz", {"x": "Hz"})
    claims = compute_claims({"zzz": zzz, "aaa": aaa}, {"q01.x": "Hz"})
    assert claims["q01.x"] == Claim(type="aaa", instance="q01", stack=["aaa", "zzz"])


def test_palette_assigns_slots_in_type_creation_order():
    """The five palette slots go to the first five Types in creation order,
    one new Type after the other as the GUI sees them."""
    palette = TypePalette()
    palette.sync(["qubit"])
    assert palette.slots == {"qubit": 0}
    palette.sync(["qubit", "readout"])
    palette.sync(["qubit", "readout", "mixer", "attenuator", "script"])
    assert palette.slots == {
        "qubit": 0,
        "readout": 1,
        "mixer": 2,
        "attenuator": 3,
        "script": 4,
    }


def test_palette_recycles_slot_zero_when_exhausted():
    """A sixth Type reuses slot 0 when all five slots are taken (the mock's
    freeTint recycles when exhausted)."""
    palette = TypePalette()
    palette.sync([f"type{index}" for index in range(5)])
    palette.sync([f"type{index}" for index in range(6)])
    assert palette.slots["type5"] == 0


def test_palette_frees_the_slot_of_a_removed_type():
    """Removing a Type frees its slot and the next new Type takes the
    lowest free slot."""
    palette = TypePalette()
    palette.sync(["a", "b", "c", "d", "e"])
    palette.sync(["a", "b", "d", "e"])  # c was removed
    palette.sync(["a", "b", "d", "e", "f"])  # a new Type arrives
    assert palette.slots["f"] == 2


def test_palette_keeps_the_slot_of_an_existing_type_across_updates():
    """A ``pm-type-update`` for an existing Type never changes its colour:
    the slot survives the update and an order change in the state."""
    palette = TypePalette()
    palette.sync(["a", "b", "c"])
    before = dict(palette.slots)
    palette.sync(["a", "b", "c"])  # the update itself
    palette.sync(["c", "b", "a"])  # ... and a reordered state
    assert palette.slots == before


def test_the_parameters_view_moves_into_a_tab_widget(qtbot, pm, server_port):
    """The existing widget becomes tab 0 ("Parameters") of a QTabWidget;
    tab 1 ("Types") hosts the Types pane (plan task 5.5); the gutter
    column is wired into the view: visual position 0, fixed width, its own
    delegate reading the GUI's palette, tree branches on the name column."""
    gui = _make_gui(qtbot, pm, server_port)
    try:
        assert gui.tabs.count() == 2
        assert gui.tabs.tabText(0) == "Parameters"
        assert gui.tabs.tabText(1) == "Types"
        parameters_tab = gui.tabs.widget(0)
        assert parameters_tab is gui.parametersTab
        assert parameters_tab.isAncestorOf(gui.view)
        types_tab = gui.tabs.widget(1)
        assert types_tab is gui.typesTab
        assert isinstance(gui.typesPane, QtWidgets.QWidget)
        assert types_tab.isAncestorOf(gui.typesPane)

        header = gui.view.header()
        assert header.visualIndex(GUTTER_COLUMN) == 0
        assert header.sectionSize(GUTTER_COLUMN) == GUTTER_WIDTH
        assert isinstance(gui.view.itemDelegateForColumn(GUTTER_COLUMN), GutterDelegate)
        assert gui.view.gutterDelegate.typePalette is gui.typePalette
        assert gui.view.treePosition() == 0
        # the Lock column sits between the unit and the delegate column
        # (visual order: gutter, name, unit, locked to, delegate), with a
        # resizable default width and its header label
        assert header.visualIndex(LOCK_COLUMN) == 3
        assert header.visualIndex(2) == 4
        assert header.sectionSize(LOCK_COLUMN) == LOCK_COLUMN_WIDTH
        assert gui.model.horizontalHeaderItem(LOCK_COLUMN).text() == "locked to"
    finally:
        gui.model.stopListener()


def _row_items(gui, path):
    """The five items of the row ``path``: name, unit, delegate, gutter and
    Lock column."""
    matches = gui.model.findItems(
        path,
        QtCore.Qt.MatchFlag.MatchExactly | QtCore.Qt.MatchFlag.MatchRecursive,
        0,
    )
    assert matches, f"no row {path!r} in the model"
    item = matches[0]
    parent = item.parent()
    if parent is None:
        return [gui.model.item(item.row(), column) for column in range(5)]
    return [parent.child(item.row(), column) for column in range(5)]


def _lock_item(gui, path):
    """The Lock column item of the row ``path``."""
    return _row_items(gui, path)[LOCK_COLUMN]


def _type_tint(gui, type_name):
    """The (tint, tintAlt) pair of the Type's palette slot, or ``None``
    while the GUI has not assigned the Type a slot."""
    slot = gui.typePalette.slots.get(type_name)
    if slot is None:
        return None
    entry = tint_colours()[slot]
    return (entry["tint"], entry["tintAlt"])


def test_tints_follow_a_second_clients_type(qtbot, pm, second_client, server_port):
    """A Type the second Client adds tints the rows its Instances carry
    (including the Instance row itself) and marks the gutter stack; when
    its entries and then the Type are removed, the rows lose them again."""
    second_pm = _second_parameter_manager(second_client)
    pm.add_parameter("q01.IF", initial_value=1.0, unit="Hz")
    pm.add_parameter("q01.readout.bw", initial_value=2.0, unit="Hz")
    pm.add_parameter("q02.IF", initial_value=3.0, unit="V")
    pm.add_parameter("other.x", initial_value=4.0, unit="s")
    pm.update()  # the GUI's tree is built from the proxy's blueprint

    gui = _make_gui(qtbot, pm, server_port)
    try:
        _wait_until_broadcasts_arrive(qtbot, gui, second_pm)

        # no creation side effect: q01 already carries IF with the unit the
        # entry declares, and no other submodule matches
        second_pm.add_type("qubit")
        second_pm.add_type_parameter("qubit", "IF", unit="Hz")

        qtbot.waitUntil(
            lambda: (
                _type_tint(gui, "qubit") is not None
                and _row_items(gui, "q01.IF")[0].data(
                    QtCore.Qt.ItemDataRole.BackgroundRole
                )
                in _type_tint(gui, "qubit")
            ),
            timeout=BROADCAST_TIMEOUT,
        )
        tint = _type_tint(gui, "qubit")
        for path in ("q01", "q01.IF"):
            # every column of a claimed row carries the tint: name, unit,
            # delegate and gutter
            for item in _row_items(gui, path):
                assert item.data(QtCore.Qt.ItemDataRole.BackgroundRole) in tint
        assert _row_items(gui, "q01.IF")[3].data(GUTTER_ROLE) == ["qubit"]
        # a wrong unit and an unrelated row carry no background
        for path in ("q02.IF", "other.x"):
            for item in _row_items(gui, path):
                assert item.data(QtCore.Qt.ItemDataRole.BackgroundRole) is None

        # q01 already carries readout.bw: no creation, and the row tints too
        second_pm.add_type_parameter("qubit", "readout.bw", unit="Hz")
        qtbot.waitUntil(
            lambda: (
                _row_items(gui, "q01.readout.bw")[0].data(
                    QtCore.Qt.ItemDataRole.BackgroundRole
                )
                in tint
            ),
            timeout=BROADCAST_TIMEOUT,
        )
        for item in _row_items(gui, "q01.readout.bw"):
            assert item.data(QtCore.Qt.ItemDataRole.BackgroundRole) in tint
        for item in _row_items(gui, "q01.IF"):
            assert item.data(QtCore.Qt.ItemDataRole.BackgroundRole) in tint

        # emptying the Type takes the tint and the gutter band away again
        second_pm.remove_type_parameter("qubit", "IF")
        second_pm.remove_type_parameter("qubit", "readout.bw")
        qtbot.waitUntil(
            lambda: (
                _row_items(gui, "q01.IF")[0].data(QtCore.Qt.ItemDataRole.BackgroundRole)
                is None
                and _row_items(gui, "q01.IF")[3].data(GUTTER_ROLE) == []
            ),
            timeout=BROADCAST_TIMEOUT,
        )

        # removing the Type clears the last tint and frees the palette slot
        second_pm.remove_type("qubit")
        qtbot.waitUntil(
            lambda: (
                _row_items(gui, "q01.readout.bw")[0].data(
                    QtCore.Qt.ItemDataRole.BackgroundRole
                )
                is None
                and "qubit" not in gui.typePalette.slots
            ),
            timeout=BROADCAST_TIMEOUT,
        )
    finally:
        gui.model.stopListener()


def test_refresh_all_recomputes_tints_after_a_model_reload(
    qtbot, pm, second_client, server_port
):
    """With the listener stopped, a Type the second Client adds still tints
    the rows once refreshAll reloads the model and the state."""
    second_pm = _second_parameter_manager(second_client)
    pm.add_parameter("eq01.IF", initial_value=1.0, unit="Hz")
    pm.update()

    gui = _make_gui(qtbot, pm, server_port)
    try:
        gui.model.stopListener()
        # no creation side effect: eq01 already carries IF with the unit the
        # entry declares
        second_pm.add_type("equbit")
        second_pm.add_type_parameter("equbit", "IF", unit="Hz")
        assert (
            _row_items(gui, "eq01.IF")[0].data(QtCore.Qt.ItemDataRole.BackgroundRole)
            is None
        )

        gui.refreshAll()
        entry = tint_colours()[gui.typePalette.slots["equbit"]]
        for item in _row_items(gui, "eq01.IF"):
            assert item.data(QtCore.Qt.ItemDataRole.BackgroundRole) in (
                entry["tint"],
                entry["tintAlt"],
            )
        assert _row_items(gui, "eq01.IF")[3].data(GUTTER_ROLE) == ["equbit"]
    finally:
        gui.model.stopListener()


def test_tints_follow_a_switch_to_a_dark_theme(qtbot, pm, second_client, server_port):
    """Switching the application to a dark palette re-tints the claimed
    rows with the dark palette entry, and switching back restores the
    light one."""
    second_pm = _second_parameter_manager(second_client)
    pm.add_parameter("dq01.IF", initial_value=1.0, unit="Hz")
    pm.update()

    app = QtWidgets.QApplication.instance()
    original = app.palette()
    # start from a light palette whatever theme the machine is in
    light = QtGui.QPalette(original)
    light.setColor(QtGui.QPalette.ColorRole.Window, QtGui.QColor("#f0f0f0"))
    light.setColor(QtGui.QPalette.ColorRole.WindowText, QtGui.QColor("#202020"))
    app.setPalette(light)
    gui = _make_gui(qtbot, pm, server_port)
    try:
        gui.model.stopListener()
        second_pm.add_type("dqubit")
        second_pm.add_type_parameter("dqubit", "IF", unit="Hz")
        gui.refreshAll()
        slot = gui.typePalette.slots["dqubit"]
        assert not is_dark_theme()
        light_entry = TINT_COLOURS[slot]
        assert _row_items(gui, "dq01.IF")[0].data(
            QtCore.Qt.ItemDataRole.BackgroundRole
        ) in (light_entry["tint"], light_entry["tintAlt"])

        dark = QtGui.QPalette(light)
        dark.setColor(QtGui.QPalette.ColorRole.Window, QtGui.QColor("#202020"))
        dark.setColor(QtGui.QPalette.ColorRole.WindowText, QtGui.QColor("#f0f0f0"))
        app.setPalette(dark)
        dark_entry = TINT_COLOURS_DARK[slot]
        qtbot.waitUntil(
            lambda: (
                _row_items(gui, "dq01.IF")[0].data(
                    QtCore.Qt.ItemDataRole.BackgroundRole
                )
                in (dark_entry["tint"], dark_entry["tintAlt"])
            ),
            timeout=BROADCAST_TIMEOUT,
        )
        assert gui.typePalette.bar_colour("dqubit") == dark_entry["bar"]

        app.setPalette(light)
        qtbot.waitUntil(
            lambda: (
                _row_items(gui, "dq01.IF")[0].data(
                    QtCore.Qt.ItemDataRole.BackgroundRole
                )
                in (light_entry["tint"], light_entry["tintAlt"])
            ),
            timeout=BROADCAST_TIMEOUT,
        )
    finally:
        app.setPalette(original)
        gui.model.stopListener()


def test_a_deletion_broadcast_recomputes_the_tints(
    qtbot, pm, second_client, server_port
):
    """A parameter-deletion Broadcast from a second Client removes the row
    and recomputes the tints: the submodule that stops carrying the whole
    set loses its Claim, so the surviving rows show no tint and no gutter
    band. Deletion is safe live (the model's deletion branch touches no
    Proxy blueprint), and creation is too since plan task 5.5 fixed the
    creation branch."""
    second_pm = _second_parameter_manager(second_client)
    pm.add_parameter("q01.IF", initial_value=1.0, unit="Hz")
    pm.add_parameter("q01.bw", initial_value=2.0, unit="Hz")
    pm.update()  # the GUI's tree is built from the proxy's blueprint

    gui = _make_gui(qtbot, pm, server_port)
    try:
        _wait_until_broadcasts_arrive(qtbot, gui, second_pm)

        # no creation side effect: q01 already carries IF and bw with the
        # units the entries declare
        second_pm.add_type("qubit")
        second_pm.add_type_parameter("qubit", "IF", unit="Hz")
        second_pm.add_type_parameter("qubit", "bw", unit="Hz")

        qtbot.waitUntil(
            lambda: (
                _type_tint(gui, "qubit") is not None
                and _row_items(gui, "q01.bw")[0].data(
                    QtCore.Qt.ItemDataRole.BackgroundRole
                )
                in _type_tint(gui, "qubit")
            ),
            timeout=BROADCAST_TIMEOUT,
        )
        tint = _type_tint(gui, "qubit")
        for item in _row_items(gui, "q01.IF"):
            assert item.data(QtCore.Qt.ItemDataRole.BackgroundRole) in tint

        # removing the parameter makes q01 stop matching, so the whole Type
        # claim is gone: the row is removed and the survivors untint
        second_pm.remove_parameter("q01.bw")

        def _q01_bw_gone_and_q01_untinted():
            matches = gui.model.findItems(
                "q01.bw",
                QtCore.Qt.MatchFlag.MatchExactly | QtCore.Qt.MatchFlag.MatchRecursive,
                0,
            )
            if matches:
                return False
            items = _row_items(gui, "q01.IF")
            return (
                all(
                    item.data(QtCore.Qt.ItemDataRole.BackgroundRole) is None
                    for item in items
                )
                and items[3].data(GUTTER_ROLE) == []
            )

        qtbot.waitUntil(_q01_bw_gone_and_q01_untinted, timeout=BROADCAST_TIMEOUT)
        for item in _row_items(gui, "q01"):
            assert item.data(QtCore.Qt.ItemDataRole.BackgroundRole) is None
    finally:
        gui.model.stopListener()


# ---------------------------------------------------------------------------
# plan task 5.3: Lock column, toggle, context menu, arm strip
# ---------------------------------------------------------------------------


def test_relative_path_strips_the_instrument_name():
    """Lock Targets are stored as full dotted paths; every string the GUI
    shows is relative to the Parameter Manager."""
    assert relative_path(f"{PM_NAME}.q01.IF", PM_NAME) == "q01.IF"
    # a path without the prefix is returned unchanged
    assert relative_path("q01.IF", PM_NAME) == "q01.IF"


def test_lock_column_text_shows_the_three_forms():
    """A Follower shows ``locked to <target>`` or ``unlocked · <target>``
    (relative Target, middle dot); a Target of N Locks — locked and
    unlocked alike — shows ``target ×N``; everything else shows nothing."""
    locks = {
        "q02.IF": PMLockBluePrint(target=f"{PM_NAME}.q01.IF", locked=True),
        "q03.IF": PMLockBluePrint(target=f"{PM_NAME}.q01.IF", locked=False),
    }
    assert lock_column_text("q02.IF", locks, PM_NAME) == "locked to q01.IF"
    assert lock_column_text("q03.IF", locks, PM_NAME) == "unlocked · q01.IF"
    # the Target note counts unlocked Locks too
    assert lock_column_text("q01.IF", locks, PM_NAME) == "target ×2"
    assert lock_column_text("other.x", locks, PM_NAME) == ""
    assert lock_column_text("q01", locks, PM_NAME) == ""


def test_lock_column_text_follower_text_wins_over_the_target_note():
    """A row that is both Follower and Target shows its own Lock state,
    like the mock's ``rec.lockedTo || srcNote(p)``."""
    locks = {
        "q02.IF": PMLockBluePrint(target=f"{PM_NAME}.q01.IF", locked=True),
        "q01.IF": PMLockBluePrint(target=f"{PM_NAME}.other.x", locked=False),
    }
    assert lock_column_text("q01.IF", locks, PM_NAME) == "unlocked · other.x"


def test_followers_reaching_walks_locked_chains():
    """Every Follower whose locked Lock targets the parameter directly or
    over a chain of locked Locks; the direct Follower and the middle hop
    both reach ``q01.IF``."""
    locks = {
        "q02.IF": PMLockBluePrint(target=f"{PM_NAME}.q01.IF", locked=True),
        "q03.IF": PMLockBluePrint(target=f"{PM_NAME}.q02.IF", locked=True),
    }
    assert sorted(followers_reaching("q01.IF", locks, PM_NAME)) == [
        "q02.IF",
        "q03.IF",
    ]
    assert followers_reaching("q02.IF", locks, PM_NAME) == ["q03.IF"]
    assert followers_reaching("q03.IF", locks, PM_NAME) == []


def test_an_unlocked_middle_hop_stops_the_chain():
    """An unlocked Lock answers ``get`` with its own value (D7), so the
    Followers behind it do not see an update made past it."""
    locks = {
        "q02.IF": PMLockBluePrint(target=f"{PM_NAME}.q01.IF", locked=False),
        "q03.IF": PMLockBluePrint(target=f"{PM_NAME}.q02.IF", locked=True),
    }
    assert followers_reaching("q01.IF", locks, PM_NAME) == []
    assert followers_reaching("q02.IF", locks, PM_NAME) == ["q03.IF"]


def test_a_cycle_in_the_locks_does_not_loop():
    """A Lock mapping that holds a cycle terminates the walk."""
    locks = {
        "q01.IF": PMLockBluePrint(target=f"{PM_NAME}.q02.IF", locked=True),
        "q02.IF": PMLockBluePrint(target=f"{PM_NAME}.q01.IF", locked=True),
    }
    assert sorted(followers_reaching("q01.IF", locks, PM_NAME)) == [
        "q01.IF",
        "q02.IF",
    ]


def test_rank_lock_targets_orders_like_the_mock():
    """Rank 0 (same relative path inside its Instance) before rank 1 (the
    relative path occurs as a submodule) before rank 2, alphabetical
    within a rank, the Follower itself excluded."""
    claims = {
        "q01.IF": Claim(type="qubit", instance="q01", stack=["qubit"]),
        "q02.IF": Claim(type="qubit", instance="q02", stack=["qubit"]),
    }
    candidates = ["q01.IF", "q05.IF.gain", "other.x", "other.a", "q02.IF"]
    ranked = rank_lock_targets("q01.IF", candidates, claims)
    assert ranked == ["q02.IF", "q05.IF.gain", "other.a", "other.x"]


def test_rank_lock_targets_without_a_claim_is_alphabetical():
    """A Follower claimed by no Type has no relative path to prefer, so
    every candidate is rank 2 and sorts alphabetically."""
    ranked = rank_lock_targets("q01.IF", ["zz.x", "aa.x", "q01.IF"], {})
    assert ranked == ["aa.x", "zz.x"]


def test_lock_arm_strip_picks_cancels_and_shows_errors(qtbot):
    """The arm strip picks with Return (the exact path, or the first
    completion the completer filters for the typed text), cancels with
    Escape and the Cancel button, shows the error text, and disarms."""
    strip = LockArmStrip()
    qtbot.addWidget(strip)
    picked = []
    strip.targetPicked.connect(picked.append)
    cancelled = []
    strip.cancelled.connect(lambda: cancelled.append(True))

    strip.arm("q01.IF", ["q02.IF", "q03.IF"])
    assert strip.label.text() == "Target for q01.IF"
    assert strip.completerModel.stringList() == ["q02.IF", "q03.IF"]
    assert not strip.isHidden()

    strip.lineEdit.setText("q02.IF")
    qtbot.keyClick(strip.lineEdit, QtCore.Qt.Key.Key_Return)
    assert picked == ["q02.IF"]

    # the completer popup's pick path (the activated signal) emits too
    strip.arm("q01.IF", ["q02.IF", "q03.IF"])
    strip.completer.activated[str].emit("q03.IF")
    assert picked == ["q02.IF", "q03.IF"]

    # a text that matches no candidate picks nothing (no unrelated Target)
    strip.arm("q01.IF", ["q02.IF", "q03.IF"])
    strip.lineEdit.setText("garbage")
    qtbot.keyClick(strip.lineEdit, QtCore.Qt.Key.Key_Return)
    assert picked == ["q02.IF", "q03.IF"]

    # a partial text that matches picks the first filtered completion
    strip.arm("q01.IF", ["q02.IF", "q03.IF"])
    strip.lineEdit.setText("q03")
    qtbot.keyClick(strip.lineEdit, QtCore.Qt.Key.Key_Return)
    assert picked == ["q02.IF", "q03.IF", "q03.IF"]

    # the error label shows the Server's text until the next disarm
    strip.show_error("cycle: cannot lock q02.IF to q01.IF")
    assert strip.errorLabel.text() == "cycle: cannot lock q02.IF to q01.IF"
    assert not strip.errorLabel.isHidden()

    # Escape cancels while the strip has focus; the strip only emits the
    # signal — hiding on cancel is the GUI's cancel_arm
    strip.show()
    qtbot.waitExposed(strip)
    strip.activateWindow()
    strip.lineEdit.setFocus()
    qtbot.wait(20)
    qtbot.keyClick(strip.lineEdit, QtCore.Qt.Key.Key_Escape)
    assert cancelled == [True]

    # so does the Cancel button, and disarming hides and clears the strip
    strip.arm("q01.IF", ["q02.IF"])
    strip.show_error("cycle: cannot lock q02.IF to q01.IF")
    strip.cancelButton.click()
    assert cancelled == [True, True]
    strip.disarm()
    assert strip.isHidden()
    assert strip.errorLabel.isHidden() and strip.errorLabel.text() == ""


def test_parameter_widget_set_read_only(qtbot):
    """set_read_only disables the input and the set button and keeps the
    get button enabled, and stores the flag."""
    from instrumentserver.params import ParameterManager

    manager = ParameterManager("pw_read_only_local")
    manager.add_parameter("x", initial_value=1.0)
    widget = ParameterWidget(manager.parameter("x"))
    qtbot.addWidget(widget)

    assert widget.read_only is False
    widget.set_read_only(True)
    assert widget.read_only is True
    assert not widget.paramWidget.isEnabled()
    assert not widget.setButton.isEnabled()
    assert widget.getButton.isEnabled()

    widget.set_read_only(False)
    assert widget.read_only is False
    assert widget.paramWidget.isEnabled()
    assert widget.setButton.isEnabled()
    assert widget.getButton.isEnabled()


def _make_live_parameters(pm):
    """Create the 5.3 live tests' parameters before the GUI is built.
    (Since the 5.5 creation-branch fix they could equally be created
    while the GUI is open; the 5.3 tests keep their original order.)"""
    pm.add_parameter("q01.IF", initial_value=1.0, unit="Hz")
    pm.add_parameter("q02.IF", initial_value=2.0, unit="Hz")
    pm.add_parameter("q03.IF", initial_value=3.0, unit="Hz")
    pm.add_parameter("other.x", initial_value=4.0, unit="s")
    pm.update()  # the GUI's tree is built from the proxy's blueprint


def _click_row(qtbot, gui, path):
    """Click the tree row ``path`` with the left mouse button; the GUI must
    be shown for the view to have geometry."""
    gui.show()
    qtbot.waitExposed(gui)
    gui.view.expandAll()
    source_index = gui.model.indexFromItem(_row_items(gui, path)[0])
    proxy_index = gui.proxyModel.mapFromSource(source_index)
    qtbot.mouseClick(
        gui.view.viewport(),
        QtCore.Qt.MouseButton.LeftButton,
        pos=gui.view.visualRect(proxy_index).center(),
    )


def test_arm_via_context_menu_pick_a_row_and_toggle(
    qtbot, pm, second_client, server_port
):
    """The plan's named flow: arm through the context menu, pick a row to
    lock, watch the Lock column and the lock button repaint through the
    Broadcast, toggle with the lock button both ways, and unlock through
    the context menu."""
    second_pm = _second_parameter_manager(second_client)
    _make_live_parameters(pm)

    gui = _make_gui(qtbot, pm, server_port)
    try:
        _wait_until_broadcasts_arrive(qtbot, gui, second_pm)

        gui.view.lastSelectedItem = _row_items(gui, "q01.IF")[0]
        gui.view.lockToAction.trigger()

        assert not gui.armStrip.isHidden()
        assert gui.armStrip.label.text() == "Target for q01.IF"
        assert gui.locksController.armed_follower == "q01.IF"
        candidates = gui.armStrip.completerModel.stringList()
        assert "q02.IF" in candidates
        assert "q01.IF" not in candidates

        # clicking the q02.IF row picks it as the Target
        _click_row(qtbot, gui, "q02.IF")
        qtbot.waitUntil(
            lambda: (
                pm.get_lock("q01.IF")
                == PMLockBluePrint(target=f"{PM_NAME}.q02.IF", locked=True)
            ),
            timeout=BROADCAST_TIMEOUT,
        )
        assert gui.armStrip.isHidden()
        assert gui.locksController.armed_follower is None

        # the pm-lock-update Broadcast repaints the Lock column and the
        # lock button, and renders the locked Follower read-only
        qtbot.waitUntil(
            lambda: _lock_item(gui, "q01.IF").text() == "locked to q02.IF",
            timeout=BROADCAST_TIMEOUT,
        )
        assert _lock_item(gui, "q02.IF").text() == "target ×1"

        follower_widget = gui.view.delegate.parameters["q01.IF"]
        button = follower_widget.lockButton
        assert not button.isHidden()
        assert button.property("locked") is True
        assert not follower_widget.paramWidget.isEnabled()

        # locking repaints the Follower's value: while locked it answers
        # get with the Target's value (D3)
        qtbot.waitUntil(
            lambda: follower_widget._getMethod() == 2.0,
            timeout=BROADCAST_TIMEOUT,
        )

        # toggle with the lock button: unlock first …
        button.click()
        qtbot.waitUntil(
            lambda: pm.get_lock("q01.IF").locked is False,
            timeout=BROADCAST_TIMEOUT,
        )
        qtbot.waitUntil(
            lambda: _lock_item(gui, "q01.IF").text() == "unlocked · q02.IF",
            timeout=BROADCAST_TIMEOUT,
        )
        assert button.property("locked") is False
        assert follower_widget.paramWidget.isEnabled()

        # unlocking exposes the Follower's own value again (D3, D5)
        qtbot.waitUntil(
            lambda: follower_widget._getMethod() == 1.0,
            timeout=BROADCAST_TIMEOUT,
        )

        # … and lock again to the remembered Target
        button.click()
        qtbot.waitUntil(
            lambda: pm.get_lock("q01.IF").locked is True,
            timeout=BROADCAST_TIMEOUT,
        )
        qtbot.waitUntil(
            lambda: _lock_item(gui, "q01.IF").text() == "locked to q02.IF",
            timeout=BROADCAST_TIMEOUT,
        )
        assert button.property("locked") is True
        qtbot.waitUntil(
            lambda: follower_widget._getMethod() == 2.0,
            timeout=BROADCAST_TIMEOUT,
        )

        # the context menu's Unlock unlocks on the Server
        gui.view.lastSelectedItem = _row_items(gui, "q01.IF")[0]
        gui.view.unlockAction.trigger()
        qtbot.waitUntil(
            lambda: pm.get_lock("q01.IF").locked is False,
            timeout=BROADCAST_TIMEOUT,
        )
        qtbot.waitUntil(
            lambda: _lock_item(gui, "q01.IF").text() == "unlocked · q02.IF",
            timeout=BROADCAST_TIMEOUT,
        )
    finally:
        gui.model.stopListener()


def test_a_cycle_attempt_shows_the_error_and_stays_armed(
    qtbot, pm, second_client, server_port
):
    """Locking the Follower's own Target back would close a cycle (D7):
    the Server refuses, the arm strip shows the error text and stays
    armed, and Escape disarms it."""
    second_pm = _second_parameter_manager(second_client)
    _make_live_parameters(pm)

    gui = _make_gui(qtbot, pm, server_port)
    try:
        _wait_until_broadcasts_arrive(qtbot, gui, second_pm)

        pm.lock("q01.IF", "q02.IF")
        qtbot.waitUntil(
            lambda: (
                gui.state.locks.get("q01.IF")
                == PMLockBluePrint(target=f"{PM_NAME}.q02.IF", locked=True)
            ),
            timeout=BROADCAST_TIMEOUT,
        )

        gui.locksController.arm_lock("q02.IF")
        assert gui.locksController.armed_follower == "q02.IF"
        assert not gui.armStrip.isHidden()

        gui.locksController.pick_lock_target("q01.IF")
        assert "cycle" in gui.armStrip.errorLabel.text()
        assert not gui.armStrip.isHidden()
        assert gui.locksController.armed_follower == "q02.IF"
        assert pm.get_lock("q02.IF") is None

        # Escape over the tree disarms the pick too (the view's Escape
        # shortcut calls cancel_arm)
        gui.show()
        qtbot.waitExposed(gui)
        gui.view.setFocus()
        qtbot.wait(20)
        qtbot.keyClick(gui.view, QtCore.Qt.Key.Key_Escape)
        assert gui.armStrip.isHidden()
        assert gui.locksController.armed_follower is None

        # re-arm: Escape in the strip's line edit disarms as well
        gui.locksController.arm_lock("q02.IF")
        assert gui.locksController.armed_follower == "q02.IF"
        gui.armStrip.activateWindow()
        gui.armStrip.lineEdit.setFocus()
        qtbot.wait(20)
        qtbot.keyClick(gui.armStrip.lineEdit, QtCore.Qt.Key.Key_Escape)
        assert gui.armStrip.isHidden()
        assert gui.locksController.armed_follower is None
    finally:
        gui.model.stopListener()


def test_setting_the_target_from_a_second_client_repaints_the_followers(
    qtbot, pm, second_client, server_port
):
    """A value the second Client sets on a Target repaints every Follower
    whose locked Lock chain reaches it (D3: a locked Follower answers get
    with the Target's value, and nothing is ever pushed into it)."""
    _make_live_parameters(pm)
    # the second Client's proxy is built after the parameters exist, so its
    # blueprint knows q02.IF
    second_pm = _second_parameter_manager(second_client)

    gui = _make_gui(qtbot, pm, server_port)
    try:
        _wait_until_broadcasts_arrive(qtbot, gui, second_pm)

        # a chain: q03.IF follows q01.IF, which follows q02.IF
        pm.lock("q01.IF", "q02.IF")
        pm.lock("q03.IF", "q01.IF")
        qtbot.waitUntil(
            lambda: (
                gui.state.locks.get("q01.IF")
                == PMLockBluePrint(target=f"{PM_NAME}.q02.IF", locked=True)
                and gui.state.locks.get("q03.IF")
                == PMLockBluePrint(target=f"{PM_NAME}.q01.IF", locked=True)
            ),
            timeout=BROADCAST_TIMEOUT,
        )

        second_pm.q02.IF.set(7)
        follower_widget = gui.view.delegate.parameters["q01.IF"]
        chain_widget = gui.view.delegate.parameters["q03.IF"]
        qtbot.waitUntil(
            lambda: follower_widget._getMethod() == 7,
            timeout=BROADCAST_TIMEOUT,
        )
        qtbot.waitUntil(
            lambda: chain_widget._getMethod() == 7,
            timeout=BROADCAST_TIMEOUT,
        )
    finally:
        gui.model.stopListener()


def test_a_second_clients_lock_shows_in_the_column_and_button(
    qtbot, pm, second_client, server_port
):
    """A Lock the second Client makes shows up in the Lock column and on
    the lock button without any GUI action."""
    second_pm = _second_parameter_manager(second_client)
    _make_live_parameters(pm)

    gui = _make_gui(qtbot, pm, server_port)
    try:
        _wait_until_broadcasts_arrive(qtbot, gui, second_pm)
        assert _lock_item(gui, "q03.IF").text() == ""

        second_pm.lock("q03.IF", "q02.IF")
        qtbot.waitUntil(
            lambda: _lock_item(gui, "q03.IF").text() == "locked to q02.IF",
            timeout=BROADCAST_TIMEOUT,
        )
        widget = gui.view.delegate.parameters["q03.IF"]
        assert not widget.lockButton.isHidden()
        assert widget.lockButton.property("locked") is True
        assert not widget.paramWidget.isEnabled()
    finally:
        gui.model.stopListener()


def test_the_context_menu_lock_actions_enable_by_the_lock_state(
    qtbot, pm, second_client, server_port
):
    """The aboutToShow rule: "Lock to…" is enabled for every parameter
    row, "Unlock" only while that row's Lock in the state is locked, and
    both are disabled on a submodule row."""
    second_pm = _second_parameter_manager(second_client)
    _make_live_parameters(pm)

    gui = _make_gui(qtbot, pm, server_port)
    try:
        _wait_until_broadcasts_arrive(qtbot, gui, second_pm)

        second_pm.lock("q03.IF", "q02.IF")
        qtbot.waitUntil(
            lambda: _lock_item(gui, "q03.IF").text() == "locked to q02.IF",
            timeout=BROADCAST_TIMEOUT,
        )

        # (a) a parameter row with a locked Lock: both enabled
        gui.view.lastSelectedItem = _row_items(gui, "q03.IF")[0]
        gui.view.contextMenu.aboutToShow.emit()
        assert gui.view.lockToAction.isEnabled()
        assert gui.view.unlockAction.isEnabled()

        # (b) the same row after the second Client unlocks: only "Lock
        # to…" stays enabled
        second_pm.unlock("q03.IF")
        qtbot.waitUntil(
            lambda: _lock_item(gui, "q03.IF").text() == "unlocked · q02.IF",
            timeout=BROADCAST_TIMEOUT,
        )
        gui.view.contextMenu.aboutToShow.emit()
        assert gui.view.lockToAction.isEnabled()
        assert not gui.view.unlockAction.isEnabled()

        # (c) a submodule row: both disabled
        gui.view.lastSelectedItem = _row_items(gui, "q03")[0]
        gui.view.contextMenu.aboutToShow.emit()
        assert not gui.view.lockToAction.isEnabled()
        assert not gui.view.unlockAction.isEnabled()
    finally:
        gui.model.stopListener()


def test_refresh_all_shows_a_lock_made_while_the_listener_was_stopped(
    qtbot, pm, second_client, server_port
):
    """With the listener stopped, a Lock the second Client makes still
    reaches the Lock column and the lock button through refreshAll's
    re-read of the state."""
    second_pm = _second_parameter_manager(second_client)
    _make_live_parameters(pm)

    gui = _make_gui(qtbot, pm, server_port)
    try:
        gui.model.stopListener()
        second_pm.lock("q03.IF", "q02.IF")
        assert _lock_item(gui, "q03.IF").text() == ""

        gui.refreshAll()
        assert _lock_item(gui, "q03.IF").text() == "locked to q02.IF"
        widget = gui.view.delegate.parameters["q03.IF"]
        assert not widget.lockButton.isHidden()
        assert widget.lockButton.property("locked") is True
        assert not widget.paramWidget.isEnabled()
    finally:
        gui.model.stopListener()


def test_a_filter_cycle_re_applies_the_lock_state(
    qtbot, pm, second_client, server_port
):
    """A filter cycle re-opens the hidden rows' persistent editors as
    fresh ParameterWidgets; apply_locks runs on filterFinished, so a
    locked Follower comes back with its lock button and read-only input."""
    second_pm = _second_parameter_manager(second_client)
    _make_live_parameters(pm)

    gui = _make_gui(qtbot, pm, server_port)
    try:
        _wait_until_broadcasts_arrive(qtbot, gui, second_pm)

        second_pm.lock("q01.IF", "q02.IF")
        qtbot.waitUntil(
            lambda: _lock_item(gui, "q01.IF").text() == "locked to q02.IF",
            timeout=BROADCAST_TIMEOUT,
        )

        def _q01_if_is_mapped(mapped: bool):
            matches = gui.model.findItems(
                "q01.IF",
                QtCore.Qt.MatchFlag.MatchExactly | QtCore.Qt.MatchFlag.MatchRecursive,
                0,
            )
            proxy_index = gui.proxyModel.mapFromSource(
                gui.model.indexFromItem(matches[0])
            )
            return proxy_index.isValid() is mapped

        # the filter hides the q01.IF row …
        gui.lineEdit.setText("other")
        qtbot.waitUntil(lambda: _q01_if_is_mapped(False), timeout=BROADCAST_TIMEOUT)

        # … and clearing it brings the row back with its Lock state
        gui.lineEdit.setText("")
        widget = gui.view.delegate.parameters["q01.IF"]
        qtbot.waitUntil(
            lambda: (
                widget.lockButton.property("locked") is True
                and not widget.lockButton.isHidden()
            ),
            timeout=BROADCAST_TIMEOUT,
        )
        assert not widget.paramWidget.isEnabled()
    finally:
        gui.model.stopListener()


# ---------------------------------------------------------------------------
# plan task 5.4: the Locks panel
# ---------------------------------------------------------------------------


def test_build_lock_rows_nests_followers_under_a_plain_target():
    """A plain Target with two Followers — one of them unlocked — builds
    one root with two children, each child carrying its own Lock (locked
    and unlocked alike, D5), and the root carrying none."""
    locks = {
        "q02.IF": PMLockBluePrint(target=f"{PM_NAME}.q01.IF", locked=True),
        "q03.IF": PMLockBluePrint(target=f"{PM_NAME}.q01.IF", locked=False),
    }
    rows = build_lock_rows(locks, {}, PM_NAME)
    assert [row.path for row in rows] == ["q01.IF"]
    root = rows[0]
    assert root.lock is None
    assert root.type_locks == []
    assert [child.path for child in root.children] == ["q02.IF", "q03.IF"]
    assert root.children[0].lock == locks["q02.IF"]
    assert root.children[1].lock == locks["q03.IF"]
    assert root.children[0].children == []


def test_build_lock_rows_walks_a_chain_nested_and_once():
    """A chain q03 → q02 → q01 nests two levels deep and the middle hop
    q02 appears once."""
    locks = {
        "q03.IF": PMLockBluePrint(target=f"{PM_NAME}.q02.IF", locked=True),
        "q02.IF": PMLockBluePrint(target=f"{PM_NAME}.q01.IF", locked=True),
    }
    rows = build_lock_rows(locks, {}, PM_NAME)
    assert [row.path for row in rows] == ["q01.IF"]
    root = rows[0]
    assert [child.path for child in root.children] == ["q02.IF"]
    assert [grandchild.path for grandchild in root.children[0].children] == ["q03.IF"]


def test_build_lock_rows_sorts_the_type_lock_target_first():
    """A Type Lock Target sorts before a plain Target and carries the
    (Type, entry) pairs whose stored Target it is."""
    dqubit = PMTypeBluePrint(
        name="dqubit",
        parameters={
            "IF": {
                "default": None,
                "unit": "Hz",
                "target": f"{PM_NAME}.tshared",
            }
        },
        nested={},
        effective={"IF": {"unit": "Hz", "from_type": "dqubit"}},
    )
    locks = {
        "q02.IF": PMLockBluePrint(target=f"{PM_NAME}.plain.x", locked=True),
        "dq01.IF": PMLockBluePrint(target=f"{PM_NAME}.tshared", locked=True),
    }
    rows = build_lock_rows(locks, {"dqubit": dqubit}, PM_NAME)
    assert [row.path for row in rows] == ["tshared", "plain.x"]
    assert rows[0].type_locks == [("dqubit", "IF")]
    assert rows[1].type_locks == []
    assert [child.path for child in rows[0].children] == ["dq01.IF"]


def test_lock_root_follows_locked_hops_only():
    """lock_root walks locked Locks to the end of the chain and stops at
    an unlocked hop, which answers ``get`` with its own value (D7)."""
    locks = {
        "q03.IF": PMLockBluePrint(target=f"{PM_NAME}.q02.IF", locked=True),
        "q02.IF": PMLockBluePrint(target=f"{PM_NAME}.q01.IF", locked=False),
    }
    assert lock_root("q03.IF", locks, PM_NAME) == "q02.IF"
    assert lock_root("q02.IF", locks, PM_NAME) == "q02.IF"
    assert lock_root("q01.IF", locks, PM_NAME) == "q01.IF"

    all_locked = {
        "q03.IF": PMLockBluePrint(target=f"{PM_NAME}.q02.IF", locked=True),
        "q02.IF": PMLockBluePrint(target=f"{PM_NAME}.q01.IF", locked=True),
    }
    assert lock_root("q03.IF", all_locked, PM_NAME) == "q01.IF"


def _panel_row_items(gui, path):
    """The three items of the Locks panel row ``path``: label, value and
    buttons."""
    matches = []

    def walk(parent):
        for row in range(parent.rowCount()):
            item = parent.child(row, 0)
            if item is None:
                continue
            if item.data(LOCK_ROW_ROLE) == path:
                matches.append([parent.child(row, column) for column in range(3)])
            walk(item)

    walk(gui.locksPanel.model.invisibleRootItem())
    assert matches, f"no Locks panel row {path!r}"
    return matches[0]


def _panel_root_paths(gui):
    """The paths of the Locks panel's depth-0 rows."""
    root = gui.locksPanel.model.invisibleRootItem()
    return [root.child(row, 0).data(LOCK_ROW_ROLE) for row in range(root.rowCount())]


def _panel_child_paths(gui, path):
    """The paths of the Locks panel row ``path``'s children."""
    item = _panel_row_items(gui, path)[0]
    return [item.child(row, 0).data(LOCK_ROW_ROLE) for row in range(item.rowCount())]


def test_the_tree_takes_the_spare_height_and_the_add_strip_sits_at_the_bottom(
    qtbot, pm, server_port
):
    """The tree (inside the Locks splitter) grows with the window, and the
    add-parameter strip keeps its own height at the bottom of the
    Parameters tab instead of sharing the spare height with the tree."""
    gui = _make_gui(qtbot, pm, server_port)
    try:
        gui.resize(900, 800)
        gui.show()
        qtbot.waitExposed(gui)
        tab = gui.parametersTab
        add_strip = gui.addParam
        assert add_strip.height() == add_strip.sizeHint().height()
        margin = tab.layout().contentsMargins().bottom()
        assert tab.height() - add_strip.geometry().bottom() - 1 == margin
        # nothing but the layout spacing between the tree and the strip
        spacing = tab.layout().spacing()
        assert (
            add_strip.geometry().top() - gui.locksSplitter.geometry().bottom() - 1
            == spacing
        )
    finally:
        gui.model.stopListener()


def _drag_header_edge(header, column, dx):
    """Drag the right edge of ``column`` on ``header`` by ``dx`` pixels
    with the left mouse button, the way a user resizes a column. (Qt's
    test mouseMove does not carry a held button, so the events are sent
    directly.)"""
    edge = header.sectionViewportPosition(column) + header.sectionSize(column) - 1
    y = header.height() // 2
    left = QtCore.Qt.MouseButton.LeftButton
    for kind, x, buttons in [
        (QtCore.QEvent.Type.MouseButtonPress, edge, left),
        (QtCore.QEvent.Type.MouseMove, edge + dx, left),
        (
            QtCore.QEvent.Type.MouseButtonRelease,
            edge + dx,
            QtCore.Qt.MouseButton.NoButton,
        ),
    ]:
        event = QtGui.QMouseEvent(
            kind,
            QtCore.QPointF(x, y),
            left,
            buttons,
            QtCore.Qt.KeyboardModifier.NoModifier,
        )
        QtWidgets.QApplication.sendEvent(header.viewport(), event)


def test_the_panel_columns_can_be_resized_and_the_value_fits(qtbot, pm, server_port):
    """The Locks panel's columns used to be fixed: no header edge could be
    dragged, and the Target's value editor was squeezed until its number
    was unreadable. Dragging the locks column's edge moves width between
    the names and the values, the buttons column can be dragged too, and
    the value column gives the editor at least the width it asks for."""
    _make_live_parameters(pm)
    pm.lock("q01.IF", "q02.IF")
    pm.update()

    gui = _make_gui(qtbot, pm, server_port)
    try:
        gui.resize(1200, 800)
        gui.show()
        qtbot.waitExposed(gui)
        gui.locksAction.trigger()
        header = gui.locksPanel.view.header()

        def _value_fits():
            # re-read the editor: a panel rebuild replaces it
            editor = gui.locksPanel.rowWidgets["q02.IF"]["editor"]
            return header.sectionSize(1) >= editor.sizeHint().width()

        # the panel lays its columns out once it has been shown
        qtbot.waitUntil(_value_fits, timeout=BROADCAST_TIMEOUT)

        name_width, value_width = header.sectionSize(0), header.sectionSize(1)
        _drag_header_edge(header, 0, -60)
        assert header.sectionSize(0) == name_width - 60
        assert header.sectionSize(1) == value_width + 60

        buttons_width = header.sectionSize(2)
        _drag_header_edge(header, 2, -20)
        assert header.sectionSize(2) == buttons_width - 20
    finally:
        gui.model.stopListener()


def test_the_locks_action_toggles_the_panel(qtbot, pm, server_port):
    """The toolbar action is checkable and unchecked, the panel starts
    hidden as the splitter's second pane, and the shortcut is registered;
    triggering the action shows the panel."""
    gui = _make_gui(qtbot, pm, server_port)
    try:
        assert gui.locksAction.isCheckable()
        assert not gui.locksAction.isChecked()
        assert gui.locksPanel.isHidden()
        assert gui.locksSplitter.widget(0) is gui.view
        assert gui.locksSplitter.widget(1) is gui.locksPanel
        assert gui.parametersTab.isAncestorOf(gui.locksSplitter)
        assert KeyboardShortcutManager.REGISTRY["toggle_locks"] == (
            "Ctrl+Shift+L",
            "Show or hide the Locks panel",
        )

        gui.locksAction.trigger()
        assert gui.locksAction.isChecked()
        assert not gui.locksPanel.isHidden()

        gui.locksAction.trigger()
        assert not gui.locksAction.isChecked()
        assert gui.locksPanel.isHidden()
    finally:
        gui.model.stopListener()


def test_the_panel_rows_reflect_list_locks_and_remove_from_the_panel(
    qtbot, pm, second_client, server_port
):
    """The plan's named tests: a second Client's locked chain shows in the
    panel as one root with its Followers beneath; the remove button removes
    the Lock on the Server and the row disappears; a Lock the second Client
    makes while the panel is open appears live; and the second Client
    unlocking a Follower flips its toggle and gives it its editor back."""
    second_pm = _second_parameter_manager(second_client)
    _make_live_parameters(pm)
    second_pm.lock("q01.IF", "q02.IF")
    second_pm.lock("q03.IF", "q01.IF")

    gui = _make_gui(qtbot, pm, server_port)
    try:
        _wait_until_broadcasts_arrive(qtbot, gui, second_pm)
        assert gui.state.locks == pm.list_locks()

        gui.locksAction.trigger()  # shows the panel and rebuilds its rows
        qtbot.waitUntil(
            lambda: _panel_root_paths(gui) == ["q02.IF"],
            timeout=BROADCAST_TIMEOUT,
        )
        assert _panel_child_paths(gui, "q02.IF") == ["q01.IF"]
        assert _panel_child_paths(gui, "q01.IF") == ["q03.IF"]

        # the root is a plain Target: no buttons and a ParameterWidget
        # value editor; its Followers are locked: a read-only label and the
        # toggle and remove buttons
        root_entry = gui.locksPanel.rowWidgets["q02.IF"]
        assert isinstance(root_entry["editor"], ParameterWidget)
        assert root_entry["toggle"] is None and root_entry["remove"] is None
        follower_entry = gui.locksPanel.rowWidgets["q01.IF"]
        assert follower_entry["label"] is not None
        assert follower_entry["editor"] is None
        assert follower_entry["toggle"] is not None
        assert follower_entry["remove"] is not None
        grandchild_entry = gui.locksPanel.rowWidgets["q03.IF"]
        assert grandchild_entry["label"] is not None

        # press the remove button of q03.IF: the Lock goes on the Server
        gui.locksPanel.rowWidgets["q03.IF"]["remove"].click()
        qtbot.waitUntil(
            lambda: pm.get_lock("q03.IF") is None, timeout=BROADCAST_TIMEOUT
        )
        qtbot.waitUntil(
            lambda: "q03.IF" not in _panel_child_paths(gui, "q01.IF"),
            timeout=BROADCAST_TIMEOUT,
        )
        assert "q03.IF" not in gui.locksPanel.rowWidgets

        # live update: a Lock the second Client makes appears as a new
        # child row
        second_pm.lock("other.x", "q02.IF")
        qtbot.waitUntil(
            lambda: "other.x" in _panel_child_paths(gui, "q02.IF"),
            timeout=BROADCAST_TIMEOUT,
        )

        # the second Client unlocks q01.IF: the toggle goes unlocked and
        # the value cell becomes an editor again
        second_pm.unlock("q01.IF")

        def _q01_unlocked_in_panel():
            entry = gui.locksPanel.rowWidgets.get("q01.IF")
            return (
                entry is not None
                and entry["toggle"] is not None
                and entry["toggle"].property("locked") is False
                and entry["editor"] is not None
            )

        qtbot.waitUntil(_q01_unlocked_in_panel, timeout=BROADCAST_TIMEOUT)
    finally:
        gui.model.stopListener()


def test_the_type_lock_rows_lock_all_and_remove_rule(
    qtbot, pm, second_client, server_port
):
    """A Type Lock Target is the panel's first root, labelled with its
    Type; "remove rule" clears only the rule and leaves the Locks; and
    "lock all" locks an unlocked Follower again through the stored
    Target."""
    second_pm = _second_parameter_manager(second_client)
    second_pm.add_parameter("dq01.IF", initial_value=1.0, unit="Hz")
    second_pm.add_parameter("dq02.IF", initial_value=2.0, unit="Hz")
    # a root-level parameter: the root is never an Instance, so targeting
    # it cannot self-lock an Instance parameter
    second_pm.add_parameter("tshared", initial_value=0.0, unit="Hz")
    second_pm.add_type("dqubit")
    second_pm.add_type_parameter("dqubit", "IF", default=1.0, unit="Hz")

    gui = _make_gui(qtbot, pm, server_port)
    try:
        _wait_until_broadcasts_arrive(qtbot, gui, second_pm)

        # an explicit Target, so no Globals parameter is created and no
        # parameter-creation Broadcast hits the model's creation branch
        second_pm.lock_type_parameter("dqubit", "IF", target="tshared")
        qtbot.waitUntil(
            lambda: (
                gui.state.types.get("dqubit") is not None
                and gui.state.types["dqubit"].parameters["IF"]["target"]
                == f"{PM_NAME}.tshared"
            ),
            timeout=BROADCAST_TIMEOUT,
        )

        gui.locksAction.trigger()
        qtbot.waitUntil(
            lambda: _panel_root_paths(gui) == ["tshared"],
            timeout=BROADCAST_TIMEOUT,
        )
        assert _panel_row_items(gui, "tshared")[0].text() == "[type: dqubit] tshared"
        assert _panel_child_paths(gui, "tshared") == ["dq01.IF", "dq02.IF"]

        # "remove rule": only the rule goes; both Locks stay
        gui.locksPanel.rowWidgets["tshared"]["removeRule"].click()
        qtbot.waitUntil(
            lambda: pm.get_type("dqubit").parameters["IF"]["target"] is None,
            timeout=BROADCAST_TIMEOUT,
        )
        assert set(pm.list_locks()) == {"dq01.IF", "dq02.IF"}
        qtbot.waitUntil(
            lambda: _panel_row_items(gui, "tshared")[0].text() == "tshared",
            timeout=BROADCAST_TIMEOUT,
        )

        # re-declare the Type Lock from the second Client, then unlock
        # dq01.IF from there too; the panel's row carries its "lock all"
        # button again once the Type Broadcast arrived and the rebuild ran
        second_pm.lock_type_parameter("dqubit", "IF", target="tshared")
        second_pm.unlock("dq01.IF")
        qtbot.waitUntil(
            lambda: (
                pm.get_lock("dq01.IF") is not None
                and pm.get_lock("dq01.IF").locked is False
            ),
            timeout=BROADCAST_TIMEOUT,
        )
        qtbot.waitUntil(
            lambda: (
                gui.state.locks.get("dq01.IF") is not None
                and gui.state.locks["dq01.IF"].locked is False
            ),
            timeout=BROADCAST_TIMEOUT,
        )
        qtbot.waitUntil(
            lambda: (
                gui.locksPanel.rowWidgets.get("tshared") is not None
                and gui.locksPanel.rowWidgets["tshared"]["lockAll"] is not None
            ),
            timeout=BROADCAST_TIMEOUT,
        )

        # ... and "lock all" locks it again through the stored Target
        gui.locksPanel.rowWidgets["tshared"]["lockAll"].click()
        qtbot.waitUntil(
            lambda: (
                pm.get_lock("dq01.IF") is not None and pm.get_lock("dq01.IF").locked
            ),
            timeout=BROADCAST_TIMEOUT,
        )
        # "lock all" passes the entry's stored Target: a call without it
        # would re-point the rule to the Globals default (D17)
        qtbot.waitUntil(
            lambda: (
                pm.get_type("dqubit").parameters["IF"]["target"] == f"{PM_NAME}.tshared"
            ),
            timeout=BROADCAST_TIMEOUT,
        )
        assert pm.get_lock("dq01.IF").target == f"{PM_NAME}.tshared"
        # the Types pane creates every entry's Globals parameter for its
        # global column, so _globals.dqubit.IF exists; the rule and the
        # Lock above still name the stored Target
    finally:
        gui.model.stopListener()


def test_the_lock_all_note_names_the_skipped_followers(
    qtbot, pm, second_client, server_port
):
    """ "lock all" names the Instance parameters it skips on the note
    label and leaves them locked to their own Target (D17): one whose
    Lock the second Client re-targeted keeps that Target."""
    second_pm = _second_parameter_manager(second_client)
    second_pm.add_parameter("dq01.IF", initial_value=1.0, unit="Hz")
    second_pm.add_parameter("dq02.IF", initial_value=2.0, unit="Hz")
    # root-level parameters: the root is never an Instance, so targeting
    # them cannot self-lock an Instance parameter
    second_pm.add_parameter("tshared", initial_value=0.0, unit="Hz")
    second_pm.add_parameter("talt", initial_value=9.0, unit="Hz")
    second_pm.add_type("dqubit")
    second_pm.add_type_parameter("dqubit", "IF", default=1.0, unit="Hz")

    gui = _make_gui(qtbot, pm, server_port)
    try:
        _wait_until_broadcasts_arrive(qtbot, gui, second_pm)

        # an explicit Target, so no Globals parameter is created and no
        # parameter-creation Broadcast hits the model's creation branch
        second_pm.lock_type_parameter("dqubit", "IF", target="tshared")
        qtbot.waitUntil(
            lambda: (
                gui.state.types.get("dqubit") is not None
                and gui.state.types["dqubit"].parameters["IF"]["target"]
                == f"{PM_NAME}.tshared"
            ),
            timeout=BROADCAST_TIMEOUT,
        )

        gui.locksAction.trigger()
        qtbot.waitUntil(
            lambda: _panel_root_paths(gui) == ["tshared"],
            timeout=BROADCAST_TIMEOUT,
        )

        # the second Client re-targets one Instance parameter; waiting for
        # the GUI's state makes sure the rebuild that replaces the panel's
        # buttons has run before the click
        second_pm.lock("dq01.IF", "talt")
        qtbot.waitUntil(
            lambda: (
                pm.get_lock("dq01.IF") is not None
                and pm.get_lock("dq01.IF").target == f"{PM_NAME}.talt"
            ),
            timeout=BROADCAST_TIMEOUT,
        )
        qtbot.waitUntil(
            lambda: (
                gui.state.locks.get("dq01.IF") is not None
                and gui.state.locks["dq01.IF"].target == f"{PM_NAME}.talt"
            ),
            timeout=BROADCAST_TIMEOUT,
        )
        qtbot.waitUntil(
            lambda: (
                gui.locksPanel.rowWidgets.get("tshared") is not None
                and gui.locksPanel.rowWidgets["tshared"]["lockAll"] is not None
            ),
            timeout=BROADCAST_TIMEOUT,
        )

        # "lock all": dq01.IF is skipped, named on the note label, and
        # stays locked to its own Target
        gui.locksPanel.rowWidgets["tshared"]["lockAll"].click()
        qtbot.waitUntil(
            lambda: "skipped: dq01.IF" in gui.locksPanel.noteLabel.text(),
            timeout=BROADCAST_TIMEOUT,
        )
        assert pm.get_lock("dq01.IF").target == f"{PM_NAME}.talt"
    finally:
        gui.model.stopListener()


def test_the_panel_value_editor_sets_the_target(qtbot, pm, second_client, server_port):
    """Typing a value into the root Target's editor and pressing its set
    button sets the parameter on the Server, and the tree's Follower row
    repaints to it (5.3's repaint path). A second Client's set repaints
    the panel in place: the root editor and the locked Follower's
    read-only label both show the new value without a rebuild."""
    # the second Client's proxy is built after the parameters exist, so
    # its blueprint knows q02.IF (attribute access resolves through it)
    _make_live_parameters(pm)
    second_pm = _second_parameter_manager(second_client)

    gui = _make_gui(qtbot, pm, server_port)
    try:
        _wait_until_broadcasts_arrive(qtbot, gui, second_pm)

        second_pm.lock("q01.IF", "q02.IF")
        qtbot.waitUntil(
            lambda: (
                gui.state.locks.get("q01.IF")
                == PMLockBluePrint(target=f"{PM_NAME}.q02.IF", locked=True)
            ),
            timeout=BROADCAST_TIMEOUT,
        )

        gui.locksAction.trigger()
        qtbot.waitUntil(
            lambda: _panel_root_paths(gui) == ["q02.IF"],
            timeout=BROADCAST_TIMEOUT,
        )
        editor = gui.locksPanel.rowWidgets["q02.IF"]["editor"]
        assert editor is not None

        editor.paramWidget.input.setText("11")
        editor.setButton.click()
        qtbot.waitUntil(lambda: pm.q02.IF.get() == 11, timeout=BROADCAST_TIMEOUT)
        tree_widget = gui.view.delegate.parameters["q01.IF"]
        qtbot.waitUntil(
            lambda: tree_widget._getMethod() == 11, timeout=BROADCAST_TIMEOUT
        )

        # the second Client's set reaches the panel without a local echo:
        # the root editor and the locked Follower's read-only label are
        # refreshed in place (a no-op refresh_values would fail here)
        second_pm.q02.IF.set(21)
        qtbot.waitUntil(
            lambda: (
                gui.locksPanel.rowWidgets.get("q02.IF") is not None
                and gui.locksPanel.rowWidgets["q02.IF"]["editor"] is not None
                and gui.locksPanel.rowWidgets["q02.IF"]["editor"]._getMethod() == 21
            ),
            timeout=BROADCAST_TIMEOUT,
        )
        qtbot.waitUntil(
            lambda: (
                gui.locksPanel.rowWidgets.get("q01.IF") is not None
                and gui.locksPanel.rowWidgets["q01.IF"]["label"] is not None
                and gui.locksPanel.rowWidgets["q01.IF"]["label"].text() == "21"
            ),
            timeout=BROADCAST_TIMEOUT,
        )
    finally:
        gui.model.stopListener()


def test_lock_selection_to_arms_the_tree_row(qtbot, pm, second_client, server_port):
    """ "Lock selection to…" shows the tree's current parameter in the
    selected label and arms the pick for it; on a submodule row it says so
    on the note label and arms nothing."""
    second_pm = _second_parameter_manager(second_client)
    _make_live_parameters(pm)

    gui = _make_gui(qtbot, pm, server_port)
    try:
        _wait_until_broadcasts_arrive(qtbot, gui, second_pm)
        gui.locksAction.trigger()
        assert gui.locksPanel.selectedLabel.text() == "no parameter selected"

        # select the other.x row in the tree: the label follows it
        source_index = gui.model.indexFromItem(_row_items(gui, "other.x")[0])
        gui.view.setCurrentIndex(gui.proxyModel.mapFromSource(source_index))
        qtbot.waitUntil(
            lambda: gui.locksPanel.selectedLabel.text() == "other.x",
            timeout=BROADCAST_TIMEOUT,
        )

        gui.locksPanel.lockSelectionButton.click()
        assert gui.locksController.armed_follower == "other.x"
        assert not gui.armStrip.isHidden()

        # a fresh pick, then a submodule row: the label shows that no
        # parameter is selected and pressing arms nothing
        gui.locksController.cancel_arm()
        source_index = gui.model.indexFromItem(_row_items(gui, "other")[0])
        gui.view.setCurrentIndex(gui.proxyModel.mapFromSource(source_index))
        qtbot.waitUntil(
            lambda: gui.locksPanel.selectedLabel.text() == "no parameter selected",
            timeout=BROADCAST_TIMEOUT,
        )
        gui.locksPanel.lockSelectionButton.click()
        assert (
            "Select a parameter in the tree first." in gui.locksPanel.noteLabel.text()
        )
        assert gui.locksController.armed_follower is None
        assert gui.armStrip.isHidden()

        # a successful arm clears the stale error from the note
        # (plan task 5.6)
        source_index = gui.model.indexFromItem(_row_items(gui, "other.x")[0])
        gui.view.setCurrentIndex(gui.proxyModel.mapFromSource(source_index))
        gui.locksPanel.lockSelectionButton.click()
        assert gui.locksController.armed_follower == "other.x"
        assert gui.locksPanel.noteLabel.text() == LOCK_PANEL_NOTE
    finally:
        gui.model.stopListener()


def test_a_panel_action_error_shows_on_the_note_label(qtbot, pm, server_port):
    """A refused panel action shows the Server's error text on the note
    label, and the next successful action restores the default note. The
    panel's toggle button runs the same action as the signal: unlock, then
    lock again."""
    pm.add_parameter("q01.x", initial_value=1.0, unit="Hz")
    pm.add_parameter("q02.x", initial_value=2.0, unit="Hz")
    pm.lock("q02.x", "q01.x")
    pm.update()  # the GUI's tree is built from the proxy's blueprint

    gui = _make_gui(qtbot, pm, server_port)
    try:
        gui.locksAction.trigger()

        # the panel's toggle button is wired to the same action: unlock,
        # then lock again; the rebuild replaces the button, so it is
        # re-read from rowWidgets before the second click
        gui.locksPanel.rowWidgets["q02.x"]["toggle"].click()
        qtbot.waitUntil(
            lambda: pm.get_lock("q02.x").locked is False,
            timeout=BROADCAST_TIMEOUT,
        )

        def _unlocked_toggle_back():
            entry = gui.locksPanel.rowWidgets.get("q02.x")
            return (
                entry is not None
                and entry["toggle"] is not None
                and entry["toggle"].property("locked") is False
            )

        qtbot.waitUntil(_unlocked_toggle_back, timeout=BROADCAST_TIMEOUT)
        gui.locksPanel.rowWidgets["q02.x"]["toggle"].click()
        qtbot.waitUntil(
            lambda: pm.get_lock("q02.x").locked is True,
            timeout=BROADCAST_TIMEOUT,
        )

        gui.locksPanel.toggleLockRequested.emit("no.such")
        assert "no.such" in gui.locksPanel.noteLabel.text()

        # a successful action restores the default note
        gui.locksPanel.toggleLockRequested.emit("q02.x")
        qtbot.waitUntil(
            lambda: pm.get_lock("q02.x").locked is False,
            timeout=BROADCAST_TIMEOUT,
        )
        assert gui.locksPanel.noteLabel.text() == LOCK_PANEL_NOTE
    finally:
        gui.model.stopListener()


def test_an_open_panel_asks_the_server_nothing_while_idle(
    qtbot, pm, second_client, server_port
):
    """The Server broadcasts a parameter-call for every ``get``, so a
    handler that answers a value Broadcast with a ``get`` feeds itself: an
    open panel with a locked Follower used to ask the Server thousands of
    times a second. With the panel open and nothing happening, the GUI
    must send no request at all, and a second Client's Target update must
    still reach the Follower's label through the Broadcast's value."""
    second_pm = _second_parameter_manager(second_client)
    _make_live_parameters(pm)
    second_pm.lock("q01.IF", "q02.IF")
    second_pm.lock("q03.IF", "q01.IF")

    gui = _make_gui(qtbot, pm, server_port)
    try:
        _wait_until_broadcasts_arrive(qtbot, gui, second_pm)
        gui.locksAction.trigger()
        qtbot.waitUntil(
            lambda: "q03.IF" in gui.locksPanel.rowWidgets,
            timeout=BROADCAST_TIMEOUT,
        )
        qtbot.wait(300)  # let the Broadcasts the panel's rebuild caused land

        asks = []
        original_ask = pm.cli.ask

        def counting_ask(message):
            asks.append(message)
            return original_ask(message)

        pm.cli.ask = counting_ask
        try:
            qtbot.wait(1000)
            assert asks == []

            second_pm.update()  # it was made before the parameters existed
            second_pm.q02.IF(7.5)
            qtbot.waitUntil(
                lambda: gui.locksPanel.rowWidgets["q03.IF"]["label"].text() == "7.5",
                timeout=BROADCAST_TIMEOUT,
            )
            assert gui.locksPanel.rowWidgets["q01.IF"]["label"].text() == "7.5"
            assert asks == []
        finally:
            del pm.cli.ask
    finally:
        gui.model.stopListener()


def test_filtering_away_a_locked_row_and_back_does_not_crash(qtbot, pm, server_port):
    """Qt deletes a row's editor when the filter hides the row, and every
    filter change re-applies the Locks to the rows' editors. The delegate
    used to keep the deleted editor, so typing a filter that hid a locked
    row ("L", then "LO") raised "wrapped C/C++ object of type QPushButton
    has been deleted". Hiding the row and bringing it back must raise
    nothing, and the returning row's editor must carry its Lock again."""
    _make_live_parameters(pm)
    pm.lock("q01.IF", "q02.IF")
    pm.update()

    gui = _make_gui(qtbot, pm, server_port)
    try:
        gui.show()
        qtbot.waitExposed(gui)
        gui.view.expandAll()
        with qtbot.captureExceptions() as exceptions:
            for text in ["L", "LO", "L", ""]:
                gui.lineEdit.setText(text)
                qtbot.wait(50)
        assert exceptions == []

        widget = gui.view.delegate.parameters["q01.IF"]
        assert widget.lockButton.isVisibleTo(widget)
        assert widget.read_only is True
    finally:
        gui.model.stopListener()


# ---------------------------------------------------------------------------
# plan task 5.5: the Types tab (and the parameter-creation branch fix)
# ---------------------------------------------------------------------------


def _row_exists(gui, path):
    """Whether the parameters tree holds the row ``path`` (a soft check
    for ``qtbot.waitUntil`` callbacks)."""
    matches = gui.model.findItems(
        path,
        QtCore.Qt.MatchFlag.MatchExactly | QtCore.Qt.MatchFlag.MatchRecursive,
        0,
    )
    return bool(matches)


def _state_type_has(gui, type_name, path):
    """Whether the GUI's state holds the Type ``type_name`` with the
    entry ``path``."""
    blueprint = gui.state.types.get(type_name)
    return blueprint is not None and path in blueprint.parameters


def _type_list_row(gui, name):
    """The three items of the Types pane's type-list row ``name``, or
    ``None`` while the row does not exist."""
    model = gui.typesPane.typeModel
    matches = model.findItems(name, QtCore.Qt.MatchFlag.MatchExactly, 0)
    if not matches:
        return None
    row = matches[0].row()
    return [model.item(row, column) for column in range(3)]


def _entry_row_items(gui, path):
    """The five items of the entries-pane row ``path`` (walked segment by
    segment through the tree), or ``None`` while the row does not
    exist."""
    item = gui.typesPane.entriesModel.invisibleRootItem()
    for segment in path.split("."):
        found = None
        for row in range(item.rowCount()):
            child = item.child(row, 0)
            if child is not None and child.text() == segment:
                found = child
                break
        if found is None:
            return None
        item = found
    parent = item.parent()
    if parent is None:
        model = gui.typesPane.entriesModel
        return [model.item(item.row(), column) for column in range(5)]
    return [parent.child(item.row(), column) for column in range(5)]


def _instance_row_items(gui, name):
    """The four items of the instances-pane row ``name``, or ``None``
    while the row does not exist."""
    model = gui.typesPane.instancesModel
    matches = model.findItems(name, QtCore.Qt.MatchFlag.MatchExactly, 0)
    if not matches:
        return None
    row = matches[0].row()
    return [model.item(row, column) for column in range(4)]


def _create_type_with_instance(qtbot, gui, pm, type_name="qubit", instance="q10"):
    """Create the Type ``type_name`` with one entry ``IF`` (default 1.0,
    unit Hz) and the Instance ``instance`` through the Types pane's
    widgets, waiting for the Server state and the pane rows each step."""
    gui.tabs.setCurrentIndex(1)
    gui.typesPane.newTypeEdit.setText(type_name)
    gui.typesPane.addTypeButton.click()
    qtbot.waitUntil(lambda: type_name in pm.list_types(), timeout=BROADCAST_TIMEOUT)
    qtbot.waitUntil(
        lambda: (
            gui.typesPane.selectedType == type_name
            and _type_list_row(gui, type_name) is not None
        ),
        timeout=BROADCAST_TIMEOUT,
    )
    gui.typesPane.entryNameEdit.setText("IF")
    gui.typesPane.entryDefaultEdit.setText("1.0")
    gui.typesPane.entryUnitEdit.setText("Hz")
    gui.typesPane.addEntryButton.click()
    qtbot.waitUntil(
        lambda: _state_type_has(gui, type_name, "IF"), timeout=BROADCAST_TIMEOUT
    )
    qtbot.waitUntil(
        lambda: gui.typesPane.entryWidgets.get("IF", {}).get("editor") is not None,
        timeout=BROADCAST_TIMEOUT,
    )
    gui.typesPane.newInstanceEdit.setText(instance)
    gui.typesPane.addInstanceButton.click()
    qtbot.waitUntil(lambda: pm.has_param(f"{instance}.IF"), timeout=BROADCAST_TIMEOUT)
    qtbot.waitUntil(
        lambda: _instance_row_items(gui, instance) is not None,
        timeout=BROADCAST_TIMEOUT,
    )


def test_type_entry_rows_build_the_segment_sorted_tree():
    """The entries rows of a Type with a Nested Type: segment-wise order
    (the mock's sort), submodule rows naming the Nested Type they
    require, own entries marked with their default and Target, nested
    entries carrying the defining Type and its own default."""
    readout = _type_blueprint("readout", {"bw": "Hz"}, defaults={"bw": 2.0})
    qubit = _type_blueprint(
        "qubit",
        {"IF": "Hz"},
        nested={"readout": "readout"},
        registry={"readout": readout},
        defaults={"IF": 1.0},
        targets={"IF": f"{PM_NAME}._globals.qubit.IF"},
    )
    rows = type_entry_rows("qubit", {"readout": readout, "qubit": qubit}, PM_NAME)
    assert [row.path for row in rows] == ["IF", "readout", "readout.bw"]
    assert rows[0].kind == "entry" and rows[0].own
    assert rows[0].from_type == "qubit"
    assert rows[0].unit == "Hz" and rows[0].default == 1.0
    assert rows[0].target == "_globals.qubit.IF"
    assert rows[1].kind == "submodule" and rows[1].nested_type == "readout"
    assert rows[2].kind == "entry" and not rows[2].own
    assert rows[2].from_type == "readout"
    assert rows[2].unit == "Hz" and rows[2].default == 2.0
    assert rows[2].target is None


def test_type_entry_rows_walks_deeper_nested_submodules():
    """A Nested Type's own Nested Type: the deeper submodule row names the
    Type required there (the mock's ``at`` walk), and its entries carry
    the defining Type's own default for the path relative to it; a
    submodule with no Nested Type is a structural row."""
    pulse_window = _type_blueprint("pulse_window", {"win": "s"}, defaults={"win": 5})
    readout = _type_blueprint(
        "readout",
        {"bw": "Hz"},
        nested={"pw": "pulse_window"},
        registry={"pulse_window": pulse_window},
    )
    qubit = _type_blueprint(
        "qubit",
        {"IF": "Hz"},
        nested={"readout": "readout"},
        registry={"readout": readout},
    )
    types = {"pulse_window": pulse_window, "readout": readout, "qubit": qubit}
    rows = type_entry_rows("qubit", types)
    assert [row.path for row in rows] == [
        "IF",
        "readout",
        "readout.bw",
        "readout.pw",
        "readout.pw.win",
    ]
    by_path = {row.path: row for row in rows}
    assert by_path["readout"].nested_type == "readout"
    assert by_path["readout.pw"].nested_type == "pulse_window"
    assert by_path["readout.pw.win"].kind == "entry"
    assert by_path["readout.pw.win"].from_type == "pulse_window"
    assert by_path["readout.pw.win"].default == 5

    deep = _type_blueprint("dq", {"short.win": "s"})
    rows = type_entry_rows("dq", {"dq": deep})
    assert [row.path for row in rows] == ["short", "short.win"]
    assert rows[0].nested_type is None


def test_type_entry_rows_of_an_unknown_type():
    """An unknown Type yields no rows."""
    assert type_entry_rows("gone", {}) == []


def test_instances_of_type_matches_like_compute_claims():
    """The client-side Instance matching follows the rules
    ``compute_claims`` matches by: every effective path with the declared
    unit, the root never, Globals never, an empty Type never, extra
    parameters do not matter."""
    qubit = _type_blueprint("qubit", {"IF": "Hz", "bw": "Hz"})
    types = {"qubit": qubit, "empty_type": _type_blueprint("empty_type", {})}
    parameters = {
        "q10.IF": "Hz",
        "q10.bw": "Hz",
        "q10.gain": "dB",
        "IF": "Hz",
        "bw": "Hz",
        "_globals.qubit.IF": "Hz",
        "_globals.qubit.bw": "Hz",
        "wrong.IF": "Hz",
        "wrong.bw": "V",
    }
    assert instances_of_type("qubit", types, parameters) == ["q10"]
    # one path missing or one unit off: no Instance
    assert instances_of_type("qubit", types, {"q10.IF": "Hz"}) == []
    assert instances_of_type("qubit", types, {"q10.IF": "Hz", "q10.bw": "V"}) == []
    # a genuinely empty Type in the registry has no Instances (D12)
    assert instances_of_type("empty_type", types, parameters) == []
    assert instances_of_type("empty", types, parameters) == []


def test_instances_of_type_with_a_nested_type():
    """The client-side matching expands Nested Types the way the Server's
    ``instances_of`` does (D12): the submodule must carry the outer
    Type's entries and the Nested Type's entries under their submodule,
    each with the unit the declaring Type declares."""
    readout = _type_blueprint("readout", {"bw": "Hz"})
    qubit = _type_blueprint(
        "qubit",
        {"IF": "Hz"},
        nested={"readout": "readout"},
        registry={"readout": readout},
    )
    types = {"qubit": qubit}
    parameters = {"q10.IF": "Hz", "q10.readout.bw": "Hz"}
    assert instances_of_type("qubit", types, parameters) == ["q10"]
    # the nested entry's unit is off: no Instance
    assert (
        instances_of_type("qubit", types, {"q10.IF": "Hz", "q10.readout.bw": "V"}) == []
    )
    # the nested entry is missing: no Instance
    assert instances_of_type("qubit", types, {"q10.IF": "Hz"}) == []


def test_also_types_lists_every_type_the_submodule_carries():
    """A submodule can be an Instance of several Types; ``also_types``
    lists them all in registry order (the Types pane filters the selected
    one out when it composes the ``also`` text)."""
    big = _type_blueprint("big", {"a": "Hz", "b": "Hz"})
    small = _type_blueprint("small", {"a": "Hz"})
    types = {"big": big, "small": small}
    parameters = {"q01.a": "Hz", "q01.b": "Hz"}
    assert also_types("q01", types, parameters) == ["big", "small"]
    assert also_types("other", types, parameters) == []


def test_parse_default_text():
    """An empty default text parses to ``None``, a literal to its value,
    and anything else stays the raw string."""
    assert parse_default_text("") is None
    assert parse_default_text("  ") is None
    assert parse_default_text("1.0") == 1.0
    assert parse_default_text("3") == 3
    assert parse_default_text("True") is True
    assert parse_default_text("abc") == "abc"
    assert parse_default_text("'xy'") == "xy"


def test_a_creation_from_a_second_client_under_an_existing_submodule_appears(
    qtbot, pm, second_client, server_port
):
    """Regression (plan task 5.5, reading 0): a parameter another Client
    creates under an existing submodule while the GUI is open appears in
    the model with its delegate widget."""
    second_pm = _second_parameter_manager(second_client)
    pm.add_parameter("cr01.x", initial_value=1.0, unit="Hz")
    pm.update()  # the GUI's tree is built from the proxy's blueprint

    gui = _make_gui(qtbot, pm, server_port)
    try:
        _wait_until_broadcasts_arrive(qtbot, gui, second_pm)

        second_pm.add_parameter("cr01.y", initial_value=2.0, unit="Hz")
        qtbot.waitUntil(
            lambda: (
                _row_exists(gui, "cr01.y") and "cr01.y" in gui.view.delegate.parameters
            ),
            timeout=BROADCAST_TIMEOUT,
        )
    finally:
        gui.model.stopListener()


def test_a_creation_from_a_second_client_in_a_new_submodule_appears(
    qtbot, pm, second_client, server_port
):
    """Regression: the same for a parameter that brings a new submodule
    with it."""
    second_pm = _second_parameter_manager(second_client)
    pm.update()

    gui = _make_gui(qtbot, pm, server_port)
    try:
        _wait_until_broadcasts_arrive(qtbot, gui, second_pm)

        second_pm.add_parameter("crnew.z", initial_value=3.0, unit="s")
        qtbot.waitUntil(
            lambda: (
                _row_exists(gui, "crnew")
                and _row_exists(gui, "crnew.z")
                and "crnew.z" in gui.view.delegate.parameters
            ),
            timeout=BROADCAST_TIMEOUT,
        )
    finally:
        gui.model.stopListener()


def test_an_add_instance_from_a_second_client_appears_and_tints(
    qtbot, pm, second_client, server_port
):
    """Regression: an Instance a second Client creates while the GUI is
    open appears row by row, with widgets, and the tints recompute so the
    new Instance's rows carry the Type's tint."""
    second_pm = _second_parameter_manager(second_client)

    gui = _make_gui(qtbot, pm, server_port)
    try:
        _wait_until_broadcasts_arrive(qtbot, gui, second_pm)

        second_pm.add_type("insttype")
        second_pm.add_type_parameter("insttype", "ix", default=1.0, unit="Hz")
        second_pm.add_type_parameter("insttype", "iy", default=2.0, unit="Hz")
        qtbot.waitUntil(
            lambda: _state_type_has(gui, "insttype", "iy"),
            timeout=BROADCAST_TIMEOUT,
        )

        second_pm.add_instance("insttype", "instq")
        qtbot.waitUntil(
            lambda: (
                _row_exists(gui, "instq.ix")
                and _row_exists(gui, "instq.iy")
                and "instq.ix" in gui.view.delegate.parameters
                and "instq.iy" in gui.view.delegate.parameters
            ),
            timeout=BROADCAST_TIMEOUT,
        )
        qtbot.waitUntil(
            lambda: (
                _type_tint(gui, "insttype") is not None
                and _row_items(gui, "instq.ix")[0].data(
                    QtCore.Qt.ItemDataRole.BackgroundRole
                )
                in _type_tint(gui, "insttype")
                and _row_items(gui, "instq.iy")[0].data(
                    QtCore.Qt.ItemDataRole.BackgroundRole
                )
                in _type_tint(gui, "insttype")
            ),
            timeout=BROADCAST_TIMEOUT,
        )
    finally:
        gui.model.stopListener()


def test_an_add_instance_from_the_gui_proxy_appears(
    qtbot, pm, second_client, server_port
):
    """Regression: the same for the GUI's own Proxy calling
    ``add_instance`` — and the Proxy is refreshed by the creation branch,
    so attribute access resolves the created parameters."""
    second_pm = _second_parameter_manager(second_client)

    gui = _make_gui(qtbot, pm, server_port)
    try:
        _wait_until_broadcasts_arrive(qtbot, gui, second_pm)

        second_pm.add_type("owntype")
        second_pm.add_type_parameter("owntype", "ox", default=1.0, unit="Hz")
        second_pm.add_type_parameter("owntype", "oy", default=2.0, unit="Hz")
        qtbot.waitUntil(
            lambda: _state_type_has(gui, "owntype", "oy"),
            timeout=BROADCAST_TIMEOUT,
        )

        pm.add_instance("owntype", "ownq")
        qtbot.waitUntil(
            lambda: (
                _row_exists(gui, "ownq.ox")
                and _row_exists(gui, "ownq.oy")
                and "ownq.ox" in gui.view.delegate.parameters
            ),
            timeout=BROADCAST_TIMEOUT,
        )
        assert pm.ownq.ox.get() == 1.0
        assert pm.ownq.oy.get() == 2.0
        qtbot.waitUntil(
            lambda: (
                _type_tint(gui, "owntype") is not None
                and _row_items(gui, "ownq.ox")[0].data(
                    QtCore.Qt.ItemDataRole.BackgroundRole
                )
                in _type_tint(gui, "owntype")
            ),
            timeout=BROADCAST_TIMEOUT,
        )
    finally:
        gui.model.stopListener()


def test_the_types_tab_creates_a_type_and_an_instance(
    qtbot, pm, second_client, server_port
):
    """The plan's named flow: a Type and an Instance created through the
    Types pane's widgets, with the Server state matching and the type
    list's Instances and parameter counts following; the new Instance's
    tree row carries the Type's tint; a second Client's entry appears in
    the panes and the tree without any GUI action."""
    second_pm = _second_parameter_manager(second_client)

    gui = _make_gui(qtbot, pm, server_port)
    try:
        _wait_until_broadcasts_arrive(qtbot, gui, second_pm)

        # no Type selected yet: the labels carry no trailing space and the
        # three strips are disabled (plan task 5.6)
        assert gui.typesPane.entriesLabel.text() == "parameters"
        assert gui.typesPane.instancesLabel.text() == "instances"
        assert not gui.typesPane.addEntryButton.isEnabled()
        assert not gui.typesPane.addNestedButton.isEnabled()
        assert not gui.typesPane.addInstanceButton.isEnabled()

        # create the Type through the widgets
        gui.tabs.setCurrentIndex(1)
        gui.typesPane.newTypeEdit.setText("qubit")
        gui.typesPane.addTypeButton.click()
        qtbot.waitUntil(lambda: "qubit" in pm.list_types(), timeout=BROADCAST_TIMEOUT)
        qtbot.waitUntil(
            lambda: (
                gui.typesPane.selectedType == "qubit"
                and _type_list_row(gui, "qubit") is not None
            ),
            timeout=BROADCAST_TIMEOUT,
        )
        # with the Type selected the strips are enabled and the labels
        # name it
        assert gui.typesPane.addEntryButton.isEnabled()
        assert gui.typesPane.addNestedButton.isEnabled()
        assert gui.typesPane.addInstanceButton.isEnabled()
        assert gui.typesPane.entriesLabel.text() == "parameters of qubit"
        assert gui.typesPane.instancesLabel.text() == "instances of qubit"

        # add the entry through the widgets
        gui.typesPane.entryNameEdit.setText("IF")
        gui.typesPane.entryDefaultEdit.setText("1.0")
        gui.typesPane.entryUnitEdit.setText("Hz")
        gui.typesPane.addEntryButton.click()
        qtbot.waitUntil(
            lambda: _state_type_has(gui, "qubit", "IF"), timeout=BROADCAST_TIMEOUT
        )
        qtbot.waitUntil(
            lambda: gui.typesPane.entryWidgets.get("IF", {}).get("editor") is not None,
            timeout=BROADCAST_TIMEOUT,
        )
        # the type list counts: one effective parameter, no Instances yet
        assert _type_list_row(gui, "qubit")[2].text() == "1"
        assert _type_list_row(gui, "qubit")[1].text() == "0"

        # the Server holds the entry with its default and unit
        assert pm.get_type("qubit").parameters["IF"] == {
            "default": 1.0,
            "unit": "Hz",
            "target": None,
        }
        # the type list shows the row, selected, with its counts
        row = _type_list_row(gui, "qubit")
        assert row is not None
        current = gui.typesPane.typeModel.item(
            gui.typesPane.typeList.currentIndex().row(), 0
        )
        assert current is not None and current.text() == "qubit"
        assert gui.typesPane.selectedType == "qubit"
        # the entry row is in the pane
        assert _entry_row_items(gui, "IF") is not None

        # create the Instance through the widgets
        gui.typesPane.newInstanceEdit.setText("q10")
        gui.typesPane.addInstanceButton.click()
        qtbot.waitUntil(lambda: pm.has_param("q10.IF"), timeout=BROADCAST_TIMEOUT)
        qtbot.waitUntil(
            lambda: _instance_row_items(gui, "q10") is not None,
            timeout=BROADCAST_TIMEOUT,
        )
        # the Instances count follows the created Instance
        qtbot.waitUntil(
            lambda: _type_list_row(gui, "qubit")[1].text() == "1",
            timeout=BROADCAST_TIMEOUT,
        )
        # the Instance was created with the entry's default and unit
        qtbot.waitUntil(lambda: _row_exists(gui, "q10.IF"), timeout=BROADCAST_TIMEOUT)
        assert pm.q10.IF.get() == 1.0
        assert pm.q10.IF.unit == "Hz"
        # the instances row shows the parameter count
        assert _instance_row_items(gui, "q10")[1].text() == "1 parameters"
        # the Parameters tree shows the q10.IF row tinted with qubit's colour
        qtbot.waitUntil(
            lambda: (
                _type_tint(gui, "qubit") is not None
                and _row_items(gui, "q10.IF")[0].data(
                    QtCore.Qt.ItemDataRole.BackgroundRole
                )
                in _type_tint(gui, "qubit")
            ),
            timeout=BROADCAST_TIMEOUT,
        )

        # a second Client's entry appears without any GUI action, and the
        # effective parameter count follows it
        second_pm.add_type_parameter("qubit", "bw", default=2.0, unit="Hz")
        qtbot.waitUntil(
            lambda: (
                _entry_row_items(gui, "bw") is not None
                and _row_exists(gui, "q10.bw")
                and _type_list_row(gui, "qubit")[2].text() == "2"
            ),
            timeout=BROADCAST_TIMEOUT,
        )
    finally:
        gui.model.stopListener()


def test_the_types_tab_edits_entries_and_nested_types(
    qtbot, pm, second_client, server_port
):
    """Entry edits through the widgets: the default editor sets the
    entry's default on the Server, Remove takes the entry off the Type
    while the Instance keeps the parameter (D13), and a Nested Type added
    through the strips shows its submodule row and "defined by" entries
    and creates the parameters on the Instances, until it is removed."""
    second_pm = _second_parameter_manager(second_client)

    gui = _make_gui(qtbot, pm, server_port)
    try:
        _wait_until_broadcasts_arrive(qtbot, gui, second_pm)
        _create_type_with_instance(qtbot, gui, pm)

        # change IF's default to 3.0 via the editor + set
        entry = gui.typesPane.entryWidgets["IF"]
        entry["editor"].setText("3.0")
        entry["set"].click()
        qtbot.waitUntil(
            lambda: pm.get_type("qubit").parameters["IF"]["default"] == 3.0,
            timeout=BROADCAST_TIMEOUT,
        )

        # a second entry via the strip, then Remove via the row button;
        # the unit is typed with a trailing space, which the strip strips
        # (D12 compares units exactly, so "Hz " would match no Instance)
        gui.typesPane.entryNameEdit.setText("bw")
        gui.typesPane.entryDefaultEdit.setText("2.0")
        gui.typesPane.entryUnitEdit.setText("Hz ")
        gui.typesPane.addEntryButton.click()
        qtbot.waitUntil(
            lambda: gui.typesPane.entryWidgets.get("bw", {}).get("remove") is not None,
            timeout=BROADCAST_TIMEOUT,
        )
        assert pm.get_type("qubit").parameters["bw"]["default"] == 2.0
        assert pm.get_type("qubit").parameters["bw"]["unit"] == "Hz"
        gui.typesPane.entryWidgets["bw"]["remove"].click()
        qtbot.waitUntil(
            lambda: "bw" not in pm.get_type("qubit").parameters,
            timeout=BROADCAST_TIMEOUT,
        )
        # D13: the Instance keeps the parameter
        assert pm.has_param("q10.bw")

        # nested: add Type "readout" with entry "bw" (Hz) through the
        # widgets
        gui.typesPane.newTypeEdit.setText("readout")
        gui.typesPane.addTypeButton.click()
        qtbot.waitUntil(
            lambda: gui.typesPane.selectedType == "readout",
            timeout=BROADCAST_TIMEOUT,
        )
        gui.typesPane.entryNameEdit.setText("bw")
        gui.typesPane.entryUnitEdit.setText("Hz")
        gui.typesPane.addEntryButton.click()
        qtbot.waitUntil(
            lambda: "bw" in pm.get_type("readout").parameters,
            timeout=BROADCAST_TIMEOUT,
        )

        # select "qubit" again through the type list, then nest readout
        # at "readout"
        row = _type_list_row(gui, "qubit")
        assert row is not None
        gui.typesPane.typeList.setCurrentIndex(
            gui.typesPane.typeModel.indexFromItem(row[0])
        )
        qtbot.waitUntil(
            lambda: gui.typesPane.selectedType == "qubit",
            timeout=BROADCAST_TIMEOUT,
        )
        gui.typesPane.nestedTypeCombo.setCurrentText("readout")
        gui.typesPane.nestedAtEdit.setText("readout")
        gui.typesPane.addNestedButton.click()
        qtbot.waitUntil(
            lambda: pm.get_type("qubit").nested == {"readout": "readout"},
            timeout=BROADCAST_TIMEOUT,
        )
        # the entries pane shows the submodule row with its Nested Type
        # and the defined-by entry
        qtbot.waitUntil(
            lambda: (
                _entry_row_items(gui, "readout") is not None
                and _entry_row_items(gui, "readout.bw") is not None
            ),
            timeout=BROADCAST_TIMEOUT,
        )
        assert _entry_row_items(gui, "readout")[4].text() == "type: readout"
        defined_by = gui.typesPane.entryWidgets["readout.bw"]["definedBy"]
        assert defined_by.text() == "defined by readout"
        assert defined_by.toolTip() == "defined by readout — change the default there"
        # the nested entry was created on the Instance
        qtbot.waitUntil(
            lambda: pm.has_param("q10.readout.bw"), timeout=BROADCAST_TIMEOUT
        )

        # Remove nested: only the requirement goes (D13)
        gui.typesPane.entryWidgets["readout"]["removeNested"].click()
        qtbot.waitUntil(
            lambda: pm.get_type("qubit").nested == {}, timeout=BROADCAST_TIMEOUT
        )
        assert pm.has_param("q10.readout.bw")
    finally:
        gui.model.stopListener()


def test_the_types_tab_type_lock_toggle(qtbot, pm, second_client, server_port):
    """The Type Lock toggle puts the Globals default Target on the entry,
    locks the Instance parameter and shows the ``_globals`` row in the
    tree; toggling again removes only the rule (D17) and the Locks stay."""
    second_pm = _second_parameter_manager(second_client)

    gui = _make_gui(qtbot, pm, server_port)
    try:
        _wait_until_broadcasts_arrive(qtbot, gui, second_pm)
        _create_type_with_instance(qtbot, gui, pm)

        globals_target = f"{PM_NAME}._globals.qubit.IF"

        def _state_target():
            blueprint = gui.state.types.get("qubit")
            return None if blueprint is None else blueprint.parameters["IF"]["target"]

        # toggle on: the Globals default Target is created and locked
        gui.typesPane.entryWidgets["IF"]["toggle"].click()
        qtbot.waitUntil(
            lambda: (
                _state_target() == globals_target
                and pm.get_type("qubit").parameters["IF"]["target"] == globals_target
            ),
            timeout=BROADCAST_TIMEOUT,
        )
        qtbot.waitUntil(
            lambda: (
                pm.get_lock("q10.IF")
                == PMLockBluePrint(target=globals_target, locked=True)
            ),
            timeout=BROADCAST_TIMEOUT,
        )
        # the _globals.qubit.IF row appears in the tree
        qtbot.waitUntil(
            lambda: _row_exists(gui, "_globals.qubit.IF"),
            timeout=BROADCAST_TIMEOUT,
        )

        # toggle again: the rule goes, the Lock stays (D17); the wait runs
        # on the state, so the next toggle reads the current rule and not
        # the one still in flight
        gui.typesPane.entryWidgets["IF"]["toggle"].click()
        qtbot.waitUntil(
            lambda: (
                _state_target() is None
                and pm.get_type("qubit").parameters["IF"]["target"] is None
            ),
            timeout=BROADCAST_TIMEOUT,
        )
        assert pm.get_lock("q10.IF") is not None

    finally:
        gui.model.stopListener()


def test_the_types_tab_names_skipped_locks_on_the_note(
    qtbot, pm, second_client, server_port
):
    """A Type Lock declaration skips the Instance parameters already
    locked to another Target (D17) and names them on the entries pane's
    note; the skipped parameter keeps its own Target."""
    second_pm = _second_parameter_manager(second_client)

    gui = _make_gui(qtbot, pm, server_port)
    try:
        _wait_until_broadcasts_arrive(qtbot, gui, second_pm)
        _create_type_with_instance(qtbot, gui, pm)

        pm.add_parameter("tshared", initial_value=0.0, unit="Hz")
        qtbot.waitUntil(lambda: _row_exists(gui, "tshared"), timeout=BROADCAST_TIMEOUT)
        pm.lock("q10.IF", "tshared")
        qtbot.waitUntil(
            lambda: (
                gui.state.locks.get("q10.IF")
                == PMLockBluePrint(target=f"{PM_NAME}.tshared", locked=True)
            ),
            timeout=BROADCAST_TIMEOUT,
        )
        qtbot.waitUntil(
            lambda: gui.typesPane.entryWidgets.get("IF", {}).get("toggle") is not None,
            timeout=BROADCAST_TIMEOUT,
        )

        gui.typesPane.entryWidgets["IF"]["toggle"].click()
        qtbot.waitUntil(
            lambda: "skipped: q10.IF" in gui.typesPane.entriesNote.text(),
            timeout=BROADCAST_TIMEOUT,
        )
        assert pm.get_lock("q10.IF").target == f"{PM_NAME}.tshared"

    finally:
        gui.model.stopListener()


def test_the_types_tab_show_button_and_also_types(
    qtbot, pm, second_client, server_port
):
    """An instance row's Show button switches to the Parameters tab,
    clears the filter and selects the Instance's first parameter row; a
    second Type the Instance also carries shows as ``also <type>``."""
    second_pm = _second_parameter_manager(second_client)

    gui = _make_gui(qtbot, pm, server_port)
    try:
        _wait_until_broadcasts_arrive(qtbot, gui, second_pm)
        _create_type_with_instance(qtbot, gui, pm)
        qtbot.waitUntil(
            lambda: gui.typesPane.showButtons.get("q10") is not None,
            timeout=BROADCAST_TIMEOUT,
        )

        # a second Type whose set q10 also carries
        second_pm.add_type("smallq")
        second_pm.add_type_parameter("smallq", "IF", unit="Hz")
        qtbot.waitUntil(
            lambda: (
                _instance_row_items(gui, "q10") is not None
                and _instance_row_items(gui, "q10")[2].text() == "also smallq"
            ),
            timeout=BROADCAST_TIMEOUT,
        )

        # press q10's Show: tab 0, filter empty, the current row is q10.IF
        gui.lineEdit.setText("no-such-parameter")
        gui.typesPane.showButtons["q10"].click()
        assert gui.tabs.currentIndex() == 0
        qtbot.waitUntil(lambda: gui.lineEdit.text() == "")
        current = gui._getCurrentItem()
        assert current is not None and current.name == "q10.IF"
    finally:
        gui.model.stopListener()


def test_the_types_tab_shows_server_errors_and_empty_names(
    qtbot, pm, second_client, server_port
):
    """The strips show the Server's refusal for a repeated name on their
    note and their own note for an empty name."""
    second_pm = _second_parameter_manager(second_client)

    gui = _make_gui(qtbot, pm, server_port)
    try:
        _wait_until_broadcasts_arrive(qtbot, gui, second_pm)

        gui.tabs.setCurrentIndex(1)
        gui.typesPane.newTypeEdit.setText("errtype")
        gui.typesPane.addTypeButton.click()
        qtbot.waitUntil(lambda: "errtype" in pm.list_types(), timeout=BROADCAST_TIMEOUT)
        qtbot.waitUntil(
            lambda: gui.typesPane.selectedType == "errtype",
            timeout=BROADCAST_TIMEOUT,
        )

        # an existing name: the Server's text on the note
        gui.typesPane.newTypeEdit.setText("errtype")
        gui.typesPane.addTypeButton.click()
        qtbot.waitUntil(
            lambda: "already exists" in gui.typesPane.typeNote.text(),
            timeout=BROADCAST_TIMEOUT,
        )

        # an empty name: the strip's own note
        gui.typesPane.newTypeEdit.setText("")
        gui.typesPane.addTypeButton.click()
        assert gui.typesPane.typeNote.text() == "Name must not be empty."

        # the New instance and "Add to type" strips refuse empty names too
        gui.typesPane.newInstanceEdit.setText("")
        gui.typesPane.addInstanceButton.click()
        assert gui.typesPane.instancesNote.text() == "Name must not be empty."
        gui.typesPane.entryNameEdit.setText("")
        gui.typesPane.addEntryButton.click()
        assert gui.typesPane.entriesNote.text() == "Name must not be empty."

        # the "Nested type" strip refuses an empty submodule before any
        # Server call: a second Type is created so the combo has the
        # other Type to offer
        gui.typesPane.newTypeEdit.setText("errtype2")
        gui.typesPane.addTypeButton.click()
        qtbot.waitUntil(
            lambda: gui.typesPane.selectedType == "errtype2",
            timeout=BROADCAST_TIMEOUT,
        )
        qtbot.waitUntil(
            lambda: gui.typesPane.nestedTypeCombo.currentText() == "errtype",
            timeout=BROADCAST_TIMEOUT,
        )
        gui.typesPane.nestedAtEdit.setText("")
        gui.typesPane.addNestedButton.click()
        assert gui.typesPane.entriesNote.text() == "Submodule must not be empty."
        # the Server's Nested Types are untouched
        assert pm.get_type("errtype2").nested == {}
    finally:
        gui.model.stopListener()


# ---------------------------------------------------------------------------
# plan task 5.6: delete-Target confirmation, shortcuts, icons, polish
# ---------------------------------------------------------------------------


def test_lock_and_unlock_icons_ship_in_the_resources():
    """resource.qrc lists lock.svg and unlock.svg (plan task 5.3 copied
    them into resource/icons), so the compiled resources expose both."""
    import instrumentserver.resource  # noqa: F401

    assert QtCore.QFile.exists(":/icons/lock.svg")
    assert QtCore.QFile.exists(":/icons/unlock.svg")


def test_the_lock_shortcuts_are_in_the_registry():
    """The three shortcut REGISTRY entries (plan task 5.6) sit after
    ``toggle_locks`` — the first key stays ``jump_filter`` — and no key
    collides with another entry."""
    registry = KeyboardShortcutManager.REGISTRY
    assert registry["lock_to"] == (
        "Ctrl+L",
        "Lock the selected parameter to… (pick a Target)",
    )
    assert registry["unlock_item"] == ("Ctrl+U", "Unlock the selected parameter")
    assert registry["show_types"] == (
        "Ctrl+Shift+Y",
        "Switch between the Parameters and Types tabs",
    )
    assert list(registry)[0] == "jump_filter"
    keys = [entry[0] for entry in registry.values()]
    assert len(keys) == len(set(keys))


def _row_remove_button(gui, path):
    """The row's delete button (the delegate's additional widget with the
    ``Delete this parameter`` tooltip)."""
    widget = gui.view.delegate.parameters[path]
    buttons = [
        button
        for button in widget.findChildren(QtWidgets.QPushButton)
        if button.toolTip() == "Delete this parameter"
    ]
    assert len(buttons) == 1, f"expected one delete button on {path}"
    return buttons[0]


def test_removing_a_target_confirms_and_cancel_keeps_the_server_untouched(
    qtbot, pm, second_client, server_port
):
    """The plan's named test: deleting a Target — through the row's delete
    button or the delete_item shortcut — pops a QMessageBox naming the
    Followers that will lose their Locks (locked and unlocked alike, with
    Cancel as the default button); Cancel leaves the Server untouched and
    no pm-lock-update is emitted, Ok removes the Target and drops the
    Locks, and a parameter without Followers is removed without a
    dialog."""
    second_pm = _second_parameter_manager(second_client)
    _make_live_parameters(pm)

    gui = _make_gui(qtbot, pm, server_port)
    try:
        _wait_until_broadcasts_arrive(qtbot, gui, second_pm)
        second_pm.lock("q01.IF", "q02.IF")
        qtbot.waitUntil(
            lambda: (
                gui.state.locks.get("q01.IF")
                == PMLockBluePrint(target=f"{PM_NAME}.q02.IF", locked=True)
            ),
            timeout=BROADCAST_TIMEOUT,
        )
        # a second Follower whose Lock the second Client unlocked: the
        # dialog names both states
        second_pm.lock("q03.IF", "q02.IF")
        second_pm.unlock("q03.IF")
        qtbot.waitUntil(
            lambda: (
                gui.state.locks.get("q03.IF")
                == PMLockBluePrint(target=f"{PM_NAME}.q02.IF", locked=False)
            ),
            timeout=BROADCAST_TIMEOUT,
        )
        assert gui.removalDialog is None

        def _cancel_dialog():
            dialog = gui.removalDialog
            assert dialog is not None
            # macOS ignores a QMessageBox's window title (it reads back
            # empty there), so the object name and text pin the dialog
            assert dialog.objectName() == "removalDialog"
            assert dialog.text().startswith(
                "Removing q02.IF also removes the Locks of:"
            )
            assert "q01.IF (locked)" in dialog.text()
            assert "q03.IF (unlocked)" in dialog.text()
            assert dialog.standardButtons() & QtWidgets.QMessageBox.StandardButton.Ok
            assert (
                dialog.standardButtons() & QtWidgets.QMessageBox.StandardButton.Cancel
            )
            assert dialog.defaultButton() is dialog.button(
                QtWidgets.QMessageBox.StandardButton.Cancel
            )
            dialog.button(QtWidgets.QMessageBox.StandardButton.Cancel).click()

        # the row's delete button path: the dialog appears, Cancel keeps
        # the Target and its Followers' Locks untouched
        QtCore.QTimer.singleShot(0, _cancel_dialog)
        _row_remove_button(gui, "q02.IF").click()
        qtbot.wait(300)  # a pm-lock-update would have arrived by now
        assert pm.has_param("q02.IF")
        assert pm.get_lock("q01.IF") == PMLockBluePrint(
            target=f"{PM_NAME}.q02.IF", locked=True
        )
        assert gui.state.locks.get("q01.IF") == PMLockBluePrint(
            target=f"{PM_NAME}.q02.IF", locked=True
        )

        # the delete_item shortcut path, with the row current
        source_index = gui.model.indexFromItem(_row_items(gui, "q02.IF")[0])
        gui.view.setCurrentIndex(gui.proxyModel.mapFromSource(source_index))
        QtCore.QTimer.singleShot(0, _cancel_dialog)
        gui._deleteCurrentItem()
        qtbot.wait(300)
        assert pm.has_param("q02.IF")
        assert pm.get_lock("q01.IF") == PMLockBluePrint(
            target=f"{PM_NAME}.q02.IF", locked=True
        )

        # the Ok path: the Target is gone, its Follower's Lock with it
        def _accept_dialog():
            dialog = gui.removalDialog
            assert dialog is not None
            dialog.button(QtWidgets.QMessageBox.StandardButton.Ok).click()

        QtCore.QTimer.singleShot(0, _accept_dialog)
        _row_remove_button(gui, "q02.IF").click()
        qtbot.waitUntil(lambda: not pm.has_param("q02.IF"), timeout=BROADCAST_TIMEOUT)
        qtbot.waitUntil(
            lambda: pm.get_lock("q01.IF") is None, timeout=BROADCAST_TIMEOUT
        )
        qtbot.waitUntil(
            lambda: _lock_item(gui, "q01.IF").text() == "",
            timeout=BROADCAST_TIMEOUT,
        )
        assert "q01.IF" not in gui.state.locks
        # the closed dialog no longer sits on the GUI
        assert gui.removalDialog is None

        # a parameter without Followers is removed with no dialog
        gui.removeParameter("other.x")
        qtbot.waitUntil(lambda: not pm.has_param("other.x"), timeout=BROADCAST_TIMEOUT)
        assert gui.removalDialog is None
    finally:
        gui.model.stopListener()


def test_removing_a_target_falls_back_to_the_client_side_followers(
    qtbot, pm, second_client, server_port, monkeypatch
):
    """When the Server call for ``followers_of`` fails, the confirmation
    falls back to the client-side list computed from the state — locked
    and unlocked alike, the Targets compared through ``relative_path``:
    the dialog still names the Followers, and Cancel leaves the Server
    untouched."""
    second_pm = _second_parameter_manager(second_client)
    _make_live_parameters(pm)

    gui = _make_gui(qtbot, pm, server_port)
    try:
        _wait_until_broadcasts_arrive(qtbot, gui, second_pm)
        second_pm.lock("q01.IF", "q02.IF")
        qtbot.waitUntil(
            lambda: (
                gui.state.locks.get("q01.IF")
                == PMLockBluePrint(target=f"{PM_NAME}.q02.IF", locked=True)
            ),
            timeout=BROADCAST_TIMEOUT,
        )

        def _raise(*args, **kwargs):
            raise RuntimeError("the Server call failed")

        # the instance attribute shadows the Proxy Instrument's proxied
        # method, so removeParameter's Server call fails
        monkeypatch.setattr(gui.instrument, "followers_of", _raise)

        def _cancel_dialog():
            dialog = gui.removalDialog
            assert dialog is not None
            assert dialog.text().startswith(
                "Removing q02.IF also removes the Locks of:"
            )
            assert "q01.IF (locked)" in dialog.text()
            dialog.button(QtWidgets.QMessageBox.StandardButton.Cancel).click()

        # the row's delete button path: the dialog is built from the
        # state, and Cancel keeps the Target and the Lock untouched
        QtCore.QTimer.singleShot(0, _cancel_dialog)
        _row_remove_button(gui, "q02.IF").click()
        qtbot.wait(300)  # a pm-lock-update would have arrived by now
        assert pm.has_param("q02.IF")
        assert pm.get_lock("q01.IF") == PMLockBluePrint(
            target=f"{PM_NAME}.q02.IF", locked=True
        )
        assert gui.state.locks.get("q01.IF") == PMLockBluePrint(
            target=f"{PM_NAME}.q02.IF", locked=True
        )
        assert gui.removalDialog is None
    finally:
        gui.model.stopListener()


def test_the_lock_shortcuts_arm_unlock_and_switch_tabs(
    qtbot, pm, second_client, server_port
):
    """Ctrl+L arms the pick for the tree's current parameter row (and
    does nothing on a submodule row), Ctrl+U unlocks the current locked
    Follower, and Ctrl+Shift+Y switches between the tabs."""
    second_pm = _second_parameter_manager(second_client)
    _make_live_parameters(pm)

    gui = _make_gui(qtbot, pm, server_port)
    try:
        _wait_until_broadcasts_arrive(qtbot, gui, second_pm)
        second_pm.lock("q01.IF", "q02.IF")
        qtbot.waitUntil(
            lambda: (
                gui.state.locks.get("q01.IF")
                == PMLockBluePrint(target=f"{PM_NAME}.q02.IF", locked=True)
            ),
            timeout=BROADCAST_TIMEOUT,
        )

        gui.show()
        qtbot.waitExposed(gui)
        gui.view.expandAll()
        control = QtCore.Qt.KeyboardModifier.ControlModifier
        control_shift = (
            QtCore.Qt.KeyboardModifier.ControlModifier
            | QtCore.Qt.KeyboardModifier.ShiftModifier
        )

        # Ctrl+L with the q01.IF row current arms the pick for it
        source_index = gui.model.indexFromItem(_row_items(gui, "q01.IF")[0])
        gui.view.setCurrentIndex(gui.proxyModel.mapFromSource(source_index))
        gui.view.setFocus()
        qtbot.wait(20)
        qtbot.keyClick(gui.view, QtCore.Qt.Key.Key_L, control)
        assert gui.locksController.armed_follower == "q01.IF"
        assert not gui.armStrip.isHidden()
        gui.locksController.cancel_arm()

        # Ctrl+U on the locked Follower unlocks it on the Server. Hiding
        # the armed strip hands focus to the next row editor, and the
        # navigation filter's FocusIn moves the tree's current row there —
        # re-establish the row the shortcut should act on.
        source_index = gui.model.indexFromItem(_row_items(gui, "q01.IF")[0])
        gui.view.setCurrentIndex(gui.proxyModel.mapFromSource(source_index))
        gui.view.setFocus()
        qtbot.wait(20)
        qtbot.keyClick(gui.view, QtCore.Qt.Key.Key_U, control)
        qtbot.waitUntil(
            lambda: pm.get_lock("q01.IF").locked is False,
            timeout=BROADCAST_TIMEOUT,
        )

        # Ctrl+U on an unlocked Follower does nothing: the Lock stays
        qtbot.keyClick(gui.view, QtCore.Qt.Key.Key_U, control)
        qtbot.wait(300)
        assert pm.get_lock("q01.IF") is not None

        # Ctrl+L on a submodule row arms nothing
        source_index = gui.model.indexFromItem(_row_items(gui, "q01")[0])
        gui.view.setCurrentIndex(gui.proxyModel.mapFromSource(source_index))
        qtbot.keyClick(gui.view, QtCore.Qt.Key.Key_L, control)
        assert gui.locksController.armed_follower is None
        assert gui.armStrip.isHidden()

        # Ctrl+Shift+Y toggles between the tabs
        assert gui.tabs.currentIndex() == 0
        qtbot.keyClick(gui.view, QtCore.Qt.Key.Key_Y, control_shift)
        assert gui.tabs.currentIndex() == 1
        qtbot.keyClick(gui.view, QtCore.Qt.Key.Key_Y, control_shift)
        assert gui.tabs.currentIndex() == 0
    finally:
        gui.model.stopListener()


def test_a_parameter_update_for_an_unknown_row_recomputes_the_tints(
    qtbot, pm, second_client, server_port
):
    """A parameter-update or parameter-call Broadcast for a parameter the
    model does not know adds the row through the base update branch; the
    tints are recomputed for it too (plan task 5.6), so the new row
    carries the claiming Type's tint once the burst of Broadcasts is over
    instead of staying untinted until the next recompute."""
    second_pm = _second_parameter_manager(second_client)
    pm.add_parameter("q01.IF", initial_value=1.0, unit="Hz")
    pm.add_type("qubit")
    pm.add_type_parameter("qubit", "IF", unit="Hz")
    pm.update()  # the GUI's tree is built from the proxy's blueprint

    gui = _make_gui(qtbot, pm, server_port)
    try:
        gui.model.stopListener()

        # created while the listener is stopped: the creation Broadcast is
        # lost, so the model has no q02.IF row; refreshing the GUI's own
        # Proxy (without reloading the model) makes the parameter resolve
        # when the update Broadcast arrives
        second_pm.add_parameter("q02.IF", initial_value=2.0, unit="Hz")
        second_pm.add_parameter("q03.IF", initial_value=3.0, unit="Hz")
        pm.update()
        assert not _row_exists(gui, "q02.IF")
        assert not _row_exists(gui, "q03.IF")

        gui.model.updateParameter(
            ParameterBroadcastBluePrint(
                name=f"{PM_NAME}.q02.IF",
                action=PARAMETER_UPDATE,
                value=2.0,
                unit="Hz",
            )
        )
        qtbot.waitUntil(lambda: _row_exists(gui, "q02.IF"), timeout=BROADCAST_TIMEOUT)
        # the recompute runs once the burst of Broadcasts is over
        qtbot.waitUntil(
            lambda: _row_items(gui, "q02.IF")[3].data(GUTTER_ROLE) == ["qubit"],
            timeout=BROADCAST_TIMEOUT,
        )
        tint = _type_tint(gui, "qubit")
        assert tint is not None
        for item in _row_items(gui, "q02.IF"):
            assert item.data(QtCore.Qt.ItemDataRole.BackgroundRole) in tint
        assert _row_items(gui, "q02.IF")[3].data(GUTTER_ROLE) == ["qubit"]

        # the base branch treats a parameter-call the same way: the row it
        # adds is recomputed too
        gui.model.updateParameter(
            ParameterBroadcastBluePrint(
                name=f"{PM_NAME}.q03.IF",
                action=PARAMETER_CALL,
                value=3.0,
                unit="Hz",
            )
        )
        qtbot.waitUntil(lambda: _row_exists(gui, "q03.IF"), timeout=BROADCAST_TIMEOUT)
        # the recompute runs once the burst of Broadcasts is over
        qtbot.waitUntil(
            lambda: _row_items(gui, "q03.IF")[3].data(GUTTER_ROLE) == ["qubit"],
            timeout=BROADCAST_TIMEOUT,
        )
        for item in _row_items(gui, "q03.IF"):
            assert item.data(QtCore.Qt.ItemDataRole.BackgroundRole) in tint
        assert _row_items(gui, "q03.IF")[3].data(GUTTER_ROLE) == ["qubit"]
    finally:
        gui.model.stopListener()


# ---------------------------------------------------------------------------
# Types tab editing: Remove type, unit and global value editors, the
# orange set buttons, instance deletion, Globals cleanup and the removed
# Type Lock re-target.
# ---------------------------------------------------------------------------


ENTRIES_HEADERS = ["parameter", "unit", "default", "global", "locked to global"]


def _pane_blueprint(name, entries, nested=None, nested_entries=None):
    """A ``PMTypeBluePrint`` for the pane tests: own ``entries`` as
    ``{path: (default, unit, target)}`` (``target`` in the full dotted form
    the Server stores, or ``None``), the ``nested`` map, and the entries the
    Nested Types bring in as ``{path: (unit, defining Type)}``."""
    parameters = {
        path: {"default": default, "unit": unit, "target": target}
        for path, (default, unit, target) in entries.items()
    }
    effective = {
        path: {"unit": unit, "from_type": name}
        for path, (_default, unit, _target) in entries.items()
    }
    for path, (unit, from_type) in (nested_entries or {}).items():
        effective[path] = {"unit": unit, "from_type": from_type}
    return PMTypeBluePrint(
        name=name, parameters=parameters, nested=nested or {}, effective=effective
    )


def _make_pane(qtbot, types, selected=None, parameters=None, global_values=None):
    """Build a standalone Types pane, rebuilt from ``types`` with
    ``selected`` selected, the parameter rows ``parameters`` and the
    global values ``global_values``. Returns the pane and a rebuild
    callable that rebuilds it from the same state."""
    pane = TypesPane(PM_NAME)
    qtbot.addWidget(pane)
    palette = TypePalette()
    palette.sync(types)
    pane.globalValues = dict(global_values or {})
    if selected is not None:
        pane.select_type(selected)

    def rebuild():
        pane.rebuild(types, parameters or {}, palette)

    rebuild()
    return pane, rebuild


def _pane_entry_items(pane, path):
    """The five items of the entries-pane row ``path`` of a standalone
    pane (walked segment by segment), or ``None`` while it does not
    exist."""
    item = pane.entriesModel.invisibleRootItem()
    for segment in path.split("."):
        found = None
        for row in range(item.rowCount()):
            child = item.child(row, 0)
            if child is not None and child.text() == segment:
                found = child
                break
        if found is None:
            return None
        item = found
    parent = item.parent()
    if parent is None:
        return [pane.entriesModel.item(item.row(), column) for column in range(5)]
    return [parent.child(item.row(), column) for column in range(5)]


def _pane_cell_widget(pane, path, column):
    """The widget the entries view hosts in ``column`` of the row
    ``path``, or ``None``."""
    items = _pane_entry_items(pane, path)
    assert items is not None, f"no entries row {path!r}"
    return pane.entriesView.indexWidget(pane.entriesModel.indexFromItem(items[column]))


def _is_pending(button):
    """Whether a set button shows an uncommitted edit (orange)."""
    return "orange" in button.styleSheet()


def _global_widgets(pane, target):
    """The (editor, set button) pair of the global value of ``target``."""
    assert target in pane.globalEditors, f"no global editor for {target!r}"
    return pane.globalEditors[target]


def _server_value(pm, path):
    """The current value of the parameter at ``path``, read through the
    Proxy after refreshing it."""
    pm.update()
    return nestedAttributeFromString(pm, path)()


def _server_unit(pm, path):
    """The current unit of the parameter at ``path`` as the refreshed
    Proxy reports it."""
    pm.update()
    return nestedAttributeFromString(pm, path).unit


def _instance_buttons(gui, name):
    """The (Show, delete) buttons of the instances-pane row ``name``."""
    items = _instance_row_items(gui, name)
    assert items is not None, f"no instance row {name!r}"
    cell = gui.typesPane.instancesView.indexWidget(
        gui.typesPane.instancesModel.indexFromItem(items[3])
    )
    assert cell is not None, f"the instance row {name!r} hosts no buttons"
    buttons = cell.findChildren(QtWidgets.QPushButton)
    show = [button for button in buttons if button.text() == "Show"]
    delete = [button for button in buttons if button.text() != "Show"]
    assert len(show) == 1 and len(delete) == 1, buttons
    return show[0], delete[0]


def _answer_dialogs(monkeypatch, answer, before=None):
    """Answer every ``QMessageBox.question`` with ``answer``, running
    ``before`` first (to change the Server while the dialog is open)."""

    def question(*args, **kwargs):
        if before is not None:
            before()
        return answer

    monkeypatch.setattr(QtWidgets.QMessageBox, "question", staticmethod(question))


def test_the_remove_type_button_shows_only_while_a_type_is_selected(qtbot):
    """With no Type there is nothing to remove and the Remove type button
    is hidden; once a Type is selected it shows next to Add, and pressing
    it asks to remove the selected Type."""
    pane, _rebuild = _make_pane(qtbot, {})
    assert pane.selectedType is None
    assert pane.removeTypeButton.isHidden()

    types = {
        "qubit": _pane_blueprint("qubit", {"IF": (1.0, "Hz", None)}),
        "readout": _pane_blueprint("readout", {"bw": (2.0, "Hz", None)}),
    }
    pane, _rebuild = _make_pane(qtbot, types, selected="readout")
    assert pane.selectedType == "readout"
    assert not pane.removeTypeButton.isHidden()

    with qtbot.waitSignal(pane.removeTypeRequested, timeout=1000) as blocker:
        pane.removeTypeButton.click()
    assert blocker.args == ["readout"]


def test_the_entries_pane_columns_put_the_global_value_before_its_lock(qtbot):
    """The entries pane reads parameter, unit, default, global and locked
    to global, left to right; a submodule row names its Nested Type in the
    last column."""
    readout = _pane_blueprint("readout", {"bw": (2.0, "Hz", None)})
    qubit = _pane_blueprint(
        "qubit",
        {"IF": (1.0, "Hz", None)},
        nested={"readout": "readout"},
        nested_entries={"readout.bw": ("Hz", "readout")},
    )
    pane, _rebuild = _make_pane(
        qtbot, {"readout": readout, "qubit": qubit}, selected="qubit"
    )

    headers = [
        pane.entriesModel.headerData(column, QtCore.Qt.Orientation.Horizontal)
        for column in range(pane.entriesModel.columnCount())
    ]
    assert headers == ENTRIES_HEADERS
    assert _pane_entry_items(pane, "readout")[4].text() == "type: readout"


def test_an_own_entry_unit_is_editable_and_return_requests_the_change(qtbot):
    """An own entry's unit cell is an editor holding the unit; Return asks
    to set the typed unit. An entry from a Nested Type keeps a read-only
    unit — its unit is edited on the Type that defines it."""
    readout = _pane_blueprint("readout", {"bw": (2.0, "Hz", None)})
    qubit = _pane_blueprint(
        "qubit",
        {"IF": (1.0, "Hz", None)},
        nested={"readout": "readout"},
        nested_entries={"readout.bw": ("Hz", "readout")},
    )
    pane, _rebuild = _make_pane(
        qtbot, {"readout": readout, "qubit": qubit}, selected="qubit"
    )

    unit_editor = _pane_cell_widget(pane, "IF", 1)
    assert isinstance(unit_editor, QtWidgets.QLineEdit)
    assert unit_editor.text() == "Hz"
    unit_editor.selectAll()
    qtbot.keyClicks(unit_editor, "MHz")
    with qtbot.waitSignal(pane.setUnitRequested, timeout=1000) as blocker:
        qtbot.keyClick(unit_editor, QtCore.Qt.Key.Key_Return)
    assert blocker.args == ["qubit", "IF", "MHz"]

    assert not isinstance(_pane_cell_widget(pane, "readout.bw", 1), QtWidgets.QLineEdit)
    assert _pane_entry_items(pane, "readout.bw")[1].text() == "Hz"


def test_every_own_entry_carries_a_global_value_editor(qtbot):
    """Every own entry shows its global value — the entry's Globals
    parameter while unlocked, the Type Lock's Target while locked — in an
    editor with a set button, whether or not it is locked; a value of
    ``None`` shows an empty editor. Entries from a Nested Type carry no
    global editor in the nesting Type."""
    readout = _pane_blueprint("readout", {"bw": (2.0, "Hz", None)})
    qubit = _pane_blueprint(
        "qubit",
        {
            "IF": (1.0, "Hz", None),
            "gain": (0.5, "", f"{PM_NAME}._globals.qubit.gain"),
            "drive": (3.0, "V", f"{PM_NAME}.tshared"),
            "spare": (None, "", None),
        },
        nested={"readout": "readout"},
        nested_entries={"readout.bw": ("Hz", "readout")},
    )
    values = {
        "_globals.qubit.IF": 5.0,
        "_globals.qubit.gain": 0.25,
        "tshared": 7,
        "_globals.qubit.spare": None,
    }
    pane, _rebuild = _make_pane(
        qtbot,
        {"readout": readout, "qubit": qubit},
        selected="qubit",
        global_values=values,
    )

    assert set(pane.globalEditors) == set(values)
    for target, value in values.items():
        editor, set_button = _global_widgets(pane, target)
        assert isinstance(editor, QtWidgets.QLineEdit)
        assert isinstance(set_button, SetButton)
        assert editor.text() == ("" if value is None else str(value))
        assert not _is_pending(set_button)
    # the editors sit in the global column of their rows
    for path, target in (
        ("IF", "_globals.qubit.IF"),
        ("gain", "_globals.qubit.gain"),
        ("drive", "tshared"),
        ("spare", "_globals.qubit.spare"),
    ):
        cell = _pane_cell_widget(pane, path, 3)
        assert cell is not None
        assert _global_widgets(pane, target)[0] in cell.findChildren(
            QtWidgets.QLineEdit
        )
    assert _pane_cell_widget(pane, "readout.bw", 3) is None


def test_a_global_value_edit_turns_its_set_button_orange_until_committed(qtbot):
    """Like a parameter row: typing in a global editor turns its set
    button orange; the edit survives a rebuild of the pane and an incoming
    value for the same Target; Return and the set button both ask to set
    the typed text; a committed value shows the value with a plain button
    again."""
    qubit = _pane_blueprint("qubit", {"IF": (1.0, "Hz", None)})
    target = "_globals.qubit.IF"
    pane, rebuild = _make_pane(
        qtbot, {"qubit": qubit}, selected="qubit", global_values={target: 5.0}
    )

    editor, set_button = _global_widgets(pane, target)
    assert not _is_pending(set_button)
    editor.selectAll()
    qtbot.keyClicks(editor, "6.5")
    assert editor.text() == "6.5"
    assert _is_pending(set_button)

    # a rebuild keeps the uncommitted edit and its orange button
    rebuild()
    editor, set_button = _global_widgets(pane, target)
    assert editor.text() == "6.5"
    assert _is_pending(set_button)

    # an incoming value does not overwrite the uncommitted edit
    pane.show_global_value(target, 8.0)
    editor, set_button = _global_widgets(pane, target)
    assert editor.text() == "6.5"
    assert _is_pending(set_button)

    with qtbot.waitSignal(pane.setGlobalRequested, timeout=1000) as blocker:
        qtbot.keyClick(editor, QtCore.Qt.Key.Key_Return)
    assert blocker.args == [target, "6.5"]
    with qtbot.waitSignal(pane.setGlobalRequested, timeout=1000) as blocker:
        set_button.click()
    assert blocker.args == [target, "6.5"]

    # the value set from the edit is committed: the button turns plain and
    # later rebuilds and incoming values show the Server's value again
    pane.show_global_value(target, 6.5, committed=True)
    editor, set_button = _global_widgets(pane, target)
    assert editor.text() == "6.5"
    assert not _is_pending(set_button)
    pane.show_global_value(target, 9.0)
    rebuild()
    editor, set_button = _global_widgets(pane, target)
    assert editor.text() == "9.0"
    assert not _is_pending(set_button)


def test_a_default_edit_turns_its_set_button_orange_until_committed(qtbot):
    """The default editor behaves like the global one: typing turns its
    set button orange, the edit survives a rebuild, Return and the set
    button ask to set the typed text, and once committed the next rebuild
    shows the stored default with a plain button."""
    qubit = _pane_blueprint("qubit", {"IF": (1.0, "Hz", None)})
    pane, rebuild = _make_pane(qtbot, {"qubit": qubit}, selected="qubit")

    widgets = pane.entryWidgets["IF"]
    assert widgets["editor"].text() == "1.0"
    assert isinstance(widgets["set"], SetButton)
    assert not _is_pending(widgets["set"])

    widgets["editor"].selectAll()
    qtbot.keyClicks(widgets["editor"], "2.5")
    assert _is_pending(widgets["set"])

    rebuild()
    widgets = pane.entryWidgets["IF"]
    assert widgets["editor"].text() == "2.5"
    assert _is_pending(widgets["set"])

    with qtbot.waitSignal(pane.setDefaultRequested, timeout=1000) as blocker:
        qtbot.keyClick(widgets["editor"], QtCore.Qt.Key.Key_Return)
    assert blocker.args == ["qubit", "IF", "2.5"]
    with qtbot.waitSignal(pane.setDefaultRequested, timeout=1000) as blocker:
        widgets["set"].click()
    assert blocker.args == ["qubit", "IF", "2.5"]

    pane.default_committed("qubit", "IF")
    rebuild()
    widgets = pane.entryWidgets["IF"]
    assert widgets["editor"].text() == "1.0"
    assert not _is_pending(widgets["set"])


def test_an_instance_row_carries_a_delete_button_next_to_show(qtbot):
    """Every instance row hosts Show and a delete button; the delete
    button asks to delete that Instance."""
    qubit = _pane_blueprint("qubit", {"IF": (1.0, "Hz", None)})
    pane, _rebuild = _make_pane(
        qtbot,
        {"qubit": qubit},
        selected="qubit",
        parameters={"q01.IF": "Hz", "q02.IF": "Hz"},
    )

    model = pane.instancesModel
    for name in ("q01", "q02"):
        matches = model.findItems(name, QtCore.Qt.MatchFlag.MatchExactly, 0)
        assert matches, f"no instance row {name!r}"
        cell = pane.instancesView.indexWidget(model.index(matches[0].row(), 3))
        buttons = cell.findChildren(QtWidgets.QPushButton)
        assert [button.text() for button in buttons].count("Show") == 1
        delete = [button for button in buttons if button.text() != "Show"]
        assert len(delete) == 1
        with qtbot.waitSignal(pane.removeInstanceRequested, timeout=1000) as blocker:
            delete[0].click()
        assert blocker.args == [name]


def test_a_type_lock_has_no_re_target_button(qtbot):
    """The Type Lock re-target is gone: a locked entry's "locked to
    global" cell holds the lock toggle and the Target's path, and no other
    button; the pane offers no re-target request and the arm ranking takes
    no entry path."""
    qubit = _pane_blueprint(
        "qubit", {"IF": (1.0, "Hz", f"{PM_NAME}._globals.qubit.IF")}
    )
    pane, _rebuild = _make_pane(
        qtbot,
        {"qubit": qubit},
        selected="qubit",
        global_values={"_globals.qubit.IF": 1.0},
    )

    widgets = pane.entryWidgets["IF"]
    assert widgets.get("retarget") is None
    lock_cell = _pane_cell_widget(pane, "IF", 4)
    assert lock_cell.findChildren(QtWidgets.QPushButton) == [widgets["toggle"]]
    labels = [label.text() for label in lock_cell.findChildren(QtWidgets.QLabel)]
    assert "_globals.qubit.IF" in labels
    assert not hasattr(pane, "retargetTypeLockRequested")

    claims = {"q01.IF": Claim(type="qubit", instance="q01", stack=["qubit"])}
    with pytest.raises(TypeError):
        rank_lock_targets("", ["q01.IF"], claims, arm_rel="IF")


def test_the_remove_type_button_removes_the_type_and_its_globals(
    qtbot, pm, second_client, server_port
):
    """Remove type removes the selected Type and its Globals parameters;
    the Instance keeps its parameters, the Type leaves the list and the
    note stays empty. Another Type whose name starts the same keeps its
    Globals parameters."""
    second_pm = _second_parameter_manager(second_client)
    gui = _make_gui(qtbot, pm, server_port)
    try:
        _wait_until_broadcasts_arrive(qtbot, gui, second_pm)
        second_pm.add_type("qubit2")
        second_pm.add_type_parameter("qubit2", "IF", default=9.0, unit="Hz")
        _create_type_with_instance(qtbot, gui, pm)
        qtbot.waitUntil(
            lambda: (
                pm.has_param("_globals.qubit.IF") and pm.has_param("_globals.qubit2.IF")
            ),
            timeout=BROADCAST_TIMEOUT,
        )

        assert gui.typesPane.selectedType == "qubit"
        gui.typesPane.removeTypeButton.click()
        qtbot.waitUntil(
            lambda: "qubit" not in pm.list_types(), timeout=BROADCAST_TIMEOUT
        )
        qtbot.waitUntil(
            lambda: not pm.has_param("_globals.qubit.IF"), timeout=BROADCAST_TIMEOUT
        )
        qtbot.waitUntil(
            lambda: _type_list_row(gui, "qubit") is None, timeout=BROADCAST_TIMEOUT
        )

        assert pm.has_param("q10.IF")
        assert pm.has_param("_globals.qubit2.IF")
        assert "qubit2" in pm.list_types()
        assert gui.typesPane.typeNote.text() == ""
    finally:
        gui.model.stopListener()


def test_removing_a_type_unlocks_the_instances_locked_to_its_globals(
    qtbot, pm, second_client, server_port
):
    """An Instance parameter locked to a Globals parameter of the removed
    Type is unlocked before that parameter goes: it keeps its parameter
    and answers with its own value again."""
    second_pm = _second_parameter_manager(second_client)
    gui = _make_gui(qtbot, pm, server_port)
    try:
        _wait_until_broadcasts_arrive(qtbot, gui, second_pm)
        _create_type_with_instance(qtbot, gui, pm)
        globals_target = f"{PM_NAME}._globals.qubit.IF"

        gui.typesPane.entryWidgets["IF"]["toggle"].click()
        qtbot.waitUntil(
            lambda: (
                pm.get_lock("q10.IF")
                == PMLockBluePrint(target=globals_target, locked=True)
            ),
            timeout=BROADCAST_TIMEOUT,
        )
        second_pm.update()
        nestedAttributeFromString(second_pm, "_globals.qubit.IF")(42.0)
        assert _server_value(pm, "q10.IF") == 42.0

        gui.typesPane.removeTypeButton.click()
        qtbot.waitUntil(
            lambda: not pm.has_param("_globals.qubit.IF"), timeout=BROADCAST_TIMEOUT
        )
        assert pm.get_lock("q10.IF") is None
        assert pm.list_locks() == {}
        assert pm.has_param("q10.IF")
        # its own value, kept underneath while it was locked
        assert _server_value(pm, "q10.IF") == 1.0
    finally:
        gui.model.stopListener()


def test_a_refused_type_removal_names_the_reason_and_removes_nothing(
    qtbot, pm, second_client, server_port
):
    """A Type nested in another cannot be removed: the Server's reason
    shows in red on the New type strip's note, and the Type and its
    Globals parameters stay."""
    second_pm = _second_parameter_manager(second_client)
    second_pm.add_type("readout")
    second_pm.add_type_parameter("readout", "bw", default=2.0, unit="Hz")
    second_pm.add_type("qubit")
    second_pm.add_nested_type("qubit", "readout", "readout")
    gui = _make_gui(qtbot, pm, server_port)
    try:
        _wait_until_broadcasts_arrive(qtbot, gui, second_pm)
        gui.tabs.setCurrentIndex(1)
        gui.typesPane.select_type("readout")
        gui.typesController.refresh_types_pane()
        qtbot.waitUntil(
            lambda: gui.typesPane.selectedType == "readout", timeout=BROADCAST_TIMEOUT
        )
        qtbot.waitUntil(
            lambda: pm.has_param("_globals.readout.bw"), timeout=BROADCAST_TIMEOUT
        )

        gui.typesPane.removeTypeButton.click()
        qtbot.waitUntil(
            lambda: gui.typesPane.typeNote.text() != "", timeout=BROADCAST_TIMEOUT
        )
        assert "red" in gui.typesPane.typeNote.styleSheet()
        assert "readout" in pm.list_types()
        assert pm.has_param("_globals.readout.bw")
    finally:
        gui.model.stopListener()


def test_removing_an_entry_removes_its_global_and_unlocks_the_instances(
    qtbot, pm, second_client, server_port
):
    """An own entry's Remove button removes the entry and its Globals
    parameter; the Instance parameter locked to it is unlocked and stays,
    and the other entries keep their Globals parameters."""
    second_pm = _second_parameter_manager(second_client)
    gui = _make_gui(qtbot, pm, server_port)
    try:
        _wait_until_broadcasts_arrive(qtbot, gui, second_pm)
        _create_type_with_instance(qtbot, gui, pm)
        gui.typesPane.entryNameEdit.setText("gain")
        gui.typesPane.entryDefaultEdit.setText("0.5")
        gui.typesPane.entryUnitEdit.setText("")
        gui.typesPane.addEntryButton.click()
        qtbot.waitUntil(
            lambda: pm.has_param("_globals.qubit.gain"), timeout=BROADCAST_TIMEOUT
        )
        qtbot.waitUntil(
            lambda: gui.typesPane.entryWidgets.get("IF", {}).get("toggle") is not None,
            timeout=BROADCAST_TIMEOUT,
        )
        gui.typesPane.entryWidgets["IF"]["toggle"].click()
        qtbot.waitUntil(
            lambda: pm.get_lock("q10.IF") is not None, timeout=BROADCAST_TIMEOUT
        )
        qtbot.waitUntil(
            lambda: gui.typesPane.entryWidgets.get("IF", {}).get("remove") is not None,
            timeout=BROADCAST_TIMEOUT,
        )

        gui.typesPane.entryWidgets["IF"]["remove"].click()
        qtbot.waitUntil(
            lambda: "IF" not in pm.get_type("qubit").parameters,
            timeout=BROADCAST_TIMEOUT,
        )
        qtbot.waitUntil(
            lambda: not pm.has_param("_globals.qubit.IF"), timeout=BROADCAST_TIMEOUT
        )
        assert pm.get_lock("q10.IF") is None
        assert pm.has_param("q10.IF")
        assert _server_value(pm, "q10.IF") == 1.0
        assert pm.has_param("_globals.qubit.gain")
        assert gui.typesPane.entriesNote.text() == ""
    finally:
        gui.model.stopListener()


def test_a_unit_edit_keeps_the_instances_recognised(
    qtbot, pm, second_client, server_port
):
    """Return in an own entry's unit editor sets the unit on the Type, on
    every Instance and on the entry's Globals parameter; the GUI shows the
    new unit and still counts the Instance as one of the Type's."""
    second_pm = _second_parameter_manager(second_client)
    gui = _make_gui(qtbot, pm, server_port)
    try:
        _wait_until_broadcasts_arrive(qtbot, gui, second_pm)
        _create_type_with_instance(qtbot, gui, pm)
        qtbot.waitUntil(
            lambda: pm.has_param("_globals.qubit.IF"), timeout=BROADCAST_TIMEOUT
        )
        items = _entry_row_items(gui, "IF")
        unit_editor = gui.typesPane.entriesView.indexWidget(
            gui.typesPane.entriesModel.indexFromItem(items[1])
        )
        assert isinstance(unit_editor, QtWidgets.QLineEdit)

        unit_editor.selectAll()
        qtbot.keyClicks(unit_editor, "MHz")
        qtbot.keyClick(unit_editor, QtCore.Qt.Key.Key_Return)
        qtbot.waitUntil(
            lambda: pm.get_type("qubit").parameters["IF"]["unit"] == "MHz",
            timeout=BROADCAST_TIMEOUT,
        )
        assert _server_unit(pm, "q10.IF") == "MHz"
        assert _server_unit(pm, "_globals.qubit.IF") == "MHz"
        assert pm.instances_of("qubit") == ["q10"]

        qtbot.waitUntil(
            lambda: _row_items(gui, "q10.IF")[1].text() == "MHz",
            timeout=BROADCAST_TIMEOUT,
        )
        qtbot.waitUntil(
            lambda: gui.state.types["qubit"].parameters["IF"]["unit"] == "MHz",
            timeout=BROADCAST_TIMEOUT,
        )
        assert instances_of_type(
            "qubit", gui.state.types, gui.model.parameter_units()
        ) == ["q10"]
        assert _instance_row_items(gui, "q10") is not None
        assert _row_items(gui, "q10.IF")[3].data(GUTTER_ROLE) == ["qubit"]
    finally:
        gui.model.stopListener()


def test_the_instance_delete_button_asks_before_deleting(
    qtbot, pm, second_client, server_port, monkeypatch
):
    """The delete button asks first; answering No leaves the Instance as
    it is."""
    second_pm = _second_parameter_manager(second_client)
    gui = _make_gui(qtbot, pm, server_port)
    try:
        _wait_until_broadcasts_arrive(qtbot, gui, second_pm)
        _create_type_with_instance(qtbot, gui, pm)
        asked = []
        _answer_dialogs(
            monkeypatch,
            QtWidgets.QMessageBox.StandardButton.No,
            before=lambda: asked.append(True),
        )

        _show, delete = _instance_buttons(gui, "q10")
        delete.click()
        qtbot.wait(200)
        assert asked == [True]
        assert pm.has_param("q10.IF")
        assert pm.instances_of("qubit") == ["q10"]
        assert _instance_row_items(gui, "q10") is not None
    finally:
        gui.model.stopListener()


def test_the_instance_delete_button_removes_the_whole_instance(
    qtbot, pm, second_client, server_port, monkeypatch
):
    """Answering Yes removes every parameter under the Instance and the
    emptied groups; other parameters stay, the instance row goes and the
    note stays empty. The proxy is refreshed once for the whole deletion,
    not once per parameter."""
    second_pm = _second_parameter_manager(second_client)
    gui = _make_gui(qtbot, pm, server_port)
    try:
        _wait_until_broadcasts_arrive(qtbot, gui, second_pm)
        _create_type_with_instance(qtbot, gui, pm)
        for path in ("q10.extra.a", "q10.extra.b", "q10.extra.deep.c", "other.x"):
            second_pm.add_parameter(path, initial_value=0.0, unit="")
        qtbot.waitUntil(lambda: _row_exists(gui, "other.x"), timeout=BROADCAST_TIMEOUT)
        qtbot.waitUntil(
            lambda: _row_exists(gui, "q10.extra.deep.c"), timeout=BROADCAST_TIMEOUT
        )
        _answer_dialogs(monkeypatch, QtWidgets.QMessageBox.StandardButton.Yes)

        updates = []
        original_update = pm.update

        def counting_update(*args, **kwargs):
            updates.append(True)
            return original_update(*args, **kwargs)

        monkeypatch.setattr(pm, "update", counting_update)
        _show, delete = _instance_buttons(gui, "q10")
        delete.click()
        monkeypatch.setattr(pm, "update", original_update)

        assert not any(path.startswith("q10.") for path in pm.list())
        assert pm.has_param("other.x")
        assert pm.instances_of("qubit") == []
        assert len(updates) == 1
        qtbot.waitUntil(
            lambda: _instance_row_items(gui, "q10") is None, timeout=BROADCAST_TIMEOUT
        )
        qtbot.waitUntil(lambda: not _row_exists(gui, "q10"), timeout=BROADCAST_TIMEOUT)
        assert gui.typesPane.instancesNote.text() == ""
    finally:
        gui.model.stopListener()


def test_a_refused_instance_deletion_shows_the_error(
    qtbot, pm, second_client, server_port, monkeypatch
):
    """When the Server refuses part of the deletion — here a parameter a
    second Client removed while the dialog was open — the error shows in
    red on the instances pane's note."""
    second_pm = _second_parameter_manager(second_client)
    gui = _make_gui(qtbot, pm, server_port)
    try:
        _wait_until_broadcasts_arrive(qtbot, gui, second_pm)
        _create_type_with_instance(qtbot, gui, pm)
        _answer_dialogs(
            monkeypatch,
            QtWidgets.QMessageBox.StandardButton.Yes,
            before=lambda: second_pm.remove_parameter("q10.IF"),
        )

        _show, delete = _instance_buttons(gui, "q10")
        delete.click()
        qtbot.waitUntil(
            lambda: gui.typesPane.instancesNote.text() != "", timeout=BROADCAST_TIMEOUT
        )
        assert "red" in gui.typesPane.instancesNote.styleSheet()
    finally:
        gui.model.stopListener()


def test_the_gui_creates_the_globals_parameter_of_every_entry(
    qtbot, pm, second_client, server_port
):
    """Every Type entry gets its Globals parameter
    ``_globals.<type>.<path>`` with the entry's default and unit — the
    entries that existed before the GUI opened, and the ones added through
    it — so every entry has a global value to edit. A Globals parameter
    never counts as an Instance."""
    second_pm = _second_parameter_manager(second_client)
    second_pm.add_type("readout")
    second_pm.add_type_parameter("readout", "bw", default=2.0, unit="Hz")
    second_pm.add_type_parameter("readout", "sub.gain", default=None, unit="dB")
    assert not pm.has_param("_globals.readout.bw")
    gui = _make_gui(qtbot, pm, server_port)
    try:
        _wait_until_broadcasts_arrive(qtbot, gui, second_pm)
        qtbot.waitUntil(
            lambda: (
                pm.has_param("_globals.readout.bw")
                and pm.has_param("_globals.readout.sub.gain")
            ),
            timeout=BROADCAST_TIMEOUT,
        )
        assert _server_value(pm, "_globals.readout.bw") == 2.0
        assert _server_unit(pm, "_globals.readout.bw") == "Hz"
        assert _server_value(pm, "_globals.readout.sub.gain") is None
        assert _server_unit(pm, "_globals.readout.sub.gain") == "dB"

        _create_type_with_instance(qtbot, gui, pm)
        qtbot.waitUntil(
            lambda: pm.has_param("_globals.qubit.IF"), timeout=BROADCAST_TIMEOUT
        )
        assert _server_value(pm, "_globals.qubit.IF") == 1.0
        assert _server_unit(pm, "_globals.qubit.IF") == "Hz"
        assert pm.instances_of("readout") == []
        assert pm.instances_of("qubit") == ["q10"]
        qtbot.waitUntil(
            lambda: "_globals.qubit.IF" in gui.typesPane.globalEditors,
            timeout=BROADCAST_TIMEOUT,
        )
        editor, _set_button = _global_widgets(gui.typesPane, "_globals.qubit.IF")
        assert editor.text() == "1.0"
    finally:
        gui.model.stopListener()


def test_the_global_editor_sets_the_value_the_locked_instances_follow(
    qtbot, pm, second_client, server_port
):
    """Setting the global value works locked or not: Return sets the
    entry's Globals parameter and turns the button plain again; once the
    entry is locked the Instances follow it, and the set button sets it as
    well; a value a second Client sets shows in the editor."""
    second_pm = _second_parameter_manager(second_client)
    gui = _make_gui(qtbot, pm, server_port)
    try:
        _wait_until_broadcasts_arrive(qtbot, gui, second_pm)
        _create_type_with_instance(qtbot, gui, pm)
        target = "_globals.qubit.IF"
        qtbot.waitUntil(
            lambda: target in gui.typesPane.globalEditors, timeout=BROADCAST_TIMEOUT
        )

        # unlocked: the Globals parameter is set, the Instance keeps its own
        editor, set_button = _global_widgets(gui.typesPane, target)
        editor.selectAll()
        qtbot.keyClicks(editor, "3.5")
        assert _is_pending(set_button)
        qtbot.keyClick(editor, QtCore.Qt.Key.Key_Return)
        qtbot.waitUntil(
            lambda: _server_value(pm, target) == 3.5, timeout=BROADCAST_TIMEOUT
        )
        qtbot.waitUntil(
            lambda: not _is_pending(_global_widgets(gui.typesPane, target)[1]),
            timeout=BROADCAST_TIMEOUT,
        )
        assert _server_value(pm, "q10.IF") == 1.0
        assert gui.typesPane.entriesNote.text() == ""

        # locked: the Instance follows the global value
        gui.typesPane.entryWidgets["IF"]["toggle"].click()
        qtbot.waitUntil(
            lambda: pm.get_lock("q10.IF") is not None, timeout=BROADCAST_TIMEOUT
        )
        assert _server_value(pm, "q10.IF") == 3.5
        qtbot.waitUntil(
            lambda: target in gui.typesPane.globalEditors, timeout=BROADCAST_TIMEOUT
        )
        editor, set_button = _global_widgets(gui.typesPane, target)
        editor.selectAll()
        qtbot.keyClicks(editor, "4.5")
        set_button.click()
        qtbot.waitUntil(
            lambda: _server_value(pm, "q10.IF") == 4.5, timeout=BROADCAST_TIMEOUT
        )
        qtbot.waitUntil(
            lambda: not _is_pending(_global_widgets(gui.typesPane, target)[1]),
            timeout=BROADCAST_TIMEOUT,
        )

        # a value set from outside shows in the editor
        second_pm.update()
        nestedAttributeFromString(second_pm, target)(5.5)
        qtbot.waitUntil(
            lambda: _global_widgets(gui.typesPane, target)[0].text() == "5.5",
            timeout=BROADCAST_TIMEOUT,
        )
    finally:
        gui.model.stopListener()


def test_an_uncommitted_global_edit_is_not_overwritten_from_outside(
    qtbot, pm, second_client, server_port
):
    """While a global edit is uncommitted, a value a second Client sets
    does not replace the typed text; committing then sets the typed
    value."""
    second_pm = _second_parameter_manager(second_client)
    gui = _make_gui(qtbot, pm, server_port)
    try:
        _wait_until_broadcasts_arrive(qtbot, gui, second_pm)
        _create_type_with_instance(qtbot, gui, pm)
        target = "_globals.qubit.IF"
        qtbot.waitUntil(
            lambda: target in gui.typesPane.globalEditors, timeout=BROADCAST_TIMEOUT
        )
        editor, set_button = _global_widgets(gui.typesPane, target)
        editor.selectAll()
        qtbot.keyClicks(editor, "8.0")

        second_pm.update()
        nestedAttributeFromString(second_pm, target)(9.0)
        qtbot.wait(500)
        editor, set_button = _global_widgets(gui.typesPane, target)
        assert editor.text() == "8.0"
        assert _is_pending(set_button)

        qtbot.keyClick(editor, QtCore.Qt.Key.Key_Return)
        qtbot.waitUntil(
            lambda: _server_value(pm, target) == 8.0, timeout=BROADCAST_TIMEOUT
        )
    finally:
        gui.model.stopListener()


def test_a_refused_global_value_shows_the_error(qtbot, pm, second_client, server_port):
    """A global value the Server cannot set — a Target that does not
    exist — shows the error in red on the entries pane's note."""
    second_pm = _second_parameter_manager(second_client)
    gui = _make_gui(qtbot, pm, server_port)
    try:
        _wait_until_broadcasts_arrive(qtbot, gui, second_pm)
        _create_type_with_instance(qtbot, gui, pm)

        gui.typesPane.setGlobalRequested.emit("no_such.parameter", "1.0")
        qtbot.waitUntil(
            lambda: gui.typesPane.entriesNote.text() != "", timeout=BROADCAST_TIMEOUT
        )
        assert "red" in gui.typesPane.entriesNote.styleSheet()
    finally:
        gui.model.stopListener()


def test_the_default_editor_sets_the_entry_default(
    qtbot, pm, second_client, server_port
):
    """Return and the set button set an own entry's default on the Server,
    and the button turns plain once the default is set."""
    second_pm = _second_parameter_manager(second_client)
    gui = _make_gui(qtbot, pm, server_port)
    try:
        _wait_until_broadcasts_arrive(qtbot, gui, second_pm)
        _create_type_with_instance(qtbot, gui, pm)

        editor = gui.typesPane.entryWidgets["IF"]["editor"]
        editor.selectAll()
        qtbot.keyClicks(editor, "2.5")
        assert _is_pending(gui.typesPane.entryWidgets["IF"]["set"])
        qtbot.keyClick(editor, QtCore.Qt.Key.Key_Return)
        qtbot.waitUntil(
            lambda: pm.get_type("qubit").parameters["IF"]["default"] == 2.5,
            timeout=BROADCAST_TIMEOUT,
        )
        qtbot.waitUntil(
            lambda: (
                gui.typesPane.entryWidgets["IF"]["editor"].text() == "2.5"
                and not _is_pending(gui.typesPane.entryWidgets["IF"]["set"])
            ),
            timeout=BROADCAST_TIMEOUT,
        )

        editor = gui.typesPane.entryWidgets["IF"]["editor"]
        editor.selectAll()
        qtbot.keyClicks(editor, "3.5")
        gui.typesPane.entryWidgets["IF"]["set"].click()
        qtbot.waitUntil(
            lambda: pm.get_type("qubit").parameters["IF"]["default"] == 3.5,
            timeout=BROADCAST_TIMEOUT,
        )
        qtbot.waitUntil(
            lambda: not _is_pending(gui.typesPane.entryWidgets["IF"]["set"]),
            timeout=BROADCAST_TIMEOUT,
        )
        # a default only seeds new parameters: the Instance keeps its value
        assert _server_value(pm, "q10.IF") == 1.0
    finally:
        gui.model.stopListener()


def test_the_live_type_lock_has_no_re_target(qtbot, pm, second_client, server_port):
    """With the Type Lock re-target gone, a locked entry offers only the
    lock toggle, and the GUI has no Type Lock arm to pick a Target for."""
    second_pm = _second_parameter_manager(second_client)
    gui = _make_gui(qtbot, pm, server_port)
    try:
        _wait_until_broadcasts_arrive(qtbot, gui, second_pm)
        _create_type_with_instance(qtbot, gui, pm)
        gui.typesPane.entryWidgets["IF"]["toggle"].click()
        qtbot.waitUntil(
            lambda: (
                gui.state.types["qubit"].parameters["IF"]["target"]
                == f"{PM_NAME}._globals.qubit.IF"
            ),
            timeout=BROADCAST_TIMEOUT,
        )
        qtbot.waitUntil(
            lambda: gui.typesPane.entryWidgets.get("IF", {}).get("toggle") is not None,
            timeout=BROADCAST_TIMEOUT,
        )
        assert gui.typesPane.entryWidgets["IF"].get("retarget") is None
        assert not hasattr(gui.locksController, "arm_type_lock")
        assert not hasattr(gui.locksController, "armed_type_lock")
    finally:
        gui.model.stopListener()


def test_a_burst_of_creations_recomputes_the_tints_once(
    qtbot, pm, second_client, server_port
):
    """A burst of parameter-creation Broadcasts — an Instance created —
    emits ``structureChanged`` once, after the burst, instead of once per
    parameter; the new rows carry the claiming Type's gutter band."""
    second_pm = _second_parameter_manager(second_client)
    second_pm.add_type("qubit")
    for name in ("a", "b", "c", "d", "e"):
        second_pm.add_type_parameter("qubit", name, default=0.0, unit="Hz")
    gui = _make_gui(qtbot, pm, server_port)
    try:
        _wait_until_broadcasts_arrive(qtbot, gui, second_pm)
        gui.model.stopListener()
        second_pm.add_instance("qubit", "q20")
        pm.update()
        emitted = []
        gui.model.structureChanged.connect(lambda: emitted.append(True))

        for name in ("a", "b", "c", "d", "e"):
            gui.model.updateParameter(
                ParameterBroadcastBluePrint(
                    name=f"{PM_NAME}.q20.{name}",
                    action=PARAMETER_CREATION,
                    value=0.0,
                    unit="Hz",
                )
            )
        qtbot.waitUntil(lambda: len(emitted) >= 1, timeout=BROADCAST_TIMEOUT)
        qtbot.wait(300)
        assert len(emitted) == 1
        for name in ("a", "b", "c", "d", "e"):
            assert _row_exists(gui, f"q20.{name}")
        qtbot.waitUntil(
            lambda: _row_items(gui, "q20.a")[3].data(GUTTER_ROLE) == ["qubit"],
            timeout=BROADCAST_TIMEOUT,
        )
    finally:
        gui.model.stopListener()


def test_a_burst_of_deletions_recomputes_the_tints_once(
    qtbot, pm, second_client, server_port
):
    """A burst of parameter-deletion Broadcasts — an Instance removed —
    emits ``structureChanged`` once, after the burst."""
    second_pm = _second_parameter_manager(second_client)
    for name in ("a", "b", "c", "d", "e"):
        second_pm.add_parameter(f"q30.{name}", initial_value=0.0, unit="Hz")
    pm.update()
    gui = _make_gui(qtbot, pm, server_port)
    try:
        _wait_until_broadcasts_arrive(qtbot, gui, second_pm)
        for name in ("a", "b", "c", "d", "e"):
            assert _row_exists(gui, f"q30.{name}")
        gui.model.stopListener()
        for name in ("a", "b", "c", "d", "e"):
            second_pm.remove_parameter(f"q30.{name}")
        pm.update()
        emitted = []
        gui.model.structureChanged.connect(lambda: emitted.append(True))

        for name in ("a", "b", "c", "d", "e"):
            gui.model.updateParameter(
                ParameterBroadcastBluePrint(
                    name=f"{PM_NAME}.q30.{name}", action=PARAMETER_DELETION
                )
            )
        qtbot.waitUntil(lambda: len(emitted) >= 1, timeout=BROADCAST_TIMEOUT)
        qtbot.wait(300)
        assert len(emitted) == 1
        assert not _row_exists(gui, "q30.a")
    finally:
        gui.model.stopListener()


# ---------------------------------------------------------------------------
# Profiles: opening the GUI switches nothing; a refused switch changes nothing
# ---------------------------------------------------------------------------

OTHER_PM_NAME = "other_pm"


@pytest.fixture()
def profile_directory(pm, second_client):
    """The working directory of the GUI's Parameter Manager, holding a
    profile file of a second Parameter Manager beside its own.

    The second Parameter Manager stays on the module's Server (the bare
    Server cannot close instruments), so it is reused across tests; its
    profile file is removed again afterwards."""
    directory = Path(str(pm.getWorkingDirectory()))
    other = second_client.find_or_create_instrument(OTHER_PM_NAME, PM_CLASS)
    if "x" not in other.list():
        other.add_parameter("x", initial_value=7, unit="V")
    other.toFile(str(directory))
    pm.add_parameter("keep", initial_value=3, unit="A")
    pm.toFile()
    pm.refresh_profiles()
    yield directory
    other_file = directory / f"parameter_manager-{OTHER_PM_NAME}.json"
    if other_file.exists():
        other_file.unlink()
    pm.refresh_profiles()


def test_opening_the_gui_keeps_the_parameter_manager_and_its_profile(
    qtbot, pm, server_port, profile_directory
):
    """With another Parameter Manager's profile in the same working
    directory, opening the GUI loads no profile: the parameters and the
    profile files stay as they were, and the combo shows this Parameter
    Manager's own profile whatever order the files are listed in."""
    own_file = profile_directory / f"parameter_manager-{PM_NAME}.json"
    before_text = own_file.read_text()

    gui = _make_gui(qtbot, pm, server_port)
    try:
        assert pm.list() == ["keep"]
        assert gui.profileManager.currentText() == PM_NAME
        items = [
            gui.profileManager.itemText(i) for i in range(gui.profileManager.count())
        ]
        assert OTHER_PM_NAME in items
        assert own_file.read_text() == before_text
    finally:
        gui.model.stopListener()


def test_picking_another_parameter_managers_profile_is_refused(
    qtbot, pm, server_port, profile_directory
):
    """Picking another Parameter Manager's profile in the combo shows a
    warning and changes nothing: the parameters stay, the own profile file
    keeps its contents, and the combo returns to the own profile."""
    own_file = profile_directory / f"parameter_manager-{PM_NAME}.json"
    before_text = own_file.read_text()

    gui = _make_gui(qtbot, pm, server_port)
    try:
        gui.profileManager.setCurrentText(OTHER_PM_NAME)

        assert gui.profileErrorDialog is not None
        assert gui.profileErrorDialog.isVisible()
        gui.profileErrorDialog.close()
        assert pm.list() == ["keep"]
        assert own_file.read_text() == before_text
        assert gui.profileManager.currentText() == PM_NAME
    finally:
        gui.model.stopListener()
