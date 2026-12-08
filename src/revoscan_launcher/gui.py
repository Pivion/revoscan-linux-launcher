"""Tk launcher UI; business logic lives in installer/gpu/runtime modules."""

from __future__ import annotations

import os
from pathlib import Path
import io
import shutil
import subprocess
import threading
import tkinter as tk
from tkinter import filedialog, font as tkfont, messagebox, ttk
import webbrowser

from .gpu import (
    AMD_TARGETS,
    DEFAULT_TARGET_KEY,
    EXPERIMENTAL_SOURCE_VENDORS,
    MAPPABLE_SOURCE_VENDORS,
    GpuAdapter,
    GpuTarget,
    detect_adapters,
)
from .installer import (
    SUPPORT_PAGE,
    download_official_installer,
    fetch_latest_official_installer,
)
from .network import (
    ensure_firewall_allows,
    firewall_report,
    parse_subnets,
    scanner_subnets,
)
from . import settings as launcher_settings
from .usb_runtime import (
    install_mf_shim,
    install_udev_rule,
    remove_mf_shim,
    start_usb_bridge,
    usb_access_report,
)
from .runtime import (
    build_revoscan_environment,
    installed_version,
    installed_executable,
    mapping_layer_dir,
    sanitize_bluetooth,
    set_wine_display_scale,
    set_wine_gpu_override,
    use_physical_gpu_identity,
)


WINDOW_TITLE = "RevoScan Linux Launcher"
# 0 writes nothing, so a size the user set in winecfg is kept; 100% is the way
# back to Wine's own default.
SCALE_LABELS = {0: "Leave as it is", **{p: f"{p}%" for p in launcher_settings.DISPLAY_SCALES}}
FONT = "Sans 10"
WINDOW_WIDTH = 780
SCREEN_MARGIN = 80  # Room for panels and window decorations.
# Lines kept free under the GPU section for the Test report, so it fills
# reserved space instead of pushing the sections below out of view.
MAPPING_STATUS_LINES = 3


def initial_height(required: int, screen: int, margin: int = SCREEN_MARGIN) -> int:
    """Window height that fits the content, capped at the screen height."""
    return min(required, screen - margin)


def reserved_height(linespace: int, lines: int = MAPPING_STATUS_LINES) -> int:
    return linespace * lines


def summarize_mapping_report(text: str) -> str:
    """Reduce a Test report to its verdict and the profile it tested.

    The full report lists every Vulkan device; the verdict is its last line,
    so it goes first where a short status area cannot clip it.
    """
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if not lines:
        return "No output."
    if len(lines) == 1:
        return lines[0]
    profile = next((line for line in lines if line.startswith("Mapping profile:")), "")
    summary = [lines[-1]]
    if profile and profile != lines[-1]:
        summary.append(profile)
    return "\n".join(summary)


def update_decision(installed: str | None, latest: str) -> str:
    """Compare the installed version with the one Revopoint lists.

    Returns "update", "current", or "unknown" when the installed version
    cannot be read.
    """
    try:
        have = tuple(int(part) for part in (installed or "").split("."))
        listed = tuple(int(part) for part in latest.split("."))
    except ValueError:
        return "unknown"
    if not have:
        return "unknown"
    width = max(len(have), len(listed))
    have += (0,) * (width - len(have))
    # A listing with fewer parts ("6.4.5") matches any build of that version.
    if listed == have[: len(listed)]:
        return "current"
    listed += (0,) * (width - len(listed))
    return "update" if listed > have else "current"


def adapter_label(adapter: GpuAdapter) -> str:
    """One-line name for the GPU list: vendor, model, PCI ID — each once."""
    vendor = adapter.vendor.upper() if adapter.vendor in ("amd", "nvidia") else adapter.vendor.title()
    name = adapter.name
    if adapter.identity in name:  # sysfs gave no product name
        name = "GPU"
    if name.casefold().startswith(vendor.casefold()):
        name = name[len(vendor):].strip() or "GPU"
    return f"{vendor} {name} ({adapter.identity})"


