RevoScan Linux Launcher 0.2.3 — laptops with two GPUs, plus a display size choice.

**What changed since 0.2.2**

- **Laptops with two GPUs** ([issue #3](https://github.com/Pivion/revoscan-linux-launcher/issues/3)): Revo Scan only looks at the first Vulkan device. On an Intel + NVIDIA laptop the first device is the Intel one, so *Report GPU as* had no effect on the NVIDIA card. While the box is ticked, Revo Scan is now shown only the card you picked under *Your GPU*; the others are hidden from it. If the chosen card is not found, nothing is hidden.
- **Test** no longer passes when the reported card exists but is not the first Vulkan device. It names the adapter that is in front of it.
- **Revo Scan size** (section 4): choose 100% to 200% if Revo Scan comes out too small or too large on your screen. It applies at the next launch and is remembered. *Leave as it is*, the default, changes nothing.

The launcher and Vulkan layer code is the same as in [0.2.3-rc1](https://github.com/Pivion/revoscan-linux-launcher/releases/tag/v0.2.3-rc1); only the version and documentation changed.

**Tested**

The reporter of issue #3 tested 0.2.3-rc1 on an Intel UHD + GeForce RTX 3060 laptop (Ubuntu 26.04, POP 4 over USB). With the NVIDIA card reported as an AMD Radeon RX 7700 XT, Revo Scan offered GPU acceleration, and a scan, fusion, meshing and STL export completed on the NVIDIA card. No `VK_DRIVER_FILES` or PRIME offload variables were needed.

**Included**

`RevoScan-Linux-Launcher-0.2.3-x86_64.AppImage` — 412,174,840 bytes
SHA-256 `d6c4214e492878adc0a16b9882e7a9da13c856e9744876cd7672446636262862`

Contains Wine 11.0 Staging, the launcher, its Python/Tk runtime, bundled CA roots, the open-source Vulkan mapping layer and the launcher's own Media Foundation capture shim — no Revopoint software, installer, prefix, licence data or scans.

**Known limits**

- The two-GPU fix is confirmed on one Intel + NVIDIA laptop. Other combinations (AMD + NVIDIA, two AMD cards) are untested.
- The size choice is manual: the launcher does not detect the right value for your screen. 100% suited a 1920x1080 screen at 100% desktop scaling; it has not been tried on a HiDPI screen from the launcher.
- USB is experimental and has only been used with a POP 4. If the scanner stops responding, unplug it and plug it back in.
- NVIDIA mapping rests on two contributors' tests (GeForce RTX 3090 desktop, RTX 3060 laptop); see `docs/nvidia-investigation.md` for what was scanned.
- With *Report GPU as* unticked, Revo Scan sees your real GPU and may grey out GPU acceleration; tick the box to get it back. Unticked launches use Wine's Vulkan renderer.
- Not on record: non-laser scan modes, and updating Revo Scan over an existing install from the launcher.
- Bluetooth scanner discovery doesn't work under Wine.
- Preview quality: built and smoke-tested on Ubuntu 22.04, used on Fedora and by a tester on Ubuntu 26.04; other distros are untested.

Full list in [CHANGELOG.md](CHANGELOG.md).
