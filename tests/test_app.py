import importlib
import importlib.util
import unittest
from pathlib import Path

from usecraft.config.transaction import ChangePlan


class AppTests(unittest.IsolatedAsyncioTestCase):
    async def test_home_exposes_global_and_package_actions(self):
        self.assertIsNotNone(
            importlib.util.find_spec("usecraft"),
            "the usecraft package must be importable",
        )
        from textual.widgets import Button

        app_module = importlib.import_module("usecraft.ui.app")
        app = app_module.UsecraftApp(
            catalog=object(),
            config_root=Path("/etc/portage"),
            change_plan=ChangePlan(),
        )
        async with app.run_test() as pilot:
            global_button = pilot.app.query_one("#global-settings", Button)
            package_button = pilot.app.query_one("#package-settings", Button)

            self.assertEqual(global_button.label, "Global settings")
            self.assertEqual(package_button.label, "Package settings")
