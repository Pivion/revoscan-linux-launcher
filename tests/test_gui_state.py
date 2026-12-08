import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from revoscan_launcher.gui import Launcher
from revoscan_launcher.network import FirewallReport


class FakeVar:
    def __init__(self, value=""):
        self.value = value

    def set(self, value):
        self.value = value

    def get(self):
        return self.value


class FakeButton:
    def __init__(self):
        self.state = None

    def configure(self, **kwargs):
        self.state = kwargs.get("state")


class FakeSection:
    """Stands in for the section frame, its update row and its install body."""

    def __init__(self):
        self.text = None
        self.shown = False

    def configure(self, **kwargs):
        self.text = kwargs.get("text", self.text)

    def pack(self, **kwargs):
        self.shown = True

    def pack_forget(self):
        self.shown = False


def _with_install_section(launcher):
    launcher.installer_box = FakeSection()
    launcher.update_row = FakeSection()
    launcher.install_body = FakeSection()
    launcher.installed_text = FakeVar()
    return launcher


class InstallerButtonStateTests(unittest.TestCase):
    def test_not_installed_shows_the_full_install_section(self):
        with tempfile.TemporaryDirectory() as temp:
            launcher = _with_install_section(Launcher.__new__(Launcher))
            launcher.installer_path = FakeVar()
            launcher.prefix = Path(temp) / "prefix"
            launcher.install_button = FakeButton()
            launcher.launch_button = FakeButton()
            launcher._refresh_install_state()
            self.assertEqual(launcher.installer_box.text, "1 · Install")
            self.assertTrue(launcher.install_body.shown)
            self.assertFalse(launcher.update_row.shown)
            self.assertEqual(launcher.launch_button.state, "disabled")

    def test_installed_collapses_to_an_update_row_with_the_version(self):
        from revoscan_launcher.runtime import installed_executable

        with tempfile.TemporaryDirectory() as temp:
            launcher = _with_install_section(Launcher.__new__(Launcher))
            launcher.installer_path = FakeVar()
            launcher.prefix = Path(temp) / "prefix"
            exe = installed_executable(launcher.prefix)
            exe.parent.mkdir(parents=True)
            exe.write_bytes(
                b"MZ" + "ProductVersion".encode("utf-16-le") + b"\0\0" + "6.4.5.1181".encode("utf-16-le") + b"\0\0"
            )
            launcher.install_button = FakeButton()
            launcher.launch_button = FakeButton()
            launcher._refresh_install_state()
            self.assertEqual(launcher.installer_box.text, "1 · Update")
            self.assertTrue(launcher.update_row.shown)
            self.assertFalse(launcher.install_body.shown)
            self.assertEqual(launcher.installed_text.get(), "Revo Scan 6.4.5.1181 is installed.")
            self.assertEqual(launcher.launch_button.state, "normal")

    def test_selecting_a_valid_installer_enables_run_installer_button(self):
        with tempfile.TemporaryDirectory() as temp:
            installer = Path(temp) / "RevoScan6-6.4.1.1088-windows-x86_64.exe"
            installer.write_bytes(b"test fixture")
            launcher = _with_install_section(Launcher.__new__(Launcher))
            launcher.installer_path = FakeVar()
            launcher.prefix = Path(temp) / "prefix"
            launcher.install_button = FakeButton()
            launcher.launch_button = FakeButton()
            launcher.set_installer_path(installer)
            self.assertEqual(launcher.install_button.state, "normal")

    def test_nonexistent_installer_keeps_run_button_disabled(self):
        with tempfile.TemporaryDirectory() as temp:
            launcher = _with_install_section(Launcher.__new__(Launcher))
            launcher.installer_path = FakeVar()
            launcher.prefix = Path(temp) / "prefix"
            launcher.install_button = FakeButton()
            launcher.launch_button = FakeButton()
            launcher.set_installer_path(Path(temp) / "missing.exe")
            self.assertEqual(launcher.install_button.state, "disabled")

    def test_open_prefix_removes_appimage_library_paths_for_desktop_opener(self):
        with tempfile.TemporaryDirectory() as temp:
            prefix = Path(temp) / "wineprefix"
            launcher = Launcher.__new__(Launcher)
            launcher.prefix = prefix
            launcher.__dict__["status"] = FakeVar()
            polluted = {
                "PATH": "/usr/bin",
                "HOME": temp,
                "LD_LIBRARY_PATH": "/tmp/_MEI123:/tmp/.mount_Revo/usr/lib",
                "LD_PRELOAD": "/tmp/_MEI123/libssl.so.3",
                "DISPLAY": ":0",
                "WAYLAND_DISPLAY": "wayland-0",
                "DBUS_SESSION_BUS_ADDRESS": "unix:path=/run/user/1000/bus",
            }
            with patch.dict(os.environ, polluted, clear=True), patch(
                "revoscan_launcher.gui.shutil.which", return_value="/usr/bin/xdg-open"
            ), patch("revoscan_launcher.gui.subprocess.Popen") as popen:
                launcher.open_prefix()
            args, kwargs = popen.call_args
            self.assertEqual(args[0], ["/usr/bin/xdg-open", str(prefix)])
            self.assertNotIn("LD_LIBRARY_PATH", kwargs["env"])
            self.assertNotIn("LD_PRELOAD", kwargs["env"])
            self.assertEqual(kwargs["env"]["DISPLAY"], ":0")
            self.assertEqual(kwargs["env"]["DBUS_SESSION_BUS_ADDRESS"], polluted["DBUS_SESSION_BUS_ADDRESS"])


