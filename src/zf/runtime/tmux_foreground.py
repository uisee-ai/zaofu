"""Linux foreground ownership evidence when tmux reports the pane shell."""

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Process:
    pid: int
    name: str
    parent: int
    group: int
    session: int
    tty: int
    foreground: int
    started: int


def _read(pid: int, root: Path) -> Process:
    body = (root / str(pid) / "stat").read_text()
    prefix, fields = body.rsplit(")", 1)
    number, name = prefix.split("(", 1)
    values = fields.split()
    if int(number) != pid or values[0] in {"Z", "X"}:
        raise ValueError("process identity is unavailable")
    return Process(pid, name, *(int(values[i]) for i in (1, 2, 3, 4, 5, 19)))


def foreground_process(pane_pid: str, *, proc_root: Path = Path("/proc")) -> Process | None:
    """Require a live foreground leader descended from this exact pane shell.

    Terminal text and a background provider are insufficient evidence. Missing
    procfs, process exit, PID reuse, or ownership changes return no evidence.
    No argv, environment, or provider credentials are read.
    """
    try:
        pid = int(pane_pid)
        if pid <= 1:
            return None
        pane = _read(pid, proc_root)
        if pane.tty == 0 or pane.foreground <= 1 or pane.foreground == pid:
            return None
        worker = _read(pane.foreground, proc_root)
        if (worker.group != worker.pid or worker.foreground != worker.group
                or worker.tty != pane.tty or worker.session != pane.session):
            return None
        parent = worker.parent
        seen = {worker.pid}
        for _ in range(32):
            if parent == pid:
                # Re-read identity and terminal ownership before admitting evidence.
                current = _read(pid, proc_root)
                latest = _read(worker.pid, proc_root)
                if (current.started == pane.started and current.tty == pane.tty
                        and current.foreground == worker.pid and latest == worker):
                    return worker
                return None
            if parent <= 1 or parent in seen:
                return None
            seen.add(parent)
            parent = _read(parent, proc_root).parent
    except (OSError, ValueError, IndexError, TypeError):
        return None
    return None


def same_process_group(process: Process, *, proc_root: Path = Path("/proc")) -> bool:
    """Recheck a previously owned leader even if its pane has since exited."""
    try:
        current = _read(process.pid, proc_root)
        return (current.started == process.started and current.group == process.group
                and current.session == process.session and current.group == current.pid)
    except (OSError, ValueError, IndexError):
        return False


def process_alive(process: Process, *, proc_root: Path = Path("/proc")) -> bool:
    """Return True only if the exact process identity (pid + start time) is still live."""
    try:
        current = _read(process.pid, proc_root)
        return current.started == process.started
    except (OSError, ValueError, IndexError):
        return False


def descendant_processes(
    root_pid: str,
    *,
    proc_root: Path = Path("/proc"),
) -> list[Process]:
    """Return live descendant processes of ``root_pid`` ordered deepest-first.

    Reads only ``/proc/<pid>/stat`` (no argv, env, or credentials) and verifies
    ``root_pid`` identity stability across the snapshot to avoid PID reuse.
    """
    try:
        pid = int(root_pid)
        if pid <= 1 or not proc_root.is_dir():
            return []
        root_before = _read(pid, proc_root)
    except (OSError, ValueError, IndexError, TypeError):
        return []

    children_by_parent: dict[int, list[Process]] = {}
    try:
        entries = list(proc_root.iterdir())
    except OSError:
        return []
    for entry in entries:
        if not entry.name.isdigit():
            continue
        child_pid = int(entry.name)
        if child_pid <= 1 or child_pid == pid:
            continue
        try:
            proc = _read(child_pid, proc_root)
        except (OSError, ValueError, IndexError):
            continue
        children_by_parent.setdefault(proc.parent, []).append(proc)

    try:
        if _read(pid, proc_root) != root_before:
            return []
    except (OSError, ValueError, IndexError):
        return []

    ordered: list[tuple[int, Process]] = []
    seen = {pid}
    stack: list[tuple[int, int]] = [(pid, 0)]
    while stack:
        current_pid, depth = stack.pop()
        if depth >= 32:
            continue
        for child in children_by_parent.get(current_pid, ()):
            if child.pid in seen:
                continue
            seen.add(child.pid)
            ordered.append((depth + 1, child))
            stack.append((child.pid, depth + 1))

    ordered.sort(key=lambda item: (-item[0], item[1].pid))
    return [proc for _, proc in ordered]


def process_cwd(pane_pid: str, *, proc_root: Path = Path('/proc')) -> str:
    """Read cwd of an owned pane PID only while its process identity is stable."""
    try:
        pid = int(pane_pid)
        if pid <= 1:
            return ''
        before = _read(pid, proc_root)
        path = (proc_root / str(pid) / 'cwd').readlink()
        if not path.is_absolute() or not path.is_dir() or _read(pid, proc_root) != before:
            return ''
        return str(path)
    except (OSError, ValueError, IndexError, TypeError):
        return ''
