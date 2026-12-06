"""Package/version search and per-package USE flag editing screens."""

import hashlib
import re
from pathlib import Path
from typing import Dict, Mapping, Optional, Sequence, Tuple

from textual import work
from textual.app import ComposeResult
from textual.containers import HorizontalGroup
from textual.screen import ModalScreen, Screen
from textual.widgets import Button, DataTable, Footer, Header, Input, Static
from textual.worker import get_current_worker

from usecraft.config.package_use import (
    PackageUseEntry,
    PackageUsePathError,
    PackageUseStore,
    load_package_use,
)
from usecraft.config.transaction import ChangePlan, FileChange
from usecraft.models import FlagSetting, PackageMetadata, PackageVersion
from usecraft.portage_data import PortageCatalog
from usecraft.ui.selection import selected_row_value


_FLAG_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_+-]*$")


class PackageSearchScreen(Screen):
    """Search all configured repositories and select a package version."""

    BINDINGS = [("escape", "cancel", "Back")]

    CSS = """
    #package-results {
        height: 1fr;
        min-height: 5;
    }

    #package-search-row,
    #package-search-actions {
        height: 3;
    }

    #package-query {
        width: 1fr;
    }

    #search-status {
        height: 1;
    }
    """

    def __init__(
        self,
        catalog: PortageCatalog,
        config_root: Path,
        change_plan: ChangePlan,
    ):
        super().__init__()
        self.catalog = catalog
        self.config_root = Path(config_root)
        self.change_plan = change_plan
        self.package_use_path = self.config_root / "package.use"
        self.status_message = ""
        self.search_error = ""
        self.search_results: Tuple[PackageVersion, ...] = ()
        self._request_id = 0
        self._versions_by_key: Dict[str, PackageVersion] = {}
        self.package_use_store: Optional[PackageUseStore] = None
        self.originals: Dict[Path, Tuple[Optional[str], Optional[str]]] = {}
        self.package_use_error = ""
        self._load_package_use_state()

    def _load_package_use_state(self) -> None:
        try:
            self.package_use_store = load_package_use(self.package_use_path)
            for path, document in self.package_use_store.documents.items():
                text = document.render()
                digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
                self.originals[path] = (digest, text)

            for path, change in self.change_plan.checkpoint().items():
                if not self._is_package_use_path(path):
                    continue
                from usecraft.config.package_use import parse_package_use

                self.package_use_store.documents[path] = parse_package_use(
                    path, change.updated_text
                )
                self.originals[path] = (
                    change.original_digest,
                    change.original_text,
                )
        except (OSError, UnicodeDecodeError, PackageUsePathError, ValueError) as error:
            self.package_use_error = str(error)

    def _is_package_use_path(self, path: Path) -> bool:
        if self.package_use_store is None:
            return False
        if self.package_use_store.kind == "file":
            return path == self.package_use_path
        return path.parent == self.package_use_path

    def compose(self) -> ComposeResult:
        yield Header()
        yield Static("Search Portage packages and versions")
        with HorizontalGroup(id="package-search-row"):
            yield Input(
                placeholder="Search category/package",
                id="package-query",
            )
            yield Button("Search", id="search-packages")
        yield DataTable(id="package-results")
        with HorizontalGroup(id="package-search-actions"):
            yield Button("Select package/version", id="select-package")
            yield Button("Back", id="cancel-package-search")
        yield Static("", id="search-status")
        yield Footer()

    def on_mount(self) -> None:
        table = self.query_one("#package-results", DataTable)
        table.add_column("Package version", key="cpv")
        table.add_column("Repository", key="repository")
        table.add_column("Description", key="description")
        table.cursor_type = "row"
        if self.package_use_error:
            self._set_status("Cannot read package.use: " + self.package_use_error)
        else:
            self._set_status("Enter a category/package name and search.")
        self.query_one("#package-query", Input).focus()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "package-query":
            self._start_search(event.value)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "search-packages":
            self._start_search(self.query_one("#package-query", Input).value)
        elif event.button.id == "select-package":
            self._select_package()
        elif event.button.id == "cancel-package-search":
            self.action_cancel()

    def _start_search(self, query: str) -> None:
        query = query.strip()
        self._request_id += 1
        request_id = self._request_id
        self.search_results = ()
        self.search_error = ""
        self._versions_by_key.clear()
        self.query_one("#package-results", DataTable).clear()
        if not query:
            self._set_status("Enter a category/package name and search.")
            return
        self._set_status("Searching configured Portage repositories…")
        self.search_catalog(query, request_id)

    @work(thread=True, exclusive=True)
    def search_catalog(self, query: str, request_id: int) -> None:
        worker = get_current_worker()
        try:
            versions = tuple(self.catalog.search_packages(query))
        except Exception as error:
            if not worker.is_cancelled:
                self.app.call_from_thread(
                    self._show_search_error,
                    request_id,
                    str(error),
                )
            return
        if not worker.is_cancelled:
            self.app.call_from_thread(
                self._populate_results,
                request_id,
                versions,
            )

    def _populate_results(
        self,
        request_id: int,
        versions: Sequence[PackageVersion],
    ) -> None:
        if request_id != self._request_id:
            return
        table = self.query_one("#package-results", DataTable)
        table.clear()
        self.search_results = tuple(versions)
        self._versions_by_key.clear()
        for version in self.search_results:
            row_key = _version_row_key(version)
            self._versions_by_key[row_key] = version
            table.add_row(
                version.cpv,
                version.repository or "",
                version.description,
                key=row_key,
            )
        self._set_status(
            "Found {} package version(s).".format(len(self.search_results))
        )

    def _show_search_error(self, request_id: int, message: str) -> None:
        if request_id != self._request_id:
            return
        self.search_results = ()
        self._versions_by_key.clear()
        self.query_one("#package-results", DataTable).clear()
        self.search_error = message
        self._set_status("Package search failed: " + message)

    def _select_package(self) -> None:
        if self.package_use_store is None:
            self._set_status("Cannot edit package.use: " + self.package_use_error)
            return
        table = self.query_one("#package-results", DataTable)
        row_value = selected_row_value(table)
        version = self._versions_by_key.get(row_value) if row_value else None
        if version is None:
            self._set_status("Select a package version first.")
            return
        self.app.push_screen(
            PackageFlagsScreen(
                catalog=self.catalog,
                version=version,
                package_use_store=self.package_use_store,
                originals=self.originals,
                change_plan=self.change_plan,
            )
        )

    def action_cancel(self) -> None:
        self.app.pop_screen()

    def _set_status(self, message: str) -> None:
        self.status_message = message
        self.query_one("#search-status", Static).update(message)


