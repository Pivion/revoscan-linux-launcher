# RevoScan Linux Launcher

An unofficial launcher that runs Revopoint's Windows **Revo Scan 6** on Linux. Wine is built in, so you don't need to install or configure it.

Not affiliated with, endorsed by, or supported by Revopoint.

![The launcher window: the Launch Revo Scan button, then sections for updating, connecting the scanner, GPU options, and display size](docs/screenshots/launcher.png)

## What it does for you

- Installs and starts Revo Scan from one window — Wine included.
- Finds the current Windows installer on Revopoint's site and downloads it after you confirm, or uses an installer you already have.
- Adds the firewall rule that lets Revo Scan see your scanner over Wi-Fi, with a button instead of a terminal command.
- Can connect the scanner by USB cable (experimental).
- Optionally reports your graphics card (AMD, Intel, or experimentally NVIDIA) to Revo Scan as a supported AMD card, if Revo Scan refuses to use the real one.
- Shows the installed Revo Scan version and checks Revopoint's site for a newer one.

## Before you start

- A 64-bit Linux desktop with working Vulkan graphics drivers.
- For Wi-Fi scanning: a way to connect to the scanner's network in your desktop settings, and firewalld if you want the firewall button to work.
- For USB scanning: `pkexec` (polkit) for the one-time *Allow USB access* button.
- Around 1 GB of free space for the launcher, Wine and Revo Scan.

## Using it

1. **Start the launcher.** Everything happens from this window.
2. **Get the installer.** Pick a `RevoScan6-…-windows-x86_64.exe` you already have, or press *Download latest from Revopoint*. It shows the version and URL and asks before downloading. You accept Revopoint's licence yourself.
3. **Install.** Press *Install Revo Scan* and complete the setup window that opens.
4. **Connect the scanner.** Power the scanner on in Wi-Fi AP mode, connect your spare Wi-Fi adapter to its network in your desktop's network settings, then press *Allow scanner*. *Check status* shows whether the firewall is still blocking it. To use a USB cable instead, see the next section.
5. **Scan.** Press *Launch Revo Scan* at the top of the window.

**Updating Revo Scan.** Once it is installed, section 1 shows the installed version. *Check for update* compares it with the version Revopoint lists and offers the download; *Update from file…* runs an installer you already have. Close Revo Scan first and complete the installer's prompts yourself.

Your Revo Scan installation and settings live in `~/.local/share/revoscan-linux-launcher`. *Open data folder* takes you there. The launcher's own choices (the USB box, the *Report GPU as* box and its target, and the *Revo Scan size*) are remembered in `~/.config/revoscan-linux-launcher/settings.json`; delete that file to reset them.

## Connecting by USB cable (experimental)

Tick **Connect by USB** in section 2 before you launch. Press **Check USB** first: if it says the control interface is locked, press **Allow USB access** once (it installs a small system rule and asks for an administrator password), then unplug and replug the scanner.

Revo Scan reads a USB scanner through Windows camera APIs that Wine doesn't have, so the launcher adds a bridge to the Linux camera drivers for this. It has been tested with one POP 4 on two computers (AMD and Intel graphics), with and without GPU acceleration in Revo Scan: it connects, shows the live preview and scans, with point clouds captured as expected. Other scanner models are untested.

With the box unticked nothing is changed, and the bridge file the launcher puts in the Revo Scan folder (`mf.dll`) is removed again on the next launch.

## If Revo Scan says your GPU is unsupported

Open section 3, tick **Report GPU as**, choose a card from the list (all are AMD, the only kind Revo Scan accepts), press **Test** to see what Revo Scan will be told, then launch.

It has been seen working with AMD and Intel graphics, and by contributors with NVIDIA. On a laptop with two GPUs, pick the one you want Revo Scan to use under *Your GPU*; while the box is ticked Revo Scan is shown only that one. A tester confirmed this on one Intel + NVIDIA laptop. On a slow integrated GPU, Revo Scan's CPU mode can still be the faster choice.

Reporting a different card changes only what Revo Scan is told about your GPU. It does not add memory, speed or features, and it can cause instability. With the box unticked, Revo Scan is shown your real GPU.

**NVIDIA cards (experimental).** Under Wine, Revo Scan can't use NVIDIA's CUDA acceleration, so with an NVIDIA card *GPU acceleration* is greyed out ("no compatible graphics found"). Reporting the card as an AMD card lets Revo Scan use it through its Vulkan path instead. This has been tested on a GeForce RTX 3090 with marker-based laser scans, fusion and meshing; other scan modes, AI foreground segmentation and other cards are untested.

## If Revo Scan looks too small or too large

In section 4, pick a **Revo Scan size** and launch again. On a 4K screen at 100% desktop scaling, 200% is a good start. If your desktop already scales that screen (for example GNOME at 150% or more), try 100%. *Leave as it is* changes nothing.

## If something goes wrong

| Problem | What to try |
| --- | --- |
| Scanner isn't found | Make sure the spare Wi-Fi adapter is connected to the scanner's network, then press *Check status* → *Allow scanner*. |
| Scanner isn't found over USB | Press *Check USB*. If the scanner stops responding, unplug it and plug it back in. |
| *Allow scanner* asks for a password | Adding a firewall rule needs admin rights — that prompt is normal. |
| *Download latest* fails | Press *Revopoint download page* and download the installer in your browser, then choose it with *Choose installer*. |
| Windows installer won't start | Make sure the file is the `windows-x86_64` build from Revopoint, not a macOS or ARM build. |

Known limits:

- Bluetooth scanner discovery does not work, because Wine doesn't implement the Windows Bluetooth APIs Revo Scan uses. Wi-Fi is unaffected; USB works only through the experimental option above.
- This is a preview build. Scan quality and distro support are still being tested.

## What isn't included

The launcher, its AppImage and this repository contain **no Revopoint software**: no installer, no installed Revo Scan files, no activation data, no scan projects, no serial numbers and no logs. You supply the installer and accept Revopoint's terms yourself.

## Status

Latest release: **0.2.3** (preview) — `RevoScan-Linux-Launcher-0.2.3-x86_64.AppImage`. Its size and SHA-256 are in `SHA256SUMS` on the [release page](https://github.com/Pivion/revoscan-linux-launcher/releases).

Built on Ubuntu 22.04 (glibc 2.35) with Wine 11.0 Staging, the Vulkan mapping layer and the USB capture bridge; contains no Revopoint software. Passed the public-payload audit, a containerised GUI smoke test, and `--check-wine` / `--vulkan-check` on a Fedora host. Scanning has been done on four machines: a Fedora desktop with AMD graphics (laser-mode scans over Wi-Fi through fusion and meshing on 0.1.3, scans over USB on 0.2.0), a Fedora laptop with Intel graphics, a contributor's NVIDIA desktop, and a tester's Intel + NVIDIA laptop on Ubuntu 26.04 (0.2.3-rc1, scan through STL export over USB). Most distros are still untested — see [PROGRESS.md](PROGRESS.md) and [docs/cross-distro-matrix.md](docs/cross-distro-matrix.md).

[CHANGELOG.md](CHANGELOG.md) lists what changed in each release.

## Development

```bash
PYTHONPATH=src python -m unittest discover -s tests -v
bash tests/run-c-tests.sh
```

The AppImage is built in a pinned container with `scripts/build-appimage.sh` (needs podman).

Build, packaging and release rules are in [AGENTS.md](AGENTS.md), status and evidence in [PROGRESS.md](PROGRESS.md), and packaging notes in `packaging/README.md` and `docs/`.
