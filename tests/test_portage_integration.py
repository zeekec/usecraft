import importlib.util
import unittest


@unittest.skipUnless(
    importlib.util.find_spec("portage") is not None,
    "Portage Python API is not available in this environment",
)
class PortageIntegrationTests(unittest.TestCase):
    def test_system_catalog_initializes_read_only(self):
        from usecraft.portage_data import PortageCatalogError, SystemPortageCatalog

        try:
            catalog = SystemPortageCatalog.from_system()
        except PortageCatalogError as error:
            self.skipTest("Portage repository data is unavailable: {}".format(error))

        self.assertIsNotNone(catalog)