class PackageFlagsScreen(Screen):
    """Edit declared, current, and custom flags for one selected package version."""

    BINDINGS = [
        ("space", "toggle_selected_flag", "Toggle flag"),
        ("escape", "cancel", "Back"),
    ]

    CSS = """
    #package-use-entries,
    #package-flags-table {
        width: 1fr;
        height: 1fr;
        min-height: 3;
    }

    #package-tables {
        height: 1fr;
        min-height: 5;
    }

    #package-scope-actions,
    #package-entry-actions,
    #package-custom-row,
    #package-final-actions {
        height: 3;
    }

    #custom-flag-name {
        width: 1fr;
    }

    #package-status,
    #package-use-migration,
    #package-conflicts,
    #target-atom {
        height: 1;
    }
    """

    def __init__(
        self,
        catalog: PortageCatalog,
        version: PackageVersion,
        package_use_store: PackageUseStore,
        originals: Mapping[Path, Tuple[Optional[str], Optional[str]]],
        change_plan: ChangePlan,
    ):
        super().__init__()
        self.catalog = catalog
        self.version = version
        self.package_use_store = package_use_store
        self.originals = originals
        self.change_plan = change_plan
        self._checkpoint = change_plan.checkpoint()
        self.metadata: Optional[PackageMetadata] = None
        self._matching_entries: Tuple[PackageUseEntry, ...] = ()
        self._entry_by_key: Dict[str, PackageUseEntry] = {}
        self._flag_state: Dict[str, Optional[bool]] = {}
        self._flag_by_row_key: Dict[str, str] = {}
        self._touched = set()
        self._editing_entry: Optional[PackageUseEntry] = None
        self._scope = "version"
        self.target_atom = _version_atom(version)
        self.status_message = ""
        self.conflict_message = ""
        self.migration_notice = ""
        if package_use_store.migration_suggestion:
            self.migration_notice = (
                "package.use is a file; edits stay here. Create package.use/ and move "
                "this file into it to use fragments."
            )

    def compose(self) -> ComposeResult:
        yield Header()
        yield Static(
            "{} ({})".format(self.version.cpv, self.version.repository or "default repo"),
            id="package-title",
        )
        with HorizontalGroup(id="package-scope-actions"):
            yield Button("Version-specific", id="scope-version")
            yield Button("Package-wide", id="scope-package")
        yield Static("Target atom: " + self.target_atom, id="target-atom")
        yield Static(self.migration_notice, id="package-use-migration")
        yield Static("", id="package-conflicts")
        with HorizontalGroup(id="package-tables"):
            yield DataTable(id="package-use-entries")
            yield DataTable(id="package-flags-table")
        with HorizontalGroup(id="package-entry-actions"):
            yield Button("Edit selected entry", id="edit-selected-entry")
            yield Button("Resolve all duplicates", id="resolve-all-entries")
        with HorizontalGroup(id="package-custom-row"):
            yield Input(placeholder="Custom USE flag", id="custom-flag-name")
            yield Button("Add flag", id="add-custom-flag")
        yield Static("", id="package-status")
        with HorizontalGroup(id="package-final-actions"):
            yield Button("Stage flags", id="stage-package-flags")
            yield Button("Back", id="cancel-package")
        yield Footer()

    def on_mount(self) -> None:
        entries_table = self.query_one("#package-use-entries", DataTable)
        entries_table.add_column("Location", key="location")
        entries_table.add_column("Atom", key="atom")
        entries_table.add_column("Flags", key="flags")
        entries_table.cursor_type = "row"

        flags_table = self.query_one("#package-flags-table", DataTable)
        flags_table.add_column("USE flag", key="flag")
        flags_table.add_column("State", key="state")
        flags_table.cursor_type = "row"

        self.query_one("#target-atom", Static).update("Target atom: " + self.target_atom)
        if self.migration_notice:
            self.query_one("#package-use-migration", Static).update(
                self.migration_notice
            )
        self._set_status("Loading package flags…")
        self.load_package_details()

    @work(thread=True, exclusive=True)
    def load_package_details(self) -> None:
        worker = get_current_worker()
        try:
            metadata = self.catalog.package_metadata(self.version)
            entries = self.package_use_store.matching_entries(
                self.version,
                self.catalog,
            )
        except Exception as error:
            if not worker.is_cancelled:
                self.app.call_from_thread(self._set_status, str(error))
            return
        if not worker.is_cancelled:
            self.app.call_from_thread(
                self._populate_package_details,
                metadata,
                entries,
            )

    def _populate_package_details(
        self,
        metadata: PackageMetadata,
        entries: Sequence[PackageUseEntry],
    ) -> None:
        self.metadata = metadata
        self._matching_entries = tuple(entries)
        self._populate_entries_table()

        exact_entries = [
            entry for entry in self._matching_entries if entry.atom == self.target_atom
        ]
        if len(exact_entries) == 1:
            self._editing_entry = exact_entries[0]
            base_entry = exact_entries[0]
        elif self._matching_entries:
            self._editing_entry = None
            base_entry = self._matching_entries[0]
        else:
            self._editing_entry = None
            base_entry = None
        self._set_flag_state(base_entry)
        self._populate_flags_table()
        self._set_conflict_message()
        self._set_status(
            "{} matching package.use row(s).".format(len(self._matching_entries))
        )

    def _populate_entries_table(self) -> None:
        table = self.query_one("#package-use-entries", DataTable)
        table.clear()
        self._entry_by_key.clear()
        for index, entry in enumerate(self._matching_entries):
            row_key = "entry:{}".format(index)
            self._entry_by_key[row_key] = entry
            table.add_row(
                "{}:{}".format(entry.path.name, entry.line_number),
                entry.atom,
                " ".join(_format_flag(setting) for setting in entry.settings),
                key=row_key,
            )

    def _set_flag_state(self, entry: Optional[PackageUseEntry]) -> None:
        names = set(self.metadata.declared_flags if self.metadata else ())
        for current_entry in self._matching_entries:
            names.update(setting.name for setting in current_entry.settings)
        self._flag_state = {name: None for name in names}
        if entry is not None:
            for setting in entry.settings:
                self._flag_state[setting.name] = setting.enabled
        self._touched.clear()

    def _populate_flags_table(self) -> None:
        table = self.query_one("#package-flags-table", DataTable)
        table.clear()
        self._flag_by_row_key.clear()
        for name in sorted(self._flag_state):
            row_key = "flag:" + name
            self._flag_by_row_key[row_key] = name
            table.add_row(name, _flag_state_label(self._flag_state[name]), key=row_key)

    def _set_conflict_message(self) -> None:
        atom_counts = {}
        for entry in self._matching_entries:
            atom_counts[entry.atom] = atom_counts.get(entry.atom, 0) + 1
        duplicates = [atom for atom, count in atom_counts.items() if count > 1]
        details = []
        if duplicates:
            for entry in self._matching_entries:
                if entry.atom in duplicates:
                    flags = " ".join(
                        _format_flag(setting) for setting in entry.settings
                    ) or "(no flags)"
                    details.append(
                        "{} at {}:{} => {}".format(
                            entry.atom,
                            entry.path,
                            entry.line_number,
                            flags,
                        )
                    )
            message = "Duplicate atom entries: " + "; ".join(details)
        elif len(self._matching_entries) > 1:
            details = [
                "{} at {}:{} => {}".format(
                    entry.atom,
                    entry.path,
                    entry.line_number,
                    " ".join(_format_flag(setting) for setting in entry.settings)
                    or "(no flags)",
                )
                for entry in self._matching_entries
            ]
            message = "Multiple atoms match this package version: " + "; ".join(details)
        else:
            message = ""
        self.conflict_message = message
        self.query_one("#package-conflicts", Static).update(message)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        button_id = event.button.id
        if button_id == "scope-version":
            self._set_scope("version")
        elif button_id == "scope-package":
            self._set_scope("package")
        elif button_id == "edit-selected-entry":
            self._edit_selected_entry()
        elif button_id == "resolve-all-entries":
            self._request_resolve_all()
        elif button_id == "add-custom-flag":
            self._add_custom_flag()
        elif button_id == "stage-package-flags":
            self._stage_flags()
        elif button_id == "cancel-package":
            self.action_cancel()

    def action_toggle_selected_flag(self) -> None:
        if self.metadata is None:
            return
        if getattr(self.focused, "id", None) != "package-flags-table":
            return
        table = self.query_one("#package-flags-table", DataTable)
        row_key = selected_row_value(table)
        if row_key is None:
            self._set_status("Select a USE flag row first.")
            return
        name = self._flag_by_row_key.get(row_key)
        if name is None:
            return
        if name == "*" or name.endswith("_*"):
            self._set_status(
                "USE_EXPAND wildcard rows cannot be toggled; edit package.use directly."
            )
            return
        current = self._flag_state.get(name)
        updated = True if current is None or current is False else False
        self._flag_state[name] = updated
        self._touched.add(name)
        table.update_cell(row_key, "state", _flag_state_label(updated))

    def _set_scope(self, scope: str) -> None:
        self._scope = scope
        self.target_atom = (
            _version_atom(self.version)
            if scope == "version"
            else self.catalog.package_atom(self.version)
        )
        self.query_one("#target-atom", Static).update("Target atom: " + self.target_atom)
        if self.metadata is None:
            return
        self._editing_entry = None
        exact_entries = [
            entry for entry in self._matching_entries if entry.atom == self.target_atom
        ]
        if len(exact_entries) == 1:
            self._editing_entry = exact_entries[0]
            base_entry = exact_entries[0]
        elif len(exact_entries) > 1:
            base_entry = exact_entries[0]
        else:
            base_entry = None
        self._set_flag_state(base_entry)
        self._populate_flags_table()
        self._set_status("Target atom set to {}.".format(self.target_atom))

    def _edit_selected_entry(self) -> None:
        table = self.query_one("#package-use-entries", DataTable)
        row_value = selected_row_value(table)
        entry = self._entry_by_key.get(row_value) if row_value else None
        if entry is None:
            self._set_status("Select a package.use row first.")
            return
        self._editing_entry = entry
        self.target_atom = entry.atom
        self._set_flag_state(entry)
        self._populate_flags_table()
        self.query_one("#target-atom", Static).update("Target atom: " + entry.atom)
        self._set_status(
            "Editing {}:{}.".format(entry.path, entry.line_number)
        )

    def _add_custom_flag(self) -> None:
        name = self.query_one("#custom-flag-name", Input).value.strip()
        if not _valid_flag_name(name):
            self._set_status("Enter a valid USE flag name.")
            return
        self._flag_state[name] = True
        self._touched.add(name)
        self._populate_flags_table()
        self.query_one("#custom-flag-name", Input).value = ""

    def _stage_flags(self) -> None:
        changes = {
            name: bool(self._flag_state[name])
            for name in self._touched
            if self._flag_state.get(name) is not None
        }
        if not changes:
            self._set_status("Toggle or add a flag before staging.")
            return

        exact_entries = [
            entry for entry in self._matching_entries if entry.atom == self.target_atom
        ]
        if self._editing_entry is not None:
            entries_to_edit = [self._editing_entry]
        elif len(exact_entries) == 1:
            entries_to_edit = exact_entries
        elif len(exact_entries) > 1:
            self._set_status("Choose a duplicate row or resolve all duplicates.")
            return
        else:
            settings = [
                FlagSetting(name, enabled)
                for name, enabled in sorted(changes.items())
            ]
            updates = self.package_use_store.add_entry(self.target_atom, settings)
            self._stage_text_changes(updates)
            self._finish_staging("Staged new package.use entry.")
            return

        entry = entries_to_edit[0]
        document = self.package_use_store.documents[entry.path]
        updated_text = document.set_entry_flags(entry, changes)
        self._stage_text_changes({entry.path: updated_text})
        self._finish_staging("Staged package.use row update.")

    def _request_resolve_all(self) -> None:
        duplicates = tuple(
            entry
            for entry in self._matching_entries
            if entry.atom == self.target_atom
        )
        if len(duplicates) < 2:
            self._set_status("No duplicate entries for the selected atom.")
            return
        if not self._touched:
            self._set_status("Toggle flags to choose the values to resolve.")
            return
        self.app.push_screen(
            ResolveAllConfirmationScreen(len(duplicates)),
            lambda confirmed: self._resolve_all(confirmed, duplicates),
        )

    def _resolve_all(
        self,
        confirmed: Optional[bool],
        duplicates: Sequence[PackageUseEntry],
    ) -> None:
        if not confirmed:
            self._set_status("Duplicate resolution canceled.")
            return
        changes = {
            name: bool(self._flag_state[name])
            for name in self._touched
            if self._flag_state.get(name) is not None
        }
        try:
            updates = self.package_use_store.resolve_all(duplicates, changes)
            self._stage_text_changes(updates)
        except Exception as error:
            self._set_status(str(error))
            return
        self._finish_staging("Resolved duplicate package.use rows.")

    def _stage_text_changes(self, updates: Mapping[Path, str]) -> None:
        for path, updated_text in updates.items():
            original = self.originals.get(path)
            if original is None:
                digest, original_text = None, None
            else:
                digest, original_text = original
            self.change_plan.stage(
                FileChange(
                    path=path,
                    original_digest=digest,
                    original_text=original_text,
                    updated_text=updated_text,
                )
            )

    def _finish_staging(self, message: str) -> None:
        self._touched.clear()
        self.app.pop_screen()
        search_screen = self.app.screen
        if isinstance(search_screen, PackageSearchScreen):
            search_screen._set_status(message)

    def action_cancel(self) -> None:
        self.change_plan.restore(self._checkpoint)
        self.app.pop_screen()

    def _set_status(self, message: str) -> None:
        self.status_message = message
        self.query_one("#package-status", Static).update(message)


