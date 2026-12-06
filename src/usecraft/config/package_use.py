"""Line-preserving reader and editor for package.use files and fragments."""

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Mapping, Optional, Sequence, Tuple

from usecraft.config.document import LineDocument, split_line_ending
from usecraft.models import FlagSetting, PackageVersion
from usecraft.portage_data import PortageCatalog


_FLAG_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_+-]*$")
_GROUP_NAME_RE = re.compile(r"^[A-Za-z0-9_]+$")
_GROUP_WILDCARD_RE = re.compile(r"^[A-Za-z0-9_]+_\*$")


class PackageUsePathError(ValueError):
    """Raised when the package.use path is not a file, directory, or missing."""


class StalePackageUseEntry(ValueError):
    """Raised when an entry no longer matches the source line it was parsed from."""


@dataclass(frozen=True)
class PackageUseEntry:
    """One parsed package.use row and its source location."""

    path: Path
    line_number: int
    atom: str
    settings: Tuple[FlagSetting, ...]
    raw_line: str
    _line_index: int = field(repr=False, compare=False)
    _group_markers: Mapping[str, str] = field(
        default_factory=dict,
        repr=False,
        compare=False,
    )


class PackageUseDocument:
    """A package.use file represented as editable, line-preserving rows."""

    def __init__(self, path: Path, text: str):
        self.path = path
        self._document = LineDocument(text)
        self._entries = self._parse_entries()

    @property
    def entries(self) -> Tuple[PackageUseEntry, ...]:
        return tuple(self._entries)

    def matching_entries(
        self,
        version: PackageVersion,
        catalog: PortageCatalog,
    ) -> Tuple[PackageUseEntry, ...]:
        return tuple(
            entry
            for entry in self._entries
            if catalog.atom_matches(entry.atom, version)
        )

    def set_entry_flags(
        self,
        entry: PackageUseEntry,
        changes: Mapping[str, bool],
    ) -> str:
        self._validate_entry_is_current(entry)
        for name in changes:
            _validate_flag_name(name, changes[name])

        line = self._document.lines()[entry._line_index]
        content, ending = split_line_ending(line)
        body, comment = _split_comment(content)
        leading = body[: len(body) - len(body.lstrip())]
        trailing = body[len(body.rstrip()) :]
        tokens = body.strip().split()
        atom = tokens[0]
        current, group_markers = _parse_tokens(tokens[1:])
        updated = _apply_flag_changes(current, changes)
        replacement = (
            leading
            + _render_tokens(atom, updated, group_markers)
            + trailing
            + comment
            + ending
        )
        self._document.replace_line(entry._line_index, replacement)
        self._entries = self._parse_entries()
        return self._document.render()

    def append_entry(
        self,
        atom: str,
        settings: Sequence[FlagSetting],
    ) -> str:
        _validate_atom(atom)
        for setting in settings:
            _validate_flag_name(setting.name, setting.enabled)
        self._document.append_line(_render_tokens(atom, settings, {}))
        self._entries = self._parse_entries()
        return self._document.render()

    def render(self) -> str:
        return self._document.render()

    def _parse_entries(self) -> Tuple[PackageUseEntry, ...]:
        entries = []
        for line_index, raw_line in enumerate(self._document.lines()):
            content, _ = split_line_ending(raw_line)
            body, _ = _split_comment(content)
            tokens = body.split()
            if not tokens:
                continue
            atom = tokens[0]
            settings, group_markers = _parse_tokens(tokens[1:])
            entries.append(
                PackageUseEntry(
                    path=self.path,
                    line_number=line_index + 1,
                    atom=atom,
                    settings=settings,
                    raw_line=raw_line,
                    _line_index=line_index,
                    _group_markers=group_markers,
                )
            )
        return tuple(entries)

    def _validate_entry_is_current(self, entry: PackageUseEntry) -> None:
        lines = self._document.lines()
        if entry.path != self.path or entry._line_index >= len(lines):
            raise StalePackageUseEntry("Package.use entry is no longer in this document")
        if lines[entry._line_index] != entry.raw_line:
            raise StalePackageUseEntry(
                "Package.use line {} changed after it was read".format(
                    entry.line_number
                )
            )


class PackageUseStore:
    """A file, fragment directory, or not-yet-created package.use location."""

    def __init__(
        self,
        path: Path,
        kind: str,
        documents: Mapping[Path, PackageUseDocument],
    ):
        self.path = path
        self.kind = kind
        self.documents: Dict[Path, PackageUseDocument] = dict(documents)
        self.migration_suggestion = kind == "file"

    @property
    def entries(self) -> Tuple[PackageUseEntry, ...]:
        return tuple(
            entry
            for document in self.documents.values()
            for entry in document.entries
        )

    def matching_entries(
        self,
        version: PackageVersion,
        catalog: PortageCatalog,
    ) -> Tuple[PackageUseEntry, ...]:
        return tuple(
            entry
            for document in self.documents.values()
            for entry in document.matching_entries(version, catalog)
        )

    def add_entry(
        self,
        atom: str,
        settings: Sequence[FlagSetting],
    ) -> Mapping[Path, str]:
        target = self.path if self.kind == "file" else self.path / "usecraft"
        document = self.documents.get(target)
        if document is None:
            document = PackageUseDocument(target, "")
            self.documents[target] = document
        return {target: document.append_entry(atom, settings)}

    def resolve_all(
        self,
        entries: Sequence[PackageUseEntry],
        changes: Mapping[str, bool],
    ) -> Mapping[Path, str]:
        by_path: Dict[Path, list] = {}
        for entry in entries:
            by_path.setdefault(entry.path, []).append(entry)

        updated = {}
        for path, path_entries in by_path.items():
            document = self.documents[path]
            for entry in sorted(path_entries, key=lambda value: value._line_index):
                current = next(
                    current_entry
                    for current_entry in document.entries
                    if current_entry._line_index == entry._line_index
                )
                document.set_entry_flags(current, changes)
            updated[path] = document.render()
        return updated


