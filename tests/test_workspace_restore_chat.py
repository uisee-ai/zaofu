"""Restore visible chat history from a relocated local backup without reviving operations."""
import argparse
import json

from zf.cli import workspace
from zf.core.workspace.registry import stable_project_id
from zf.web.agent_conversation_store import AgentConversationStore
from zf.web.main_bot_threads import MainBotThreadMetaStore


def test_restore_chat_is_explicit_scoped_searchable_and_repeatable(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("ZF_WORKSPACE_HOME", str(tmp_path / "home"))
    monkeypatch.chdir(tmp_path)
    (tmp_path / "zf.yaml").write_text('version: "1.0"\nproject: {name: ticket, state_dir: runtime}\n')
    state = tmp_path / "runtime"
    source = tmp_path / "original"
    old = stable_project_id(name="ticket", root=source)
    new = stable_project_id(name="ticket", root=tmp_path)
    chats = AgentConversationStore(state)
    meta = MainBotThreadMetaStore(state)
    for project in (old, "unrelated"):
        ident = dict(project_id=project, conversation_id=f"kanban-agent:{project}", thread_id=f"kanban:{project}")
        chats.add_message(**ident, role="user", origin="user", content=f"harbor {project}")
        hidden, _ = chats.add_message(**ident, role="user", origin="user", content="excluded")
        chats.hide(hidden["message_id"])
        chats.add_message(**ident, role="assistant", origin="model", content="done",
                          attachment_refs=[{"turn_id": "never-resume"}])
    parser = argparse.ArgumentParser()
    workspace.register(parser.add_subparsers())

    def invoke(*extra):
        args = parser.parse_args(["workspace", "restore-chat", "--from-root", str(source), *extra])
        assert args.func(args) == 0
        return json.loads(capsys.readouterr().out)

    assert invoke()["visible_messages"] == 2
    assert not meta.list_threads(project_id=new)
    assert invoke("--apply")["imported"] == 2
    assert invoke("--apply")["imported"] == 0
    hit, = meta.search_fts(project_id=new, query="harbor")
    assert hit["thread_id"] != f"kanban:{old}"
    items = chats.list_messages(project_id=new, thread_id=hit["thread_id"], conversation_id=f"kanban-agent:{new}")["items"]
    assert [row["content"] for row in items] == [f"harbor {old}", "done"]
    assert not any(row["attachment_refs"] for row in items)
    assert len(meta.list_threads(project_id=old)) == 1
