# NVIDIA GPU acceleration investigation

Branch: `fix/nvidia-gpu`. Status: **implemented and verified on one NVIDIA host; experimental**. This is a working log; newest entries go at the bottom of each section.

## Problem

On an NVIDIA host (GeForce RTX 3090, 24 GB, proprietary driver 620.85.02, CachyOS), Revo Scan 6 runs under the 0.1.3 AppImage but *Options → Performance* offers only CPU acceleration. GPU acceleration is greyed out with "no compatible graphics found". The launcher's *Report GPU as* list is disabled for NVIDIA adapters.

## Findings

### Revo Scan's GPU selection (from its own log, unmapped run)

```
RvGPUUtils.cpp:217 hasDiscreteNvidiaGpu   found NVIDIA discrete GPU: NVIDIA GeForce RTX 3090
RvGPUUtils.cpp:327 getDiscreteGpuInfo     CUDA DeviceQuery ret=-1, count=0
RvGPUUtils.cpp:341 getDiscreteGpuInfo     Vulkan EnumerateVulkanDevices ret=0, count=1
RvGPUUtils.cpp:345 getDiscreteGpuInfo     Vulkan device index=0, name=NVIDIA GeForce RTX 3090, amdDiscrete=no
RvGPUUtils.cpp:359 getDiscreteGpuInfo     no AMD discrete Vulkan device after filter
ScanSamServiceWorker.cpp:66               Foregroundsegmentation init skipped: no supported discrete GPU
```

Revo Scan has two GPU paths: **NVIDIA via CUDA**, and a **Vulkan path restricted to AMD discrete GPUs**. An NVIDIA card fails both under this build:

- **CUDA:** Windows programs reach CUDA through `nvcuda.dll`. The bundled WineHQ Staging 11.0 has none, so CUDA calls never reach the host `libcuda.so` (which is installed and working).
- **Vulkan:** the device is seen correctly but rejected by the AMD-only filter.

### CUDA bridge options checked

- CachyOS `wine-cachyos-opt` 10.0 ships `lib/wine/x86_64-windows/nvcuda.dll`, but it is a 37 KB placeholder with an empty export table (no `cu*` functions). It cannot provide CUDA.
- Proton-CachyOS ships a real bridge (`lib/wine/nvidia-libs/nvcuda/*.dll.so`). It is a winelib module built against Proton's own Wine, not this launcher's Wine. Not pursued.

### Upstream project notes (as of `v0.1.3`)

- NVIDIA or CUDA is not mentioned in any doc or commit message. The tests have rejected NVIDIA sources since the initial commit; `AGENTS.md` scopes the project to AMD/Intel sources. This was a scoping choice, not a documented failure.
- Verified upstream (Intel 8086:fd80 → AMD RX 7700 XT): identity mapping applies inside Revo Scan, the DXGI-based check passes once Wine's `HKCU\Software\Wine\Direct3D\renderer` is `vulkan`, and the GPU-acceleration option becomes selectable.
- **Not verified upstream:** that GPU compute actually works after mapping. `PROGRESS.md` states compute/scanning compatibility is unproven and that no complete scan/fusion/export has been done. The 0.1.3 release note "GPU acceleration actually works" is stronger than that evidence. The quoted 78 fps is the scanner's depth stream, which also runs with CPU processing (`fusion_useGpuTsdf=0` in such runs).

### Experiment 1: NVIDIA → AMD identity mapping (2026-12-06)

Setup (nothing in the repo changed):

- Runtime unpacked from the verified 0.1.3 AppImage (Wine 11.0 Staging).
- Throwaway layer build from `src/vulkan_layer` with `0x10de` added to the source-vendor checks in `gpu_map_config.c` and `gpu_property_map.c` (two one-line changes).
- Launch environment from the repo's own `runtime.build_revoscan_environment`, plus `REVOSCAN_MAP_*` for `10de:2204` → `1002:7480` "AMD Radeon RX 7700 XT", and `set_wine_gpu_override` (`HKCU\Software\Wine\Direct3D\renderer=vulkan`). Prefix registry backed up first.

Host check (`vulkaninfo --summary` with the mapping environment): `vendorID 0x1002`, `deviceID 0x7480`, `AMD Radeon RX 7700 XT`, discrete, while `driverName NVIDIA` / `driverInfo 620.85.02` show the real driver underneath. The layer's log line ends "(deviceID preserved)" even though the device ID was replaced; that message is stale upstream text.

Revo Scan's GPU check with the mapping applied:

