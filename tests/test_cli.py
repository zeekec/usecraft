import importlib
import importlib.util
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import ANY, patch


class CliTests(unittest.TestCase):
    def test_main_runs_app(self):
        self.assertIsNotNone(
            importlib.util.find_spec("usecraft"),
            "the usecraft package must be importable",
        )
        cli = importlib.import_module("usecraft.cli")
        self.assertTrue(
            hasattr(cli, "SystemPortageCatalog"),
            "the CLI must construct the system Portage catalog",
        )

        catalog = object()
        with patch.object(
            cli.SystemPortageCatalog,
            "from_system",
            return_value=catalog,
        ) as from_system, patch.object(cli, "UsecraftApp") as app:
            cli.main([])

        from_system.assert_called_once_with()
        app.assert_called_once_with(
            catalog=catalog,
            config_root=Path("/etc/portage"),
            change_plan=ANY,
        )
        app.return_value.run.assert_called_once_with()

    def test_help_lists_config_root_argument(self):
        cli = importlib.import_module("usecraft.cli")

        with patch("sys.stdout", new_callable=io.StringIO) as stdout:
            with self.assertRaises(SystemExit) as raised:
                cli.main(["--help"])

        self.assertEqual(raised.exception.code, 0)
        output = stdout.getvalue()
        self.assertIn("usage:", output)
        self.assertIn("config_root", output)

    def test_positional_config_root_is_passed_to_app(self):
        cli = importlib.import_module("usecraft.cli")
        with tempfile.TemporaryDirectory() as temp_dir:
            config_root = Path(temp_dir)
            catalog = object()
            with patch.object(
                cli.SystemPortageCatalog,
                "from_system",
                return_value=catalog,
            ), patch.object(cli, "UsecraftApp") as app:
                cli.main([str(config_root)])

        app.assert_called_once_with(
            catalog=catalog,
            config_root=config_root,
            change_plan=ANY,
        )

    def test_non_directory_config_root_is_rejected(self):
        cli = importlib.import_module("usecraft.cli")
        with tempfile.NamedTemporaryFile() as handle, patch(
            "sys.stderr", new_callable=io.StringIO
        ) as stderr, patch.object(cli, "UsecraftApp") as app:
            with self.assertRaises(SystemExit) as raised:
                cli.main([handle.name])

        self.assertEqual(raised.exception.code, 2)
        self.assertIn("not a directory", stderr.getvalue())
        app.assert_not_called()

    def test_main_reports_portage_error_without_traceback(self):
        self.assertIsNotNone(
            importlib.util.find_spec("usecraft"),
            "the usecraft package must be importable",
        )
        cli = importlib.import_module("usecraft.cli")
        self.assertTrue(
            hasattr(cli, "SystemPortageCatalog"),
            "the CLI must handle Portage catalog errors",
        )

        with patch.object(
            cli.SystemPortageCatalog,
            "from_system",
            side_effect=cli.PortageCatalogError("Portage is unavailable"),
        ), patch("sys.stderr", new_callable=io.StringIO) as stderr, patch.object(
            cli, "UsecraftApp"
        ) as app:
            cli.main([])

        self.assertIn("Portage is unavailable", stderr.getvalue())
        self.assertNotIn("Traceback", stderr.getvalue())
        app.assert_not_called()