def parse_package_use(path: Path, text: str) -> PackageUseDocument:
    """Parse a package.use fragment without changing its original text."""
    return PackageUseDocument(path, text)


def load_package_use(path: Path) -> PackageUseStore:
    """Load a package.use regular file, fragment directory, or missing location."""
    if path.is_file():
        return PackageUseStore(
            path,
            "file",
            {path: parse_package_use(path, _read_text(path))},
        )

    if path.is_dir():
        documents = {}
        try:
            children = sorted(path.iterdir(), key=lambda child: child.name)
            for child in children:
                if child.name.startswith(".") or child.name.endswith("~"):
                    continue
                if child.is_file():
                    documents[child] = parse_package_use(child, _read_text(child))
        except OSError as error:
            raise PackageUsePathError(
                "Unable to read package.use directory {}: {}".format(path, error)
            ) from error
        return PackageUseStore(path, "directory", documents)

    if not path.exists():
        return PackageUseStore(path, "missing", {})

    raise PackageUsePathError(
        "package.use must be a regular file or directory: {}".format(path)
    )


def _read_text(path: Path) -> str:
    with path.open("r", encoding="utf-8", newline="") as stream:
        return stream.read()


def _split_comment(line: str) -> Tuple[str, str]:
    for index, character in enumerate(line):
        if character == "#" and (index == 0 or line[index - 1].isspace()):
            start = index
            while start > 0 and line[start - 1].isspace():
                start -= 1
            return line[:start], line[start:]
    return line, ""


def _parse_tokens(
    tokens: Sequence[str],
) -> Tuple[Tuple[FlagSetting, ...], Mapping[str, str]]:
    settings = []
    group_markers = {}
    current_prefix = ""
    for token in tokens:
        if token.endswith(":") and len(token) > 1:
            variable = token[:-1]
            if not _GROUP_NAME_RE.fullmatch(variable):
                raise ValueError("Invalid USE_EXPAND group: {!r}".format(variable))
            current_prefix = variable.lower() + "_"
            group_markers[current_prefix] = variable
            continue

        if token == "-*":
            settings.append(
                FlagSetting(current_prefix + "*", False)
                if current_prefix
                else FlagSetting("*", False)
            )
            continue

        if token.startswith("-"):
            name, enabled = token[1:], False
        elif token.startswith("+"):
            name, enabled = token[1:], True
        else:
            name, enabled = token, True
        if current_prefix:
            name = current_prefix + name
        _validate_flag_name(name, enabled)
        settings.append(FlagSetting(name, enabled))
    return tuple(settings), group_markers


def _render_tokens(
    atom: str,
    settings: Sequence[FlagSetting],
    group_markers: Mapping[str, str],
) -> str:
    tokens = [atom]
    active_prefix = None
    prefixes = sorted(group_markers, key=len, reverse=True)
    for setting in settings:
        prefix = next(
            (candidate for candidate in prefixes if setting.name.startswith(candidate)),
            None,
        )
        if prefix is None:
            active_prefix = None
            tokens.append(_serialize_flag(setting))
            continue

        if active_prefix != prefix:
            tokens.append(group_markers[prefix] + ":")
            active_prefix = prefix
        value = setting.name[len(prefix) :]
        if value == "*":
            if setting.enabled:
                raise ValueError("A USE_EXPAND group wildcard cannot be enabled")
            tokens.append("-*")
        else:
            tokens.append(("-" if not setting.enabled else "") + value)
    return " ".join(tokens)


def _validate_flag_name(name: str, enabled: bool) -> None:
    if name == "*" and not enabled:
        return
    if _GROUP_WILDCARD_RE.fullmatch(name) and not enabled:
        return
    if not _FLAG_RE.fullmatch(name):
        raise ValueError("Invalid USE flag name: {!r}".format(name))


def _validate_atom(atom: str) -> None:
    if not atom or any(character.isspace() for character in atom) or "#" in atom:
        raise ValueError("Invalid package atom: {!r}".format(atom))


def _serialize_flag(setting: FlagSetting) -> str:
    _validate_flag_name(setting.name, setting.enabled)
    if setting.name == "*":
        return "-*"
    return setting.name if setting.enabled else "-" + setting.name


def _apply_flag_changes(
    current: Sequence[FlagSetting],
    changes: Mapping[str, bool],
) -> Tuple[FlagSetting, ...]:
    result = []
    seen = set()
    for setting in current:
        if setting.name not in changes:
            result.append(setting)
        elif setting.name not in seen:
            result.append(FlagSetting(setting.name, changes[setting.name]))
            seen.add(setting.name)
    for name, enabled in changes.items():
        if name not in seen:
            result.append(FlagSetting(name, enabled))
    return tuple(result)
