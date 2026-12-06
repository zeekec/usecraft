import importlib
import importlib.util
import tempfile
import unittest
from pathlib import Path

from textual.widgets import DataTable

from usecraft.config.transaction import ChangePlan, FileChange
from usecraft.models import PackageMetadata, PackageVersion
from usecraft.ui.app import UsecraftApp


class FakeCatalog:
    def __init__(self, fail_query=None):
        self.versions = (
            PackageVersion("cat/pkg-1.0", "overlay", "Package overlay"),
            PackageVersion("cat/pkg-1.0", "gentoo", "Package gentoo"),
            PackageVersion("cat/pkg-2.0", "gentoo", "Package v2"),
        )
        self.fail_query = fail_query

    def search_packages(self, query):
        if query == self.fail_query:
            raise RuntimeError("catalog search failed")
        query = query.casefold()
        return tuple(
            version
            for version in self.versions
            if query in version.cpv.casefold()
            or query in (version.repository or "").casefold()
        )

    def package_metadata(self, version):
        return PackageMetadata(
            version=version,
            declared_flags=frozenset({"foo", "video_cards_i915"}),
            expand_groups={"VIDEO_CARDS": frozenset({"i915"})},
        )

    def package_atom(self, version):
        return "cat/pkg"

    def atom_matches(self, atom, version):
        if atom == "cat/pkg":
            return version.cpv.startswith("cat/pkg-")
        if atom.startswith("="):
            candidate = atom[1:]
            if "::" in candidate:
                cpv, repository = candidate.split("::", 1)
                return cpv == version.cpv and repository == version.repository
            return candidate == version.cpv
        return False


