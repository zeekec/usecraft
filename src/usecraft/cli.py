"""Command-line entry point for usecraft."""

import argparse
import sys
from pathlib import Path
from typing import Optional, Sequence

from usecraft.config.transaction import ChangePlan
from usecraft.portage_data import PortageCatalogError, SystemPortageCatalog
from usecraft.ui.app import UsecraftApp


def main(argv: Optional[Sequence[str]] = None) -> None:
    """Run the terminal application."""
    parser = argparse.ArgumentParser(
        prog="usecraft",
        description="Edit Gentoo USE and USE_EXPAND settings in a terminal UI.",
    )
    parser.add_argument(
        "config_root",
        nargs="?",
        type=Path,
        default=Path("/etc/portage"),
        help="Portage configuration directory (default: /etc/portage)",
    )
    arguments = parser.parse_args(argv)
    if not arguments.config_root.is_dir():
        parser.error(
            "config root is not a directory: {}".format(arguments.config_root)
        )

    try:
        catalog = SystemPortageCatalog.from_system()
    except PortageCatalogError as error:
        print("usecraft: {}".format(error), file=sys.stderr)
        return

    UsecraftApp(
        catalog=catalog,
        config_root=arguments.config_root,
        change_plan=ChangePlan(),
    ).run()