class FakeRoot:
    def after(self, _delay, callback):
        callback()


class FirewallUiTests(unittest.TestCase):
    def make_launcher(self):
        launcher = Launcher.__new__(Launcher)
        launcher.root = FakeRoot()
        launcher.scanner_subnet = FakeVar("")
        launcher.firewall_status = FakeVar()
        launcher.firewall_button = FakeButton()
        return launcher

    def test_report_prefills_detected_subnet_and_describes_state(self):
        launcher = self.make_launcher()
        report = FirewallReport(state="running", missing=("192.168.179.0/24",))
        launcher._show_firewall_report(["192.168.179.0/24"], report)
        self.assertEqual(launcher.scanner_subnet.get(), "192.168.179.0/24")
        self.assertIn("Allow scanner", launcher.firewall_status.get())

    def test_report_keeps_a_manually_entered_subnet(self):
        launcher = self.make_launcher()
        launcher.scanner_subnet.set("10.0.0.0/24")
        launcher._show_firewall_report(
            ["192.168.179.0/24"], FirewallReport(state="running")
        )
        self.assertEqual(launcher.scanner_subnet.get(), "10.0.0.0/24")

    def test_allow_worker_applies_each_subnet_and_reports_messages(self):
        launcher = self.make_launcher()
        calls = []

        def fake_allow(address):
            calls.append(address)
            return True, f"firewalld now allows {address} (rule persisted)."

        with patch("revoscan_launcher.gui.ensure_firewall_allows", side_effect=fake_allow):
            launcher._firewall_allow_worker(["192.168.179.0/24", "192.168.8.0/24"])
        self.assertEqual(calls, ["192.168.179.0/24", "192.168.8.0/24"])
        self.assertIn("192.168.8.0/24", launcher.firewall_status.get())
        self.assertEqual(launcher.firewall_button.state, "normal")

    def test_allow_worker_stops_after_elevation_failure(self):
        launcher = self.make_launcher()
        calls = []

        def fake_allow(address):
            calls.append(address)
            return False, "Elevation required — run: sudo firewall-cmd …"

        with patch("revoscan_launcher.gui.ensure_firewall_allows", side_effect=fake_allow):
            launcher._firewall_allow_worker(["192.168.179.0/24", "192.168.8.0/24"])
        self.assertEqual(calls, ["192.168.179.0/24"])
        self.assertIn("Elevation required", launcher.firewall_status.get())

    def test_allow_button_rejects_invalid_subnet_without_running_anything(self):
        launcher = self.make_launcher()
        launcher.scanner_subnet.set("999.1.1.1")
        with patch("revoscan_launcher.gui.threading.Thread") as thread:
            launcher.allow_firewall()
        thread.assert_not_called()
        self.assertIn("valid address", launcher.firewall_status.get())

    def test_allow_button_asks_for_a_subnet_when_empty(self):
        launcher = self.make_launcher()
        with patch.object(Launcher, "_detected_scanner_subnets", return_value=[]), patch(
            "revoscan_launcher.gui.threading.Thread"
        ) as thread:
            launcher.allow_firewall()
        thread.assert_not_called()
        self.assertIn("Enter the scanner", launcher.firewall_status.get())

    def test_allow_button_auto_detects_a_subnet_when_the_field_is_empty(self):
        launcher = self.make_launcher()
        created = []

        class FakeThread:
            def __init__(self, target=None, args=(), daemon=None):
                created.append((target, args))

            def start(self):
                pass

        with patch.object(
            Launcher, "_detected_scanner_subnets", return_value=["192.168.179.0/24"]
        ), patch("revoscan_launcher.gui.threading.Thread", FakeThread):
            launcher.allow_firewall()
        self.assertEqual(launcher.scanner_subnet.get(), "192.168.179.0/24")
        self.assertEqual(created[0][1], (["192.168.179.0/24"],))
        self.assertEqual(launcher.firewall_button.state, "disabled")


