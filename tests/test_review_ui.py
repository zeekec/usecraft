import hashlib
import importlib
import importlib.util
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from textual.containers import VerticalScroll
from textual.widgets import DataTable, Static

from usecraft.config.transaction import ChangePlan, FileChange, SaveReport, WriteError
from usecraft.models import PackageMetadata, PackageVersion
from usecraft.ui.app import UsecraftApp


class FakeCatalog:
    versions = (
        PackageVersion("cat/pkg-1.0", "overlay", "Package overlay"),
        PackageVersion("cat/pkg-2.0", "gentoo", "Package v2"),
    )

    def search_packages(self, query):
        query = query.casefold()
        return tuple(version for version in self.versions if query in version.cpv)

    def package_metadata(self, version):
        return PackageMetadata(
            version=version,
            declared_flags=frozenset({"foo", "bar"}),
            expand_groups={},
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

    def global_use_flags(self):
        return ("gui", "ssl")

    def use_expand_variables(self):
        return ("LINGUAS",)

    def use_expand_unprefixed_variables(self):
        return ()

    def use_expand_values(self, variable):
        return ("en", "fr")


class ReviewUiTests(unittest.IsolatedAsyncioTestCase):
    def load_review_module(self):
        self.assertIsNotNone(
            importlib.util.find_spec("usecraft.ui.review"),
            "the diff review screen must exist",
        )
        return importlib.import_module("usecraft.ui.review")

    def staged_change(self, path, original, updated):
        return FileChange(
            path=path,
            original_digest=hashlib.sha256(original.encode()).hexdigest(),
            original_text=original,
            updated_text=updated,
        )

    async def open_review(self, pilot):
        await pilot.click("#review-changes")
        await pilot.pause()

    async def test_review_displays_staged_diff(self):
        self.load_review_module()
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "make.conf"
            path.write_text('USE="old"\n')
            plan = ChangePlan()
            plan.stage(self.staged_change(path, 'USE="old"\n', 'USE="new"\n'))
            app = UsecraftApp(FakeCatalog(), Path(temp_dir), plan)
            async with app.run_test() as pilot:
                await self.open_review(pilot)
                screen = pilot.app.screen

                self.assertIn(str(path), screen.diff_text)
                self.assertIn('-USE="old"', screen.diff_text)
                self.assertIn('+USE="new"', screen.diff_text)
                self.assertIn('+USE="new"', str(screen.query_one("#review-diff", Static).render()))

    async def test_review_diff_expands_with_terminal_height(self):
        self.load_review_module()
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "make.conf"
            path.write_text('USE="old"\n')
            plan = ChangePlan()
            plan.stage(self.staged_change(path, 'USE="old"\n', 'USE="new"\n'))
            app = UsecraftApp(FakeCatalog(), Path(temp_dir), plan)
            async with app.run_test(size=(80, 40)) as pilot:
                await self.open_review(pilot)

                diff = pilot.app.screen.query_one(
                    "#review-diff-scroll", VerticalScroll
                )

                self.assertGreater(diff.size.height, 12)

    async def test_review_diff_scrolls_with_keyboard(self):
        self.load_review_module()
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "make.conf"
            original = "".join("line {}\n".format(index) for index in range(80))
            updated = original.replace("line 1\n", "line one\n")
            path.write_text(original)
            plan = ChangePlan()
            plan.stage(self.staged_change(path, original, updated))
            app = UsecraftApp(FakeCatalog(), Path(temp_dir), plan)
            async with app.run_test(size=(80, 24)) as pilot:
                await self.open_review(pilot)
                scroll = pilot.app.screen.query_one(
                    "#review-diff-scroll", VerticalScroll
                )
                self.assertEqual(scroll.scroll_y, 0)

                await pilot.press("pagedown")
                await pilot.pause()

                self.assertGreater(scroll.scroll_y, 0)

    async def test_cancel_keeps_files_unchanged(self):
        self.load_review_module()
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "make.conf"
            original = 'USE="old"\n'
            path.write_text(original)
            plan = ChangePlan()
            plan.stage(self.staged_change(path, original, 'USE="new"\n'))
            app = UsecraftApp(FakeCatalog(), Path(temp_dir), plan)
            async with app.run_test() as pilot:
                await self.open_review(pilot)
                await pilot.click("#cancel-review")
                await pilot.pause()

                self.assertEqual(path.read_text(), original)
                self.assertEqual(plan.diff(), "")

    async def test_save_requires_confirmation(self):
        self.load_review_module()
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "make.conf"
            original = 'USE="old"\n'
            path.write_text(original)
            plan = ChangePlan()
            plan.stage(self.staged_change(path, original, 'USE="new"\n'))
            app = UsecraftApp(FakeCatalog(), Path(temp_dir), plan)
            async with app.run_test() as pilot:
                await self.open_review(pilot)
                real_save = ChangePlan.save
                calls = []
                def counted_save(change_plan):
                    calls.append(change_plan)
                    return real_save(change_plan)
                with patch.object(ChangePlan, "save", counted_save):
                    await pilot.click("#save-changes")
                    await pilot.pause()
                    self.assertEqual(path.read_text(), original)
                    self.assertEqual(calls, [])

                    await pilot.click("#confirm-save")
                    await pilot.pause()

                self.assertEqual(path.read_text(), 'USE="new"\n')
                self.assertEqual(len(calls), 1)

    async def test_save_report_shows_backups_and_partial_failure(self):
        self.load_review_module()
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "make.conf"
            backup = Path(temp_dir) / ".usecraft-make.conf-20261206T000000Z.bak"
            path.write_text('USE="old"\n')
            plan = ChangePlan()
            plan.stage(self.staged_change(path, 'USE="old"\n', 'USE="new"\n'))
            report = SaveReport(
                written=(path,),
                created_directories=(),
                backups=(backup,),
                errors=(WriteError(Path("/blocked"), "write", "Permission denied"),),
            )
            app = UsecraftApp(FakeCatalog(), Path(temp_dir), plan)
            async with app.run_test() as pilot:
                await self.open_review(pilot)
                with patch.object(ChangePlan, "save", return_value=report):
                    await pilot.click("#save-changes")
                    await pilot.pause()
                    await pilot.click("#confirm-save")
                    await pilot.pause()

                screen = pilot.app.screen
                self.assertIn("incomplete", screen.status_message.lower())
                self.assertIn(str(path), screen.status_message)
                self.assertIn(str(backup), screen.status_message)
                self.assertIn("Permission denied", screen.status_message)
                self.assertNotIn("Save complete", screen.status_message)

    async def stage_global_and_package_edits(self, pilot):
        await pilot.click("#global-settings")
        await pilot.pause()
        await pilot.click("#global-use-table")
        await pilot.press("space")
        await pilot.click("#done-global")
        await pilot.pause()

        await pilot.click("#package-settings")
        await pilot.pause()
        await pilot.click("#package-query")
        await pilot.press(*"cat/pkg")
        await pilot.press("enter")
        await pilot.pause()
        await pilot.click("#select-package")
        await pilot.pause()
        await pilot.click("#package-flags-table")
        await pilot.press("space")
        await pilot.click("#stage-package-flags")
        await pilot.pause()
        await pilot.click("#cancel-package-search")
        await pilot.pause()

    async def test_end_to_end_directory_layout_review_cancel_then_save(self):
        self.load_review_module()
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            make_conf = root / "make.conf"
            make_conf.write_text('USE="-gui"\n')
            (root / "package.use").mkdir()
            app = UsecraftApp(FakeCatalog(), root, ChangePlan())
            async with app.run_test() as pilot:
                await self.stage_global_and_package_edits(pilot)
                plan = pilot.app.change_plan
                staged_diff = plan.diff()
                self.assertIn(str(make_conf), staged_diff)
                self.assertIn(str(root / "package.use" / "usecraft"), staged_diff)

                await self.open_review(pilot)
                self.assertIn(str(make_conf), pilot.app.screen.diff_text)
                await pilot.click("#cancel-review")
                await pilot.pause()
                self.assertEqual(make_conf.read_text(), 'USE="-gui"\n')
                self.assertFalse((root / "package.use" / "usecraft").exists())

                await self.stage_global_and_package_edits(pilot)
                await self.open_review(pilot)
                await pilot.click("#save-changes")
                await pilot.pause()
                await pilot.click("#confirm-save")
                await pilot.pause()

            self.assertIn("gui", make_conf.read_text())
            self.assertTrue((root / "package.use" / "usecraft").exists())

    async def test_end_to_end_file_layout_shows_migration_without_moving(self):
        self.load_review_module()
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            (root / "make.conf").write_text('USE="gui"\n')
            package_use = root / "package.use"
            package_use.write_text("other/pkg untouched\n")
            app = UsecraftApp(FakeCatalog(), root, ChangePlan())
            async with app.run_test() as pilot:
                await pilot.click("#package-settings")
                await pilot.pause()
                await pilot.click("#package-query")
                await pilot.press(*"cat/pkg")
                await pilot.press("enter")
                await pilot.pause()
                await pilot.click("#select-package")
                await pilot.pause()
                screen = pilot.app.screen
                self.assertIn("move", screen.migration_notice.lower())

                await pilot.click("#package-flags-table")
                await pilot.press("space")
                await pilot.click("#stage-package-flags")
                await pilot.pause()
                await pilot.click("#cancel-package-search")
                await pilot.pause()
                await self.open_review(pilot)
                self.assertIn(str(package_use), pilot.app.screen.diff_text)
                await pilot.click("#cancel-review")
                await pilot.pause()

            self.assertTrue(package_use.is_file())
            self.assertFalse((root / "package.use").is_dir())
