RevoScan Linux Launcher 0.2.1 — AMD-only "Report GPU as" list with a working default, and corrected documentation.

**What changed**

- **The Intel Arc B580 choice is gone from *Report GPU as*, and it is no longer the default.** Revo Scan's GPU check accepts AMD cards only, so that target could never enable GPU acceleration; this was confirmed again on an Intel laptop. The list is now AMD-only and defaults to AMD Radeon RX 6750 GRE, the oldest of the three profiles. Intel and NVIDIA cards are still reported *as* an AMD card.
- **Intel graphics now count as tested for mapping.** On a Fedora laptop with Intel graphics, a scan ran with GPU acceleration through an AMD target and the point clouds looked right. It was slower than Revo Scan's CPU mode on that laptop, so on a slow integrated GPU CPU mode can be the better choice.
- **USB scanning confirmed.** Scans over USB capture point clouds as expected on a POP 4, on two computers (AMD and Intel graphics).
- **Documentation corrected.** The README bundled in 0.2.0 still named 0.1.3; the test command needed `PYTHONPATH=src`; NetworkManager was listed as a requirement though it is no longer used; packaging notes, the distro matrix, third-party notices (mingw-w64 runtime and libgcc in the USB shim) and PROGRESS.md contradicted the published releases or newer evidence in several places.

Everything else is as in [0.2.0](https://github.com/Pivion/revoscan-linux-launcher/releases/tag/v0.2.0): the experimental USB connection, experimental NVIDIA mapping, the Update row and the Launch button at the top.

**Included**

`RevoScan-Linux-Launcher-0.2.1-x86_64.AppImage` — 412,125,688 bytes
SHA-256 `8f8b1278b79479ed550617aaa41bacd54c9daa7ccbfaa0d14ea93d6ffc7c8065`

Contains Wine 11.0 Staging, the launcher, its Python/Tk runtime, bundled CA roots, the open-source Vulkan mapping layer and the launcher's own Media Foundation capture shim — no Revopoint software, installer, prefix, licence data or scans.

**Known limits**

- USB is experimental and has only been used with a POP 4. If the scanner stops responding, unplug it and plug it back in.
- NVIDIA mapping rests on one contributor's tests (GeForce RTX 3090, marker-based laser scans).
- With *Report GPU as* unticked, Revo Scan sees your real GPU and may grey out GPU acceleration; tick the box to get it back. Unticked launches use Wine's Vulkan renderer.
- Not on record: a model export, non-laser scan modes, and updating Revo Scan over an existing install from the launcher (no newer Revo Scan version was available to test with).
- Bluetooth scanner discovery doesn't work under Wine.
- Preview quality: built and smoke-tested on Ubuntu 22.04, used on Fedora; other distros are untested.
- Mapping changes what the app is told about your GPU, not what your GPU can do. It can be unstable; keep it off unless you need it.

Full list in [CHANGELOG.md](CHANGELOG.md).