class MappingStatusTests(unittest.TestCase):
    def test_missing_layer_is_reported_instead_of_claiming_mapping(self):
        with tempfile.TemporaryDirectory() as temp:
            launcher = Launcher.__new__(Launcher)
            launcher.adapter_items = []
            launcher.adapter_combo = FakeCombo(-1)
            launcher.mapping_enabled = FakeVar(True)
            launcher.mapping_status = FakeVar()
            with patch.object(Launcher, "_appdir_for_runtime", return_value=Path(temp)):
                launcher._update_mapping_status()
            self.assertIn("isn't available", launcher.mapping_status.get())

    def test_ready_layer_path_is_shown(self):
        with tempfile.TemporaryDirectory() as temp:
            layer_dir = Path(temp) / "usr/share/vulkan/explicit_layer.d"
            layer_dir.mkdir(parents=True)
            (layer_dir / "VK_LAYER_REVOSCAN_LINUX_GPU_MAP.json").write_text("{}", encoding="utf-8")
            (layer_dir / "librevoscan_gpu_map.so").write_bytes(b"so")
            launcher = Launcher.__new__(Launcher)
            launcher.adapter_items = []
            launcher.adapter_combo = FakeCombo(-1)
            launcher.mapping_enabled = FakeVar(True)
            launcher.mapping_status = FakeVar()
            with patch.object(Launcher, "_appdir_for_runtime", return_value=Path(temp)):
                launcher._update_mapping_status()
            self.assertEqual(launcher.mapping_status.get(), "Ready.")


class FakeSizingRoot:
    def __init__(self, required=850, screen=1440):
        self.required, self.screen = required, screen
        self.geometries = []

    def update_idletasks(self):
        pass

    def winfo_reqheight(self):
        return self.required

    def winfo_screenheight(self):
        return self.screen

    def geometry(self, spec):
        self.geometries.append(spec)


class WindowSizeTests(unittest.TestCase):
    def test_initial_height_fits_content_within_the_screen(self):
        from revoscan_launcher.gui import initial_height

        self.assertEqual(initial_height(required=850, screen=1440), 850)
        # Never taller than the screen minus a margin for panels/decorations.
        self.assertEqual(initial_height(required=1200, screen=1080), 1000)

    def test_mapping_status_area_reserves_whole_lines(self):
        from revoscan_launcher.gui import MAPPING_STATUS_LINES, reserved_height

        # The Test report is summarised to its verdict plus the profile line.
        self.assertGreaterEqual(MAPPING_STATUS_LINES, 3)
        self.assertEqual(reserved_height(linespace=17, lines=7), 119)

    def test_window_is_sized_once_to_its_content(self):
        launcher = Launcher.__new__(Launcher)
        launcher.root = FakeSizingRoot(required=905, screen=1440)
        launcher._size_to_content()
        # Size only, no position: the window manager places the window, and
        # nothing resizes it after it is shown.
        self.assertEqual(launcher.root.geometries, ["780x905"])


class FakeCombo:
    def __init__(self, index=0, text=""):
        self.index = index
        self.text = text
        self.state = None

    def current(self):
        return self.index

    def get(self):
        return self.text

    def configure(self, **kwargs):
        self.state = kwargs.get("state")


