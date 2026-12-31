"""A live reused provider must not consume task input in a model chooser."""

from pathlib import Path

import pytest

from zf.runtime.provider_interactive_prompt import provider_interactive_prompt_marker
from zf.runtime.tmux import TmuxError
from zf.runtime.transport import DispatchContext, TmuxTransport


CHOOSER = """Approaching rate limits
Switch to gpt-6-luna for lower usage?
› 1. Switch to gpt-6-luna
  2. Keep current model
enter select · esc back
"""
BANNER = "Heads up, you have less than 5% of your weekly limit left. Run /status."
REFRESH_ERROR = ("■ Your access token could not be refreshed because you have since "
                 "logged out or signed in to another account. Please sign in again.")
COMPLETED = "\n• READY\n\n  Worked for 6s • 09:52\n\n› Ask Codex to do anything\n"


class Pane:
    dry_run = False

    def __init__(self, screen: str):
        self.screen = screen
        self.inputs = []

    def pane_pid(self, role):
        return "42"

    def pane_alive(self, role):
        return True

    def pane_current_command(self, role):
        return "codex"

    def pane_current_path(self, role):
        return "/project"

    def capture_pane(self, role, *, lines=120):
        return self.screen

    def wait_for_prompt(self, role, pattern, *, timeout):
        return True

    def clear_input(self, role):
        self.inputs.append("clear")

    def send_paste(self, role, prompt, *, before_submit=None):
        self.inputs.append(prompt)
        if before_submit:
            before_submit()


def test_quota_model_chooser_is_not_a_passive_warning():
    assert provider_interactive_prompt_marker(CHOOSER) == "quota_model_switch"
    assert provider_interactive_prompt_marker(BANNER) == ""


def test_hard_quota_failure_takes_precedence_over_model_chooser():
    screen = "■ You’ve hit your usage limit. Try again later.\n" + CHOOSER
    assert provider_interactive_prompt_marker(screen) == "usage_limit_reached"
    transport = TmuxTransport(Pane(screen))
    assert not transport.wait_ready("planner", r"[›>]", timeout=1)
    assert transport.readiness_diagnostics("planner")["failure_class"] == "provider_quota_interactive"


def test_old_quota_error_does_not_mask_a_resumed_active_turn():
    screen = "■ You’ve hit your usage limit.\n◦ Working (1m • esc to interrupt)"
    assert provider_interactive_prompt_marker(screen) == ""


def test_resumed_historical_inline_auth_error_does_not_block_next_dispatch():
    pane = Pane(REFRESH_ERROR + COMPLETED)
    transport = TmuxTransport(pane)
    assert transport.wait_ready("orchestrator", r"[›>]", timeout=1)
    transport.send_task("orchestrator", Path("briefing.md"), "checkpoint",
                        context=DispatchContext(backend="codex"))
    assert pane.inputs == ["clear", "checkpoint"]


def test_wrapped_historical_inline_auth_error_can_be_retired():
    import textwrap

    assert provider_interactive_prompt_marker(textwrap.fill(REFRESH_ERROR, width=45) + COMPLETED) == ""


@pytest.mark.parametrize("screen,marker", [
    (REFRESH_ERROR + "\n› Ask Codex to do anything", "login_required"),
    (COMPLETED + REFRESH_ERROR, "login_required"),
    ("Please sign in" + COMPLETED, "login_required"),
    ("Do you trust the files?" + COMPLETED, "trust_prompt"),
    (CHOOSER + COMPLETED, "quota_model_switch"),
    ("You’ve hit your usage limit" + COMPLETED, "usage_limit_reached"),
    (REFRESH_ERROR + COMPLETED + CHOOSER, "quota_model_switch"),
])
def test_completed_footer_never_waives_a_current_or_distinct_gate(screen, marker):
    assert provider_interactive_prompt_marker(screen) == marker


@pytest.mark.parametrize("old_prompt", [CHOOSER, "Please sign in", "Do you trust the files?"])
def test_historical_prompts_do_not_park_a_resumed_worker(old_prompt):
    screen = old_prompt + "\n◦ Working (2m • esc to interrupt)"
    assert provider_interactive_prompt_marker(screen) == ""


def test_reused_provider_checks_current_modal_before_touching_input():
    pane = Pane(BANNER)
    transport = TmuxTransport(pane)
    assert transport.wait_ready("planner", r"[›>]", timeout=1)
    # A quota chooser appears after initial readiness, before the next dispatch.
    pane.screen = CHOOSER
    with pytest.raises(TmuxError):
        transport.send_task("planner", Path("briefing.md"), "new task",
                            context=DispatchContext(backend="codex"))
    assert pane.inputs == []
    assert transport.readiness_diagnostics("planner")["interactive_prompt_marker"] == "quota_model_switch"
    assert transport.readiness_diagnostics("planner")["input_not_sent"] is True

    # Operator dismissed the dialog; ordinary low-quota warning does not block.
    pane.screen = BANNER
    transport.send_task("planner", Path("briefing.md"), "new task",
                        context=DispatchContext(backend="codex"))
    assert pane.inputs == ["clear", "new task"]


def test_startup_readiness_rejects_quota_model_chooser():
    transport = TmuxTransport(Pane(CHOOSER))
    assert not transport.wait_ready("planner", r"[›>]", timeout=1)


@pytest.mark.parametrize("screen", ["Please sign in", "Do you trust the files?"])
def test_existing_interactive_blockers_also_prevent_dispatch(screen):
    pane = Pane(screen)
    with pytest.raises(TmuxError):
        TmuxTransport(pane).send_task("planner", Path("briefing.md"), "new task",
                                      context=DispatchContext(backend="codex"))
    assert pane.inputs == []


@pytest.mark.parametrize("screen", [
    "Folder access\n  /tmp/task\nTrust this folder? Codex can read, edit, and run files here.\n"
    "› 1. Trust and continue\n  2. Back to Agent Command Center\n  enter continue · esc back",
    "Trust this\nfolder? Codex can read files here.\n› 1. Trust and continue",
    "  1. Trust and continue\n› 2. Back to Agent Command Center",
])
def test_codex_folder_access_blocks_launch_and_reused_panes(screen):
    pane = Pane(screen)
    transport = TmuxTransport(pane)
    assert not transport.wait_ready("writer", "›", timeout=1)
    assert transport.readiness_diagnostics("writer")["failure_class"] == "provider_trust_interactive"
    with pytest.raises(TmuxError):
        transport.send_task("writer", Path("briefing.md"), "task", context=DispatchContext(backend="codex"))
    assert not pane.inputs


def test_codex_folder_access_words_in_a_normal_message_do_not_block_dispatch():
    assert not provider_interactive_prompt_marker("Explain the Trust and continue option.\n› Ask Codex")


def test_codex_trust_dialog_during_paste_withholds_enter():
    class LatePrompt(Pane):
        def send_paste(self, role, prompt, *, before_submit=None):
            self.inputs.append(prompt)
            self.screen = "Folder access\n› 1. Trust and continue"
            before_submit()
            self.inputs.append("enter")

    pane = LatePrompt("› Ask Codex to do anything")
    transport = TmuxTransport(pane)
    with pytest.raises(TmuxError):
        transport.send_task("writer", Path("briefing.md"), "task", context=DispatchContext(backend="codex"))
    assert pane.inputs == ["clear", "task"]
    assert transport.readiness_diagnostics("writer")["input_not_sent"] is False
