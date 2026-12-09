# Changelog

## 0.2.3 — 2026-12-09

The same launcher and Vulkan layer code as 0.2.3-rc1, released after a tester confirmed the two-GPU fix.

- Laptops with two GPUs (issue #3): confirmed by the reporter with 0.2.3-rc1 on an Intel UHD + GeForce RTX 3060 laptop (Ubuntu 26.04, POP 4 over USB). With the NVIDIA card reported as an AMD Radeon RX 7700 XT, Revo Scan saw one Vulkan device, offered GPU acceleration, and a scan, fusion, meshing and STL export completed on the NVIDIA card. The PRIME offload variables were not needed. One laptop; other hybrid combinations are untested.
- **Revo Scan size**: the reporter found 100% right on a 1920x1080 screen at 100% desktop scaling (200% far too large there). Not yet tried on a HiDPI screen from the launcher.

Docs

- The README shows a screenshot of the launcher window.

## 0.2.3-rc1 — 2026-12-08 (pre-release for testing)

Vulkan layer

- Laptops with two GPUs (issue #3): Revo Scan only looks at the first Vulkan device, so on an Intel + NVIDIA laptop *Report GPU as* had no effect when the chosen card was not first. While a card is being reported as another, the layer now shows Revo Scan only that card and hides the others. If the chosen card is not found, nothing is hidden. Checked on an Intel machine with a second (software) Vulkan device; not yet confirmed on a hybrid laptop.

Launcher

- **Test** no longer passes when the reported card exists but is not the first Vulkan device; it names the adapter that is in front of it.
- New **Revo Scan size** choice in section 4 (issue #3): 100% to 200%, for screens where Revo Scan comes out too small or too large. Wine does not follow the desktop's scale factor, and the right value depends on the monitor, so it is a manual choice. It sets Wine's DPI (`LogPixels`) at the next launch and is remembered. The default, *Leave as it is*, writes nothing; choose 100% to go back to Wine's normal size.

## 0.2.2 — 2026-12-07

Launcher

- The launcher remembers your last choices between runs: the *Connect by USB* box, the *Report GPU as* box and its target. They are stored in `~/.config/revoscan-linux-launcher/settings.json`. A first start, or a missing or unreadable file, still means everything off.

## 0.2.1 — 2026-12-07

Launcher

- The Intel Arc B580 choice is gone from *Report GPU as*. Revo Scan's GPU check accepts AMD cards only, so that target could never enable GPU acceleration (confirmed again on an Intel laptop); it was also the default. The list is now AMD-only and defaults to AMD Radeon RX 6750 GRE (the oldest of the three, so the most likely to be recognised), in the window and in `--vulkan-check`. Intel cards can still be reported *as* an AMD card, and GPU acceleration was seen working that way on an Intel laptop (slower than CPU mode there).

Vulkan layer

- Only AMD target identities are accepted; an Intel target is refused by the parser and the mapper.

Docs

- README *Status* names the current release and points to the release page for size and checksum (the 0.2.0 AppImage shipped with the 0.1.3 values in its bundled README), the test command includes `PYTHONPATH=src`, and requirements no longer list NetworkManager.
- Packaging notes, the distro matrix, third-party notices (mingw-w64 runtime and libgcc in the USB shim) and PROGRESS.md corrected where they contradicted the published releases or newer evidence, and now record the laser-mode Wi-Fi scans completed on 0.1.3 and that scanning over USB works on the POP 4.

## 0.2.0 — 2026-12-07

Launcher

- New experimental **Connect by USB** option. Revo Scan reads USB scanners through Windows Media Foundation capture, which Wine does not implement, so until now a USB-connected scanner was never found. The launcher now bridges those calls to the Linux camera drivers (V4L2) and the scanner's UVC extension unit. Tested on one POP 4 with Revo Scan 6.4.5: the scanner connects as "USB 3.0", the preview runs and both cameras stream. Works with and without GPU acceleration in Revo Scan. *Check USB* and *Allow USB access* handle the one permission the scanner's control interface needs.
- Earlier notes said USB connections were "unaffected" under Wine. That was untested and wrong: USB did not work before this option.
- The window title and app-menu name are now "RevoScan Linux Launcher".
- With **Report GPU as** unticked, Revo Scan now sees your real GPU. Before, Wine's default renderer invented an adapter ("ATI Radeon HD 5600 Series") that Revo Scan accepted as an AMD card, so GPU acceleration stayed available as if a mapping were on. Unticked launches now select Wine's Vulkan renderer without the mapping layer. If Revo Scan then rejects your real GPU, tick the box and choose a target.
- Section 1 becomes a one-line **Update** row once Revo Scan is installed: it shows the installed version, *Check for update* compares it with the version Revopoint lists, and *Update from file…* runs an installer you already have. Downloads and the installer still ask first, and you complete the installer yourself.
- Tidier window: the scanner section is split into Wi-Fi and USB, GPU entries no longer repeat the PCI ID, the *Test* result is a two-line summary with the verdict first (the long report used to push it out of view), and the disclaimers are merged into one line.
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
