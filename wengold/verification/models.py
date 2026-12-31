"""Versioned, content-addressed metadata for verification executions."""
from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Mapping


def _canonical_json(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False, allow_nan=False).encode("utf-8")


@dataclass(frozen=True)
class RunManifest:
    """Reproducibility metadata; artifact truth remains in the existing ledger.

    Environment values are represented by a digest rather than copied into the
    manifest, avoiding accidental persistence of credentials or secret values.
    Input digests are sorted before hashing so caller ordering is immaterial.
    """
    tool: str
    argv: tuple[str, ...]
    source_digests: tuple[tuple[str, str], ...] = ()
    testbench_digests: tuple[tuple[str, str], ...] = ()
    config_digests: tuple[tuple[str, str], ...] = ()
    tool_version: str | None = None
    seed: int | None = None
    timeout_seconds: float | None = None
    environment_digest: str | None = None
    schema_version: int = 1
    metadata: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.tool, str) or not self.tool.strip():
            raise ValueError("tool must be a non-empty identifier")
        if type(self.schema_version) is not int or self.schema_version != 1:
            raise ValueError(f"unsupported RunManifest schema_version: {self.schema_version}")
        if self.timeout_seconds is not None:
            timeout = self.timeout_seconds
            try:
                valid_timeout = (type(timeout) in (int, float)
                                 and timeout > 0 and math.isfinite(timeout))
            except OverflowError:
                valid_timeout = False
            if not valid_timeout:
                raise ValueError("timeout_seconds must be finite and positive")
        if self.seed is not None and type(self.seed) is not int:
            raise ValueError("seed must be an integer or None")
        for field_name in ("tool_version", "environment_digest"):
            value = getattr(self, field_name)
            if value is not None and not isinstance(value, str):
                raise ValueError(f"{field_name} must be a string or None")

        # A frozen dataclass alone does not freeze caller-owned mutable values.
        # Capture immutable copies so later list/map mutations cannot change
        # this content-addressed manifest's digest or serialized evidence.
        if not isinstance(self.argv, (tuple, list)) or not all(
                isinstance(arg, str) for arg in self.argv):
            raise ValueError("argv must contain strings")
        object.__setattr__(self, "argv", tuple(self.argv))
        for field_name in ("source_digests", "testbench_digests", "config_digests"):
            incoming = getattr(self, field_name)
            if not isinstance(incoming, (tuple, list)):
                raise ValueError(f"{field_name} must contain path/digest pairs")
            pairs = []
            for pair in incoming:
                if (not isinstance(pair, (tuple, list)) or len(pair) != 2 or
                        not all(isinstance(value, str) and value for value in pair)):
                    raise ValueError(f"{field_name} entries require non-empty path and digest")
                pairs.append(tuple(pair))
            if len({path for path, _digest in pairs}) != len(pairs):
                raise ValueError(f"{field_name} contains duplicate paths")
            object.__setattr__(self, field_name, tuple(pairs))
        if not isinstance(self.metadata, Mapping):
            raise ValueError("metadata must be a string mapping")
        metadata = dict(self.metadata)
        if not all(isinstance(key, str) and isinstance(value, str)
                   for key, value in metadata.items()):
            raise ValueError("metadata keys and values must be strings")
        object.__setattr__(self, "metadata", MappingProxyType(metadata))

    def as_dict(self) -> dict:
        return {
            "schema_version": self.schema_version,
            "tool": self.tool,
            "tool_version": self.tool_version,
            "argv": list(self.argv),
            "source_digests": dict(sorted(self.source_digests)),
            "testbench_digests": dict(sorted(self.testbench_digests)),
            "config_digests": dict(sorted(self.config_digests)),
            "seed": self.seed,
            "timeout_seconds": self.timeout_seconds,
            "environment_digest": self.environment_digest,
            "metadata": dict(sorted(self.metadata.items())),
        }

    @property
    def digest(self) -> str:
        """Full SHA-256 digest of the canonical manifest."""
        return "sha256:" + hashlib.sha256(_canonical_json(self.as_dict())).hexdigest()
