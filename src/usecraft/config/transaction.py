"""Staged config diffs, backups, and safe per-file writes."""

import difflib
import hashlib
import os
import shutil
import stat
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from types import MappingProxyType
from typing import Dict, Mapping, Optional, Sequence, Tuple


@dataclass(frozen=True)
class FileChange:
    """A staged replacement for one existing or new UTF-8 config file."""

    path: Path
    original_digest: Optional[str]
    original_text: Optional[str]
    updated_text: str

    def __post_init__(self):
        if (self.original_digest is None) != (self.original_text is None):
            raise ValueError("original_digest and original_text must both be set or absent")


@dataclass(frozen=True)
class WriteError:
    """One path-specific error encountered while saving a change plan."""

    path: Path
    operation: str
    message: str


@dataclass(frozen=True)
class SaveReport:
    """The exact results of attempting to save a change plan."""

    written: Tuple[Path, ...]
    created_directories: Tuple[Path, ...]
    backups: Tuple[Path, ...]
    errors: Tuple[WriteError, ...]

    @property
    def succeeded(self) -> bool:
        return not self.errors


class _WriteProblem(Exception):
    def __init__(self, path: Path, operation: str, message: str):
        super().__init__(message)
        self.path = path
        self.operation = operation


class ChangePlan:
    """Collect file replacements and apply them only when explicitly requested."""

    def __init__(self):
        self._changes: Dict[Path, FileChange] = {}

    def stage(self, change: FileChange) -> None:
        existing = self._changes.get(change.path)
        if existing is not None:
            if (
                existing.original_digest != change.original_digest
                or existing.original_text != change.original_text
            ):
                raise ValueError(
                    "A staged change for {} must retain its original snapshot".format(
                        change.path
                    )
                )
            change = FileChange(
                path=change.path,
                original_digest=existing.original_digest,
                original_text=existing.original_text,
                updated_text=change.updated_text,
            )
        self._changes[change.path] = change

    def checkpoint(self) -> Mapping[Path, FileChange]:
        """Return an immutable snapshot for screen-local cancellation."""
        return MappingProxyType(dict(self._changes))

    def restore(self, checkpoint: Mapping[Path, FileChange]) -> None:
        """Restore staged changes to a previously captured checkpoint."""
        self._changes = dict(checkpoint)

    def diff(self) -> str:
        chunks = []
        for path in sorted(self._changes, key=str):
            change = self._changes[path]
            before = (
                []
                if change.original_text is None
                else change.original_text.splitlines(keepends=True)
            )
            after = change.updated_text.splitlines(keepends=True)
            from_file = "/dev/null" if change.original_text is None else "a/{}".format(path)
            to_file = "b/{}".format(path)
            chunks.extend(
                difflib.unified_diff(
                    before,
                    after,
                    fromfile=from_file,
                    tofile=to_file,
                    lineterm="",
                )
            )
        return "\n".join(chunks)

    def save(self) -> SaveReport:
        changes = tuple(self._changes[path] for path in sorted(self._changes, key=str))
        preflight_errors = []
        for change in changes:
            try:
                _validate_change(change)
            except _WriteProblem as error:
                preflight_errors.append(
                    WriteError(error.path, error.operation, str(error))
                )
        if preflight_errors:
            return SaveReport((), (), (), tuple(preflight_errors))

        written = []
        created_directories = []
        backups = []
        errors = []

        for change in changes:
            try:
                created_directories.extend(_create_missing_parents(change.path))
                _validate_change(change)

                if change.original_digest is None:
                    _atomic_create(change.path, change.updated_text)
                else:
                    mode = stat.S_IMODE(change.path.stat().st_mode)
                    backup = _create_backup(change.path)
                    backups.append(backup)
                    _validate_change(change)
                    _atomic_replace(change.path, change.updated_text, mode)
                written.append(change.path)
            except _WriteProblem as error:
                errors.append(WriteError(error.path, error.operation, str(error)))
                break
            except OSError as error:
                errors.append(WriteError(change.path, "write", str(error)))
                break

        for path in written:
            self._changes.pop(path, None)

        return SaveReport(
            tuple(written),
            tuple(created_directories),
            tuple(backups),
            tuple(errors),
        )


def _validate_change(change: FileChange) -> None:
    path = change.path
    absolute = path.absolute()
    components = (absolute,) + tuple(absolute.parents)
    for component in components:
        if component.is_symlink():
            raise _WriteProblem(
                path,
                "preflight",
                "Refusing to write through symlink {}".format(component),
            )

    parent = path.parent
    existing_parent = parent
    while not existing_parent.exists():
        existing_parent = existing_parent.parent
    if not existing_parent.is_dir():
        raise _WriteProblem(
            path,
            "preflight",
            "Parent path is not a directory: {}".format(existing_parent),
        )

    if change.original_digest is None:
        if path.exists():
            raise _WriteProblem(
                path,
                "preflight",
                "New target already exists: {}".format(path),
            )
        return

    if not path.is_file():
        raise _WriteProblem(
            path,
            "preflight",
            "Staged file no longer exists as a regular file: {}".format(path),
        )
    try:
        current_digest = hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError as error:
        raise _WriteProblem(path, "preflight", str(error)) from error
    if current_digest != change.original_digest:
        raise _WriteProblem(
            path,
            "preflight",
            "File changed after staging: {}".format(path),
        )


def _create_missing_parents(path: Path) -> Tuple[Path, ...]:
    missing = []
    current = path.parent
    while not current.exists():
        missing.append(current)
        current = current.parent
    if current.is_symlink() or not current.is_dir():
        raise _WriteProblem(
            path,
            "mkdir",
            "Parent path is not a safe directory: {}".format(current),
        )

    created = []
    for directory in reversed(missing):
        try:
            directory.mkdir(mode=0o755)
            created.append(directory)
        except FileExistsError:
            if directory.is_symlink() or not directory.is_dir():
                raise _WriteProblem(
                    path,
                    "mkdir",
                    "Parent path changed while saving: {}".format(directory),
                )
        except OSError as error:
            raise _WriteProblem(path, "mkdir", str(error)) from error
    return tuple(created)


def _create_backup(path: Path) -> Path:
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    suffix = 0
    while True:
        collision_suffix = "" if suffix == 0 else "-{}".format(suffix)
        backup = path.with_name(
            ".usecraft-{}-{}{}.bak".format(
                path.name,
                timestamp,
                collision_suffix,
            )
        )
        if not backup.exists() and not backup.is_symlink():
            break
        suffix += 1
    try:
        shutil.copy2(path, backup)
    except OSError as error:
        raise _WriteProblem(path, "backup", str(error)) from error
    return backup


def _write_temporary(path: Path, contents: str) -> Path:
    descriptor, temporary_name = tempfile.mkstemp(
        prefix="." + path.name + ".usecraft-",
        dir=str(path.parent),
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="") as stream:
            stream.write(contents)
            stream.flush()
            os.fsync(stream.fileno())
    except OSError:
        temporary.unlink(missing_ok=True)
        raise
    return temporary


def _atomic_replace(path: Path, contents: str, mode: int) -> None:
    temporary = _write_temporary(path, contents)
    try:
        os.chmod(temporary, mode)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _atomic_create(path: Path, contents: str) -> None:
    temporary = _write_temporary(path, contents)
    try:
        os.chmod(temporary, 0o644)
        os.link(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
