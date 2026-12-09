# Cross-distro release matrix

No distro family is yet marked fully supported. Pin concrete image tags and record kernel, libc, graphics stack, and test result before release. The current build baseline is Ubuntu 22.04 / glibc 2.35.

| Family | Planned pinned smoke test | Launcher GUI | Wine prefix | Vulkan / scan | State |
|---|---|---|---|---|---|
| Ubuntu | 22.04 builder image + Xvfb | passed | not fully tested | no GPU | partial |
| Debian | 12 slim + Xvfb | passed | 64-bit prefix created; container lacked Vulkan/desktop driver | no GPU | partial |
| Pop!_OS | 24.04 desktop; 0.1.2 AppImage | CLI Wine/TLS checks pass | 0.1.1 failed: RevoScan6 died at `rvscan` plugin start (window never mapped) because Wine's `winebth` driver exposed the host BlueZ radio and `simpleble.dll` hit still-stubbed WinRT Bluetooth APIs (`E_NOTIMPL`). 0.1.2 strips the driver from the bundled Wine and sanitizes prefixes; full UI launches and renders on the COSMIC Wayland session (`DISPLAY=:1`) | POP 4 detected by an earlier system-Wine run; no scan | passes for Revo Scan UI on 0.1.2; BLE scanner discovery disabled (WLAN unaffected) |
| Fedora | 44 container + Xvfb | timed out during WineBoot | inconclusive | no GPU | not passed |
| Fedora (desktop) | one Fedora 45 KDE Plasma (Wayland) desktop, Radeon 780M; 0.2.0 AppImage | passed | install and launch work | 0.1.3: multiple laser-mode scans over Wi-Fi with GPU mapping, through fusion and meshing (maintainer; Revo Scan log 2026-11-29 and 2026-12-04). 0.2.0: scanning over USB also works (maintainer: point clouds captured as expected). Export not recorded | scanning works over Wi-Fi and USB, one machine |
| Fedora (Intel laptop) | maintainer's Fedora laptop, described as "Intel 5 320"; tested 2026-12-07 | passed | install and launch work | USB scanner connection works; Wi-Fi worked on an earlier occasion (from memory); the Intel Arc B580 target did not enable GPU acceleration; GPU acceleration works with an AMD target and a scan produced point clouds that looked right (slower than CPU mode on this laptop) | works, one machine |
| openSUSE | pinned Leap image + Xvfb | not run | not run | not run | untested |
| Arch Linux | pinned image + Xvfb | not run | not run | not run | untested |
| CachyOS (Arch-based) | contributor's KDE Wayland desktop, GeForce RTX 3090; AppImage built from the NVIDIA branch | reported working | reported working | contributor report: NVIDIA mapped to AMD, marker-based laser scans through fusion and meshing (`docs/nvidia-investigation.md`); export not tested | contributor report, one machine |
| Ubuntu (hybrid laptop) | tester's Ubuntu 26.04.1 GNOME laptop, Intel UHD + GeForce RTX 3060 Laptop (driver 595.112.07); 0.2.3-rc1 AppImage | reported working | reported working | tester report (issue #3): NVIDIA card mapped to AMD RX 7700 XT without PRIME offload variables; scan over USB (POP 4), fusion, meshing and STL export completed | tester report, one machine |

The AppImage was built on Ubuntu 22.04 to lower the glibc baseline. A preview binary launching on one distro does not establish compatibility across all target families; AppImage guidance calls for target-specific builds and tests.

## Required checks per target

- AppImage runtime extraction and launcher startup.
- Launcher opens before Wine/Revo Scan; no automatic installer launch.
- Bundled 64-bit Wine ELF dependencies resolve on the target baseline.
- Host Vulkan loader and driver remain host-provided; enumerate actual adapters without substituting host graphics libraries.
- Download flow accepts only official HTTPS URLs, uses the bundled CA bundle, and enforces installer-size limits.
- Local installer path and existing user prefix are handled without overwriting user data.
- Intel source mapping is tested on one Intel GPU (scan with GPU acceleration through an AMD target). NVIDIA source mapping stays experimental beyond the contributor's recorded scan modes. Passing Revo Scan's identity filter alone is never proof of compute compatibility.
- USB connection is reported as experimental for any scanner model it has not been scanned with; so far that is everything except the POP 4 (connected over USB on two machines).
- At least one complete POP 4 scan/fusion/export on each supported GPU mapping before claiming scanning success.
