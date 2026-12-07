# Changelog

## Unreleased

Launcher

- The *Test* report no longer pushes section 4 off the bottom of the window. The GPU section keeps room for the report, and the window opens at the height its content needs (it previously cut off the bottom on some displays). The window is never resized after it opens, so it does not jump on desktops that re-place resized windows.
- NVIDIA graphics cards can now use *Report GPU as* (experimental). Under Wine, Revo Scan's NVIDIA (CUDA) acceleration is unavailable and its Vulkan path accepts only AMD cards; reporting the NVIDIA card as AMD enables GPU acceleration. Tested on a GeForce RTX 3090 with Revo Scan 6.4.5: marker-based laser scanning, GPU fusion and meshing worked. Foreground segmentation and other scan modes are untested. The window marks NVIDIA mapping as experimental. Known issue: with the Dark object preset the live preview can take a few seconds to start; wait, or restart the scan.
- `--vulkan-check` now also picks an NVIDIA adapter when it is the only mappable GPU.

Vulkan layer

- Accepts NVIDIA (`0x10de`) as a source adapter. Target identities are unchanged (AMD/Intel profiles only).
- The mapping log line says "(deviceID preserved)" only when the device ID was actually kept; it previously printed it even when a target device ID replaced it.

## 0.1.3 — 2026-11-06

Launcher

- Scanner setup is now one button: the launcher detects the scanner's subnet on your spare Wi-Fi adapter, adds the firewalld rule (runtime + permanent) and shows whether traffic is already allowed. Scanning for and connecting Wi-Fi networks inside the launcher is gone — connect the adapter in your desktop's network settings.
- The firewall status is only checked when you press *Check status*, so opening the launcher no longer triggers a password prompt.
- GPU mapping now works: mapping also switches Wine to its Vulkan renderer, which is what Revo Scan's GPU check reads. Revo Scan lists the selected AMD card and enables GPU acceleration.
- New *Test* button shows exactly what Revo Scan will be told about your GPU.
- Mapping is not claimed when the layer is unavailable; Revo Scan starts unmapped and the status says so.
- `python -m revoscan_launcher` now honours `--check-wine`, `--vulkan-check` and `--check-latest-installer` instead of starting the GUI.
- Rewritten window copy and README: usage-first, shorter labels, no implementation detail.

Packaging

- The Vulkan layer manifest uses a manifest-relative `./librevoscan_gpu_map.so` path; a bare name failed to load in some launcher/Wine environments.
- `VK_LAYER_PATH` is only set when the layer manifest and library are both present.
- Build script takes the version from `pyproject.toml` and writes `dist/RevoScan-Linux-Launcher-<version>-x86_64.AppImage`.

Known limits

- Bluetooth scanner discovery does not work under Wine; Wi-Fi and USB are unaffected.
- Preview build: distro coverage is still Ubuntu 22.04-built-with-host-drivers only.
