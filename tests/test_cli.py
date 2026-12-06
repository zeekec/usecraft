import importlib
import importlib.util
import unittest
from unittest.mock import patch


class CliTests(unittest.TestCase):
    def test_main_runs_app(self):
        self.assertIsNotNone(
            importlib.util.find_spec("usecraft"),
            "the usecraft package must be importable",
        )
        cli = importlib.import_module("usecraft.cli")

        with patch.object(cli.UsecraftApp, "run") as run:
            cli.main()

        run.assert_called_once_with()
