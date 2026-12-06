"""Application shell and home screen."""

from pathlib import Path

from textual.app import App, ComposeResult
from textual.widgets import Button, Footer, Header, Static

from usecraft.config.transaction import ChangePlan
from usecraft.portage_data import PortageCatalog
from usecraft.ui.global_settings import GlobalSettingsScreen
from usecraft.ui.package_settings import PackageSearchScreen
from usecraft.ui.review import ReviewScreen


class UsecraftApp(App[None]):
    """Top-level terminal application."""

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

    def compose(self) -> ComposeResult:
        yield Header()
        yield Static("Manage Gentoo USE settings")
        yield Button("Global settings", id="global-settings")
        yield Button("Package settings", id="package-settings")
        yield Button("Review changes", id="review-changes")
        yield Footer()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "global-settings":
            self.push_screen(
                GlobalSettingsScreen(
                    catalog=self.catalog,
                    config_root=self.config_root,
                    change_plan=self.change_plan,
                )
            )
        elif event.button.id == "package-settings":
            self.push_screen(
                PackageSearchScreen(
                    catalog=self.catalog,
                    config_root=self.config_root,
                    change_plan=self.change_plan,
                )
            )
        elif event.button.id == "review-changes":
            self.push_screen(ReviewScreen(self.change_plan))