def _mapping_launcher(adapter, layer_root):
    from revoscan_launcher.gpu import AMD_TARGETS

    launcher = Launcher.__new__(Launcher)
    launcher.adapter_items = [adapter]
    launcher.adapter_combo = FakeCombo(0)
    launcher.mapping_enabled = FakeVar(True)
    launcher.target_combo = FakeCombo(text=AMD_TARGETS["rx-7700-xt"].name)
    launcher._target_by_name = {t.name: t for t in AMD_TARGETS.values()}
    launcher.status = FakeVar()
    launcher.mapping_status = FakeVar()
    layer_dir = Path(layer_root) / "usr/share/vulkan/explicit_layer.d"
    layer_dir.mkdir(parents=True)
    (layer_dir / "VK_LAYER_REVOSCAN_LINUX_GPU_MAP.json").write_text("{}", encoding="utf-8")
    (layer_dir / "librevoscan_gpu_map.so").write_bytes(b"so")
    return launcher


class MappingControlTests(unittest.TestCase):
    def test_nvidia_adapter_unlocks_target_list_and_is_marked_experimental(self):
        from revoscan_launcher.gpu import GpuAdapter

        nvidia = GpuAdapter.from_pci("0x10de", "0x2204", "NVIDIA GeForce RTX 3090")
        with tempfile.TemporaryDirectory() as temp:
            launcher = _mapping_launcher(nvidia, temp)
            with patch.object(Launcher, "_appdir_for_runtime", return_value=Path(temp)):
                launcher._update_mapping_controls()
                adapter, target = launcher._selected_gpu()
        self.assertEqual(launcher.target_combo.state, "readonly")
        self.assertIn("experimental", launcher.mapping_status.get().lower())
        self.assertIs(adapter, nvidia)
        self.assertEqual(target.key, "rx-7700-xt")

    def test_amd_adapter_status_is_plain_ready(self):
        from revoscan_launcher.gpu import GpuAdapter

        amd = GpuAdapter.from_pci("0x1002", "0x1900", "Radeon 780M")
        with tempfile.TemporaryDirectory() as temp:
            launcher = _mapping_launcher(amd, temp)
            with patch.object(Launcher, "_appdir_for_runtime", return_value=Path(temp)):
                launcher._update_mapping_controls()
        self.assertEqual(launcher.target_combo.state, "readonly")
        self.assertEqual(launcher.mapping_status.get(), "Ready.")

    def test_unknown_vendor_keeps_target_list_disabled(self):
        from revoscan_launcher.gpu import GpuAdapter

        other = GpuAdapter(0x1234, 0x0001, "Unknown GPU")
        with tempfile.TemporaryDirectory() as temp:
            launcher = _mapping_launcher(other, temp)
            with patch.object(Launcher, "_appdir_for_runtime", return_value=Path(temp)):
                launcher._update_mapping_controls()
                _, target = launcher._selected_gpu()
        self.assertEqual(launcher.target_combo.state, "disabled")
        self.assertIsNone(target)
        self.assertIn("NVIDIA", launcher.status.get())


class UsbLaunchTests(unittest.TestCase):
    def _launcher(self, enabled):
        launcher = Launcher.__new__(Launcher)
        launcher.usb_enabled = FakeVar(enabled)
        launcher.usb_status = FakeVar()
        launcher.prefix = Path("/prefix")
        return launcher

    def test_usb_off_removes_the_shim_and_starts_no_bridge(self):
        launcher = self._launcher(False)
        env = {}
        with patch.object(Launcher, "_appdir_for_runtime", return_value=Path("/appdir")), patch(
            "revoscan_launcher.gui.remove_mf_shim"
        ) as remove, patch("revoscan_launcher.gui.start_usb_bridge") as start:
            launcher._apply_usb(env)
        remove.assert_called_once_with(Path("/prefix"))
        start.assert_not_called()
        self.assertEqual(env, {})

    def test_usb_on_installs_the_shim_and_passes_the_bridge_address(self):
        launcher = self._launcher(True)
        env = {}
        bridge = type("Bridge", (), {"environment": lambda self: {"REVOSCAN_USB_BRIDGE": "1:t"}})()
        with patch.object(Launcher, "_appdir_for_runtime", return_value=Path("/appdir")), patch(
            "revoscan_launcher.gui.install_mf_shim", return_value=True
        ) as install, patch("revoscan_launcher.gui.start_usb_bridge", return_value=bridge):
            launcher._apply_usb(env)
        install.assert_called_once_with(Path("/appdir"), Path("/prefix"))
        self.assertEqual(env, {"REVOSCAN_USB_BRIDGE": "1:t"})

    def test_usb_on_without_shim_in_this_build_says_so_and_starts_nothing(self):
        launcher = self._launcher(True)
        env = {}
        with patch.object(Launcher, "_appdir_for_runtime", return_value=Path("/appdir")), patch(
            "revoscan_launcher.gui.install_mf_shim", return_value=False
        ), patch("revoscan_launcher.gui.start_usb_bridge") as start:
            launcher._apply_usb(env)
        start.assert_not_called()
        self.assertEqual(env, {})
        self.assertIn("isn't available", launcher.usb_status.get())

    def test_bridge_failure_does_not_block_the_launch(self):
        launcher = self._launcher(True)
        env = {}
        with patch.object(Launcher, "_appdir_for_runtime", return_value=Path("/appdir")), patch(
            "revoscan_launcher.gui.install_mf_shim", return_value=True
        ), patch("revoscan_launcher.gui.start_usb_bridge", side_effect=RuntimeError("no")):
            launcher._apply_usb(env)
        self.assertEqual(env, {})
        self.assertIn("could not start", launcher.usb_status.get())


