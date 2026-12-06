"""Command-line entry point for usecraft."""

import sys
from pathlib import Path

from usecraft.config.transaction import ChangePlan
from usecraft.portage_data import PortageCatalogError, SystemPortageCatalog
from usecraft.ui.app import UsecraftApp


def main() -> None:
    """Run the terminal application."""
    try:
        catalog = SystemPortageCatalog.from_system()
    except PortageCatalogError as error:
        print("usecraft: {}".format(error), file=sys.stderr)
        return

    UsecraftApp(
        catalog=catalog,
        config_root=Path("/etc/portage"),
        change_plan=ChangePlan(),
    ).run()
