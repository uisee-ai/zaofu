"""Canonical provider backend identities shared by config-producing surfaces."""

from __future__ import annotations

from zf.core.config.provider_registry import (
    canonical_workflow_backend,
    provider_family,
)


def canonical_backend_id(value: object) -> str:
    """Return the runtime adapter id for a user- or catalog-facing backend."""

    return canonical_workflow_backend(value)


def catalog_backend_id(value: object) -> str:
    """Return the provider-family id used by the finite flow catalog."""

    backend = canonical_backend_id(value)
    if not backend:
        return ""
    family = provider_family(backend)
    return family if family and family != "unknown" else backend


__all__ = ["canonical_backend_id", "catalog_backend_id"]
