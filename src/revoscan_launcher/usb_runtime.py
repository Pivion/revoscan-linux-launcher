"""Launcher-side setup for the experimental USB scanner connection.

Two pieces have to be in place before Revo Scan starts: the Media Foundation
shim (``mf.dll``) next to ``RevoScan6.exe``, and the native bridge process it
talks to. Both are opt-in and reversible; nothing here runs unless asked.
"""

from __future__ import annotations

import os
import secrets
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from .runtime import installed_executable
from .usb_bridge import ALLOWED_VENDORS, discover_cameras

# Present in the shim binary (it is the name of the variable the shim reads),
# and used to recognise our own mf.dll so foreign files are never touched.
SHIM_MARKER = b"REVOSCAN_USB_BRIDGE"
SHIM_RELATIVE_PATH = "usr/lib/revoscan-mf-shim/mf.dll"
_PORT_PREFIX = "REVOSCAN_USB_BRIDGE_PORT="


def mf_shim_path(appdir: Path) -> Path | None:
    candidate = Path(appdir) / SHIM_RELATIVE_PATH
    return candidate if candidate.is_file() else None


def _installed_shim(prefix: Path) -> Path:
    return installed_executable(prefix).parent / "mf.dll"


def _is_ours(path: Path) -> bool:
    try:
        return SHIM_MARKER in path.read_bytes()
    except OSError:
        return False


def install_mf_shim(appdir: Path, prefix: Path) -> bool:
    """Copy the shim next to Revo Scan. Returns True when it is in place."""
    source = mf_shim_path(appdir)
    if source is None or not installed_executable(prefix).is_file():
        return False
    target = _installed_shim(prefix)
    if target.exists() and not _is_ours(target):
        return False
    if not target.exists() or target.read_bytes() != source.read_bytes():
        shutil.copyfile(source, target)
    return True


def remove_mf_shim(prefix: Path) -> bool:
    """Remove our shim from the Revo Scan folder. Foreign files are left alone."""
    target = _installed_shim(prefix)
    if not target.is_file() or not _is_ours(target):
        return False
    target.unlink()
    return True


def bridge_command() -> list[str]:
    if getattr(sys, "frozen", False):
        return [sys.executable, "--usb-bridge"]
    return [sys.executable, "-m", "revoscan_launcher", "--usb-bridge"]


@dataclass
class UsbBridge:
    port: int
    token: str
    process: object

    def environment(self) -> dict[str, str]:
        return {"REVOSCAN_USB_BRIDGE": f"{self.port}:{self.token}"}


def start_usb_bridge(popen=subprocess.Popen, base_env: dict[str, str] | None = None) -> UsbBridge:
    """Start the native bridge and wait for the port it listens on.

    The token travels in the child's environment, never on its command line.
    The bridge exits by itself once no client has used it for a while.
    """
    token = secrets.token_hex(16)
    env = dict(os.environ if base_env is None else base_env)
    env["REVOSCAN_USB_BRIDGE_TOKEN"] = token
    if getattr(sys, "frozen", False):
        # Give the helper its own unpack directory so it outlives the launcher.
        env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    process = popen(
        bridge_command(),
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        start_new_session=True,
    )
    line = process.stdout.readline().strip()
    if not line.startswith(_PORT_PREFIX) or not line[len(_PORT_PREFIX):].isdigit():
        process.kill()
        raise RuntimeError("The USB bridge did not start.")
    return UsbBridge(port=int(line[len(_PORT_PREFIX):]), token=token, process=process)


# --- access to the scanner's HID control interface ---------------------------

UDEV_RULE_PATH = "/etc/udev/rules.d/70-revopoint-scanner.rules"


def udev_rule_text() -> str:
    """udev rule letting the logged-in desktop user open a Revopoint scanner's
    HID control interface. The cameras need no rule: desktop Linux already
    grants the seated user access to video devices."""
    lines = [
        "# Installed by RevoScan Linux Launcher: USB scanner control interface.",
    ]
    for vendor in sorted(ALLOWED_VENDORS):
        lines.append(
            f'KERNEL=="hidraw*", SUBSYSTEM=="hidraw", ATTRS{{idVendor}}=="{vendor:04x}", '
            'ATTRS{manufacturer}=="Revopoint", TAG+="uaccess"'
        )
    return "\n".join(lines) + "\n"


def install_udev_rule(run=subprocess.run, which=shutil.which) -> tuple[bool, str]:
    """Install the rule with one administrator prompt (pkexec)."""
    pkexec = which("pkexec")
    if not pkexec:
        return False, (
            f"pkexec was not found. Save the rule to {UDEV_RULE_PATH} as administrator, "
            "then replug the scanner."
        )
    with tempfile.NamedTemporaryFile("w", suffix=".rules", delete=False, encoding="ascii") as handle:
        handle.write(udev_rule_text())
        staged = handle.name
    script = (
        f"install -m 644 '{staged}' '{UDEV_RULE_PATH}' && udevadm control --reload && "
        "udevadm trigger --action=add --subsystem-match=hidraw"
    )
    try:
        done = run([pkexec, "sh", "-c", script], capture_output=True, text=True, timeout=300, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, f"USB access rule not installed: {exc}"
    finally:
        try:
            os.unlink(staged)
        except OSError:
            pass
    if done.returncode != 0:
        return False, "USB access rule not installed (the administrator prompt was cancelled or failed)."
    return True, "USB access allowed. If the scanner is not found, unplug it and plug it back in."


def _hid_nodes(sysfs: Path, dev: Path) -> list[Path]:
    nodes: list[Path] = []
    try:
        entries = sorted((Path(sysfs) / "class/hidraw").iterdir(), key=lambda p: (len(p.name), p.name))
    except OSError:
        return nodes
    for entry in entries:
        try:
            current = entry.resolve()
        except OSError:
            continue
        for parent in current.parents:
            vendor_file = parent / "idVendor"
            if vendor_file.is_file():
                try:
                    vendor = int(vendor_file.read_text().strip(), 16)
                except (OSError, ValueError):
                    break
                if vendor in ALLOWED_VENDORS:
                    nodes.append(Path(dev) / entry.name)
                break
    return nodes


@dataclass
class UsbAccessReport:
    scanner_present: bool
    hid_nodes: list[Path] = field(default_factory=list)
    hid_accessible: bool = False

    @property
    def ready(self) -> bool:
        return self.scanner_present and bool(self.hid_nodes) and self.hid_accessible

    def describe(self) -> str:
        if not self.scanner_present:
            return "No USB scanner found. Plug the scanner in with its USB cable."
        if not self.hid_nodes:
            return "Scanner cameras found, but not its control interface. Unplug it and plug it back in."
        if not self.hid_accessible:
            return "Scanner found, but its control interface is locked. Click Allow USB access."
        return "USB scanner ready."


def usb_access_report(
    sysfs: Path = Path("/sys"),
    dev: Path = Path("/dev"),
    cameras=None,
    can_access=lambda path: os.access(path, os.R_OK | os.W_OK),
) -> UsbAccessReport:
    found = discover_cameras(sysfs=sysfs, dev=dev) if cameras is None else cameras
    nodes = _hid_nodes(Path(sysfs), Path(dev))
    return UsbAccessReport(
        scanner_present=bool(found),
        hid_nodes=nodes,
        hid_accessible=bool(nodes) and all(can_access(node) for node in nodes),
    )
