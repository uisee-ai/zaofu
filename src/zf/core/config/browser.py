"""Opt-in settings for the isolated static browser checks."""

from dataclasses import dataclass
import re


def validate_journey(spec):
    """Four declarative actions against synthetic static files in a networkless container."""
    from zf.core.security.redaction import redact_text

    if not isinstance(spec, dict) or set(spec) != {"entry", "assets", "steps"}:
        raise ValueError("Expected browser.journey entry, assets and steps.")
    assets = spec["assets"]
    if (not isinstance(spec["entry"], str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}\.html", spec["entry"])
            or not isinstance(assets, list) or len(assets) > 7
            or not all(isinstance(a, str) and re.fullmatch(r"[a-zA-Z0-9_-]{1,64}\.(m?js|css)", a) for a in assets)
            or len(set(assets)) != len(assets)):
        raise ValueError("Use local HTML, JavaScript and CSS file names only.")
    if not isinstance(spec["steps"], list) or len(spec["steps"]) != 4:
        raise ValueError("Define exactly four static browser steps.")
    for step in spec["steps"]:
        if not isinstance(step, dict) or step.get("action") not in ("click", "fill", "reload", "expect"):
            raise ValueError("Unknown static browser step.")
        action = step["action"]
        fields = {"action"}
        if action != "reload":
            fields.add("selector")
            selector = step.get("selector")
            if not isinstance(selector, str) or not re.fullmatch(r"#[a-zA-Z][\w-]{0,63}", selector):
                raise ValueError("Use a single element ID.")
        if action in ("fill", "expect"):
            fields.add("value")
            value = step.get("value")
            if (not isinstance(value, str) or not re.fullmatch(r"[\w\u4e00-\u9fff][\w .,!\uff0c\u3002\uff01+-]{0,79}", value)
                    or value.strip() != value or value != redact_text(value)):
                raise ValueError("Use short synthetic browser data only.")
        if set(step) != fields:
            raise ValueError("Unexpected static browser arguments.")
    if spec["steps"][-1]["action"] != "expect":
        raise ValueError("Finish the journey with a visible text assertion.")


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
    journey: dict | None = None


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
    if policy.journey is not None:
        if policy.runtime != "container":
            raise ValueError("Custom journeys require a networkless container.")
        validate_journey(policy.journey)
    return policy
