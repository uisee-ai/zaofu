"""Independent Reader preview ownership and transport-only readiness checks."""
import ipaddress
import re
import shlex
import socket
import sys
import time
from pathlib import Path
from urllib.parse import unquote, urlsplit


def _preview_binding(spec: dict) -> tuple[dict, str, int] | None:
    """Only probe numeric loopback origins explicitly shared by the journey and its entrypoint."""
    checks = spec.get("independent_checks")
    if not isinstance(checks, dict) or not checks.get("entrypoint_id"):
        return None
    url = checks.get("browser_url")
    if not isinstance(url, str) or not url or any(ord(c) <= 32 for c in url):
        return None
    rows = [row for row in spec.get("entrypoints", []) if isinstance(row, dict)
            and row.get("entrypoint_id") == checks["entrypoint_id"]]
    if len(rows) != 1:
        return None
    targets = [rows[0][k] for k in ("browser_url", "url") if k in rows[0]]
    if not targets or any(target != url for target in targets):
        return None
    try:
        parsed = urlsplit(url)
    except ValueError:
        return None
    match = re.fullmatch(r"(127\.0\.0\.1|\[::1\]):([1-9][0-9]{3,4})", parsed.netloc)
    if parsed.scheme in ("http", "https") and match and 1024 <= int(match[2]) <= 65535:
        return rows[0], match[1].strip("[]"), int(match[2])
    return None


def _local_preview_host(host: str) -> bool:
    """Recognize local browser aliases without DNS or expanding the listener allowlist."""
    host = unquote(host).strip()
    try:
        if ":" in host:
            address = ipaddress.IPv6Address(host)
            return (address.ipv4_mapped or address).is_loopback
        host = host.encode("idna").decode("ascii").rstrip(".").lower()
        if host == "localhost" or host.endswith(".localhost"):
            return True
        # Browsers also interpret abbreviated, octal and integer IPv4 literals.
        return ipaddress.IPv4Address(socket.inet_aton(host)).is_loopback
    except (ValueError, OSError):
        return False


def preview_scope_conflict(spec: dict, *, container_commands: tuple[str, ...] | list[str] = ()) -> str:
    """A short-lived Verify process cannot also serve a later independent Reader."""
    checks = spec.get("independent_checks")
    if not isinstance(checks, dict) or not isinstance(checks.get("browser_url"), str) or not checks["browser_url"]:
        return ""
    for entry in spec.get("entrypoints", []):
        if not isinstance(entry, dict) or entry.get("entrypoint_id") != checks.get("entrypoint_id"):
            continue
        owner = entry.get("start_owner")
        owner = owner.strip().casefold() if isinstance(owner, str) else ""
        if owner == "container_check" or entry.get("start_command") in container_commands:
            return (
                "The protected Verify command ends before independent browser acceptance. "
                "Keep that command on Candidate Verify. Declare a separate authorized start_owner, "
                "start_command and matching browser_url for a live preview of the same frozen Candidate "
                "through independent acceptance. Confirm how two isolated resources can be checked "
                "within the approved scope. If extra previews are prohibited, request an owner decision "
                "before approval. Do not repeat the protected command or start extra services."
            )
        try:
            host = urlsplit(checks["browser_url"]).hostname
        except ValueError:
            return "Fix the malformed independent_checks.browser_url before approval."
        if (container_commands and host and _local_preview_host(host)
                and (not _preview_binding(spec) or (checks.get("resource_scope") and not owner))):
            return (
                "Independent local acceptance after a protected check requires an explicit start_owner "
                "and a matching entrypoint browser_url and independent_checks.browser_url. Use "
                "127.0.0.1 or [::1] with an explicit port from 1024 to 65535, or confirm an authorized "
                "external preview with its owner before approval."
            )
    return ""


def preview_endpoint(spec: dict) -> tuple[str, int] | None:
    binding = _preview_binding(spec)
    return binding[1:] if binding else None


def preview_owner_warning(spec: dict) -> str:
    """An entrypoint owner may own the module without running a separate QA service."""
    binding = _preview_binding(spec)
    if not binding or str(binding[0].get("start_owner") or "").strip():
        return ""
    return (
        f"Confirm who will serve entrypoint {binding[0]['entrypoint_id']} after the container exits. "
        "The independent product Reader must be able to open the approved URL on the same frozen "
        "candidate. Record the authorized startup owner in the Plan or clarify restrictions before approval."
    )


def preview_guidance(spec: dict) -> list[str]:
    if conflict := preview_scope_conflict(spec):
        return [f"- {conflict} Return verdict=blocked and recommendation=abstain (dependency_blocked)."]
    endpoint = preview_endpoint(spec)
    if endpoint is None:
        return []
    host, port = endpoint
    return [
        "- During independent acceptance, follow the approved entrypoint ownership and health checks. "
        "If QA owns startup, wait for QA. Never launch a container-only service or repeat a frozen probe. "
        "A two-resource isolation check grants no authority to start another service. "
        "Report blocked if the approved scope cannot support it. "
        "After dispatch, check the preview listener once using this bounded command:",
        "```bash",
        shlex.join([sys.executable, "-I", "-S", str(Path(__file__).resolve()), host, str(port)]),
        "```",
        "- Record the observation. A listener does not prove readiness. Use agent-browser on the exact "
        "approved URL and inspect the interaction and visible result even if the transport check failed. "
        "If the preview remains unreachable, report verdict=blocked and recommendation=abstain "
        "(dependency_blocked), with a blocked product report and the observed error. Ask the preview "
        "owner to restore access for this frozen target before requesting an authenticated Reader retry.",
    ]


def wait_for_listener(host: str, port: int) -> bool:
    """No DNS, HTTP, redirects, credentials or project commands. Allow a late QA listener."""
    if host not in ("127.0.0.1", "::1") or not 1024 <= port <= 65535:
        raise ValueError("Expected a numeric loopback endpoint and an unprivileged port")
    family = socket.AF_INET6 if host == "::1" else socket.AF_INET
    for attempt in range(8):
        if attempt:
            time.sleep(1)
        try:
            with socket.socket(family, socket.SOCK_STREAM) as sock:
                sock.settimeout(0.25)
                sock.connect((host, port))
                return True
        except OSError:
            continue
    return False


if __name__ == "__main__":
    ready = wait_for_listener(sys.argv[1], int(sys.argv[2]))
    print("Preview TCP listener", sys.argv[1], sys.argv[2], "listening" if ready else "unavailable after 8 attempts")
    sys.exit(0 if ready else 1)
