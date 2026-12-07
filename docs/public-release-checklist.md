# Public release checklist

- [ ] AppImage opens the launcher first.
- [ ] Public payload contains no Revo Scan installer, application files, installed prefix, activation state, scan projects, logs, serials, or credentials.
- [ ] User explicitly selects a local installer or confirms an official-page download.
- [ ] Installer URL uses HTTPS, comes from the official Revopoint support page, and final redirect host is allowlisted.
- [ ] EULA and activation remain user-controlled.
- [ ] GPU identity mapping is opt-in, reversible, and defaults to disabled.
- [ ] UI separates actual adapter/driver from spoofed AMD target and warns that identity spoofing adds no capabilities.
- [ ] AMD, Intel, NVIDIA, and no-spoof choices are validated; Intel claims limited to the hardware actually scanned with (one Fedora Intel laptop as of 2026-12-07); NVIDIA claims limited to the scan modes recorded in `docs/nvidia-investigation.md`.
- [ ] License and source notices for every bundled dependency are included.
- [ ] AppImage built on the oldest pinned target and smoke-tested on all advertised families.
- [ ] Real GPU and POP 4 scan/fusion/export tested; otherwise mark those features unverified.
- [ ] Run `scripts/audit_public_artifact.py` against the AppDir and release file.
- [ ] Review `git status --short`; verify no files under `local/` are tracked.
- [ ] README *Status* section names the version being released (0.2.0 shipped with 0.1.3 still named in its bundled README). Size and SHA-256 go in the release notes and `SHA256SUMS`, not the README, because the README is bundled inside the AppImage it would describe.
- [ ] Release title and the first line of the release notes read `RevoScan Linux Launcher <version>` (matching the README header and AppImage name), not "Revo Scan on Linux".
