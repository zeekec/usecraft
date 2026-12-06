"""Final diff review, save confirmation, and save-result reporting."""

from typing import Optional

from textual.app import ComposeResult
from textual.containers import HorizontalGroup, VerticalScroll
from textual.screen import ModalScreen, Screen
from textual.widgets import Button, Footer, Header, Static

from usecraft.config.transaction import ChangePlan, SaveReport


class SaveConfirmationScreen(ModalScreen[bool]):
    """Confirm writing the staged diff before any file is touched."""

    def __init__(self, file_count: int):
        super().__init__()
        self.file_count = file_count

    def compose(self) -> ComposeResult:
        yield Static(
            "Write {} staged file(s)? Existing files are backed up first.".format(
                self.file_count
            ),
            id="save-confirmation-question",
        )
        with HorizontalGroup():
            yield Button("Save", id="confirm-save")
            yield Button("Cancel", id="cancel-save")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.dismiss(event.button.id == "confirm-save")


class ReviewScreen(Screen):
    """Show the combined staged diff and save it only after confirmation."""

    BINDINGS = [("escape", "cancel", "Cancel")]

    CSS = """
    #review-diff-scroll {
        height: 1fr;
        min-height: 5;
    }

    #review-diff {
        height: auto;
        width: 100%;
    }

    #review-actions {
        height: 3;
    }

    #review-status {
        height: 4;
    }
    """

    def __init__(self, change_plan: ChangePlan):
        super().__init__()
        self.change_plan = change_plan
        self.diff_text = change_plan.diff()
        self.status_message = ""

    def compose(self) -> ComposeResult:
        yield Header()
        yield Static("Review staged changes")
        with VerticalScroll(id="review-diff-scroll"):
            yield Static(
                self.diff_text or "(no staged changes)",
                id="review-diff",
            )
        with HorizontalGroup(id="review-actions"):
            yield Button("Save changes", id="save-changes")
            yield Button("Cancel and discard", id="cancel-review")
        yield Static("", id="review-status")
        yield Footer()

    def on_mount(self) -> None:
        self.query_one("#review-diff-scroll", VerticalScroll).focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "save-changes":
            self._request_save()
        elif event.button.id == "cancel-review":
            self.action_cancel()

    def _request_save(self) -> None:
        if not self.diff_text:
            self._set_status("No staged changes to save.")
            return
        file_count = len(self.change_plan.checkpoint())
        self.app.push_screen(
            SaveConfirmationScreen(file_count),
            self._handle_save_confirmation,
        )

    def _handle_save_confirmation(self, confirmed: Optional[bool]) -> None:
        if not confirmed:
            self._set_status("Save canceled; staged changes are still pending.")
            return
        report = self.change_plan.save()
        self._show_save_report(report)
        if report.succeeded:
            self.change_plan.restore({})
            self.diff_text = ""
            self.query_one("#review-diff", Static).update(
                "(staged changes saved; nothing pending)"
            )

    def _show_save_report(self, report: SaveReport) -> None:
        lines = []
        if report.errors:
            lines.append(
                "Save incomplete: some files may have been written. Check the paths below."
            )
        else:
            lines.append("Save complete.")

        if report.written:
            lines.append("Written:")
            lines.extend("  " + str(path) for path in report.written)
        else:
            lines.append("Written: none")

        if report.created_directories:
            lines.append("Created directories:")
            lines.extend("  " + str(path) for path in report.created_directories)

        if report.backups:
            lines.append("Backups:")
            lines.extend("  " + str(path) for path in report.backups)
        else:
            lines.append("Backups: none")

        if report.errors:
            lines.append("Errors:")
            lines.extend(
                "  {} ({}): {}".format(error.path, error.operation, error.message)
                for error in report.errors
            )

        self.diff_text = self.change_plan.diff()
        self.query_one("#review-diff", Static).update(
            self.diff_text or "(no staged changes remain)"
        )
        self._set_status("\n".join(lines))

    def action_cancel(self) -> None:
        self.change_plan.restore({})
        self.app.pop_screen()

    def _set_status(self, message: str) -> None:
        self.status_message = message
        self.query_one("#review-status", Static).update(message)