def desktop_opener_environment(base_env: dict[str, str] | None = None) -> dict[str, str]:
    """Keep AppImage/PyInstaller libraries from shadowing the host file manager."""
    env = dict(os.environ if base_env is None else base_env)
    for key in (
        "LD_LIBRARY_PATH",
        "LD_PRELOAD",
        "PYTHONHOME",
        "PYTHONPATH",
        "QT_PLUGIN_PATH",
        "QT_QPA_PLATFORM_PLUGIN_PATH",
    ):
        env.pop(key, None)
    return env


class Launcher:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title(WINDOW_TITLE)
        self.root.minsize(700, 660)
        self.root.option_add("*Font", FONT)
        style = ttk.Style(self.root)
        if "clam" in style.theme_names():
            style.theme_use("clam")

        self.appdir = Path(os.environ["APPDIR"]) if os.environ.get("APPDIR") else None
        self.data_home = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share"))
        self.data_dir = self.data_home / "revoscan-linux-launcher"
        self.prefix = self.data_dir / "wineprefix"
        self.cache_dir = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "revoscan-linux-launcher"
        self.installer_path = tk.StringVar()
        self.selected_adapter: GpuAdapter | None = None
        self.adapter_items: list[GpuAdapter] = []
        self.mapping_enabled = tk.BooleanVar(value=False)
        self.target_key = tk.StringVar(value=DEFAULT_TARGET_KEY)
        self.status = tk.StringVar(value="Choose the Revo Scan installer to begin.")
        self._busy = False
        self.settings_path = launcher_settings.default_path()

        self._build_ui()
        self._restore_settings()
        self.refresh_adapters()
        # The firewall probe runs only when the user asks for it: firewalld
        # queries go through polkit and can prompt for a password, which must
        # never happen as a side effect of opening the launcher.
        self._refresh_install_state()
        self._size_to_content()

    def _build_ui(self) -> None:
        outer = ttk.Frame(self.root, padding=18)
        outer.pack(fill="both", expand=True)

        header = ttk.Frame(outer)
        header.pack(fill="x")
        ttk.Label(header, text=WINDOW_TITLE, font=("Sans", 18, "bold")).pack(side="left")
        # Launch sits at the top: it is what a returning user came for. The
        # scanner and GPU choices below apply to the next launch.
        style = ttk.Style(self.root)
        style.configure("Launch.TButton", font=("Sans", 11, "bold"), padding=(18, 8))
        self.launch_button = ttk.Button(
            header, text="Launch Revo Scan", style="Launch.TButton", command=self.launch_revoscan
        )
        self.launch_button.pack(side="right")
        ttk.Label(
            outer,
            text=(
                "Unofficial launcher for Revo Scan 6 — not supported by Revopoint. "
                "Revopoint software is not bundled."
            ),
            foreground="#9a4b00",
            wraplength=720,
        ).pack(anchor="w", pady=(3, 14))

        self.installer_box = ttk.LabelFrame(outer, text="1 · Install", padding=12)
        self.installer_box.pack(fill="x", pady=(0, 12))
        # Once Revo Scan is installed the section collapses to this one row.
        self.update_row = ttk.Frame(self.installer_box)
        self.installed_text = tk.StringVar(value="")
        ttk.Label(self.update_row, textvariable=self.installed_text).pack(side="left")
        ttk.Button(self.update_row, text="Update from file…", command=self.update_from_file).pack(side="right")
        ttk.Button(self.update_row, text="Check for update", command=self.find_latest).pack(
            side="right", padx=8
        )
        self.install_body = ttk.Frame(self.installer_box)
        row = ttk.Frame(self.install_body)
        row.pack(fill="x")
        ttk.Entry(row, textvariable=self.installer_path).pack(side="left", fill="x", expand=True)
        ttk.Button(row, text="Choose installer…", command=self.choose_installer).pack(side="left", padx=(8, 0))
        buttons = ttk.Frame(self.install_body)
        buttons.pack(fill="x", pady=(8, 0))
        ttk.Button(buttons, text="Download latest from Revopoint", command=self.find_latest).pack(side="left")
        ttk.Button(buttons, text="Revopoint download page", command=lambda: webbrowser.open(SUPPORT_PAGE)).pack(side="left", padx=8)
        self.install_button = ttk.Button(buttons, text="Install Revo Scan", command=self.run_installer)
        self.install_button.pack(side="right")
        ttk.Label(
            self.install_body,
            text="Downloads come from Revopoint and ask for your confirmation. You accept their terms.",
            foreground="#555555",
            wraplength=700,
        ).pack(anchor="w", pady=(8, 0))

        scan_box = ttk.LabelFrame(outer, text="2 · Scanner", padding=12)
        scan_box.pack(fill="x", pady=(0, 12))
        ttk.Label(scan_box, text="Wi-Fi", font=("Sans", 10, "bold")).pack(anchor="w")
        ttk.Label(
            scan_box,
            text=(
                "Connect your spare Wi-Fi adapter to the scanner in your desktop's network "
                "settings, then allow it through the firewall."
            ),
            foreground="#555555",
            wraplength=700,
        ).pack(anchor="w", pady=(2, 0))
        firewall_row = ttk.Frame(scan_box)
        firewall_row.pack(fill="x", pady=(6, 0))
        ttk.Label(firewall_row, text="Scanner network:").pack(side="left")
        self.scanner_subnet = tk.StringVar()
        ttk.Entry(firewall_row, textvariable=self.scanner_subnet, width=24).pack(side="left", padx=8)
        self.firewall_button = ttk.Button(
            firewall_row, text="Allow scanner", command=self.allow_firewall
        )
        self.firewall_button.pack(side="left")
        ttk.Button(
            firewall_row, text="Check status", command=self.refresh_firewall_status
        ).pack(side="left", padx=8)
        self.firewall_status = tk.StringVar(value="Not checked yet.")
        ttk.Label(scan_box, textvariable=self.firewall_status, wraplength=700).pack(
            anchor="w", pady=(6, 0)
        )

        ttk.Separator(scan_box).pack(fill="x", pady=10)
        ttk.Label(scan_box, text="USB cable (experimental)", font=("Sans", 10, "bold")).pack(anchor="w")
        usb_row = ttk.Frame(scan_box)
        usb_row.pack(fill="x", pady=(6, 0))
        self.usb_enabled = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            usb_row, text="Connect by USB", variable=self.usb_enabled, command=self._save_settings
        ).pack(side="left")
        self.usb_button = ttk.Button(usb_row, text="Allow USB access", command=self.allow_usb)
        self.usb_button.pack(side="left", padx=(16, 8))
        ttk.Button(usb_row, text="Check USB", command=self.refresh_usb_status).pack(side="left")
        self.usb_status = tk.StringVar(value="Not checked yet. Tested with a POP 4 only.")
        ttk.Label(scan_box, textvariable=self.usb_status, wraplength=700).pack(anchor="w", pady=(6, 0))

        gpu_box = ttk.LabelFrame(outer, text="3 · GPU (optional)", padding=12)
        gpu_box.pack(fill="x", pady=(0, 12))
        adapter_row = ttk.Frame(gpu_box)
        adapter_row.pack(fill="x")
        ttk.Label(adapter_row, text="Your GPU:").pack(side="left")
        self.adapter_combo = ttk.Combobox(adapter_row, state="readonly", width=56)
        self.adapter_combo.pack(side="left", fill="x", expand=True, padx=8)
        self.adapter_combo.bind("<<ComboboxSelected>>", lambda _event: self._update_mapping_controls())
        ttk.Button(adapter_row, text="Refresh", command=self.refresh_adapters).pack(side="left")
        ttk.Button(adapter_row, text="Test", command=self.verify_mapping).pack(
            side="left", padx=(8, 0)
        )
        target_row = ttk.Frame(gpu_box)
        target_row.pack(fill="x", pady=(8, 0))
        ttk.Checkbutton(
            target_row,
            text="Report GPU as:",
            variable=self.mapping_enabled,
            command=self._mapping_toggled,
        ).pack(side="left")
        self.target_combo = ttk.Combobox(
            target_row,
            state="disabled",
            textvariable=self.target_key,
            values=tuple(AMD_TARGETS),
            width=28,
        )
        self.target_combo.pack(side="left", padx=8)
        self.target_combo.bind("<<ComboboxSelected>>", lambda _event: self._save_settings())
        self.target_combo.configure(values=tuple(t.name for t in AMD_TARGETS.values()))
        self._target_by_name = {t.name: t for t in AMD_TARGETS.values()}
        self.target_combo.set(AMD_TARGETS[DEFAULT_TARGET_KEY].name)
        ttk.Label(
            gpu_box,
            text=(
                "Only if Revo Scan won't use your GPU. This changes what Revo Scan is told, "
                "not what your GPU can do."
            ),
            foreground="#555555",
            wraplength=700,
        ).pack(anchor="w", pady=(8, 0))
        self.mapping_status = tk.StringVar(value="")
        # Fixed-height area: a Test report fills it instead of growing the
        # layout. The window is never resized after it is shown, because
        # window managers differ in how they apply later resizes.
        status_area = ttk.Frame(
            gpu_box,
            height=reserved_height(tkfont.Font(root=self.root, font=FONT).metrics("linespace")),
        )
        status_area.pack(fill="x", pady=(6, 0))
        status_area.pack_propagate(False)
        ttk.Label(status_area, textvariable=self.mapping_status, wraplength=700).pack(anchor="nw")

        run_box = ttk.LabelFrame(outer, text="4 · Display and data", padding=12)
        run_box.pack(fill="x", pady=(0, 12))
        scale_row = ttk.Frame(run_box)
        scale_row.pack(fill="x", pady=(0, 8))
        ttk.Label(scale_row, text="Revo Scan size:").pack(side="left")
        self.scale_combo = ttk.Combobox(
            scale_row, state="readonly", width=16, values=tuple(SCALE_LABELS.values())
        )
        self.scale_combo.pack(side="left", padx=8)
        self.scale_combo.set(SCALE_LABELS[0])
        self.scale_combo.bind("<<ComboboxSelected>>", lambda _event: self._save_settings())
        ttk.Label(
            scale_row,
            text="If Revo Scan looks too small or too large. Applies at the next launch.",
            foreground="#555555",
        ).pack(side="left")
        run_row = ttk.Frame(run_box)
        run_row.pack(fill="x")
        ttk.Button(run_row, text="Open data folder", command=self.open_prefix).pack(side="right")
        ttk.Label(run_row, text=str(self.prefix), foreground="#555555").pack(side="left")

        ttk.Label(outer, textvariable=self.status, wraplength=720).pack(anchor="w", pady=(2, 0))

    def _size_to_content(self) -> None:
        """Size the window once, before it is shown, to fit its content."""
        self.root.update_idletasks()
        height = initial_height(self.root.winfo_reqheight(), self.root.winfo_screenheight())
        self.root.geometry(f"{WINDOW_WIDTH}x{height}")

    def _runtime_appdir(self) -> Path | None:
        """AppImage dir when running from the AppImage, else the extracted
        per-user runtime (~/.local/share/revoscan-linux-launcher/appdir)."""
        if self.appdir and (self.appdir / "usr/bin/wine64").is_file():
            return self.appdir
        extracted = self.data_dir / "appdir"
        if (extracted / "usr/bin/wine64").is_file():
            return extracted
        return None

    def _wine_executable(self) -> Path | None:
        appdir = self._runtime_appdir()
        if appdir:
            candidate = appdir / "usr/bin/wine64"
            if candidate.is_file():
                return candidate
        for candidate in (shutil.which("wine64"), shutil.which("wine")):
            if candidate:
                return Path(candidate)
        return None

    def _appdir_for_runtime(self) -> Path:
        return self._runtime_appdir() or Path("/")

    def _current_adapter(self) -> GpuAdapter | None:
        index = self.adapter_combo.current()
        return self.adapter_items[index] if 0 <= index < len(self.adapter_items) else None

    def _selected_gpu(self) -> tuple[GpuAdapter | None, GpuTarget | None]:
        adapter = self._current_adapter()
        if (
            not self.mapping_enabled.get()
            or adapter is None
            or adapter.vendor not in MAPPABLE_SOURCE_VENDORS
        ):
            return adapter, None
        target = self._target_by_name.get(self.target_combo.get())
        return adapter, target

    def refresh_adapters(self) -> None:
        self.adapter_items = detect_adapters()
        labels = [adapter_label(a) for a in self.adapter_items]
        self.adapter_combo["values"] = labels
        if labels:
            if self.adapter_combo.current() < 0:
                self.adapter_combo.current(0)
            self.status.set(f"Found {len(labels)} GPU(s).")
        else:
            self.adapter_combo.set("No AMD, Intel or NVIDIA GPU found")
            self.status.set("No GPU found. Check your graphics driver, then refresh.")
        self._update_mapping_controls()

    def _update_mapping_controls(self) -> None:
        adapter = self._current_adapter()
        supported = adapter is not None and adapter.vendor in MAPPABLE_SOURCE_VENDORS
        enabled = self.mapping_enabled.get() and supported
        self.target_combo.configure(state="readonly" if enabled else "disabled")
        if self.mapping_enabled.get() and not supported:
            self.status.set(
                "GPU mapping works with AMD, Intel and NVIDIA GPUs."
            )
        self._update_mapping_status()

    def _update_mapping_status(self) -> None:
        if not self.mapping_enabled.get():
            self.mapping_status.set("Off. Revo Scan sees your real GPU.")
            return
        layer_dir = mapping_layer_dir(self._appdir_for_runtime())
        if layer_dir is None:
            self.mapping_status.set(
                "GPU mapping isn't available in this build. Revo Scan will start without it."
            )
        else:
            adapter = self._current_adapter()
            if adapter is not None and adapter.vendor in EXPERIMENTAL_SOURCE_VENDORS:
                self.mapping_status.set(
                    f"Ready. Experimental on {adapter.vendor.upper()} GPUs: "
                    "tested with marker-based laser scans only."
                )
            else:
                self.mapping_status.set("Ready.")

    def verify_mapping(self) -> None:
        adapter, target = self._selected_gpu()
        if target is None or adapter is None:
            self.mapping_status.set("Turn on GPU mapping and pick a target first.")
            return
        self.mapping_status.set("Testing…")
        threading.Thread(
            target=self._verify_mapping_worker, args=(adapter, target), daemon=True
        ).start()

    def _verify_mapping_worker(self, adapter: GpuAdapter, target: GpuTarget) -> None:
        from .entrypoint import check_vulkan_identity

        buffer = io.StringIO()
        try:
            check_vulkan_identity(buffer, source=adapter, target=target)
            text = buffer.getvalue().strip()
        except Exception as exc:  # pragma: no cover - defensive
            text = f"Mapping check failed: {exc}"
        self.root.after(0, lambda: self.mapping_status.set(summarize_mapping_report(text)))

    def _detected_scanner_subnets(self) -> list[str]:
        try:
            return [link.cidr for link in scanner_subnets()]
        except (OSError, subprocess.SubprocessError):
            return []

    def refresh_firewall_status(self) -> None:
        threading.Thread(target=self._firewall_status_worker, daemon=True).start()

    def _firewall_status_worker(self) -> None:
        subnets = self._detected_scanner_subnets()
        try:
            report = firewall_report(subnets[:1])
        except Exception as exc:
            self.root.after(
                0, lambda error=exc: self.firewall_status.set(f"Firewall check failed: {error}")
            )
            return
        self.root.after(0, lambda: self._show_firewall_report(subnets, report))

    def _show_firewall_report(self, subnets: list[str], report) -> None:
        if not self.scanner_subnet.get() and subnets:
            self.scanner_subnet.set(subnets[0])
        self.firewall_status.set(report.describe())

    def allow_firewall(self) -> None:
        text = self.scanner_subnet.get().strip()
        if not text:
            # Cheap, password-free lookup: only `ip`, never firewalld.
            detected = self._detected_scanner_subnets()
            if detected:
                self.scanner_subnet.set(detected[0])
                text = detected[0]
        try:
            targets = parse_subnets(text)
        except ValueError as exc:
            self.firewall_status.set(f"That isn't a valid address: {exc}")
            return
        if not targets:
            self.firewall_status.set(
                "Enter the scanner's network first."
            )
            return
        self.firewall_button.configure(state="disabled")
        self.firewall_status.set("Allowing the scanner…")
        threading.Thread(target=self._firewall_allow_worker, args=(targets,), daemon=True).start()

    def _firewall_allow_worker(self, targets: list[str]) -> None:
        messages: list[str] = []
        for target in targets:
            try:
                ok, message = ensure_firewall_allows(target)
            except Exception as exc:  # pragma: no cover - defensive
                ok, message = False, f"{target}: {exc}"
            messages.append(message)
            if not ok:
                break
        self.root.after(0, lambda: self._firewall_allow_done(messages))

    def _firewall_allow_done(self, messages: list[str]) -> None:
        self.firewall_button.configure(state="normal")
        self.firewall_status.set(" ".join(messages))

    def _mapping_toggled(self) -> None:
        self._update_mapping_controls()
        self._save_settings()

    def _selected_scale(self) -> int:
        """Chosen display scale in percent; 0 leaves Wine's setting alone."""
        text = self.scale_combo.get()
        return next((percent for percent, label in SCALE_LABELS.items() if label == text), 0)

    def _save_settings(self) -> None:
        """Remember the USB box, the GPU box, its target and the display scale."""
        target = self._target_by_name.get(self.target_combo.get())
        launcher_settings.save(
            self.settings_path,
            launcher_settings.Settings(
                usb_enabled=bool(self.usb_enabled.get()),
                mapping_enabled=bool(self.mapping_enabled.get()),
                target_key=target.key if target else DEFAULT_TARGET_KEY,
                display_scale=self._selected_scale(),
            ),
        )

    def _restore_settings(self) -> None:
        saved = launcher_settings.load(self.settings_path)
        self.usb_enabled.set(saved.usb_enabled)
        self.mapping_enabled.set(saved.mapping_enabled)
        self.target_combo.set(AMD_TARGETS[saved.target_key].name)
        self.scale_combo.set(SCALE_LABELS[saved.display_scale])

    def refresh_usb_status(self) -> None:
        self.usb_status.set(usb_access_report().describe())

    def allow_usb(self) -> None:
        if not messagebox.askokcancel(
            "Allow USB access",
            "This installs a system rule (udev) that lets you, the logged-in user, open the "
            "control interface of Revopoint USB scanners. It asks for an administrator password.",
            parent=self.root,
        ):
            return
        self.usb_button.configure(state="disabled")
        self.usb_status.set("Waiting for the administrator prompt…")
        threading.Thread(target=self._allow_usb_worker, daemon=True).start()

    def _allow_usb_worker(self) -> None:
        try:
            _, message = install_udev_rule()
        except Exception as exc:  # pragma: no cover - defensive
            message = f"USB access rule not installed: {exc}"
        self.root.after(0, lambda: self._allow_usb_done(message))

    def _allow_usb_done(self, message: str) -> None:
        self.usb_button.configure(state="normal")
        self.usb_status.set(message)

    def _apply_usb(self, env: dict[str, str]) -> None:
        """Set up or remove the USB scanner path for this launch."""
        if not self.usb_enabled.get():
            remove_mf_shim(self.prefix)
            return
        if not install_mf_shim(self._appdir_for_runtime(), self.prefix):
            self.usb_status.set("USB support isn't available in this build. Starting without it.")
            return
        try:
            bridge = start_usb_bridge()
        except (OSError, RuntimeError):
            self.usb_status.set("The USB helper could not start. Starting without USB.")
            return
        env.update(bridge.environment())

    def set_installer_path(self, path: str | Path) -> None:
        self.installer_path.set(str(path))
        self._refresh_install_state()

    def choose_installer(self) -> None:
        selected = filedialog.askopenfilename(
            title="Select the official Revo Scan Windows installer",
            filetypes=[("Windows installer", "RevoScan6-*-windows-x86_64.exe"), ("Executable", "*.exe")],
        )
        if selected:
            self.set_installer_path(selected)
            self.status.set("Installer selected. Click Install Revo Scan.")

    def find_latest(self) -> None:
        if self._busy:
            return
        self._busy = True
        self.status.set("Looking for the latest installer…")
        threading.Thread(target=self._lookup_latest_worker, daemon=True).start()

    def _lookup_latest_worker(self) -> None:
        try:
            release = fetch_latest_official_installer()
            self.root.after(0, lambda: self._handle_latest(release))
        except Exception as exc:
            self.root.after(0, lambda error=exc: self._lookup_failed(error))

    def _lookup_failed(self, exc: Exception) -> None:
        self._busy = False
        self.status.set(f"Couldn't find a download link: {exc}")
        if messagebox.askyesno(
            "Manual download",
            "No download link found. Open Revopoint's download page in your browser?",
            parent=self.root,
        ):
            webbrowser.open(SUPPORT_PAGE)

    def _handle_latest(self, release) -> None:
        installed = installed_version(self.prefix)
        if installed_executable(self.prefix).is_file() and update_decision(installed, release.version) == "current":
            self._busy = False
            self.status.set(f"Revo Scan {installed} is the latest version Revopoint lists ({release.version}).")
            return
        self._confirm_download(release)

    def update_from_file(self) -> None:
        self.choose_installer()
        if Path(self.installer_path.get()).expanduser().is_file():
            self._offer_update_run("the selected installer")

    def _offer_update_run(self, what: str) -> None:
        if messagebox.askyesno(
            "Update Revo Scan",
            f"Run {what} now?\n\nClose Revo Scan first. The installer opens its own window; "
            "you complete its prompts and accept Revopoint's terms yourself.",
            parent=self.root,
        ):
            self.run_installer()

    def _confirm_download(self, release) -> None:
        if not messagebox.askyesno(
            "Confirm official installer download",
            f"Revopoint lists Revo Scan {release.version}.\n\nURL:\n{release.url}\n\nDownload to the launcher cache?",
            parent=self.root,
        ):
            self._busy = False
            self.status.set("Download cancelled.")
            return
        self.status.set(f"Downloading Revo Scan {release.version}…")
        threading.Thread(target=self._download_worker, args=(release,), daemon=True).start()

    def _download_worker(self, release) -> None:
        destination = self.cache_dir / Path(release.url).name
        try:
            path = download_official_installer(
                release,
                destination,
                progress=lambda done, total: self.root.after(
                    0, lambda: self.status.set(self._progress_text(done, total))
                ),
            )
            self.root.after(0, lambda: self._download_succeeded(path, release.version))
        except Exception as exc:
            self.root.after(0, lambda error=exc: self._download_failed(error))

    @staticmethod
    def _progress_text(done: int, total: int | None) -> str:
        if total:
            return f"Downloading… {done / total:.0%} ({done // (1024 * 1024)} / {total // (1024 * 1024)} MiB)"
        return f"Downloading… {done // (1024 * 1024)} MiB"

    def _download_succeeded(self, path: Path, version: str) -> None:
        self._busy = False
        self.set_installer_path(path)
        self.status.set(f"Downloaded Revo Scan {version}.")
        if installed_executable(self.prefix).is_file():
            self._offer_update_run(f"the Revo Scan {version} installer")

    def _download_failed(self, exc: Exception) -> None:
        self._busy = False
        self.status.set(f"Installer download failed: {exc}")
        messagebox.showerror("Download failed", str(exc), parent=self.root)

    def _refresh_install_state(self) -> None:
        executable = installed_executable(self.prefix)
        selected_installer = Path(self.installer_path.get()).expanduser()
        installed = executable.is_file()
        self.launch_button.configure(state="normal" if installed else "disabled")
        self.install_button.configure(state="normal" if selected_installer.is_file() else "disabled")
        # Installed: collapse section 1 to a one-line update row.
        if installed:
            version = installed_version(self.prefix)
            self.installed_text.set(f"Revo Scan {version} is installed." if version else "Revo Scan is installed.")
            self.installer_box.configure(text="1 · Update")
            self.install_body.pack_forget()
            self.update_row.pack(fill="x")
        else:
            self.installer_box.configure(text="1 · Install")
            self.update_row.pack_forget()
            self.install_body.pack(fill="x")

    def run_installer(self) -> None:
        installer = Path(self.installer_path.get()).expanduser()
        wine = self._wine_executable()
        if not installer.is_file():
            messagebox.showerror("No installer", "Choose the Revo Scan installer first.", parent=self.root)
            return
        if not wine:
            messagebox.showerror("Wine missing", "Wine is missing from this build.", parent=self.root)
            return
        self.data_dir.mkdir(parents=True, exist_ok=True)
        env = build_revoscan_environment(self._appdir_for_runtime(), self.prefix, None, None)
        self._sanitize_prefix(env)
        env["WINELOADER"] = str(wine)
        try:
            process = subprocess.Popen([str(wine), str(installer)], env=env, cwd=str(installer.parent))
            self.status.set("Follow the installer's prompts.")
            self._poll_installer(process)
        except OSError as exc:
            messagebox.showerror("Could not start installer", str(exc), parent=self.root)

    def _poll_installer(self, process: subprocess.Popen) -> None:
        if process.poll() is None:
            self.root.after(1000, lambda: self._poll_installer(process))
            return
        self._refresh_install_state()
        self.status.set("Installation finished." if installed_executable(self.prefix).is_file() else "Installer closed. Check its output if Revo Scan didn't install.")

    def launch_revoscan(self) -> None:
        executable = installed_executable(self.prefix)
        wine = self._wine_executable()
        if not executable.is_file():
            messagebox.showerror("Revo Scan not installed", "Install Revo Scan first.", parent=self.root)
            return
        if not wine:
            messagebox.showerror("Wine missing", "Wine is missing from this build.", parent=self.root)
            return
        adapter, target = self._selected_gpu()
        if target is not None and mapping_layer_dir(self._appdir_for_runtime()) is None:
            target = None
            self.mapping_status.set(
                "GPU mapping isn't available here — starting without it."
            )
        try:
            env = build_revoscan_environment(
                self._appdir_for_runtime(), self.prefix, adapter, target
            )
            self._sanitize_prefix(env)
            env["WINELOADER"] = str(wine)
            self._apply_usb(env)
            if target:
                # Revo Scan reads its GPU list from DXGI; the wined3d renderer
                # switch makes that read the layer's mapped Vulkan identity.
                set_wine_gpu_override(self.prefix, wine, env, target)
            else:
                # Without this Wine invents an adapter that Revo Scan accepts,
                # so "off" would still behave like a mapping.
                use_physical_gpu_identity(self.prefix, wine, env)
            set_wine_display_scale(wine, env, self._selected_scale())
            subprocess.Popen([str(wine), str(executable)], env=env, cwd=str(executable.parent))
            if target:
                self.status.set(
                    f"Revo Scan started. GPU reported as {target.name}."
                )
            else:
                self.status.set("Revo Scan started.")
        except (OSError, ValueError) as exc:
            messagebox.showerror("Could not launch Revo Scan", str(exc), parent=self.root)

    def _sanitize_prefix(self, env: dict[str, str]) -> None:
        """Strip Wine's Bluetooth driver from the prefix before wine runs."""
        removed = sanitize_bluetooth(self.prefix)
        if removed:
            self.status.set(
                "Adjusted the Wine setup for this launch."
            )

    def open_prefix(self) -> None:
        self.prefix.mkdir(parents=True, exist_ok=True)
        opener = shutil.which("xdg-open")
        command = [opener, str(self.prefix)] if opener else None
        if command is None:
            gio = shutil.which("gio")
            command = [gio, "open", str(self.prefix)] if gio else None
        if command is None:
            self.status.set(f"No file manager found. Data folder: {self.prefix}")
            return
        try:
            subprocess.Popen(command, env=desktop_opener_environment())
            self.status.set(f"Opening {self.prefix}")
        except OSError as exc:
            self.status.set(f"Couldn't open the data folder: {exc}")


def main() -> None:
    root = tk.Tk()
    Launcher(root)
    root.mainloop()