class ResolveAllConfirmationScreen(ModalScreen[bool]):
    """Explicit confirmation before applying flag values to duplicate rows."""

    def __init__(self, row_count: int):
        super().__init__()
        self.row_count = row_count

    def compose(self) -> ComposeResult:
        yield Static(
            "Apply selected flag values to all {} duplicate rows?".format(
                self.row_count
            )
        )
        with HorizontalGroup():
            yield Button("Resolve all", id="confirm-resolve-all")
            yield Button("Cancel", id="cancel-resolve-all")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.dismiss(event.button.id == "confirm-resolve-all")


def _version_row_key(version: PackageVersion) -> str:
    return "{}::{}".format(version.cpv, version.repository or "")


def _version_atom(version: PackageVersion) -> str:
    atom = "=" + version.cpv
    if version.repository:
        atom += "::" + version.repository
    return atom


def _flag_state_label(state: Optional[bool]) -> str:
    if state is None:
        return "unset"
    return "enabled" if state else "disabled"


def _valid_flag_name(name: str) -> bool:
    return bool(_FLAG_RE.fullmatch(name))


def _format_flag(setting: FlagSetting) -> str:
    if setting.name == "*" and not setting.enabled:
        return "-*"
    return setting.name if setting.enabled else "-" + setting.name
