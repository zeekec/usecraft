"""Textual workflow for global USE and USE_EXPAND settings."""

import hashlib
from pathlib import Path
from typing import Dict, Mapping, Sequence, Tuple

from textual import work
from textual.app import ComposeResult
from textual.containers import HorizontalGroup
from textual.screen import Screen
from textual.widgets import Button, DataTable, Footer, Header, Input, Static
from textual.worker import get_current_worker

from usecraft.config.make_conf import (
    MakeConfDocument,
    UnsupportedConfigSyntax,
    parse_make_conf,
)
from usecraft.config.transaction import ChangePlan, FileChange
from usecraft.models import FlagSetting
from usecraft.portage_data import PortageCatalog, PortageCatalogError
from usecraft.ui.selection import selected_row_value


class GlobalSettingsScreen(Screen):
    """Edit global USE/USE_EXPAND assignments as staged file changes."""

    BINDINGS = [
        ("space", "toggle_selected", "Toggle"),
        ("escape", "cancel", "Cancel"),
    ]

    CSS = """
    #global-use-table {
        height: 1fr;
        min-height: 3;
    }

    #expand-table {
        height: 1fr;
        min-height: 3;
    }

    #global-status {
        height: 1;
    }

    #custom-expand-row,
    #global-actions {
        height: 3;
    }

    #custom-expand-variable,
    #custom-expand-value {
        width: 1fr;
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
        self.make_conf_path = self.config_root / "make.conf"
        self.change_plan = change_plan
        self._checkpoint = change_plan.checkpoint()
        self._error = None
        self._ready = False
        self.status_message = ""
        self._use_expand_variables = ()
        self._use_state: Dict[str, Dict[str, bool]] = {}
        self._use_row_to_flag = {}
        self._expand_row_to_value = {}

        self._original_digest = None
        self._original_text = None
        self._current_text = ""
        self._make_conf = None
        try:
            self._use_expand_variables = tuple(catalog.use_expand_variables())
            managed = {"USE"}.union(self._use_expand_variables)
            staged_change = self._checkpoint.get(self.make_conf_path)
            if staged_change is not None:
                self._original_digest = staged_change.original_digest
                self._original_text = staged_change.original_text
                self._current_text = staged_change.updated_text
            elif self.make_conf_path.is_symlink():
                raise UnsupportedConfigSyntax(
                    "Refusing to edit symlinked make.conf: {}".format(
                        self.make_conf_path
                    )
                )
            elif self.make_conf_path.exists():
                original_bytes = self.make_conf_path.read_bytes()
                self._original_text = original_bytes.decode("utf-8")
                self._original_digest = hashlib.sha256(original_bytes).hexdigest()
                self._current_text = self._original_text
            self._make_conf = parse_make_conf(self._current_text, managed)
            for variable in managed:
                self._state_for(variable)
        except (
            OSError,
            UnicodeDecodeError,
            PortageCatalogError,
            UnsupportedConfigSyntax,
            ValueError,
        ) as error:
            self._error = str(error)

    def compose(self) -> ComposeResult:
        yield Header()
        yield Static("Global USE", id="global-use-heading")
        yield DataTable(id="global-use-table")
        yield Static("Global USE_EXPAND", id="expand-heading")
        yield DataTable(id="expand-table")
        with HorizontalGroup(id="custom-expand-row"):
            yield Input(placeholder="USE_EXPAND variable", id="custom-expand-variable")
            yield Input(placeholder="Custom value", id="custom-expand-value")
            yield Button("Add custom value", id="add-custom-expand-value")
        yield Static("", id="global-status")
        with HorizontalGroup(id="global-actions"):
            yield Button("Done", id="done-global")
            yield Button("Cancel", id="cancel-global")
        yield Footer()

    def on_mount(self) -> None:
        use_table = self.query_one("#global-use-table", DataTable)
        use_table.add_column("Flag", key="flag")
        use_table.add_column("State", key="state")
        use_table.cursor_type = "row"

        expand_table = self.query_one("#expand-table", DataTable)
        expand_table.add_column("Variable", key="variable")
        expand_table.add_column("Value", key="value")
        expand_table.add_column("State", key="state")
        expand_table.cursor_type = "row"

        if self._error:
            self._set_status(self._error)
            return
        self._set_status("Loading Portage USE metadata…")
        self.load_choices()

    @work(thread=True, exclusive=True)
    def load_choices(self) -> None:
        worker = get_current_worker()
        try:
            use_flags = tuple(self.catalog.global_use_flags())
            expand_values = {
                variable: tuple(self.catalog.use_expand_values(variable))
                for variable in self._use_expand_variables
            }
        except Exception as error:
            if not worker.is_cancelled:
                self.app.call_from_thread(self._show_error, str(error))
            return

        if not worker.is_cancelled:
            self.app.call_from_thread(
                self._populate_tables,
                use_flags,
                expand_values,
            )

    def _populate_tables(
        self,
        use_flags: Sequence[str],
        expand_values: Mapping[str, Sequence[str]],
    ) -> None:
        use_table = self.query_one("#global-use-table", DataTable)
        use_names = sorted(set(use_flags).union(self._state_for("USE")))
        for flag in use_names:
            row_key = "use:" + flag
            self._use_row_to_flag[row_key] = flag
            use_table.add_row(
                flag,
                _state_label(self._state_for("USE").get(flag, False)),
                key=row_key,
            )

        expand_table = self.query_one("#expand-table", DataTable)
        for variable in self._use_expand_variables:
            state = self._state_for(variable)
            values = sorted(set(expand_values.get(variable, ())).union(state))
            for value in values:
                row_key = _expand_row_key(variable, value)
                self._expand_row_to_value[row_key] = (variable, value)
                expand_table.add_row(
                    variable,
                    value,
                    _state_label(state.get(value, False)),
                    key=row_key,
                )

        self._ready = True
        self._set_status(
            "Space toggles the selected value; edits are staged for review."
        )
        use_table.focus()

    def action_toggle_selected(self) -> None:
        if not self._ready:
            return
        focused = self.focused
        if getattr(focused, "id", None) == "global-use-table":
            self._toggle_use_flag()
        elif getattr(focused, "id", None) == "expand-table":
            self._toggle_expand_value()

    def _toggle_use_flag(self) -> None:
        table = self.query_one("#global-use-table", DataTable)
        key = selected_row_value(table)
        if key is None:
            self._set_status("Select a USE flag row first.")
            return
        flag = self._use_row_to_flag.get(key)
        if flag is None:
            return
        if flag == "*":
            self._set_status(
                "The -* wildcard cannot be toggled; edit make.conf directly."
            )
            return
        state = self._state_for("USE")
        state[flag] = not state.get(flag, False)
        table.update_cell(key, "state", _state_label(state[flag]))
        self._stage_variable("USE")

    def _toggle_expand_value(self) -> None:
        table = self.query_one("#expand-table", DataTable)
        key = selected_row_value(table)
        if key is None:
            self._set_status("Select a USE_EXPAND value first.")
            return
        selected = self._expand_row_to_value.get(key)
        if selected is None:
            return
        variable, value = selected
        state = self._state_for(variable)
        state[value] = not state.get(value, False)
        table.update_cell(key, "state", _state_label(state[value]))
        self._stage_variable(variable)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "cancel-global":
            self.action_cancel()
        elif event.button.id == "done-global":
            self.app.pop_screen()
        elif event.button.id == "add-custom-expand-value":
            self._add_custom_expand_value()

    def action_cancel(self) -> None:
        self.change_plan.restore(self._checkpoint)
        self.app.pop_screen()

    def _add_custom_expand_value(self) -> None:
        if self._make_conf is None:
            self._set_status(
                "Fix the make.conf syntax error before adding values."
            )
            return
        variable = self.query_one("#custom-expand-variable", Input).value.strip().upper()
        value = self.query_one("#custom-expand-value", Input).value.strip()
        if variable not in self._use_expand_variables:
            self._set_status("Choose a profile USE_EXPAND variable first.")
            return
        if not value:
            self._set_status("Enter a USE_EXPAND value.")
            return

        state = self._state_for(variable)
        previous_value = state.get(value)
        state[value] = True
        row_key = _expand_row_key(variable, value)
        try:
            self._stage_variable(variable)
        except UnsupportedConfigSyntax as error:
            if previous_value is None:
                state.pop(value, None)
            else:
                state[value] = previous_value
            self._set_status(str(error))
            return

        if row_key not in self._expand_row_to_value:
            self._expand_row_to_value[row_key] = (variable, value)
            self.query_one("#expand-table", DataTable).add_row(
                variable,
                value,
                _state_label(True),
                key=row_key,
            )
        self.query_one("#custom-expand-variable", Input).value = ""
        self.query_one("#custom-expand-value", Input).value = ""
        self._set_status("Staged custom value {} for {}.".format(value, variable))

    def _state_for(self, variable: str) -> Dict[str, bool]:
        state = self._use_state.get(variable)
        if state is None:
            state = {
                setting.name: setting.enabled
                for setting in self._make_conf.values(variable)
            }
            self._use_state[variable] = state
        return state

    def _stage_variable(self, variable: str) -> None:
        if self._make_conf is None:
            return
        state = self._state_for(variable)
        settings = [
            FlagSetting(name, enabled)
            for name, enabled in sorted(state.items())
        ]
        self._current_text = self._make_conf.set_values(variable, settings)
        self.change_plan.stage(
            FileChange(
                path=self.make_conf_path,
                original_digest=self._original_digest,
                original_text=self._original_text,
                updated_text=self._current_text,
            )
        )

    def _show_error(self, message: str) -> None:
        self._set_status(message)

    def _set_status(self, message: str) -> None:
        self.status_message = message
        self.query_one("#global-status", Static).update(message)


def _expand_row_key(variable: str, value: str) -> str:
    return "expand:{}:{}".format(variable, value)


def _state_label(enabled: bool) -> str:
    return "enabled" if enabled else "disabled"
