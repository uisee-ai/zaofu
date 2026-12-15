"""Opt-in settings for the isolated issue-board pilot."""

from dataclasses import dataclass


@dataclass(frozen=True)
class BrowserConfig:
    enabled: bool = False
    runtime: str = "container"
    container_engine: str = "docker"
    engine: str = "agent-browser"
    fallback: str = "playwright"
    recording: str = "on_failure"
    max_steps: int = 30
    timeout_seconds: int = 600


def parse_browser(raw) -> BrowserConfig:
    if not isinstance(raw, dict):
        raise ValueError("browser must be a mapping")
    try:
        policy = BrowserConfig(**raw)
    except TypeError as exc:
        raise ValueError("Unknown browser configuration field") from exc
    if (
        type(policy.enabled) is not bool
        or policy.runtime not in ("native", "container")
        or policy.container_engine not in ("podman", "docker")
        or policy.engine != "agent-browser"
        or policy.fallback != "playwright"
        or policy.recording not in ("off", "on_failure", "always")
        or type(policy.max_steps) is not int
        or not 4 <= policy.max_steps <= 30
        or type(policy.timeout_seconds) is not int
        or not 30 <= policy.timeout_seconds <= 600
    ):
        raise ValueError("Invalid browser configuration or session budget")
    return policy
