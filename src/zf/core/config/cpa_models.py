"""Versioned workspace model policy delivered by the cloud provisioner."""

import hashlib
import json
import re
from dataclasses import dataclass


@dataclass(frozen=True)
class CPAModelPolicy:
    models: dict[str, list[str]]
    defaults: dict[str, str]

    direct: bool = False

    @classmethod
    def parse(cls, value, clients):
        if (
            not isinstance(value, dict)
            or type(value.get("version")) is not int
            or value["version"] not in (1, 2)
            or set(value) != ({"version", "models", "defaults", "access_path"} if value["version"] == 2 else {"version", "models", "defaults"})
            or (value["version"] == 2 and value.get("access_path") != "direct")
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
        return cls(models, defaults, value["version"] == 2)

    @property
    def digest(self):
        raw = json.dumps(
            {"version": 2 if self.direct else 1, "models": self.models, "defaults": self.defaults,
             **({"access_path": "direct"} if self.direct else {})},
            sort_keys=True,
            separators=(",", ":"),
        )
        return hashlib.sha256(raw.encode()).hexdigest()
