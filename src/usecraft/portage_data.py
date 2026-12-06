"""Read-only discovery of package versions and USE metadata through Portage."""

from dataclasses import replace
from threading import RLock
from types import MappingProxyType
from typing import FrozenSet, Mapping, Protocol, Sequence, Tuple

from usecraft.models import PackageMetadata, PackageVersion


class PortageCatalogError(RuntimeError):
    """Raised when configured Portage metadata cannot be read."""


class PortageDataSource(Protocol):
    """Small boundary around the system Portage APIs."""

    def all_versions(self) -> Sequence[PackageVersion]:
        ...

    def description(self, version: PackageVersion) -> str:
        ...

    def iuse(self, version: PackageVersion) -> str:
        ...

    def use_expand_variables(self) -> Sequence[str]:
        ...

    def use_expand_unprefixed_variables(self) -> Sequence[str]:
        ...

    def use_expand_values(self, variable: str) -> Sequence[str]:
        ...

    def atom_matches(self, atom: str, version: PackageVersion) -> bool:
        ...

    def package_atom(self, version: PackageVersion) -> str:
        ...

    def package_atom(self, version: PackageVersion) -> str:
        ...

    def package_atom(self, version: PackageVersion) -> str:
        ...


class PortageCatalog(Protocol):
    """Consumer-facing interface for repository and USE flag discovery."""

    def search_packages(self, query: str) -> Sequence[PackageVersion]:
        ...

    def package_metadata(self, version: PackageVersion) -> PackageMetadata:
        ...

    def use_expand_variables(self) -> Sequence[str]:
        ...

    def use_expand_unprefixed_variables(self) -> Sequence[str]:
        ...

    def expand_flag_name(self, variable: str, value: str) -> str:
        ...

    def global_use_flags(self) -> Sequence[str]:
        ...

    def use_expand_values(self, variable: str) -> Sequence[str]:
        ...

    def atom_matches(self, atom: str, version: PackageVersion) -> bool:
        ...

    def package_atom(self, version: PackageVersion) -> str:
        ...

    def package_atom(self, version: PackageVersion) -> str:
        ...

    def package_atom(self, version: PackageVersion) -> str:
        ...


class SystemPortageCatalog:
    """Portage metadata catalog with an injectable source for tests."""

    def __init__(self, source: PortageDataSource):
        self._source = source
        self._lock = RLock()
        self._versions = None
        self._metadata = {}
        self._expand_variables = None
        self._unprefixed_variables = None
        self._global_use_flags = None
        self._expand_values = {}

    @classmethod
    def from_system(cls):
        """Create a catalog using the system's configured Portage trees."""
        try:
            import portage

            return cls(_SystemPortageSource(portage))
        except Exception as error:
            raise PortageCatalogError(
                "Unable to initialize Portage metadata: {}".format(error)
            ) from error

    def _all_versions(self) -> Tuple[PackageVersion, ...]:
        with self._lock:
            if self._versions is None:
                try:
                    self._versions = tuple(self._source.all_versions())
                except Exception as error:
                    raise PortageCatalogError(
                        "Unable to enumerate configured Portage repositories: "
                        "{}".format(error)
                    ) from error
            return self._versions

    def search_packages(self, query: str) -> Tuple[PackageVersion, ...]:
        """Return repository-aware matches, preserving Portage's result order."""
        needle = query.strip().casefold()
        if not needle:
            return ()

        matches = []
        for version in self._all_versions():
            description = version.description
            if needle not in version.cpv.casefold() and (
                version.repository is None
                or needle not in version.repository.casefold()
            ):
                continue
            if not description:
                description = self._source.description(version)
            matches.append(replace(version, description=description))
        return tuple(matches)

    def package_metadata(self, version: PackageVersion) -> PackageMetadata:
        """Return cached, normalized IUSE and USE_EXPAND metadata."""
        key = (version.cpv, version.repository)
        with self._lock:
            cached = self._metadata.get(key)
            if cached is not None:
                return cached

            try:
                iuse = self._source.iuse(version)
            except Exception as error:
                raise PortageCatalogError(
                    "Unable to read IUSE for {}::{}: {}".format(
                        version.cpv, version.repository or "", error
                    )
                ) from error

            flags = frozenset(
                token[1:] if token[:1] in ("+", "-") else token
                for token in iuse.split()
                if token.lstrip("+-")
            )
            groups = self._groups_for_flags(flags)
            metadata = PackageMetadata(
                version=version,
                declared_flags=flags,
                expand_groups=MappingProxyType(
                    {name: frozenset(values) for name, values in groups.items()}
                ),
            )
            self._metadata[key] = metadata
            return metadata

    def use_expand_variables(self) -> Tuple[str, ...]:
        with self._lock:
            if self._expand_variables is None:
                values = set(self._source.use_expand_variables())
                values.update(self._source.use_expand_unprefixed_variables())
                self._expand_variables = tuple(sorted(values))
            return self._expand_variables

    def use_expand_unprefixed_variables(self) -> Tuple[str, ...]:
        with self._lock:
            if self._unprefixed_variables is None:
                self._unprefixed_variables = tuple(
                    sorted(set(self._source.use_expand_unprefixed_variables()))
                )
            return self._unprefixed_variables

    def expand_flag_name(self, variable: str, value: str) -> str:
        """Map one USE_EXPAND value to its package.use flag spelling."""
        if variable not in self.use_expand_variables():
            raise ValueError("Unknown USE_EXPAND variable: {}".format(variable))
        if variable in self.use_expand_unprefixed_variables():
            return value
        return "{}_{}".format(variable.lower(), value)

    def global_use_flags(self) -> Tuple[str, ...]:
        """Return declared ordinary USE flags, excluding expanded values."""
        with self._lock:
            if self._global_use_flags is not None:
                return self._global_use_flags

            flags = set()
            for version in self._all_versions():
                flags.update(self.package_metadata(version).declared_flags)

            for variable in self.use_expand_variables():
                if variable in self.use_expand_unprefixed_variables():
                    flags.difference_update(self.use_expand_values(variable))
                else:
                    prefix = variable.lower() + "_"
                    flags = {flag for flag in flags if not flag.startswith(prefix)}

            self._global_use_flags = tuple(sorted(flags))
            return self._global_use_flags

    def use_expand_values(self, variable: str) -> Tuple[str, ...]:
        """Return profile values plus values observed in repository IUSE."""
        if variable not in self.use_expand_variables():
            raise ValueError("Unknown USE_EXPAND variable: {}".format(variable))
        with self._lock:
            cached = self._expand_values.get(variable)
            if cached is not None:
                return cached

            values = set(self._source.use_expand_values(variable))
            if variable not in self.use_expand_unprefixed_variables():
                prefix = variable.lower() + "_"
                for version in self._all_versions():
                    for flag in self.package_metadata(version).declared_flags:
                        if flag.startswith(prefix):
                            values.add(flag[len(prefix) :])

            result = tuple(sorted(values))
            self._expand_values[variable] = result
            return result

    def atom_matches(self, atom: str, version: PackageVersion) -> bool:
        """Delegate atom parsing/matching to the Portage data source."""
        return self._source.atom_matches(atom, version)

    def package_atom(self, version: PackageVersion) -> str:
        """Return the version-free category/package atom from Portage."""
        return self._source.package_atom(version)

    def package_atom(self, version: PackageVersion) -> str:
        """Return the version-free category/package atom from Portage."""
        return self._source.package_atom(version)

    def package_atom(self, version: PackageVersion) -> str:
        """Return the version-free category/package atom from Portage."""
        return self._source.package_atom(version)

    def _groups_for_flags(self, flags: FrozenSet[str]) -> Mapping[str, set]:
        groups = {}
        unprefixed = set(self.use_expand_unprefixed_variables())
        variables = self.use_expand_variables()

        for variable in variables:
            if variable in unprefixed:
                values = set(self._source.use_expand_values(variable))
                group_flags = flags.intersection(values)
            else:
                prefix = variable.lower() + "_"
                group_flags = {
                    flag[len(prefix) :]
                    for flag in flags
                    if flag.startswith(prefix) and len(flag) > len(prefix)
                }
            if group_flags:
                groups[variable] = group_flags
        return groups


