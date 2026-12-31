"""Publish checkout-scoped user links without replacing existing commands or units."""

from __future__ import annotations

import argparse
import hashlib
import os
from pathlib import Path
import sys


def links(root: Path) -> list[tuple[Path, Path]]:
    home = Path.home()
    config = Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config")
    unit = "zaofu-" + hashlib.sha256(os.fsencode(root)).hexdigest()[:16] + ".service"
    user = config / "systemd/user"
    target = root / ".venv" / unit
    return [
        (home / ".local/bin/zf", root / ".venv/bin/zf"),
        (user / unit, target),
        (user / "default.target.wants" / unit, target),
    ]


def owns_link(link: Path, target: Path) -> bool:
    return link.is_symlink() and os.readlink(link) == str(target)


def unlink_owned(root: Path) -> None:
    for link, target in reversed(links(root)):
        if owns_link(link, target):
            link.unlink()


def publish(link: Path, target: Path) -> None:
    link.parent.mkdir(parents=True, exist_ok=True)
    try:
        link.symlink_to(target)
    except FileExistsError:
        if not owns_link(link, target):
            raise


def unit_arg(value: str) -> str:
    if any(ord(char) < 32 for char in value):
        raise ValueError("Control characters are not supported in login service paths")
    escaped = value.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%").replace("$", "$$")
    return f'"{escaped}"'


def enable_login(root: Path, args: argparse.Namespace) -> None:
    _, (unit, target), (wanted, _) = links(root)
    for link in (unit, wanted):
        if (link.exists() or link.is_symlink()) and not owns_link(link, target):
            raise ValueError(f"Existing service link preserved: {link}")
    command = " ".join(unit_arg(item) for item in (
        str(root / "install.sh"), "--yes", "--skip-deps", "--workspace-home", args.workspace_home,
        "--workspace-config", args.workspace_config, "--host", args.host, "--port", args.port,
    ))
    body = (
        "[Unit]\nDescription=ZaoFu standalone Dashboard\n"
        "[Service]\nType=oneshot\nRemainAfterExit=yes\n"
        f"ExecStart=/bin/bash {command}\n"
        "[Install]\nWantedBy=default.target\n"
    )
    try:
        with target.open("x", encoding="utf-8") as stream:
            stream.write(body)
    except FileExistsError:
        if target.is_symlink() or not target.is_file() or target.read_text(encoding="utf-8") != body:
            raise ValueError(f"Existing service definition differs. Review {target} before retrying")
    # Enable for the next user manager startup without touching a running manager.
    publish(unit, target)
    publish(wanted, target)
    print(f"Login startup enabled: {unit.name} (next systemd user session)")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--autostart", action="store_true")
    for name in ("workspace-home", "workspace-config", "host", "port"):
        parser.add_argument(f"--{name}", required=True)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    link, target = links(root)[0]
    if not os.access(target, os.X_OK):
        raise ValueError("Missing .venv/bin/zf. Rerun the installer without --skip-deps")
    if args.autostart:
        enable_login(root, args)
    try:
        publish(link, target)
    except FileExistsError:
        print(f"Preserved existing {link}. Use {target} for this checkout.")
    else:
        print(f"User command: {link}")
        if str(link.parent) not in os.environ.get("ZF_ORIGINAL_PATH", "").split(os.pathsep):
            print('For this shell, run: export PATH="$HOME/.local/bin:$PATH"')
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError) as exc:
        sys.exit(f"Could not configure the user command or login service: {exc}")
