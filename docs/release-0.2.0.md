RevoScan Linux Launcher 0.2.0 — USB scanner connection (experimental), NVIDIA GPU mapping (experimental), and a tidier window.

**Highlights**

- **Connect the scanner by USB cable (experimental).** Revo Scan reads USB scanners through Windows camera APIs that Wine does not have, so until now a USB-connected scanner was never found. The launcher now bridges those calls to the Linux camera drivers. Tested on one POP 4 with Revo Scan 6.4.5: it connects as "USB 3.0", the live preview runs and both cameras stream, with and without GPU acceleration in Revo Scan. Other scanner models are untested.
- **NVIDIA cards can use *Report GPU as* (experimental).** Contributed by ShaunDwyer and tested by them on a GeForce RTX 3090 with marker-based laser scans. Other scan modes and cards are untested.
- **"Report GPU as" unticked now really means off.** Wine's default renderer used to invent an AMD card that Revo Scan accepted, so GPU acceleration stayed on as if a mapping were set. Unticked launches now show Revo Scan your real GPU.
- **Launch button at the top**, and the install section collapses to a one-line **Update** row once Revo Scan is installed, showing the installed version with *Check for update* and *Update from file…*.
- **Tidier window**: scanner section split into Wi-Fi and USB, a short GPU test result with the verdict first, one disclaimer line.

**What you do**

1. Start the AppImage.
2. First time: choose your Revo Scan installer, or press *Download latest from Revopoint*, then *Install Revo Scan* and finish the setup window. You accept Revopoint's licence yourself.
3. Connect the scanner.
   - Wi-Fi: put the scanner in Wi-Fi AP mode, connect a spare Wi-Fi adapter to it in your desktop settings, press *Allow scanner*.
   - USB: tick *Connect by USB*. Press *Check USB*; if it says the control interface is locked, press *Allow USB access* once (administrator password), then replug the scanner.
4. Press *Launch Revo Scan* at the top.

If Revo Scan says your GPU is unsupported: section 3 → tick *Report GPU as* → pick an AMD card → *Test* → launch.

**Included**

`RevoScan-Linux-Launcher-0.2.0-x86_64.AppImage` — 412,125,688 bytes
SHA-256 `34b4f2536a7095aa98aa7c946a941bccdfbe014a13cbdfadf2b69929a5e88dba`

Contains Wine 11.0 Staging, the launcher, its Python/Tk runtime, bundled CA roots, the open-source Vulkan mapping layer and the launcher's own Media Foundation capture shim — no Revopoint software, installer, prefix, licence data or scans.

**Known limits**

- USB is new. A complete scan through fusion and meshing over USB has not been verified, and only a POP 4 was tested. In one early CPU-only test run Revo Scan fell behind the camera and froze; that was not reproduced later and is unexplained. If the scanner stops responding, unplug it and plug it back in.
- Because unticked launches now show your real GPU, Revo Scan may grey out GPU acceleration where it previously (by accident) did not. Tick *Report GPU as* to get it back. Unticked launches now use Wine's Vulkan renderer.
- The default "Report GPU as" target is still Intel Arc B580; Revo Scan 6.4.5 accepts AMD cards only, so pick an AMD target.
- Updating Revo Scan over an existing install from the launcher has not been exercised (no newer Revo Scan version was available to test with).
- Bluetooth scanner discovery doesn't work under Wine.
- Preview quality: built and smoke-tested on Ubuntu 22.04, run on Fedora; other distros are untested.
- Mapping changes what the app is told about your GPU, not what your GPU can do. It can be unstable; keep it off unless you need it.

**Changes since 0.1.3**

- USB bridge: a stand-in `mf.dll` placed next to Revo Scan while USB is ticked (removed again otherwise) and a native helper that drives the cameras through V4L2 and the scanner's UVC extension unit.
- NVIDIA accepted as an experimental mapping source in the launcher and the Vulkan layer.
- Unmapped launches report the physical GPU.
- Window: Launch at the top, Update row with installed version, split scanner section, compact GPU test result, new title "RevoScan Linux Launcher".
- The claim in earlier notes that USB was "unaffected" under Wine was wrong and is corrected.
- Full list in [CHANGELOG.md](CHANGELOG.md).
