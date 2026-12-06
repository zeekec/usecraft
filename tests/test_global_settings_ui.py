import importlib
import importlib.util
import hashlib
import tempfile
import unittest
from pathlib import Path

from textual.widgets import DataTable

from usecraft.config.transaction import ChangePlan, FileChange
from usecraft.models import FlagSetting


class FakeCatalog:
    def global_use_flags(self):
        return ("gui", "ssl")

    def use_expand_variables(self):
        return ("ARCH", "LINGUAS")

    def use_expand_unprefixed_variables(self):
        return ("ARCH",)

    def use_expand_values(self, variable):
        return {
            "ARCH": ("amd64", "x86"),
            "LINGUAS": ("en", "fr"),
        }[variable]

    def expand_flag_name(self, variable, value):
        return value if variable == "ARCH" else "{}_{}".format(variable.lower(), value)


class EmptyCatalog(FakeCatalog):
    def global_use_flags(self):
        return ()


class GlobalSettingsUiTests(unittest.IsolatedAsyncioTestCase):
    def load_app(self):
        self.assertIsNotNone(
            importlib.util.find_spec("usecraft.ui.global_settings"),
            "the global settings screen must exist",
        )
        return importlib.import_module("usecraft.ui.app").UsecraftApp

    async def open_global_screen(self, app, pilot):
        await pilot.click("#global-settings")
        await pilot.pause()
        return pilot.app.screen

    async def test_global_screen_lists_use_and_expand_variables(self):
        app_class = self.load_app()
        with tempfile.TemporaryDirectory() as temp_dir:
            config_root = Path(temp_dir)
            (config_root / "make.conf").write_text(
                'USE="-gui"\nARCH="amd64"\nLINGUAS="en"\n'
            )
            app = app_class(
                catalog=FakeCatalog(),
                config_root=config_root,
                change_plan=ChangePlan(),
            )
            async with app.run_test() as pilot:
                await self.open_global_screen(app, pilot)
                use_table = pilot.app.screen.query_one("#global-use-table", DataTable)
                expand_table = pilot.app.screen.query_one("#expand-table", DataTable)

                use_row, _ = use_table.coordinate_to_cell_key(
                    use_table.cursor_coordinate
                )
                expand_row, _ = expand_table.coordinate_to_cell_key(
                    expand_table.cursor_coordinate
                )

                self.assertEqual(use_row.value, "use:gui")
                self.assertEqual(expand_row.value, "expand:ARCH:amd64")

    async def test_toggle_stages_global_use_change(self):
        app_class = self.load_app()
        with tempfile.TemporaryDirectory() as temp_dir:
            config_root = Path(temp_dir)
            make_conf = config_root / "make.conf"
            original = 'USE="-gui"\n'
            make_conf.write_text(original)
            change_plan = ChangePlan()
            app = app_class(
                catalog=FakeCatalog(),
                config_root=config_root,
                change_plan=change_plan,
            )
            async with app.run_test() as pilot:
                await self.open_global_screen(app, pilot)
                await pilot.click("#global-use-table")
                await pilot.press("space")

                self.assertIn('USE="gui"', change_plan.diff())
                self.assertEqual(make_conf.read_text(), original)

    async def test_expand_variable_accepts_custom_value(self):
        app_class = self.load_app()
        with tempfile.TemporaryDirectory() as temp_dir:
            config_root = Path(temp_dir)
            make_conf = config_root / "make.conf"
            make_conf.write_text('USE="gui"\nLINGUAS="en"\n')
            change_plan = ChangePlan()
            app = app_class(
                catalog=FakeCatalog(),
                config_root=config_root,
                change_plan=change_plan,
            )
            async with app.run_test() as pilot:
                await self.open_global_screen(app, pilot)
                await pilot.click("#custom-expand-variable")
                await pilot.press(*"LINGUAS")
                await pilot.click("#custom-expand-value")
                await pilot.press(*"pt_BR")
                await pilot.click("#add-custom-expand-value")

                self.assertIn('LINGUAS="en pt_BR"', change_plan.diff())

    async def test_invalid_custom_value_does_not_stage(self):
        app_class = self.load_app()
        with tempfile.TemporaryDirectory() as temp_dir:
            config_root = Path(temp_dir)
            (config_root / "make.conf").write_text('USE="gui"\n')
            change_plan = ChangePlan()
            app = app_class(
                catalog=FakeCatalog(),
                config_root=config_root,
                change_plan=change_plan,
            )
            async with app.run_test() as pilot:
                await self.open_global_screen(app, pilot)
                await pilot.click("#custom-expand-variable")
                await pilot.press(*"LINGUAS")
                await pilot.click("#custom-expand-value")
                await pilot.press(*"two words")
                await pilot.click("#add-custom-expand-value")

                self.assertEqual(change_plan.diff(), "")

    async def test_wildcard_use_row_cannot_be_toggled(self):
        app_class = self.load_app()
        with tempfile.TemporaryDirectory() as temp_dir:
            config_root = Path(temp_dir)
            (config_root / "make.conf").write_text('USE="-* foo"\n')
            change_plan = ChangePlan()
            app = app_class(
                catalog=FakeCatalog(),
                config_root=config_root,
                change_plan=change_plan,
            )
            async with app.run_test() as pilot:
                await self.open_global_screen(app, pilot)
                use_table = pilot.app.screen.query_one("#global-use-table", DataTable)
                row_key, _ = use_table.coordinate_to_cell_key(
                    use_table.cursor_coordinate
                )
                self.assertEqual(row_key.value, "use:*")

                await pilot.click("#global-use-table")
                await pilot.press("space")

                self.assertEqual(change_plan.diff(), "")
                self.assertIn("wildcard", pilot.app.screen.status_message.lower())

    async def test_empty_use_table_space_does_not_crash(self):
        app_class = self.load_app()
        with tempfile.TemporaryDirectory() as temp_dir:
            config_root = Path(temp_dir)
            (config_root / "make.conf").write_text("")
            app = app_class(
                catalog=EmptyCatalog(),
                config_root=config_root,
                change_plan=ChangePlan(),
            )
            async with app.run_test() as pilot:
                await self.open_global_screen(app, pilot)
                await pilot.click("#global-use-table")
                await pilot.press("space")

                self.assertIn("Select", pilot.app.screen.status_message)

    async def test_custom_value_after_refused_make_conf_parse_shows_error(self):
        app_class = self.load_app()
        with tempfile.TemporaryDirectory() as temp_dir:
            config_root = Path(temp_dir)
            (config_root / "make.conf").write_text(
                'USE="${USE} gui"\nLINGUAS="en"\n'
            )
            app = app_class(
                catalog=FakeCatalog(),
                config_root=config_root,
                change_plan=ChangePlan(),
            )
            async with app.run_test() as pilot:
                await self.open_global_screen(app, pilot)
                await pilot.click("#custom-expand-variable")
                await pilot.press(*"LINGUAS")
                await pilot.click("#custom-expand-value")
                await pilot.press(*"fr")
                await pilot.click("#add-custom-expand-value")

                self.assertIn("make.conf", pilot.app.screen.status_message)

    async def test_flag_tables_expand_with_terminal_height(self):
        app_class = self.load_app()
        with tempfile.TemporaryDirectory() as temp_dir:
            config_root = Path(temp_dir)
            (config_root / "make.conf").write_text('USE="gui"\nLINGUAS="en"\n')
            app = app_class(
                catalog=FakeCatalog(),
                config_root=config_root,
                change_plan=ChangePlan(),
            )
            async with app.run_test(size=(80, 40)) as pilot:
                await self.open_global_screen(app, pilot)
                screen = pilot.app.screen

                self.assertGreater(
                    screen.query_one("#global-use-table", DataTable).size.height,
                    5,
                )
                self.assertGreater(
                    screen.query_one("#expand-table", DataTable).size.height,
                    5,
                )

    async def test_cancel_does_not_change_config_or_stage_edits(self):
        app_class = self.load_app()
        with tempfile.TemporaryDirectory() as temp_dir:
            config_root = Path(temp_dir)
            make_conf = config_root / "make.conf"
            original = 'USE="-gui"\n'
            make_conf.write_text(original)
            change_plan = ChangePlan()
            app = app_class(
                catalog=FakeCatalog(),
                config_root=config_root,
                change_plan=change_plan,
            )
            async with app.run_test() as pilot:
                await self.open_global_screen(app, pilot)
                await pilot.click("#global-use-table")
                await pilot.press("space")
                self.assertNotEqual(change_plan.diff(), "")

                await pilot.click("#cancel-global")

                self.assertEqual(change_plan.diff(), "")
                self.assertEqual(make_conf.read_text(), original)

    async def test_screen_edits_existing_staged_make_conf_state(self):
        app_class = self.load_app()
        with tempfile.TemporaryDirectory() as temp_dir:
            config_root = Path(temp_dir)
            make_conf = config_root / "make.conf"
            original = 'USE="-gui"\n'
            staged = 'USE="gui"\n'
            make_conf.write_text(original)
            change_plan = ChangePlan()
            change_plan.stage(
                FileChange(
                    path=make_conf,
                    original_digest=hashlib.sha256(original.encode()).hexdigest(),
                    original_text=original,
                    updated_text=staged,
                )
            )
            app = app_class(
                catalog=FakeCatalog(),
                config_root=config_root,
                change_plan=change_plan,
            )
            async with app.run_test() as pilot:
                await self.open_global_screen(app, pilot)
                await pilot.click("#global-use-table")
                await pilot.press("space")

                staged_change = change_plan.checkpoint()[make_conf]
                self.assertEqual(staged_change.updated_text, 'USE="-gui"\n')
