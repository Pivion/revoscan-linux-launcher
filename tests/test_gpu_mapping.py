import unittest

from revoscan_launcher.gpu import (
    AMD_TARGETS,
    DEFAULT_TARGET_KEY,
    MAPPABLE_SOURCE_VENDORS,
    GpuAdapter,
    GpuTarget,
    build_mapping_environment,
    parse_pci_id,
)


class GpuMappingTests(unittest.TestCase):
    def test_recognizes_amd_and_intel_pci_vendors(self):
        amd = GpuAdapter.from_pci("0x1002", "0x1900", "Radeon 780M")
        intel = GpuAdapter.from_pci("0x8086", "0x7d55", "Arc Graphics")
        self.assertEqual(amd.vendor, "amd")
        self.assertEqual(intel.vendor, "intel")
        self.assertEqual(parse_pci_id("0x8086"), 0x8086)

    def test_invalid_pci_ids_are_rejected(self):
        with self.assertRaises(ValueError):
            parse_pci_id("not-a-pci-id")

    def test_targets_are_known_profiles_and_mapping_is_explicit(self):
        self.assertTrue(AMD_TARGETS)
        # Revo Scan's Vulkan filter accepts AMD only, so every target is AMD.
        self.assertTrue(all(t.vendor_id == 0x1002 for t in AMD_TARGETS.values()))
        self.assertNotIn("intel-b580", AMD_TARGETS)
        # The oldest profile is the default: most likely to be known to any Revo Scan build.
        self.assertEqual(DEFAULT_TARGET_KEY, "rx-6750-gre")
        self.assertEqual(next(iter(AMD_TARGETS)), DEFAULT_TARGET_KEY)
        self.assertIn(DEFAULT_TARGET_KEY, AMD_TARGETS)
        self.assertTrue(all(t.device_id != 0 for t in AMD_TARGETS.values()))
        source = GpuAdapter.from_pci("0x8086", "0x7d55", "Intel Arc Graphics")
        self.assertEqual(build_mapping_environment(source, None), {})
        target = AMD_TARGETS["rx-7700-xt"]
        env = build_mapping_environment(source, target)
        self.assertEqual(env["REVOSCAN_MAP_SOURCE_VENDOR"], "8086")
        self.assertEqual(env["REVOSCAN_MAP_SOURCE_DEVICE"], "7d55")
        self.assertEqual(env["REVOSCAN_MAP_TARGET_VENDOR"], "1002")
        self.assertEqual(env["REVOSCAN_MAP_TARGET_NAME"], target.name)

    def test_non_amd_targets_are_rejected(self):
        source = GpuAdapter.from_pci("0x8086", "0xfd80", "Intel Graphics")
        with self.assertRaises(ValueError):
            build_mapping_environment(
                source, GpuTarget("intel-b580", "Intel(R) Arc(TM) B580 Graphics", 0x8086, 0xE202)
            )
        with self.assertRaises(ValueError):
            build_mapping_environment(source, GpuTarget("fake", "Fake GPU", 0x10DE, 0x1234))

    def test_nvidia_source_maps_to_a_built_in_target(self):
        source = GpuAdapter.from_pci("0x10de", "0x2204", "NVIDIA GeForce RTX 3090")
        target = AMD_TARGETS["rx-7700-xt"]
        env = build_mapping_environment(source, target)
        self.assertEqual(env["REVOSCAN_MAP_SOURCE_VENDOR"], "10de")
        self.assertEqual(env["REVOSCAN_MAP_SOURCE_DEVICE"], "2204")
        self.assertEqual(env["REVOSCAN_MAP_TARGET_VENDOR"], "1002")
        self.assertEqual(env["REVOSCAN_MAP_TARGET_DEVICE"], "7480")

    def test_mappable_source_vendors(self):
        self.assertEqual(MAPPABLE_SOURCE_VENDORS, frozenset({"amd", "intel", "nvidia"}))

    def test_mapping_rejects_unknown_source_vendors(self):
        source = GpuAdapter.from_pci("0x1234", "0x0001", "Unknown GPU")
        self.assertEqual(source.vendor, "unknown")
        with self.assertRaises(ValueError):
            build_mapping_environment(source, AMD_TARGETS["rx-7700-xt"])


if __name__ == "__main__":
    unittest.main()
