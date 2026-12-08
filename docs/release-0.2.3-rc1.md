RevoScan Linux Launcher 0.2.3-rc1 — test build for laptops with two GPUs, plus a display size choice.

**This is a pre-release for testing.** It has not been confirmed on a hybrid laptop yet. Unless you have a laptop with two GPUs and want to help test, use [0.2.2](https://github.com/Pivion/revoscan-linux-launcher/releases/tag/v0.2.2).

**What changed**

- **Laptops with two GPUs** ([issue #3](https://github.com/Pivion/revoscan-linux-launcher/issues/3)): Revo Scan only looks at the first Vulkan device. On an Intel + NVIDIA laptop the first device is the Intel one, so *Report GPU as* had no effect on the NVIDIA card. While the box is ticked, Revo Scan is now shown only the card you picked under *Your GPU*; the others are hidden from it. If the chosen card is not found, nothing is hidden.
- **Test** no longer passes when the reported card exists but is not the first Vulkan device. It names the adapter that is in front of it.
- **Revo Scan size** (section 4): choose 100% to 200% if Revo Scan comes out too small or too large on your screen. It applies at the next launch and is remembered. *Leave as it is*, the default, changes nothing.

Everything else is as in 0.2.2.

**How to test**

1. Start the AppImage normally, without `VK_DRIVER_FILES`, `__NV_PRIME_RENDER_OFFLOAD` or `__GLX_VENDOR_LIBRARY_NAME`.
2. In section 3 pick your discrete card under *Your GPU*, tick *Report GPU as*, press *Test*. It should list one device, the chosen AMD card.
3. Launch Revo Scan and check whether GPU acceleration is offered.
4. If Revo Scan is too small or too large, try the *Revo Scan size* choices in section 4 and note which one suits which screen.
5. Report the result on issue #3, with the `RvGPUUtils.cpp` lines from Revo Scan's log if it still fails.

**Included**

`RevoScan-Linux-Launcher-0.2.3rc1-x86_64.AppImage` — 412,170,744 bytes
SHA-256 `9e621cb931123f7ffbf3ecf7a54daa7af4c29d871191b16655bb1ef3b95f12f4`

Contains Wine 11.0 Staging, the launcher, its Python/Tk runtime, bundled CA roots, the open-source Vulkan mapping layer and the launcher's own Media Foundation capture shim — no Revopoint software, installer, prefix, licence data or scans.

**Known limits**

- Checked only on an Intel machine with a second, software Vulkan device. Not yet run on a hybrid laptop.
- Whether an NVIDIA laptop still needs the PRIME offload variables is not known.
- The size choice is manual: the launcher does not detect the right value for your screen, and it has not been checked on a HiDPI screen yet.
- The limits listed for 0.2.2 still apply.

Full list in [CHANGELOG.md](CHANGELOG.md).