```
RvGPUUtils.cpp:233 hasDiscreteNvidiaGpu   no NVIDIA discrete GPU found
RvGPUUtils.cpp:345 getDiscreteGpuInfo     Vulkan device index=0, name=AMD Radeon RX 7700 XT, amdDiscrete=yes
RvGPUUtils.cpp:356 getDiscreteGpuInfo     selected Vulkan device index=0, name=AMD Radeon RX 7700 XT
ScanSamServiceWorker.cpp:64               gpuType resolved, runtimeDir=C:/Program Files/Revo Scan 6/AMD
RpaForegroundSegmentationLoader.cpp:66    loaded RPAForegroundSegmentation_amd.dll from C:/Program Files/Revo Scan 6/AMD
RvGPUUtils.cpp:183 hasDiscreteGpu         name=AMD Radeon RX 7700 XT, vram=26027753472
```

The identity filter passes. What the "AMD" path actually uses, from the installed Revo Scan 6 files:

| Path | Components | Under Wine |
|---|---|---|
| NVIDIA | ONNX Runtime CUDA provider (`onnxruntime_providers_cuda.dll`, `cudart64_12.dll`, `cudnn*64_9.dll`) | blocked: no `nvcuda.dll` bridge |
| "AMD" | `RPAForegroundSegmentation_amd.dll` → `onnxruntime.dll` (DirectML provider) + `DirectML.dll` + `d3d12.dll`/`dxgi.dll`; `dxcompiler.dll` present | D3D12 goes through Wine's built-in vkd3d to Vulkan |

DirectML is vendor-neutral on Windows, so the "AMD" path is not inherently AMD-only. The open risk is whether Wine's vkd3d supports the D3D12 compute features DirectML needs. That risk applies equally to real AMD cards under this launcher and was not tested upstream on any GPU.

With GPU acceleration selected and a scan started, Revo Scan enabled its GPU fusion path (in the earlier unmapped runs these values were `0`):

```
ScanService.cpp:237 appendGpuTsdfFusionParams   fusion_useGpuTsdf=1 laserGpuMode=1 gpuTsdfBackendOk=1
gputype vulkan
```

Errors logged at scan start (`ScanManager::scanPrepare curRenderer is nullptr`, `configureScanParams Invalid depth resolution: 0x0`, `ScanToolBar setAccuracy/setFeature … not found`) also appear in the earlier unmapped CPU-only runs in the same log, so they are pre-existing and not caused by the mapping.

The scan completed and Revo Scan saved a fused point-cloud preview (`ScanService::complete`, `ScanService::saveTo Final fused point cloud preview`). Post-processing then initialised its GPU fusion backend:

```
fusion_gpurhi vulkan
fusion_gpushadercontentroot C:/Program Files/Revo Scan 6/Resources/compute_shader
fusion_usegputsdf 1
FuseService.cpp:149 initFuse   GPU backend pre-init SUCC
```

So Revo Scan has two separate GPU consumers: GPU TSDF fusion runs on **Vulkan compute shaders** (no DirectML involved), and the ONNX/DirectML path is used for foreground segmentation. `Camera path param error!` and `enterRedoUndoMode print error 0, message Operation successful` also appear in the unmapped runs.

**Result: success.** Marker-based laser scan (POP 4 over Wi-Fi) with GPU acceleration selected in *Options → Performance* (the option listed "AMD Radeon RX 7700 XT"), followed by fusion and meshing:

```
FuseService.cpp:279 fuse                    fusion success, point count: 51379        (13:20:21 → 13:20:26, ~5 s; estimate was 30 s)
RvPointCloudDocument.cpp:486 meshing        triMesh meshing end, duration: 323, result: 0
TriMeshDisplay.cpp:297                      Normal mode indices for 40286 triangles
```

- User report: scanning worked well; frame rate and responsiveness felt the same as this PC under native Windows. Fusion and meshing completed and the model looked correct. The scanned object was small.
- No `VK_ERROR`, device-lost, exception, out-of-memory or crash lines in the run's Revo Scan log; the layer applied the mapping throughout (1,682 mapping lines on stderr).

**What this proves and doesn't:**

| Component | Status on NVIDIA via mapping |
|---|---|
| Revo Scan GPU check / GPU acceleration option | works |
| GPU TSDF fusion during scan (Vulkan compute, `laserGpuMode=1`) | works (laser, marker mode) |
| Post-scan point fusion | works (51k points) |
| Meshing (mode 0, optimize 1, no hole fill) | works (40k triangles) |
| Foreground segmentation (ONNX Runtime + DirectML over Wine vkd3d) | initialises (`Foregroundsegmentation init success`) but **not exercised**: this scan had `fg_segment=0` |
| Other meshing modes, texture/colour scans, feature/non-marker modes, large scans, export | not tested |

## Plan

## Plan

