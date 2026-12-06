import importlib
import importlib.util
import unittest


class AppTests(unittest.IsolatedAsyncioTestCase):
    async def test_home_exposes_global_and_package_actions(self):
        self.assertIsNotNone(
            importlib.util.find_spec("usecraft"),
            "the usecraft package must be importable",
        )
        from textual.widgets import Button

        app_module = importlib.import_module("usecraft.ui.app")
        async with app_module.UsecraftApp().run_test() as pilot:
            global_button = pilot.app.query_one("#global-settings", Button)
            package_button = pilot.app.query_one("#package-settings", Button)

            self.assertEqual(global_button.label, "Global settings")
            self.assertEqual(package_button.label, "Package settings")
