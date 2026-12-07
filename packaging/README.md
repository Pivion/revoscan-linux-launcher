# AppImage packaging notes

The public AppImage must start `AppRun` and therefore the launcher GUI first. It contains the launcher, its Python/Tk runtime, Wine 64-bit runtime, the Vulkan layer, the Media Foundation capture shim for USB scanners, and license/source notices. It does **not** contain any Revopoint installer, Revo Scan application directory, Wine prefix, or user data.

Build dependencies and Wine must be staged from the pinned Ubuntu baseline container (see `Containerfile.ubuntu22`). Do not copy the local Fedora Wine AppDir into a public build: its ABI was only tested on the build host. The host provides Mesa/RADV/Intel or proprietary NVIDIA Vulkan drivers and device permissions; those are not copied into the AppImage.

The layer manifest uses a manifest-relative library path (`./librevoscan_gpu_map.so`). `AppRun`/`runtime.py` add the layer directory to `LD_LIBRARY_PATH` as well, but the loader resolves `./` relative to the manifest, so the layer still loads when a Wine child has a rewritten library path. A bare `librevoscan_gpu_map.so` is not equivalent: the loader treats it as a system library name and dlopen fails. `runtime.py` only sets `VK_LAYER_PATH` when that directory actually contains both the manifest and the library. The mapping is set only for a user-selected AMD, Intel or NVIDIA adapter and one of the built-in AMD targets.

## Public build status

Preview releases are published from the pinned Ubuntu 22.04 builder (`scripts/build-appimage.sh`), each after the payload audit and the container GUI smoke test. The distro matrix (`docs/cross-distro-matrix.md`) is still incomplete, so every release so far is a preview and no distro family is claimed as fully supported.

The Media Foundation capture shim (`usr/lib/revoscan-mf-shim/mf.dll`, built from `src/mf_shim` with the container's mingw-w64 by `scripts/build-mf-shim.sh`) is this project's own code. Its export list is generated from the bundled Wine's `mf.dll` at build time; no Wine code is copied into it. The launcher copies it next to `RevoScan6.exe` only when the user ticks *Connect by USB*, and removes it again otherwise. It is cross-compiled for Windows and links the mingw-w64 runtime and libgcc statically (see `third-party-notices.txt`).
