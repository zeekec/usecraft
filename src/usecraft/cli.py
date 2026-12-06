"""Command-line entry point for usecraft."""

from usecraft.ui.app import UsecraftApp


def main() -> None:
    """Run the terminal application."""
    UsecraftApp().run()
