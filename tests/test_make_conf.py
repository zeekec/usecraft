import importlib
import importlib.util
import unittest


class MakeConfTests(unittest.TestCase):
    def load_api(self):
        self.assertIsNotNone(
            importlib.util.find_spec("usecraft.config"),
            "the usecraft config package must exist",
        )
        make_conf = importlib.import_module("usecraft.config.make_conf")
        models = importlib.import_module("usecraft.models")
        return make_conf, models.FlagSetting

    def test_round_trips_supported_assignments_and_unrelated_lines(self):
        make_conf, flag_setting = self.load_api()
        source = (
            "# keep this comment\n"
            'USE="foo -bar" # retain inline comment\n'
            'CFLAGS="${CFLAGS} -O2"\n'
        )
        document = make_conf.parse_make_conf(source, {"USE"})

        self.assertEqual(
            document.values("USE"),
            (flag_setting("foo", True), flag_setting("bar", False)),
        )
        updated = document.set_values(
            "USE",
            [flag_setting("foo", True), flag_setting("baz", False)],
        )

        self.assertEqual(
            document.values("USE"),
            (flag_setting("foo", True), flag_setting("baz", False)),
        )
        self.assertEqual(
            updated,
            "# keep this comment\n"
            'USE="foo -baz" # retain inline comment\n'
            'CFLAGS="${CFLAGS} -O2"\n',
        )

    def test_preserves_comments_quotes_and_final_newline(self):
        make_conf, flag_setting = self.load_api()
        source = "USE='foo -bar' # keep"
        document = make_conf.parse_make_conf(source, {"USE"})

        updated = document.set_values(
            "USE",
            [flag_setting("foo", True), flag_setting("baz", False)],
        )

        self.assertEqual(updated, "USE='foo -baz' # keep")
        self.assertFalse(updated.endswith("\n"))

    def test_adds_missing_variable(self):
        make_conf, flag_setting = self.load_api()
        source = 'CFLAGS="-O2"\n'
        document = make_conf.parse_make_conf(source, {"USE"})

        updated = document.set_values(
            "USE",
            [flag_setting("ssl", True), flag_setting("test", False)],
        )

        self.assertEqual(updated, 'CFLAGS="-O2"\nUSE="ssl -test"\n')

    def test_parses_multiline_use_and_reflows_edited_tokens(self):
        make_conf, flag_setting = self.load_api()
        source = 'USE="foo bar\n     baz -qux"\nCFLAGS="-O2"\n'
        document = make_conf.parse_make_conf(source, {"USE"})

        self.assertEqual(
            document.values("USE"),
            (
                flag_setting("foo", True),
                flag_setting("bar", True),
                flag_setting("baz", True),
                flag_setting("qux", False),
            ),
        )
        updated = document.set_values(
            "USE",
            [
                flag_setting("foo", True),
                flag_setting("bar", False),
                flag_setting("baz", True),
                flag_setting("qux", False),
                flag_setting("new", True),
            ],
        )

        self.assertEqual(
            updated,
            'USE="foo -bar\n     baz -qux new"\nCFLAGS="-O2"\n',
        )

    def test_multiline_preserves_quotes_indentation_comment_and_final_newline(self):
        make_conf, flag_setting = self.load_api()
        source = "USE='foo\n\tbar -baz' # keep"
        document = make_conf.parse_make_conf(source, {"USE"})

        updated = document.set_values(
            "USE",
            [flag_setting("foo", False), flag_setting("baz", False)],
        )

        self.assertEqual(updated, "USE='-foo\n\t-baz' # keep")

    def test_multiline_target_with_expansion_is_rejected_without_change(self):
        make_conf, _ = self.load_api()
        source = 'USE="foo\n     ${BAR}"\n'

        with self.assertRaises(make_conf.UnsupportedConfigSyntax) as raised:
            make_conf.parse_make_conf(source, {"USE"})

        self.assertIn("expansion", str(raised.exception))
        self.assertEqual(source, 'USE="foo\n     ${BAR}"\n')

    def test_rejects_duplicate_managed_assignments(self):
        make_conf, _ = self.load_api()

        with self.assertRaises(make_conf.UnsupportedConfigSyntax):
            make_conf.parse_make_conf('USE="foo"\nUSE="-bar"\n', {"USE"})

    def test_rejects_expansion_or_multiline_target_without_changing_source(self):
        make_conf, _ = self.load_api()
        unsupported_sources = (
            'USE="${USE} foo"\n',
            'USE="foo \\\nbar"\n',
            "USE=$(printf foo)\n",
        )

        for source in unsupported_sources:
            with self.subTest(source=source):
                original = source
                with self.assertRaises(make_conf.UnsupportedConfigSyntax):
                    make_conf.parse_make_conf(source, {"USE"})
                self.assertEqual(source, original)
