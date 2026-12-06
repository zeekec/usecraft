import hashlib
import importlib
import importlib.util
import os
import re
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


class TransactionTests(unittest.TestCase):
    def load_api(self):
        self.assertIsNotNone(
            importlib.util.find_spec("usecraft.config.transaction"),
            "the config transaction module must exist",
        )
        self.transaction = importlib.import_module("usecraft.config.transaction")
        return self.transaction

    def existing_change(self, path, updated_text):
        original_bytes = path.read_bytes()
        original_text = original_bytes.decode("utf-8")
        digest = hashlib.sha256(original_bytes).hexdigest()
        return self.transaction.FileChange(
            path=path,
            original_digest=digest,
            original_text=original_text,
            updated_text=updated_text,
        )

    def test_diff_contains_only_staged_changes(self):
        transaction = self.load_api()
        with tempfile.TemporaryDirectory() as temp_dir:
            changed = Path(temp_dir) / "make.conf"
            untouched = Path(temp_dir) / "other.conf"
            changed.write_text('USE="old"\n')
            untouched.write_text('CFLAGS="-O2"\n')
            plan = transaction.ChangePlan()
            plan.stage(self.existing_change(changed, 'USE="new"\n'))

            diff = plan.diff()

        self.assertIn(str(changed), diff)
        self.assertIn('-USE="old"', diff)
        self.assertIn('+USE="new"', diff)
        self.assertNotIn(str(untouched), diff)

    def test_checkpoint_restore_removes_only_later_staged_changes(self):
        transaction = self.load_api()
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "make.conf"
            path.write_text('USE="old"\n')
            plan = transaction.ChangePlan()
            plan.stage(self.existing_change(path, 'USE="prior"\n'))
            self.assertTrue(
                hasattr(plan, "checkpoint"),
                "ChangePlan must support screen-local staging checkpoints",
            )
            checkpoint = plan.checkpoint()
            plan.stage(self.existing_change(path, 'USE="temporary"\n'))

            plan.restore(checkpoint)

            self.assertIn('+USE="prior"', plan.diff())
            self.assertNotIn("temporary", plan.diff())

    def test_save_creates_timestamped_backup_and_atomic_replacement(self):
        transaction = self.load_api()
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "make.conf"
            path.write_text('USE="old"\n')
            path.chmod(0o640)
            plan = transaction.ChangePlan()
            plan.stage(self.existing_change(path, 'USE="new"\n'))

            report = plan.save()

            self.assertEqual(path.read_text(), 'USE="new"\n')
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o640)
            self.assertEqual(report.written, (path,))
            self.assertEqual(len(report.backups), 1)
            backup = report.backups[0]
            self.assertRegex(
                backup.name,
                r"^make\.conf\.usecraft-\d{8}T\d{6}Z(?:-\d+)?\.bak$",
            )
            self.assertEqual(backup.read_text(), 'USE="old"\n')

    def test_save_creates_missing_package_use_directory_and_fragment(self):
        transaction = self.load_api()
        with tempfile.TemporaryDirectory() as temp_dir:
            package_use = Path(temp_dir) / "package.use"
            target = package_use / "usecraft"
            plan = transaction.ChangePlan()
            plan.stage(
                transaction.FileChange(
                    path=target,
                    original_digest=None,
                    original_text=None,
                    updated_text="cat/pkg foo\n",
                )
            )

            report = plan.save()

            self.assertEqual(target.read_text(), "cat/pkg foo\n")
            self.assertIn(package_use, report.created_directories)
            self.assertEqual(report.written, (target,))
            self.assertEqual(report.backups, ())

    def test_rejects_symlink_target(self):
        transaction = self.load_api()
        with tempfile.TemporaryDirectory() as temp_dir:
            target = Path(temp_dir) / "make.conf"
            target.write_text('USE="old"\n')
            link = Path(temp_dir) / "linked-make.conf"
            link.symlink_to(target)
            plan = transaction.ChangePlan()
            plan.stage(self.existing_change(link, 'USE="new"\n'))

            report = plan.save()

            self.assertEqual(report.written, ())
            self.assertTrue(report.errors)
            self.assertEqual(target.read_text(), 'USE="old"\n')

    def test_rejects_file_changed_after_staging_before_any_write(self):
        transaction = self.load_api()
        with tempfile.TemporaryDirectory() as temp_dir:
            first = Path(temp_dir) / "make.conf"
            second = Path(temp_dir) / "package.use"
            first.write_text('USE="old"\n')
            second.write_text("cat/pkg old\n")
            plan = transaction.ChangePlan()
            plan.stage(self.existing_change(first, 'USE="new"\n'))
            plan.stage(self.existing_change(second, "cat/pkg new\n"))
            second.write_text("cat/pkg changed elsewhere\n")

            report = plan.save()

            self.assertEqual(report.written, ())
            self.assertTrue(report.errors)
            self.assertEqual(first.read_text(), 'USE="old"\n')
            self.assertEqual(report.backups, ())

    def test_rejects_new_target_created_after_staging(self):
        transaction = self.load_api()
        with tempfile.TemporaryDirectory() as temp_dir:
            target = Path(temp_dir) / "new-usecraft"
            plan = transaction.ChangePlan()
            plan.stage(
                transaction.FileChange(
                    path=target,
                    original_digest=None,
                    original_text=None,
                    updated_text="cat/pkg foo\n",
                )
            )
            target.write_text("created by another editor\n")

            report = plan.save()

            self.assertEqual(report.written, ())
            self.assertTrue(report.errors)
            self.assertEqual(target.read_text(), "created by another editor\n")

    def test_reports_permission_error_without_partial_claim(self):
        transaction = self.load_api()
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "make.conf"
            path.write_text('USE="old"\n')
            plan = transaction.ChangePlan()
            plan.stage(self.existing_change(path, 'USE="new"\n'))

            with patch(
                "usecraft.config.transaction.os.replace",
                side_effect=PermissionError("read-only"),
            ):
                report = plan.save()

            self.assertEqual(report.written, ())
            self.assertEqual(len(report.errors), 1)
            self.assertEqual(report.errors[0].path, path)
            self.assertEqual(path.read_text(), 'USE="old"\n')

    def test_reports_mid_save_failure_with_written_files_and_backups(self):
        transaction = self.load_api()
        with tempfile.TemporaryDirectory() as temp_dir:
            first = Path(temp_dir) / "make.conf"
            second = Path(temp_dir) / "package.use"
            first.write_text('USE="old"\n')
            second.write_text("cat/pkg old\n")
            plan = transaction.ChangePlan()
            plan.stage(self.existing_change(first, 'USE="new"\n'))
            plan.stage(self.existing_change(second, "cat/pkg new\n"))
            real_replace = os.replace
            replace_count = 0

            def fail_second_replace(source, destination):
                nonlocal replace_count
                replace_count += 1
                if replace_count == 2:
                    raise OSError("injected disk failure")
                return real_replace(source, destination)

            with patch(
                "usecraft.config.transaction.os.replace",
                side_effect=fail_second_replace,
            ):
                report = plan.save()

            self.assertEqual(report.written, (first,))
            self.assertEqual(first.read_text(), 'USE="new"\n')
            self.assertEqual(second.read_text(), "cat/pkg old\n")
            self.assertEqual(len(report.errors), 1)
            self.assertEqual(report.errors[0].path, second)
            self.assertEqual(len(report.backups), 2)
