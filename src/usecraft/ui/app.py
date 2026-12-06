"""Application shell and home screen."""

from textual.app import App, ComposeResult
from textual.widgets import Button, Footer, Header, Static


class UsecraftApp(App[None]):
    """Top-level terminal application."""

    def compose(self) -> ComposeResult:
        yield Header()
        yield Static("Manage Gentoo USE settings")
        yield Button("Global settings", id="global-settings")
        yield Button("Package settings", id="package-settings")
        yield Footer()
