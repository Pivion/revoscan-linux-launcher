import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from revoscan_launcher import usb_runtime as ur
from revoscan_launcher.runtime import installed_executable

SHIM_BYTES = b"MZ...shim..." + ur.SHIM_MARKER + b"...end"


def _layout(root: Path, with_shim: bool = True) -> tuple[Path, Path]:
    appdir = root / "appdir"
    prefix = root / "prefix"
    exe = installed_executable(prefix)
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"MZ")
    if with_shim:
        shim = appdir / "usr/lib/revoscan-mf-shim/mf.dll"
        shim.parent.mkdir(parents=True)
        shim.write_bytes(SHIM_BYTES)
    return appdir, prefix


class ShimInstallTests(unittest.TestCase):
    def test_shim_is_copied_next_to_revo_scan(self):
        with tempfile.TemporaryDirectory() as temp:
            appdir, prefix = _layout(Path(temp))
            self.assertTrue(ur.install_mf_shim(appdir, prefix))
            target = installed_executable(prefix).parent / "mf.dll"
            self.assertEqual(target.read_bytes(), SHIM_BYTES)

    def test_missing_shim_in_build_installs_nothing(self):
        with tempfile.TemporaryDirectory() as temp:
            appdir, prefix = _layout(Path(temp), with_shim=False)
            self.assertIsNone(ur.mf_shim_path(appdir))
            self.assertFalse(ur.install_mf_shim(appdir, prefix))
            self.assertFalse((installed_executable(prefix).parent / "mf.dll").exists())

    def test_foreign_mf_dll_is_never_overwritten_or_removed(self):
        with tempfile.TemporaryDirectory() as temp:
            appdir, prefix = _layout(Path(temp))
            target = installed_executable(prefix).parent / "mf.dll"
            target.write_bytes(b"somebody else's mf.dll")
            self.assertFalse(ur.install_mf_shim(appdir, prefix))
            self.assertFalse(ur.remove_mf_shim(prefix))
            self.assertEqual(target.read_bytes(), b"somebody else's mf.dll")

    def test_older_shim_is_replaced_and_removal_is_reversible(self):
        with tempfile.TemporaryDirectory() as temp:
            appdir, prefix = _layout(Path(temp))
            target = installed_executable(prefix).parent / "mf.dll"
            target.write_bytes(b"old " + ur.SHIM_MARKER)
            self.assertTrue(ur.install_mf_shim(appdir, prefix))
            self.assertEqual(target.read_bytes(), SHIM_BYTES)
            self.assertTrue(ur.remove_mf_shim(prefix))
            self.assertFalse(target.exists())
            self.assertFalse(ur.remove_mf_shim(prefix))

    def test_not_installed_revo_scan_installs_nothing(self):
        with tempfile.TemporaryDirectory() as temp:
            appdir, prefix = _layout(Path(temp))
            installed_executable(prefix).unlink()
            self.assertFalse(ur.install_mf_shim(appdir, prefix))


class UdevRuleTests(unittest.TestCase):
    def test_rule_grants_the_seated_user_access_to_revopoint_hid_only(self):
        text = ur.udev_rule_text()
        self.assertIn('SUBSYSTEM=="hidraw"', text)
        self.assertIn('ATTRS{idVendor}=="2207"', text)
        self.assertIn('ATTRS{manufacturer}=="Revopoint"', text)
        self.assertIn('TAG+="uaccess"', text)
        self.assertNotIn("MODE=", text)  # never world-writable
        # uaccess rules must sort before systemd's 73-seat-late.rules.
        self.assertLess(Path(ur.UDEV_RULE_PATH).name, "73-")

    def test_install_runs_one_pkexec_command_and_reloads_udev(self):
        calls = []

        def run(command, **kwargs):
            calls.append(command)
            return type("Done", (), {"returncode": 0, "stdout": "", "stderr": ""})()

        ok, message = ur.install_udev_rule(run=run, which=lambda name: f"/usr/bin/{name}")
        self.assertTrue(ok, message)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][0], "/usr/bin/pkexec")
        script = calls[0][-1]
        self.assertIn(ur.UDEV_RULE_PATH, script)
        self.assertIn("udevadm control --reload", script)
        self.assertIn("udevadm trigger", script)

    def test_install_without_pkexec_explains_instead_of_failing_silently(self):
        ok, message = ur.install_udev_rule(run=None, which=lambda name: None)
        self.assertFalse(ok)
        self.assertIn("pkexec", message)

    def test_cancelled_prompt_is_reported(self):
        def run(command, **kwargs):
            return type("Done", (), {"returncode": 126, "stdout": "", "stderr": "dismissed"})()

        ok, message = ur.install_udev_rule(run=run, which=lambda name: f"/usr/bin/{name}")
        self.assertFalse(ok)
        self.assertIn("not installed", message.lower())


