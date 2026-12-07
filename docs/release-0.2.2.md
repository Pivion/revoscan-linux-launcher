RevoScan Linux Launcher 0.2.2 — the launcher remembers your choices.

**What changed**

- **Your last choices are remembered between runs:** the *Connect by USB* box, the *Report GPU as* box and its target. They are stored in `~/.config/revoscan-linux-launcher/settings.json`; delete that file to reset them.
- A first start, or a missing or unreadable settings file, still means everything off. GPU mapping is never on unless you turned it on yourself.

Everything else is as in [0.2.1](https://github.com/Pivion/revoscan-linux-launcher/releases/tag/v0.2.1).

**Included**

`RevoScan-Linux-Launcher-0.2.2-x86_64.AppImage` — 412,166,648 bytes
SHA-256 `651267ae79b33be77cf7ba8ac5a9d66debde4532789ff87e052048026b4e2dde`

Contains Wine 11.0 Staging, the launcher, its Python/Tk runtime, bundled CA roots, the open-source Vulkan mapping layer and the launcher's own Media Foundation capture shim — no Revopoint software, installer, prefix, licence data or scans.

**Known limits**

- USB is experimental and has only been used with a POP 4. If the scanner stops responding, unplug it and plug it back in.
- NVIDIA mapping rests on one contributor's tests (GeForce RTX 3090, marker-based laser scans).
- With *Report GPU as* unticked, Revo Scan sees your real GPU and may grey out GPU acceleration; tick the box to get it back. Unticked launches use Wine's Vulkan renderer.
- Not on record: a model export, non-laser scan modes, and updating Revo Scan over an existing install from the launcher.
- Bluetooth scanner discovery doesn't work under Wine.
- Preview quality: built and smoke-tested on Ubuntu 22.04, used on Fedora; other distros are untested.

Full list in [CHANGELOG.md](CHANGELOG.md).
