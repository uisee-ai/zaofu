"""Exercise independent control-plane and single-role restart layouts."""

import json
import shutil
from types import SimpleNamespace
import uuid
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from zf.runtime.tmux import TmuxSession
from zf.runtime.tmux_layout import PaneGridLayout
from zf.runtime.transport import TmuxTransport


def test_stale_cache_invalidation_preserves_newer_pane(tmp_path):
    path = tmp_path / "panes.json"
    layout = PaneGridLayout(binding_path=path)
    session = TmuxSession(session_name="grid", dry_run=True, layout=layout)
    layout._record_binding(session, "planner", "%27", cwd="/new")
    layout._forget_binding("planner", "%26")
    assert layout._binding_entry("planner")["pane"] == "%27"
    assert layout.expected_cwd("planner") == "/new"
    layout._forget_binding("planner", "%27")
    assert not layout._binding_entry("planner")


@pytest.fixture
def grids(tmp_path):
    if not shutil.which("tmux"):
        pytest.skip("tmux is unavailable")
    name = "zf-rebind-" + uuid.uuid4().hex[:10]
    path = tmp_path / "panes.json"

    def new_client():
        return TmuxSession(
            session_name=name, layout=PaneGridLayout(binding_path=path), socket_path=socket,
        )

    # The Unix socket path must fit even on hosts with long pytest directories.
    with TemporaryDirectory(prefix="zf-grid-") as directory:
        socket = Path(directory) / "server"
        original = new_client()
        original.create_session()
        try:
            yield original, new_client(), path
        finally:
            original.kill_session()


def _spawn(client, name):
    return client.layout.create_slot(client, SimpleNamespace(name=name, instance_id=name))


@pytest.mark.host
@pytest.mark.parametrize("split_first", [True, False])
def test_stale_controller_retains_role_replaced_by_cli(grids, split_first):
    controller, cli, path = grids
    old = _spawn(controller, "planner")
    cli.layout.kill_slot(cli, cli.layout.resolve(cli, "planner"), instance_id="planner")
    replacement = _spawn(cli, "planner")
    assert replacement != old
    pid = cli.pane_pid("planner")
    if split_first:
        _spawn(controller, "developer")
    assert controller.pane_pid("planner") == pid and pid
    assert json.loads(path.read_text())["roles"]["planner"]["pane"] == replacement.address()
    if split_first:
        assert controller.pane_pid("developer") != pid
        windows = controller._run(["tmux", "list-windows", "-t", controller.session_name,
                                  "-F", "#{window_name}"], capture=True)
        assert windows.stdout.splitlines().count("roles") == 1


def _extra_window(client, title, owner):
    pane = client._run(["tmux", "new-window", "-d", "-P", "-F", "#{pane_id}",
                        "-t", client.session_name, "-n", title], capture=True).stdout.strip()
    client._run(["tmux", "set-option", "-p", "-t", pane, "@zf_instance_id", owner])
    return pane


@pytest.mark.host
def test_attach_finds_only_exact_owner_in_another_grid_window(grids):
    controller, cli, _ = grids
    developer = _spawn(controller, "developer")
    before = controller.pane_pid("developer")
    planner = _extra_window(cli, "roles", "planner")
    _extra_window(cli, "unrelated", "planner")
    controller._run(["tmux", "select-pane", "-t", developer.address(), "-T", "planner"])
    assert TmuxTransport(controller).attach_handle("planner").argv[-1] == planner
    assert controller.pane_pid("developer") == before and before
    assert controller.layout.target_owned_by(controller, developer, "developer")


@pytest.mark.host
def test_duplicate_owners_do_not_authorize_rediscovery(grids):
    controller, cli, _ = grids
    _extra_window(cli, "roles", "planner")
    _extra_window(cli, "roles", "planner")
    assert not controller.pane_pid("planner")