1. ✅ *Done 2026-12-06, succeeded (Experiment 1 above).* **Quick experiment (no repo changes):** build a throwaway copy of the layer that accepts an NVIDIA source, launch Revo Scan once by hand with the mapping environment and the Wine Vulkan renderer, enable GPU acceleration, and complete one real scan through fusion. Record the log evidence here.
2. ✅ *Implemented and verified live from source (see Implementation and Live verification below).* **Only if step 1 works:** implement NVIDIA as a mapping source properly (TDD: Python + C tests; GUI, `gpu.py`, `entrypoint.py`, `gpu_map_config.c`), keep it experimental and opt-in, and update user docs.
3. If step 1 fails: record how it fails and stop; CPU acceleration remains the supported path on NVIDIA.

## Implementation

NVIDIA is an experimental, opt-in mapping source. Nothing changes for users who leave *Report GPU as* unticked, and targets are still limited to the built-in AMD/Intel profiles.

- `gpu.py`: `MAPPABLE_SOURCE_VENDORS` (`amd`, `intel`, `nvidia`) and `EXPERIMENTAL_SOURCE_VENDORS` (`nvidia`) replace four copies of a hard-coded AMD/Intel set; `build_mapping_environment` accepts NVIDIA sources.
- `gui.py`: the *Report GPU as* list unlocks for NVIDIA adapters; the mapping status reads "Ready. Experimental on NVIDIA GPUs: tested with marker-based laser scans only."
- `entrypoint.py`: `--vulkan-check` auto-selects an NVIDIA adapter when it is the only mappable GPU.
- Vulkan layer: `REVOSCAN_GPU_IS_SOURCE_VENDOR()` in `gpu_property_map.h` accepts `0x10de` in both `parse_gpu_map` and `apply_gpu_map`.
- Tests (written first and observed failing): NVIDIA source mapping and unknown-vendor rejection (Python and C), GUI control state for NVIDIA/AMD/unknown adapters, and `--vulkan-check` on an NVIDIA-only host. Python suite 58 → 64 tests; all pass, as does the C suite.

### Live verification from source (2026-12-06)

Launcher run from the branch (`PYTHONPATH=src APPDIR=<unpacked 0.1.3 runtime> python3 -m revoscan_launcher`) with the layer rebuilt from committed source by `scripts/build-layer.sh`:

- `--vulkan-check` auto-selected the NVIDIA adapter (`10de:2204`) and reported "Mapping applied".
- Committed layer source maps `10de:2204 → 1002:7480`; its log line now omits "(deviceID preserved)" when a target device ID is set, and keeps it when none is.
- Launched from the GUI with *Report GPU as* → AMD Radeon RX 7700 XT: the launcher wrote `HKCU\Software\Wine\Direct3D\renderer=vulkan`, and Revo Scan logged `Vulkan device index=0, name=AMD Radeon RX 7700 XT, amdDiscrete=yes`, `selected Vulkan device … AMD Radeon RX 7700 XT`, `hasDiscreteGpu … vram=26027753472` and `Foregroundsegmentation init success`.
- Launcher window (user-confirmed): *Report GPU as* unlocks for the NVIDIA adapter; with AMD Radeon RX 7700 XT selected the status reads "Ready. Experimental on NVIDIA GPUs: tested with marker-based laser scans only."; *Test* reports `vendorID = 0x1002` and "Mapping applied"; in Revo Scan, *Options → Performance* offers GPU acceleration on the RX 7700 XT.
- Revo Scan's built-in performance check (observed with `nvtop`/`htop`): in CPU mode all CPU cores sit at 100%; in GPU mode the Revo Scan process uses about 25% of the RTX 3090 in `nvtop`, so the GPU does real compute work rather than only passing the identity check.
- Second marker-based laser scan with the **Dark** object preset (`scanObject: 4`) and adjusted distance limits: the first attempt felt sluggish, the distance meter did not respond, and Revo Scan logged `getDirtyPreview failed: Frontend error: frontend is not initialized` about 20 times a second for 9 s, then `enterRedoUndoMode … no new input frames` when stopped; nothing was captured. Restarting the scan worked: the same error appeared for about 4 s, then capture proceeded and completed. Post-processing then succeeded: `fusion success, point count: 107160`, isolation removal `107160 -> 101502 -> 97168`, meshing in 1,468 ms to 192,397 triangles.
- Revo Scan exits with code 247 after a clean shutdown (`Plugin shutdown complete`, no crash reports); the teardown errors `ScanService::complete m_fusionFlow is nullptr` and `PartConnectDialog … Service is unregistered` also occur in unmapped sessions.

### AppImage build (2026-12-06)

Built with `scripts/build-appimage.sh` (rootless podman 5 on CachyOS, `crun`) in the pinned Ubuntu 22.04 container: WineHQ Staging `11.0.0~jammy-1`, PyInstaller 6.22.3, layer compiled from this branch.