class WindowCopyTests(unittest.TestCase):
    def test_test_report_is_summarised_with_the_verdict_first(self):
        from revoscan_launcher.gui import MAPPING_STATUS_LINES, summarize_mapping_report

        report = "\n".join(
            [
                "Mapping profile: 1002:1900 (Radeon 780M) -> AMD Radeon RX 6750 GRE",
                "vendorID = 0x1002", "deviceID = 0x73df", "deviceName = AMD Radeon RX 6750 GRE",
                "vendorID = 0x10005", "deviceID = 0x0000", "deviceName = llvmpipe",
                "vendorID = 0x8086", "deviceID = 0x1234", "deviceName = Intel",
                "Mapping target requested: AMD Radeon RX 6750 GRE",
                "Mapping applied: the reported identity is the mapped target.",
            ]
        )
        summary = summarize_mapping_report(report)
        lines = summary.splitlines()
        self.assertEqual(lines[0], "Mapping applied: the reported identity is the mapped target.")
        self.assertIn("Mapping profile: 1002:1900", lines[1])
        self.assertLessEqual(len(lines), MAPPING_STATUS_LINES)

    def test_single_line_reports_are_kept_as_they_are(self):
        from revoscan_launcher.gui import summarize_mapping_report

        self.assertEqual(summarize_mapping_report("vulkaninfo was not found."), "vulkaninfo was not found.")
        self.assertEqual(summarize_mapping_report("  \n"), "No output.")

    def test_gpu_label_does_not_repeat_the_pci_id(self):
        from revoscan_launcher.gpu import GpuAdapter
        from revoscan_launcher.gui import adapter_label

        unnamed = GpuAdapter(0x1002, 0x1900, "Amd GPU 1002:1900")
        self.assertEqual(adapter_label(unnamed), "AMD GPU (1002:1900)")
        named = GpuAdapter(0x10DE, 0x2204, "GeForce RTX 3090")
        self.assertEqual(adapter_label(named), "NVIDIA GeForce RTX 3090 (10de:2204)")
        already = GpuAdapter(0x8086, 0xE202, "Intel Arc B580")
        self.assertEqual(adapter_label(already), "Intel Arc B580 (8086:e202)")


class UpdateDecisionTests(unittest.TestCase):
    def test_newer_listed_version_is_an_update(self):
        from revoscan_launcher.gui import update_decision

        self.assertEqual(update_decision("6.4.5.1181", "6.5.0.1200"), "update")
        self.assertEqual(update_decision("6.4.5.1181", "6.4.10.5"), "update")

    def test_same_or_older_listed_version_is_current(self):
        from revoscan_launcher.gui import update_decision

        self.assertEqual(update_decision("6.4.5.1181", "6.4.5.1181"), "current")
        self.assertEqual(update_decision("6.4.5.1181", "6.4.5"), "current")
        self.assertEqual(update_decision("6.4.5.1181", "6.3.9.900"), "current")

    def test_unknown_installed_version_cannot_be_compared(self):
        from revoscan_launcher.gui import update_decision

        self.assertEqual(update_decision(None, "6.5.0"), "unknown")
        self.assertEqual(update_decision("garbage", "6.5.0"), "unknown")