class _SystemPortageSource:
    """Read-only adapter over the configured Portage porttree database."""

    def __init__(self, portage):
        self._portage = portage
        self._trees = portage.create_trees()
        self._root = portage.settings["EROOT"]
        self._portdb = self._trees[self._root]["porttree"].dbapi
        self._repositories = tuple(self._portdb.repositories)
        self._settings = portage.settings
        if not self._repositories:
            raise PortageCatalogError("No configured Portage repositories found")

    def all_versions(self) -> Sequence[PackageVersion]:
        versions = []
        for repository in self._repositories:
            categories = self._portdb.cp_all(
                trees=[repository.location],
                sort=True,
            )
            for cp in categories:
                for cpv in self._portdb.cp_list(cp, mytree=repository.location):
                    versions.append(PackageVersion(cpv, repository.name, ""))
        return tuple(versions)

    def description(self, version: PackageVersion) -> str:
        return self._portdb.aux_get(
            version.cpv,
            ["DESCRIPTION"],
            myrepo=version.repository,
        )[0]

    def iuse(self, version: PackageVersion) -> str:
        return self._portdb.aux_get(
            version.cpv,
            ["IUSE"],
            myrepo=version.repository,
        )[0]

    def use_expand_variables(self) -> Sequence[str]:
        return tuple(self._settings.get("USE_EXPAND", "").split())

    def use_expand_unprefixed_variables(self) -> Sequence[str]:
        return tuple(self._settings.get("USE_EXPAND_UNPREFIXED", "").split())

    def use_expand_values(self, variable: str) -> Sequence[str]:
        key = "USE_EXPAND_VALUES_" + variable
        return tuple(self._settings.get(key, "").split())

    def atom_matches(self, atom: str, version: PackageVersion) -> bool:
        from portage.dep import match_from_list

        candidate = version.cpv
        if version.repository:
            candidate += "::" + version.repository
        try:
            return bool(match_from_list(atom, [candidate]))
        except self._portage.exception.InvalidAtom:
            return False

    def package_atom(self, version: PackageVersion) -> str:
        return self._portage.cpv_getkey(version.cpv)

    def package_atom(self, version: PackageVersion) -> str:
        return self._portage.cpv_getkey(version.cpv)

    def package_atom(self, version: PackageVersion) -> str:
        return self._portage.cpv_getkey(version.cpv)
