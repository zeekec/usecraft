import importlib
import importlib.util
import unittest


class FakePortageSource:
    def __init__(
        self,
        versions,
        iuse_by_package,
        expand_variables,
        matcher,
        unprefixed_variables=("ARCH",),
        expand_values=None,
        package_atoms=None,
    ):
        self._versions = tuple(versions)
        self._iuse_by_package = iuse_by_package
        self._expand_variables = tuple(expand_variables)
        self._unprefixed_variables = tuple(unprefixed_variables)
        self._expand_values = expand_values or {}
        self._package_atoms = package_atoms or {}
        self._matcher = matcher

    def all_versions(self):
        return self._versions

    def iuse(self, version):
        return self._iuse_by_package[(version.cpv, version.repository)]

    def use_expand_variables(self):
        return self._expand_variables

    def use_expand_unprefixed_variables(self):
        return self._unprefixed_variables

    def use_expand_values(self, variable):
        return self._expand_values.get(variable, ())

    def atom_matches(self, atom, version):
        return self._matcher(atom, version)

    def package_atom(self, version):
        return self._package_atoms[(version.cpv, version.repository)]


class PortageDataTests(unittest.TestCase):
    def load_api(self):
        self.assertIsNotNone(
            importlib.util.find_spec("usecraft.portage_data"),
            "the Portage catalog module must exist",
        )
        return (
            importlib.import_module("usecraft.models"),
            importlib.import_module("usecraft.portage_data"),
        )

    def make_catalog(
        self,
        models,
        portage_data,
        versions,
        iuse_by_package,
        package_atoms=None,
    ):
        source = FakePortageSource(
            versions,
            iuse_by_package,
            ("ARCH", "LINGUAS", "CPU_FLAGS_X86"),
            lambda atom, version: atom
            == "={}::{}".format(version.cpv, version.repository),
            expand_values={
                "ARCH": ("amd64", "x86"),
                "LINGUAS": ("en", "fr"),
                "CPU_FLAGS_X86": ("sse2", "sse4_2"),
            },
            package_atoms=package_atoms,
        )
        return portage_data.SystemPortageCatalog(source)

    def test_search_keeps_repository_and_portage_version_order(self):
        models, portage_data = self.load_api()
        versions = [
            models.PackageVersion("dev-libs/alpha-2.10", "gentoo", "Alpha"),
            models.PackageVersion("dev-libs/alpha-2.10", "overlay", "Alpha overlay"),
            models.PackageVersion("dev-libs/alpha-2.9", "gentoo", "Alpha"),
        ]
        catalog = self.make_catalog(models, portage_data, versions, {})

        result = catalog.search_packages("dev-libs/alpha")

        self.assertEqual(
            [(version.cpv, version.repository) for version in result],
            [
                ("dev-libs/alpha-2.10", "gentoo"),
                ("dev-libs/alpha-2.10", "overlay"),
                ("dev-libs/alpha-2.9", "gentoo"),
            ],
        )

    def test_metadata_maps_iuse_and_expand_groups(self):
        models, portage_data = self.load_api()
        version = models.PackageVersion("app-editors/editor-1.0", "gentoo", "Editor")
        catalog = self.make_catalog(
            models,
            portage_data,
            [version],
            {
                (version.cpv, version.repository):
                "+gui -debug linguas_en cpu_flags_x86_sse2 amd64"
            },
        )

        metadata = catalog.package_metadata(version)

        self.assertEqual(
            metadata.declared_flags,
            frozenset({"gui", "debug", "linguas_en", "cpu_flags_x86_sse2", "amd64"}),
        )
        self.assertEqual(
            dict(metadata.expand_groups),
            {
                "ARCH": frozenset({"amd64"}),
                "LINGUAS": frozenset({"en"}),
                "CPU_FLAGS_X86": frozenset({"sse2"}),
            },
        )

    def test_global_use_flags_exclude_expand_values(self):
        models, portage_data = self.load_api()
        version = models.PackageVersion("app-editors/editor-1.0", "gentoo", "Editor")
        catalog = self.make_catalog(
            models,
            portage_data,
            [version],
            {(version.cpv, version.repository): "+gui -debug linguas_en amd64"},
        )

        self.assertEqual(catalog.global_use_flags(), ("debug", "gui"))

    def test_expand_values_are_grouped_by_variable(self):
        models, portage_data = self.load_api()
        english = models.PackageVersion("app-text/reader-1.0", "gentoo", "Reader")
        french = models.PackageVersion("app-text/reader-2.0", "gentoo", "Reader")
        catalog = self.make_catalog(
            models,
            portage_data,
            [english, french],
            {
                (english.cpv, english.repository): "linguas_en cpu_flags_x86_sse2",
                (french.cpv, french.repository): "linguas_fr cpu_flags_x86_sse4_2",
            },
        )

        self.assertEqual(
            catalog.use_expand_variables(),
            ("ARCH", "CPU_FLAGS_X86", "LINGUAS"),
        )
        self.assertEqual(catalog.use_expand_values("ARCH"), ("amd64", "x86"))
        self.assertEqual(catalog.use_expand_values("LINGUAS"), ("en", "fr"))
        self.assertEqual(catalog.use_expand_values("CPU_FLAGS_X86"), ("sse2", "sse4_2"))

    def test_expand_flag_name_respects_unprefixed_variables(self):
        models, portage_data = self.load_api()
        version = models.PackageVersion("app-text/reader-1.0", "gentoo", "Reader")
        catalog = self.make_catalog(
            models,
            portage_data,
            [version],
            {(version.cpv, version.repository): "amd64 linguas_en"},
        )

        self.assertEqual(catalog.expand_flag_name("ARCH", "amd64"), "amd64")
        self.assertEqual(catalog.expand_flag_name("LINGUAS", "en"), "linguas_en")

    def test_atom_matching_respects_version_and_repository(self):
        models, portage_data = self.load_api()
        version = models.PackageVersion("dev-libs/library-1.0", "overlay", "Library")
        catalog = self.make_catalog(
            models,
            portage_data,
            [version],
            {(version.cpv, version.repository): "ssl"},
        )

        self.assertTrue(catalog.atom_matches("=dev-libs/library-1.0::overlay", version))
        self.assertFalse(catalog.atom_matches("=dev-libs/library-1.0::gentoo", version))
        self.assertFalse(catalog.atom_matches("=dev-libs/library-2.0::overlay", version))

    def test_same_cpv_metadata_is_repository_specific(self):
        models, portage_data = self.load_api()
        gentoo = models.PackageVersion("cat/pkg-1.0", "gentoo", "Package")
        overlay = models.PackageVersion("cat/pkg-1.0", "overlay", "Package overlay")
        catalog = self.make_catalog(
            models,
            portage_data,
            [gentoo, overlay],
            {
                (gentoo.cpv, gentoo.repository): "gentoo_only",
                (overlay.cpv, overlay.repository): "overlay_only",
            },
        )

        self.assertEqual(
            catalog.package_metadata(gentoo).declared_flags,
            frozenset({"gentoo_only"}),
        )
        self.assertEqual(
            catalog.package_metadata(overlay).declared_flags,
            frozenset({"overlay_only"}),
        )

    def test_source_failure_is_reported_as_catalog_error(self):
        models, portage_data = self.load_api()
        version = models.PackageVersion("cat/pkg-1.0", "gentoo", "Package")

        class BrokenSource(FakePortageSource):
            def iuse(self, selected):
                raise RuntimeError("metadata unavailable")

        source = BrokenSource(
            [version],
            {},
            ("ARCH",),
            lambda atom, selected: False,
        )
        catalog = portage_data.SystemPortageCatalog(source)

        with self.assertRaises(portage_data.PortageCatalogError):
            catalog.package_metadata(version)

    def test_package_atom_uses_catalog_package_key(self):
        models, portage_data = self.load_api()
        version = models.PackageVersion(
            "dev-libs/soap-client-2.1-r3",
            "overlay",
            "SOAP client",
        )
        catalog = self.make_catalog(
            models,
            portage_data,
            [version],
            {(version.cpv, version.repository): "ssl"},
            package_atoms={(version.cpv, version.repository): "dev-libs/soap-client"},
        )
        self.assertTrue(
            hasattr(catalog, "package_atom"),
            "the catalog must provide a version-free package atom",
        )

        self.assertEqual(catalog.package_atom(version), "dev-libs/soap-client")