class PackageSettingsUiTests(unittest.IsolatedAsyncioTestCase):
    def load_package_module(self):
        self.assertIsNotNone(
            importlib.util.find_spec("usecraft.ui.package_settings"),
            "the package settings screens must exist",
        )
        return importlib.import_module("usecraft.ui.package_settings")

    async def open_package_search(self, pilot):
        await pilot.click("#package-settings")
        await pilot.pause()

    async def search_packages(self, pilot, query="cat/pkg"):
        await pilot.click("#package-query")
        await pilot.press(*query)
        await pilot.click("#search-packages")
        await pilot.pause()

    async def select_package(self, pilot):
        await pilot.click("#select-package")
        await pilot.pause()

    async def open_selected_package(self, pilot, query="cat/pkg"):
        await self.open_package_search(pilot)
        await self.search_packages(pilot, query)
        await self.select_package(pilot)
        await pilot.pause()

    async def toggle_first_flag(self, pilot):
        await pilot.click("#package-flags-table")
        await pilot.press("space")

    async def test_search_shows_repository_and_version(self):
        self.load_package_module()
        with tempfile.TemporaryDirectory() as temp_dir:
            app = UsecraftApp(FakeCatalog(), Path(temp_dir), ChangePlan())
            async with app.run_test() as pilot:
                await self.open_package_search(pilot)
                await self.search_packages(pilot)
                results = pilot.app.screen.query_one("#package-results", DataTable)
                row_key, _ = results.coordinate_to_cell_key(results.cursor_coordinate)

                self.assertEqual(row_key.value, "cat/pkg-1.0::overlay")

    async def test_selecting_version_loads_declared_flags(self):
        self.load_package_module()
        with tempfile.TemporaryDirectory() as temp_dir:
            app = UsecraftApp(FakeCatalog(), Path(temp_dir), ChangePlan())
            async with app.run_test() as pilot:
                await self.open_selected_package(pilot)
                flags = pilot.app.screen.query_one("#package-flags-table", DataTable)
                row_key, _ = flags.coordinate_to_cell_key(flags.cursor_coordinate)

                self.assertEqual(row_key.value, "flag:foo")

    async def _stage_with_scope(self, package_scope):
        self.load_package_module()
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            plan = ChangePlan()
            app = UsecraftApp(FakeCatalog(), root, plan)
            async with app.run_test() as pilot:
                await self.open_selected_package(pilot)
                if package_scope:
                    await pilot.click("#scope-package")
                await self.toggle_first_flag(pilot)
                await pilot.click("#stage-package-flags")
                return plan.diff()

    async def test_version_and_package_wide_scope_build_distinct_atoms(self):
        version_diff = await self._stage_with_scope(package_scope=False)
        package_diff = await self._stage_with_scope(package_scope=True)

        self.assertIn("=cat/pkg-1.0::overlay foo", version_diff)
        self.assertIn("cat/pkg foo", package_diff)
        self.assertNotIn("=cat/pkg-1.0::overlay foo", package_diff)

    async def test_edit_one_duplicate_row_changes_only_that_row(self):
        self.load_package_module()
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            package_use = root / "package.use"
            package_use.mkdir()
            first = package_use / "10-local"
            second = package_use / "20-version"
            first.write_text("cat/pkg foo\n")
            second.write_text("=cat/pkg-1.0::overlay -foo\n")
            plan = ChangePlan()
            app = UsecraftApp(FakeCatalog(), root, plan)
            async with app.run_test() as pilot:
                await self.open_selected_package(pilot)
                entries = pilot.app.screen.query_one(
                    "#package-use-entries", DataTable
                )
                await pilot.click("#package-use-entries")
                await pilot.press("down")
                await pilot.click("#edit-selected-entry")
                await pilot.click("#package-flags-table")
                await pilot.press("space")
                await pilot.click("#stage-package-flags")

                diff = plan.diff()
                self.assertIn(str(second), diff)
                self.assertNotIn(str(first), diff)
                self.assertIn("=cat/pkg-1.0::overlay foo", diff)

    async def test_resolve_all_requires_explicit_confirmation(self):
        self.load_package_module()
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            package_use = root / "package.use"
            package_use.mkdir()
            first = package_use / "10-local"
            second = package_use / "20-custom"
            first.write_text("=cat/pkg-1.0::overlay foo\n")
            second.write_text("=cat/pkg-1.0::overlay -foo\n")
            plan = ChangePlan()
            app = UsecraftApp(FakeCatalog(), root, plan)
            async with app.run_test() as pilot:
                await self.open_selected_package(pilot)
                screen = pilot.app.screen
                self.assertTrue(
                    hasattr(screen, "conflict_message"),
                    "the duplicate view must summarize conflicting flag values",
                )
                self.assertIn("10-local", screen.conflict_message)
                self.assertIn("20-custom", screen.conflict_message)
                self.assertIn("foo", screen.conflict_message)
                self.assertIn("-foo", screen.conflict_message)
                await self.toggle_first_flag(pilot)
                await pilot.click("#custom-flag-name")
                await pilot.press(*"bar")
                await pilot.click("#add-custom-flag")
                await pilot.click("#resolve-all-entries")
                await pilot.click("#cancel-resolve-all")
                self.assertEqual(plan.diff(), "")

                await pilot.click("#resolve-all-entries")
                await pilot.click("#confirm-resolve-all")

                diff = plan.diff()
                self.assertIn(str(first), diff)
                self.assertIn(str(second), diff)
                self.assertIn("-foo", diff)

    async def test_select_before_search_does_not_crash(self):
        self.load_package_module()
        with tempfile.TemporaryDirectory() as temp_dir:
            app = UsecraftApp(FakeCatalog(), Path(temp_dir), ChangePlan())
            async with app.run_test() as pilot:
                await self.open_package_search(pilot)
                await pilot.click("#select-package")

                self.assertIn("Select", pilot.app.screen.status_message)

    async def test_edit_with_no_matching_entries_does_not_crash(self):
        self.load_package_module()
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            (root / "package.use").mkdir()
            app = UsecraftApp(FakeCatalog(), root, ChangePlan())
            async with app.run_test() as pilot:
                await self.open_selected_package(pilot)
                await pilot.click("#edit-selected-entry")

                self.assertIn("Select", pilot.app.screen.status_message)

    async def test_wildcard_flag_cannot_be_staged(self):
        self.load_package_module()
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            package_use = root / "package.use"
            package_use.mkdir()
            (package_use / "10-local").write_text("cat/pkg -* foo\n")
            plan = ChangePlan()
            app = UsecraftApp(FakeCatalog(), root, plan)
            async with app.run_test() as pilot:
                await self.open_selected_package(pilot)
                flags = pilot.app.screen.query_one("#package-flags-table", DataTable)
                row_key, _ = flags.coordinate_to_cell_key(flags.cursor_coordinate)
                self.assertEqual(row_key.value, "flag:*")

                await pilot.click("#package-flags-table")
                await pilot.press("space")
                await pilot.click("#stage-package-flags")

                self.assertEqual(plan.diff(), "")

    async def test_group_wildcard_flag_cannot_be_staged(self):
        self.load_package_module()
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            package_use = root / "package.use"
            package_use.mkdir()
            (package_use / "00-expand.use").write_text(
                "cat/pkg LLVM_TARGETS: -* AMDGPU\n"
            )
            plan = ChangePlan()
            app = UsecraftApp(FakeCatalog(), root, plan)
            async with app.run_test() as pilot:
                await self.open_selected_package(pilot)
                flags = pilot.app.screen.query_one("#package-flags-table", DataTable)

                await pilot.click("#package-flags-table")
                await pilot.press("down")
                row_key, _ = flags.coordinate_to_cell_key(flags.cursor_coordinate)
                self.assertEqual(row_key.value, "flag:llvm_targets_*")
                await pilot.press("space")
                await pilot.click("#stage-package-flags")

                self.assertEqual(plan.diff(), "")

    async def test_package_tables_expand_with_terminal_height(self):
        self.load_package_module()
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            (root / "package.use").mkdir()
            app = UsecraftApp(FakeCatalog(), root, ChangePlan())
            async with app.run_test(size=(80, 40)) as pilot:
                await self.open_selected_package(pilot)
                screen = pilot.app.screen

                self.assertGreater(
                    screen.query_one("#package-use-entries", DataTable).size.height,
                    4,
                )
                self.assertGreater(
                    screen.query_one("#package-flags-table", DataTable).size.height,
                    5,
                )

    async def test_file_layout_edits_directly_and_suggests_migration(self):
        self.load_package_module()
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            package_use = root / "package.use"
            package_use.write_text("other/pkg untouched\n")
            plan = ChangePlan()
            app = UsecraftApp(FakeCatalog(), root, plan)
            async with app.run_test() as pilot:
                await self.open_selected_package(pilot)
                screen = pilot.app.screen
                self.assertTrue(screen.package_use_store.migration_suggestion)
                self.assertIn("move", screen.migration_notice.lower())

                await self.toggle_first_flag(pilot)
                await pilot.click("#stage-package-flags")
                diff = plan.diff()

                self.assertIn(str(package_use), diff)
                self.assertNotIn(str(package_use / "usecraft"), diff)

    async def test_directory_layout_stages_usecraft_fragment(self):
        self.load_package_module()
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            package_use = root / "package.use"
            package_use.mkdir()
            (package_use / "10-local").write_text("other/pkg untouched\n")
            plan = ChangePlan()
            app = UsecraftApp(FakeCatalog(), root, plan)
            async with app.run_test() as pilot:
                await self.open_selected_package(pilot)
                await self.toggle_first_flag(pilot)
                await pilot.click("#stage-package-flags")

                self.assertIn(str(package_use / "usecraft"), plan.diff())

    async def test_stale_or_failed_search_shows_error_without_old_results(self):
        self.load_package_module()
        with tempfile.TemporaryDirectory() as temp_dir:
            app = UsecraftApp(
                FakeCatalog(fail_query="broken"),
                Path(temp_dir),
                ChangePlan(),
            )
            async with app.run_test() as pilot:
                await self.open_package_search(pilot)
                await self.search_packages(pilot)
                screen = pilot.app.screen
                self.assertTrue(screen.search_results)

                query = screen.query_one("#package-query")
                query.value = "broken"
                await pilot.click("#package-query")
                await pilot.press("enter")
                await pilot.pause()

                self.assertEqual(screen.search_results, ())
                self.assertIn("catalog search failed", screen.status_message)

    async def test_reopened_search_uses_existing_staged_package_use_entry(self):
        self.load_package_module()
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            plan = ChangePlan()
            staged_fragment = root / "package.use" / "usecraft"
            plan.stage(
                FileChange(
                    path=staged_fragment,
                    original_digest=None,
                    original_text=None,
                    updated_text="cat/pkg foo\n",
                )
            )
            app = UsecraftApp(FakeCatalog(), root, plan)
            async with app.run_test() as pilot:
                await self.open_selected_package(pilot)
                screen = pilot.app.screen
                entry_table = screen.query_one("#package-use-entries", DataTable)
                row_key, _ = entry_table.coordinate_to_cell_key(
                    entry_table.cursor_coordinate
                )

                self.assertEqual(row_key.value, "entry:0")
                self.assertEqual(screen._matching_entries[0].path, staged_fragment)
                self.assertEqual(screen._flag_state["foo"], True)