- Public-payload audit passed on the AppDir and on the finished AppImage; the Xvfb GUI smoke test passed (expected timeout 124).
- On the NVIDIA host: `--check-wine` → `wine-11.0 (Staging)`; `--vulkan-check` selects `10de:2204` and reports "Mapping applied" (the 0.1.3 release prints "No AMD or Intel adapter detected" here).
- The script names the output from `pyproject.toml`, so it produced `RevoScan-Linux-Launcher-0.1.3-x86_64.AppImage`, the same name as the published 0.1.3 release with different contents. The local test build was renamed `RevoScan-Linux-Launcher-0.1.3+nvidia-x86_64.AppImage` (411,830,776 bytes; SHA-256 `8322214956b00fdc57dc02242d44724f5d7accc01685653448312f61ffb699e3`). The version number is left for the maintainer to set at release.

### Hybrid laptop report (0.2.3-rc1, issue #3, 2026-12-09)

A second NVIDIA machine, reported by a tester and not reproduced by the maintainer: Intel UHD `8086:9a60` + GeForce RTX 3060 Laptop `10de:2520`, Ubuntu 26.04.1, driver 595.112.07, POP 4 over USB, 0.2.3-rc1 AppImage started without `VK_DRIVER_FILES`, `__NV_PRIME_RENDER_OFFLOAD` or `__GLX_VENDOR_LIBRARY_NAME`.

- Mapped to AMD Radeon RX 7700 XT: Revo Scan's log shows `EnumerateVulkanDevices ret=0, count=1`, the AMD name at index 0, `fusion_useGpuTsdf=1 laserGpuMode=1 gpuTsdfBackendOk=1`, `Foregroundsegmentation init success`, a successful fusion (968,288 points) and a completed meshing pass. The exported binary STL holds 3,017,034 triangles. `nvidia-smi` lists `RevoScan6.exe` on the RTX 3060 (type C+G, about 1 GB). No `VK_ERROR` or device-lost lines.
- Unmapped: Revo Scan sees only the Intel UHD and uses CPU acceleration.
- The report does not name the scan mode or preset, so it does not extend the tested scan modes beyond what the log lines above show. "Foregroundsegmentation init success" is an initialisation line, not evidence that AI segmentation was used in a scan.

## Known issues

- **Slow live-preview start (Dark preset, GPU mode):** at scan start the live preview can take several seconds to initialise (`frontend is not initialized`), and a scan stopped during that window captures nothing. Waiting or restarting the scan works. The unmapped CPU-only sessions on this host used only the default object preset, so it is not yet known whether this is specific to the GPU path or to the Dark preset. With the default preset in GPU mode the error appeared once at scan start, with no effect.

## Follow-ups (not in this branch)

- **Preview-start comparison:** a few seconds of scanning with the Dark preset in CPU mode would show whether the slow preview start is GPU-specific.

- **Default target (resolved 2026-12-07, after 0.2.0):** the Intel Arc B580 target was removed and the default is now AMD Radeon RX 6750 GRE. Original note: the window and `--vulkan-check` default to the Intel Arc B580 profile. Revo Scan 6.4.5's Vulkan filter accepts AMD discrete GPUs only (`no AMD discrete Vulkan device after filter`), so the B580 target is unlikely to enable GPU acceleration on 6.4.5. Upstream documented B580 as a mapped identity under Wine but not as passing the filter on this version. Verify, then consider defaulting to an AMD profile.
- **Renderer confirmation text:** `set_wine_gpu_override` reports the last line of `wine reg query` output; with the mapping environment active that line is the layer's stderr log rather than the registry value. The GUI ignores the return value, so it is cosmetic.
- **Foreground segmentation on NVIDIA:** exercise a scan mode that enables it (`fg_segment=1`) to test DirectML over Wine's vkd3d.
- **CUDA bridge:** running Revo Scan's native NVIDIA (CUDA) path would need an `nvcuda.dll` bridge such as the one Proton uses (nvidia-libs). It is independent of the build distro; Ubuntu 22.04 remains the baseline for glibc compatibility.

## Development environment

Host used: CachyOS (Arch-based), Python 3.14, GCC, `vulkan-tools` 1.4.363.

- Baseline on this branch before changes: C mapping tests pass; Python tests 46/47 pass. `test_gui_state` cannot import without the host `tk` package (`libtk8.6.so`). After `pacman -S tk`: all 58 Python tests and the C tests pass.
- Host packages installed for this work: `tk`, `podman` (with `crun`, `netavark`), `github-cli`. Rootless podman verified (`podman info` → rootless `true`; `ubuntu:22.04` pulls and runs).
- AppImage builds need `podman` (`scripts/build-appimage.sh`); rootless podman needs `/etc/subuid` and `/etc/subgid` entries for the user.
- `gh` is only needed to open pull requests or fetch releases from GitHub; it is not needed to build or test.
