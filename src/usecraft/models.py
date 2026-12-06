"""Immutable domain objects shared by the Portage, config, and UI layers."""

from dataclasses import dataclass
from typing import FrozenSet, Mapping, Optional


@dataclass(frozen=True)
class PackageVersion:
    """One package version from one configured repository."""

    cpv: str
    repository: Optional[str]
    description: str


@dataclass(frozen=True)
class PackageMetadata:
    """USE metadata for a selected package version."""

    version: PackageVersion
    declared_flags: FrozenSet[str]
    expand_groups: Mapping[str, FrozenSet[str]]


@dataclass(frozen=True)
class FlagSetting:
    """An explicitly enabled or disabled USE flag."""

    name: str
    enabled: bool
