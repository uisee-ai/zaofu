"""Execution and mutation fences cover the workspace and declared resources."""
from contextlib import contextmanager
from collections.abc import Iterator
import fcntl
import json
from pathlib import Path
import sys

from zf.core.state.locks import lock_path_for
from zf.runtime import environment_exec
from zf.runtime.environment_preparation import environment_preparation_dir
from zf.runtime.environment_resources import environment_lock_plan, relative_resource_paths


class _Contention:
    def __init__(self, message: str, *, diagnostics: dict | None = None) -> None:
        self.diagnostics = diagnostics or {}
        if self.diagnostics:
            paths = ', '.join(self.diagnostics['resource_paths'])
            pids = ', '.join(map(str, self.diagnostics['holder_pids'])) or 'unknown'
            message += f' (resources: {paths}, holder PIDs: {pids})'
        super().__init__(message)


class EnvironmentResourceBusy(_Contention, TimeoutError):
    """An exclusive environment operation was refused by a live lock or holder."""


class EnvironmentInUse(_Contention, RuntimeError):
    """A provider cannot enter resources held by a mutating operation."""


def environment_lock_path(worktree: Path) -> Path:
    return lock_path_for(environment_preparation_dir(worktree) / 'prepare')


@contextmanager
def environment_in_use(worktree: Path) -> Iterator[dict]:
    try:
        plan = environment_lock_plan(worktree)
        with environment_exec.resource_locks(plan, fcntl.LOCK_SH):
            yield plan
    except environment_exec.ResourceConflict as exc:
        raise EnvironmentInUse('environment preparation is active; worker must wait',
                               diagnostics=exc.diagnostics) from exc


def guarded_provider_argv(worktree: Path, argv: list[str]) -> list[str]:
    return [sys.executable, str(Path(environment_exec.__file__)),
            json.dumps(environment_lock_plan(worktree)), '--', *argv]


def assert_workspace_idle(worktree: Path) -> None:
    """Fence a successor writer without excluding other shared-env consumers."""
    plan = environment_lock_plan(worktree)
    plan.update(bindings={}, instances={}, locks=plan['locks'][:1])
    try:
        with environment_exec.resource_locks(plan, fcntl.LOCK_EX):
            pass
    except environment_exec.ResourceConflict as exc:
        raise EnvironmentInUse('prior workspace still has live or unknown process holders',
                               diagnostics=exc.diagnostics) from exc


def _shared_locks(plan: dict, paths: list[str]) -> frozenset[str]:
    """Only external symlinks disjoint from all writable targets may be shared."""
    root = Path(plan['workspace'])
    selected = {str(root / p) for p in relative_resource_paths(paths)}
    if not selected.issubset(plan['bindings']):
        raise ValueError('read-only resource is not declared')
    readers, writers = set(), {root}
    for logical, target in plan['bindings'].items():
        if logical in selected and Path(logical).is_symlink() and Path(target).is_dir():
            readers.add(Path(target))
        else:
            writers.add(Path(target))
    safe = {str(path) for path in readers if not any(
        path.is_relative_to(other) or other.is_relative_to(path) for other in writers
    )}
    return frozenset(name for name, target in plan['lock_targets'].items() if target in safe)


@contextmanager
def environment_mutation(worktree: Path, *, read_only_paths: list[str] | None = None) -> Iterator[None]:
    plan = environment_lock_plan(worktree)
    shared = _shared_locks(plan, read_only_paths) if read_only_paths else frozenset()
    try:
        with environment_exec.resource_locks(plan, fcntl.LOCK_EX, shared_locks=shared):
            yield
    except environment_exec.ResourceConflict as exc:
        raise EnvironmentResourceBusy('environment resource in use; wait for holders to exit',
                                      diagnostics=exc.diagnostics) from exc
