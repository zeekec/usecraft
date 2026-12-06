import importlib
import importlib.util
import tempfile
import unittest
from pathlib import Path


class FakeCatalog:
    def atom_matches(self, atom, version):
        if atom == "*/*":
            return True
        if atom == "cat/pkg":
            return version.cpv.startswith("cat/pkg-")
        if atom == "=cat/pkg-1.0":
            return version.cpv == "cat/pkg-1.0"
        if atom == "=cat/pkg-1.0::overlay":
            return (
                version.cpv == "cat/pkg-1.0"
                and version.repository == "overlay"
            )
        return False


class PackageUseTests(unittest.TestCase):
    def load_api(self):
        self.assertIsNotNone(
            importlib.util.find_spec("usecraft.config.package_use"),
            "the package.use editor module must exist",
        )
        return (
            importlib.import_module("usecraft.config.package_use"),
            importlib.import_module("usecraft.models"),
        )

    def test_parses_atoms_flags_and_comments(self):
        package_use, models = self.load_api()
        path = Path("package.use/local")
        document = package_use.parse_package_use(
            path,
            "# heading\ncat/pkg foo -bar # preserve this\n\n",
        )

        self.assertEqual(len(document.entries), 1)
        entry = document.entries[0]
        self.assertEqual(entry.path, path)
        self.assertEqual(entry.line_number, 2)
        self.assertEqual(entry.atom, "cat/pkg")
        self.assertEqual(
            entry.settings,
            (models.FlagSetting("foo", True), models.FlagSetting("bar", False)),
        )
        self.assertEqual(entry.raw_line, "cat/pkg foo -bar # preserve this\n")

    def test_preserves_unknown_flags_and_unrelated_lines(self):
        package_use, _ = self.load_api()
        path = Path("package.use/local")
        source = (
            "# keep heading\n"
            "cat/pkg future -old # keep note\n"
            "other/pkg untouched\n"
        )
        document = package_use.parse_package_use(path, source)

        updated = document.set_entry_flags(
            document.entries[0],
            {"new": True},
        )

        self.assertEqual(
            updated,
            "# keep heading\n"
            "cat/pkg future -old new # keep note\n"
            "other/pkg untouched\n",
        )

    def test_matches_versioned_and_unversioned_atoms_through_catalog(self):
        package_use, models = self.load_api()
        version = models.PackageVersion("cat/pkg-1.0", "overlay", "Package")
        document = package_use.parse_package_use(
            Path("package.use/local"),
            "cat/pkg foo\n=cat/pkg-1.0 bar\n"
            "=cat/pkg-1.0::overlay baz\n=cat/pkg-2.0 nope\n",
        )

        matches = document.matching_entries(version, FakeCatalog())

        self.assertEqual(
            [(entry.atom, entry.line_number) for entry in matches],
            [
                ("cat/pkg", 1),
                ("=cat/pkg-1.0", 2),
                ("=cat/pkg-1.0::overlay", 3),
            ],
        )

    def test_parses_use_expand_group_markers(self):
        package_use, models = self.load_api()
        document = package_use.parse_package_use(
            Path("package.use/00-expand.use"),
            "*/*\tLLVM_TARGETS: -* AMDGPU BPF\n",
        )

        entry = document.entries[0]
        self.assertEqual(entry.atom, "*/*")
        self.assertEqual(
            entry.settings,
            (
                models.FlagSetting("llvm_targets_*", False),
                models.FlagSetting("llvm_targets_AMDGPU", True),
                models.FlagSetting("llvm_targets_BPF", True),
            ),
        )

    def test_edits_use_expand_group_value_in_place(self):
        package_use, _ = self.load_api()
        document = package_use.parse_package_use(
            Path("package.use/00-expand.use"),
            "*/*\tLLVM_TARGETS: -* AMDGPU BPF\n",
        )

        updated = document.set_entry_flags(
            document.entries[0],
            {"llvm_targets_AMDGPU": False},
        )

        self.assertEqual(updated, "*/* LLVM_TARGETS: -* -AMDGPU BPF\n")

    def test_adds_value_to_existing_use_expand_group(self):
        package_use, _ = self.load_api()
        document = package_use.parse_package_use(
            Path("package.use/00-expand.use"),
            "*/* LLVM_TARGETS: -* AMDGPU BPF\n",
        )

        updated = document.set_entry_flags(
            document.entries[0],
            {"llvm_targets_X86": True},
        )

        self.assertEqual(updated, "*/* LLVM_TARGETS: -* AMDGPU BPF X86\n")

    def test_group_wildcard_cannot_be_enabled(self):
        package_use, _ = self.load_api()
        document = package_use.parse_package_use(
            Path("package.use/00-expand.use"),
            "*/* LLVM_TARGETS: -* AMDGPU\n",
        )

        with self.assertRaises(ValueError):
            document.set_entry_flags(
                document.entries[0],
                {"llvm_targets_*": True},
            )

    def test_wildcard_atom_matches_any_version_through_catalog(self):
        package_use, models = self.load_api()
        version = models.PackageVersion("cat/pkg-1.0", "gentoo", "Package")
        document = package_use.parse_package_use(
            Path("package.use/00-expand.use"),
            "*/* LLVM_TARGETS: AMDGPU\n",
        )

        self.assertEqual(len(document.matching_entries(version, FakeCatalog())), 1)

    def test_editing_one_duplicate_row_leaves_other_rows_untouched(self):
        package_use, _ = self.load_api()
        document = package_use.parse_package_use(
            Path("package.use/local"),
            "cat/pkg foo -bar\ncat/pkg bar custom\n",
        )

        updated = document.set_entry_flags(
            document.entries[0],
            {"foo": False},
        )

        self.assertEqual(updated, "cat/pkg -foo -bar\ncat/pkg bar custom\n")

    def test_resolve_all_updates_only_selected_flags_in_every_matching_row(self):
        package_use, models = self.load_api()
        version = models.PackageVersion("cat/pkg-1.0", "overlay", "Package")
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir) / "package.use"
            root.mkdir()
            first = root / "10-local"
            second = root / "20-custom"
            first.write_text("# first fragment\ncat/pkg foo -bar\nother/pkg untouched\n")
            second.write_text("# second fragment\n=cat/pkg-1.0::overlay -foo custom\n")
            store = package_use.load_package_use(root)

            entries = store.matching_entries(version, FakeCatalog())
            updated = store.resolve_all(entries, {"foo": True})

        self.assertEqual(
            updated[first],
            "# first fragment\ncat/pkg foo -bar\nother/pkg untouched\n",
        )
        self.assertEqual(
            updated[second],
            "# second fragment\n=cat/pkg-1.0::overlay foo custom\n",
        )

    def test_file_layout_edits_or_appends_in_the_file(self):
        package_use, models = self.load_api()
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "package.use"
            path.write_text("# existing config\ncat/pkg foo\n")
            store = package_use.load_package_use(path)

            self.assertEqual(store.kind, "file")
            new_entry = store.add_entry(
                "cat/other",
                [models.FlagSetting("ssl", True)],
            )

        self.assertEqual(
            new_entry[path],
            "# existing config\ncat/pkg foo\ncat/other ssl\n",
        )

    def test_file_layout_sets_migration_suggestion(self):
        package_use, _ = self.load_api()
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "package.use"
            path.write_text("cat/pkg foo\n")
            store = package_use.load_package_use(path)

        self.assertTrue(store.migration_suggestion)

    def test_directory_loader_skips_hidden_and_tilde_files_like_portage(self):
        package_use, _ = self.load_api()
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "package.use"
            path.mkdir()
            real = path / "10-local"
            real.write_text("cat/pkg foo\n")
            (path / ".10-local.swp").write_bytes(b"\xff\xfe")
            (path / "10-local~").write_text("cat/pkg -foo\n")

            store = package_use.load_package_use(path)

        self.assertEqual(tuple(store.documents), (real,))

    def test_directory_layout_appends_to_usecraft_fragment(self):
        package_use, models = self.load_api()
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "package.use"
            path.mkdir()
            target = path / "usecraft"
            target.write_text("# managed settings\ncat/old oldflag\n")
            store = package_use.load_package_use(path)

            new_entry = store.add_entry(
                "cat/new",
                [models.FlagSetting("wayland", True)],
            )

        self.assertEqual(store.kind, "directory")
        self.assertFalse(store.migration_suggestion)
        self.assertEqual(
            new_entry[target],
            "# managed settings\ncat/old oldflag\ncat/new wayland\n",
        )

    def test_missing_layout_stages_usecraft_fragment(self):
        package_use, models = self.load_api()
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "package.use"
            store = package_use.load_package_use(path)
            new_entry = store.add_entry(
                "cat/new",
                [models.FlagSetting("video_cards_i915", True)],
            )

        self.assertEqual(store.kind, "missing")
        self.assertFalse(store.migration_suggestion)
        self.assertEqual(
            new_entry[path / "usecraft"],
            "cat/new video_cards_i915\n",
        )
        self.assertFalse(path.exists())