class UnmappedLaunchTests(unittest.TestCase):
    def test_mapping_status_when_off_says_what_revo_scan_sees(self):
        with tempfile.TemporaryDirectory() as temp:
            launcher = Launcher.__new__(Launcher)
            launcher.adapter_items = []
            launcher.adapter_combo = FakeCombo(-1)
            launcher.mapping_enabled = FakeVar(False)
            launcher.mapping_status = FakeVar()
            with patch.object(Launcher, "_appdir_for_runtime", return_value=Path(temp)):
                launcher._update_mapping_status()
            self.assertIn("real GPU", launcher.mapping_status.get())


class RememberedSettingsTests(unittest.TestCase):
    def _launcher(self, temp):
        from revoscan_launcher.gpu import AMD_TARGETS

        launcher = Launcher.__new__(Launcher)
        launcher.settings_path = Path(temp) / "settings.json"
        launcher.usb_enabled = FakeVar(False)
        launcher.mapping_enabled = FakeVar(False)
        launcher._target_by_name = {t.name: t for t in AMD_TARGETS.values()}
        launcher.target_combo = FakeCombo(text=AMD_TARGETS["rx-6750-gre"].name)
        launcher.scale_combo = FakeCombo(text="Leave as it is")
        launcher.scale_combo.set = lambda text: setattr(launcher.scale_combo, "text", text)
        return launcher

    def test_display_scale_is_saved_and_restored(self):
        from revoscan_launcher import settings

        with tempfile.TemporaryDirectory() as temp:
            first = self._launcher(temp)
            first.scale_combo.text = "200%"
            first._save_settings()
            self.assertEqual(settings.load(first.settings_path).display_scale, 200)

            second = self._launcher(temp)
            second.target_combo.set = lambda name: setattr(second.target_combo, "text", name)
            second._restore_settings()
            self.assertEqual(second.scale_combo.get(), "200%")

    def test_first_start_leaves_the_display_scale_alone(self):
        with tempfile.TemporaryDirectory() as temp:
            launcher = self._launcher(temp)
            launcher.target_combo.set = lambda name: setattr(launcher.target_combo, "text", name)
            launcher._restore_settings()
            self.assertEqual(launcher.scale_combo.get(), "Leave as it is")

    def test_choices_are_saved_and_restored_on_the_next_start(self):
        from revoscan_launcher import settings
        from revoscan_launcher.gpu import AMD_TARGETS

        with tempfile.TemporaryDirectory() as temp:
            first = self._launcher(temp)
            first.usb_enabled.set(True)
            first.mapping_enabled.set(True)
            first.target_combo.text = AMD_TARGETS["rx-7700-xt"].name
            first._save_settings()
            self.assertEqual(
                settings.load(first.settings_path),
                settings.Settings(usb_enabled=True, mapping_enabled=True, target_key="rx-7700-xt"),
            )

            second = self._launcher(temp)
            second.target_combo.set = lambda name: setattr(second.target_combo, "text", name)
            second._restore_settings()
            self.assertTrue(second.usb_enabled.get())
            self.assertTrue(second.mapping_enabled.get())
            self.assertEqual(second.target_combo.get(), AMD_TARGETS["rx-7700-xt"].name)

    def test_first_start_keeps_everything_off(self):
        with tempfile.TemporaryDirectory() as temp:
            launcher = self._launcher(temp)
            launcher.target_combo.set = lambda name: setattr(launcher.target_combo, "text", name)
            launcher._restore_settings()
            self.assertFalse(launcher.usb_enabled.get())
            self.assertFalse(launcher.mapping_enabled.get())


class WindowTitleTests(unittest.TestCase):
    def test_window_title_matches_the_project_name(self):
        from revoscan_launcher.gui import WINDOW_TITLE

        self.assertEqual(WINDOW_TITLE, "RevoScan Linux Launcher")

    def test_desktop_entry_uses_the_same_name(self):
        from revoscan_launcher.gui import WINDOW_TITLE

        desktop = Path(__file__).resolve().parents[1] / "packaging/revoscan-linux-launcher.desktop"
        self.assertIn(f"Name={WINDOW_TITLE}\n", desktop.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
