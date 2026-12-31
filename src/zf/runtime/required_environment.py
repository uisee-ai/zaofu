"""Mechanical admission of explicitly required workspace preparation outputs."""
import json
from pathlib import Path
from typing import TYPE_CHECKING, NoReturn

from zf.runtime.environment_preparation import environment_preparation_dir
from zf.runtime.environment_resources import relative_resource_paths, register_environment_resources
from zf.runtime.environment_usage import EnvironmentInUse, environment_in_use

if TYPE_CHECKING:
    from zf.runtime.worktree_env import ProjectSetupResult


class RequiredEnvironmentError(RuntimeError):
    """Public failure facts. Installer output stays in the local receipt."""

    def __init__(
        self, message: str, *, failure_class: str = "environment_not_ready",
        resource_path: str = "", receipt_ref: str = "",
    ) -> None:
        super().__init__(message)
        self.failure_class = failure_class
        self.resource_path = resource_path
        self.receipt_ref = receipt_ref


def python_bootstrap_error(
    worktree: Path, python_extras: list[str] | None = None,
) -> RequiredEnvironmentError | None:
    """Check only the receipt for these inputs and this local virtual environment."""
    from zf.runtime.worktree_env import _local_venv_identity, _setup_digest, _uv_bootstrap_digest_key

    path = environment_preparation_dir(worktree) / "uv-bootstrap.json"
    try:
        receipt = json.loads(path.read_text())
    except (OSError, ValueError):
        receipt = None
    digest = _setup_digest(worktree, _uv_bootstrap_digest_key(python_extras))
    if isinstance(receipt, dict) and receipt.get("digest") == digest:
        if receipt.get("status") == "ready":
            identity = _local_venv_identity(worktree)
            if identity and receipt.get("environment") == identity:
                return None
        code = receipt.get("exit_code")
        failure_class = receipt.get("failure_class")
        if (receipt.get("status") == "failed" and not receipt.get("cancelled")
                and failure_class in (None, "environment_install_failed")
                and ((type(code) is int and code != 0)
                     or (code is None and failure_class == "environment_install_failed"))):
            suffix = f" (exit {code})" if type(code) is int else ""
            return RequiredEnvironmentError(
                f"required environment .venv: uv sync failed{suffix}; check {path} and retry setup",
                failure_class="environment_install_failed", resource_path=".venv", receipt_ref=str(path),
            )
    return RequiredEnvironmentError(
        f"required environment .venv has no current successful bootstrap receipt; check {path} and run project setup",
        resource_path=".venv", receipt_ref=str(path),
    )


def require_workspace_environment(
    worktree: Path, paths: list[str], *, qualified_setup: bool = False,
    bootstrap_uv_dev: bool = False, python_extras: list[str] | None = None,
) -> None:
    required = relative_resource_paths(paths)
    if not required:
        return
    register_environment_resources(worktree, required)
    with environment_in_use(worktree):
        if (bootstrap_uv_dev and not qualified_setup and (worktree / "pyproject.toml").exists()
                and any(Path(p).parts[0] == ".venv" for p in required)):
            failure = python_bootstrap_error(worktree, python_extras)
            if failure:
                raise failure
        for name in required:
            target = worktree / name
            if not target.exists():
                raise RequiredEnvironmentError(
                    f"required environment path unavailable: {name}; run project setup", resource_path=name,
                )


def raise_reader_setup_error(worktree: Path, result: "ProjectSetupResult") -> NoReturn:
    """Map a failed Reader setup to public facts, excluding scripts and output."""
    if result.waiting_for_resources:
        raise EnvironmentInUse("Reader setup resources in use", diagnostics=result.diagnostics)
    failed = result.ran and not result.cancelled and result.exit_code != 0
    if result.cancelled:
        message = "Reader setup cancelled"
    elif result.timed_out:
        message = "Reader setup timed out"
    elif failed:
        message = "Reader setup failed"
    else:
        message = "Reader environment is not ready"
    raise RequiredEnvironmentError(
        message,
        failure_class="environment_install_failed" if failed else "environment_not_ready",
        resource_path=str(worktree),
    )