class AccessReportTests(unittest.TestCase):
    def _sysfs(self, root: Path, vendor="2207") -> None:
        usb = root / "devices/usb6/6-1"
        hid = usb / "6-1:1.4/0003:2207:110C.0001/hidraw/hidraw14"
        hid.mkdir(parents=True)
        (usb / "idVendor").write_text(vendor + "\n")
        (root / "class/hidraw").mkdir(parents=True)
        (root / "class/hidraw/hidraw14").symlink_to(hid)

    def test_reports_no_scanner_when_nothing_is_plugged_in(self):
        with tempfile.TemporaryDirectory() as temp:
            report = ur.usb_access_report(sysfs=Path(temp), dev=Path(temp), cameras=[])
        self.assertFalse(report.scanner_present)
        self.assertIn("No USB scanner", report.describe())

    def test_reports_missing_hid_permission(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self._sysfs(root)
            report = ur.usb_access_report(
                sysfs=root, dev=root / "dev", cameras=["cam"], can_access=lambda path: False
            )
        self.assertTrue(report.scanner_present)
        self.assertEqual([p.name for p in report.hid_nodes], ["hidraw14"])
        self.assertFalse(report.ready)
        self.assertIn("Allow USB access", report.describe())

    def test_reports_ready_when_hid_is_accessible(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self._sysfs(root)
            report = ur.usb_access_report(
                sysfs=root, dev=root / "dev", cameras=["cam"], can_access=lambda path: True
            )
        self.assertTrue(report.ready)
        self.assertIn("ready", report.describe().lower())

    def test_other_vendors_hid_devices_are_ignored(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self._sysfs(root, vendor="3434")
            report = ur.usb_access_report(sysfs=root, dev=root / "dev", cameras=["cam"])
        self.assertEqual(report.hid_nodes, [])


class BridgeCommandTests(unittest.TestCase):
    def test_source_run_uses_the_module(self):
        with patch.object(sys, "frozen", False, create=True):
            command = ur.bridge_command()
        self.assertEqual(command[1:], ["-m", "revoscan_launcher", "--usb-bridge"])

    def test_frozen_run_uses_the_launcher_binary(self):
        with patch.object(sys, "frozen", True, create=True), patch.object(sys, "executable", "/x/revoscan-launcher"):
            self.assertEqual(ur.bridge_command(), ["/x/revoscan-launcher", "--usb-bridge"])


class FakeProcess:
    def __init__(self, lines):
        self.stdout = io.StringIO("".join(lines))
        self.killed = False

    def poll(self):
        return None

    def kill(self):
        self.killed = True


class BridgeStartTests(unittest.TestCase):
    def test_start_passes_token_by_environment_and_reads_the_port(self):
        seen = {}

        def popen(command, **kwargs):
            seen["command"], seen["env"] = command, kwargs["env"]
            return FakeProcess(["REVOSCAN_USB_BRIDGE_PORT=45678\n"])

        bridge = ur.start_usb_bridge(popen=popen, base_env={"PATH": "/usr/bin"})
        self.assertEqual(bridge.port, 45678)
        self.assertEqual(len(bridge.token), 32)
        self.assertEqual(seen["env"]["REVOSCAN_USB_BRIDGE_TOKEN"], bridge.token)
        self.assertNotIn(bridge.token, " ".join(seen["command"]))
        self.assertEqual(bridge.environment(), {"REVOSCAN_USB_BRIDGE": f"45678:{bridge.token}"})

    def test_frozen_bridge_unpacks_independently_of_the_launcher(self):
        seen = {}

        def popen(command, **kwargs):
            seen["env"] = kwargs["env"]
            return FakeProcess(["REVOSCAN_USB_BRIDGE_PORT=1\n"])

        with patch.object(sys, "frozen", True, create=True):
            ur.start_usb_bridge(popen=popen, base_env={})
        # Otherwise the helper would share the launcher's temporary unpack
        # directory and die when the launcher window is closed.
        self.assertEqual(seen["env"]["PYINSTALLER_RESET_ENVIRONMENT"], "1")

    def test_bridge_that_reports_no_port_is_killed(self):
        process = FakeProcess(["something unexpected\n"])
        with self.assertRaises(RuntimeError):
            ur.start_usb_bridge(popen=lambda command, **kwargs: process, base_env={})
        self.assertTrue(process.killed)


class EntrypointTests(unittest.TestCase):
    def test_usb_bridge_flag_runs_the_bridge_with_the_environment_token(self):
        from revoscan_launcher.entrypoint import run

        calls = []
        with patch.dict(os.environ, {"REVOSCAN_USB_BRIDGE_TOKEN": "ab" * 16}), patch(
            "revoscan_launcher.usb_bridge.run_bridge", side_effect=lambda token, **kw: calls.append(token) or 0
        ):
            self.assertEqual(run(argv=["--usb-bridge"], stdout=io.StringIO()), 0)
        self.assertEqual(calls, ["ab" * 16])

    def test_usb_bridge_flag_without_token_fails(self):
        from revoscan_launcher.entrypoint import run

        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("REVOSCAN_USB_BRIDGE_TOKEN", None)
            self.assertEqual(run(argv=["--usb-bridge"], stdout=io.StringIO()), 2)


if __name__ == "__main__":
    unittest.main()
