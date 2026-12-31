"""Opt in to isolated Agent Browser recovery for exact frozen commands."""
from dataclasses import dataclass, field
import re


@dataclass
class BrowserRecoveryConfig:
    enabled: bool = False
    approval_ref: str = ""
    runner_sha256: str = ""
    commands: list[str] = field(default_factory=list)


def parse_browser_recovery(raw) -> BrowserRecoveryConfig:
    if raw is None:
        return BrowserRecoveryConfig()
    if not isinstance(raw, dict) or set(raw) - set(BrowserRecoveryConfig.__dataclass_fields__):
        raise ValueError("runtime.browser_recovery requires a known policy mapping")
    policy = BrowserRecoveryConfig(**raw)
    if (type(policy.enabled) is not bool or not isinstance(policy.approval_ref, str)
            or not isinstance(policy.commands, list) or len(policy.commands) > 64
            or any(not isinstance(c, str) or not c.strip() or len(c) > 4096 for c in policy.commands)
            or not isinstance(policy.runner_sha256, str)
            or policy.enabled and (not policy.approval_ref.strip() or not policy.commands
                                   or not re.fullmatch("[0-9a-f]{64}", policy.runner_sha256))):
        raise ValueError("browser_recovery needs explicit approval, exact commands and a pinned runner SHA-256")
    return policy


@dataclass
class ReaderBrowserConfig:
    """A pinned host tool for verification Readers. Grants no retry authority."""

    enabled: bool = False
    approval_ref: str = ""
    runner_sha256: str = ""
    # Separately authorize development to exercise the same tool before freezing.
    impl_preflight: bool = False


def parse_reader_browser(raw: object) -> ReaderBrowserConfig:
    if raw is None:
        return ReaderBrowserConfig()
    if not isinstance(raw, dict) or set(raw) - set(ReaderBrowserConfig.__dataclass_fields__):
        raise ValueError("runtime.reader_browser requires a known policy mapping")
    policy = ReaderBrowserConfig(**raw)
    if type(policy.impl_preflight) is not bool or (policy.impl_preflight and not policy.enabled):
        raise ValueError("runtime.reader_browser.impl_preflight requires an enabled Reader browser")
    if (type(policy.enabled) is not bool or not isinstance(policy.approval_ref, str)
            or not isinstance(policy.runner_sha256, str)
            or policy.enabled and (not policy.approval_ref.strip()
                                   or not re.fullmatch("[0-9a-f]{64}", policy.runner_sha256))):
        raise ValueError("runtime.reader_browser needs explicit approval and a pinned runner SHA-256")
    return policy
