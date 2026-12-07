import importlib.util
import unittest
from pathlib import Path

_SPEC = importlib.util.spec_from_file_location(
    "mf_shim_exports", Path(__file__).resolve().parents[1] / "scripts/mf_shim_exports.py"
)
exports = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(exports)

OBJDUMP = """
[Ordinal/Name Pointer] Table
\t[   0] +base[   1] 1234 MFCreateDeviceSource
\t[   1] +base[   2] 1250 MFCreateTopology
\t[   2] MFEnumDeviceSources

The Function Table
"""


class ExportGenerationTests(unittest.TestCase):
    def test_names_are_read_from_both_objdump_layouts(self):
        self.assertEqual(
            exports.parse_export_names(OBJDUMP),
            ["MFCreateDeviceSource", "MFCreateTopology", "MFEnumDeviceSources"],
        )

    def test_only_the_two_device_calls_are_replaced(self):
        text = exports.render_def(exports.parse_export_names(OBJDUMP))
        self.assertIn("MFCreateDeviceSource = shim_MFCreateDeviceSource", text)
        self.assertIn("MFEnumDeviceSources = shim_MFEnumDeviceSources", text)
        self.assertIn("MFCreateTopology = forward_MFCreateTopology", text)

    def test_every_forwarded_export_gets_a_thunk_slot(self):
        text = exports.render_thunks(exports.parse_export_names(OBJDUMP))
        self.assertIn("shim_forward_slots[1]", text)
        self.assertIn('"MFCreateTopology"', text)
        self.assertIn("forward_MFCreateTopology", text)
        self.assertNotIn("forward_MFEnumDeviceSources", text)


if __name__ == "__main__":
    unittest.main()
