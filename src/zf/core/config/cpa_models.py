"""Versioned workspace model policy delivered by the cloud provisioner."""

import hashlib
import json
import re
from dataclasses import dataclass


@dataclass(frozen=True)
class CPAModelPolicy:
    models: dict[str, list[str]]
    defaults: dict[str, str]

    @classmethod
    def parse(cls, value, clients):
        if (
            not isinstance(value, dict)
            or set(value) != {"version", "models", "defaults"}
            or type(value["version"]) is not int
            or value["version"] != 1
        ):
            raise ValueError("unsupported CPA model policy version")
        models, defaults = value["models"], value["defaults"]
        if (
            not isinstance(models, dict)
            or not 1 <= len(models) <= 100
            or not isinstance(defaults, dict)
            or not clients
            or set(defaults) != clients
        ):
            raise ValueError("invalid CPA model policy")
        for name, users in models.items():
            if (
                not isinstance(name, str)
                or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,159}", name)
                or name == "unknown"
                or not isinstance(users, list)
                or not users
                or not all(isinstance(user, str) and user in clients for user in users)
                or len(set(users)) != len(users)
            ):
                raise ValueError("invalid CPA model or client")
        if any(
            not isinstance(model, str) or client not in models.get(model, [])
            for client, model in defaults.items()
        ):
            raise ValueError("invalid CPA default model")
        return cls(models, defaults)

    @property
    def digest(self):
        raw = json.dumps(
            {"version": 1, "models": self.models, "defaults": self.defaults},
            sort_keys=True,
            separators=(",", ":"),
        )
        return hashlib.sha256(raw.encode()).hexdigest()
