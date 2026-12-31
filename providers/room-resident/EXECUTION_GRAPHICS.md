# NVIDIA whole-host admission

Only a running, matched primary lease can be inspected. The graphics layer is a template for the primary's image. It does not rent, start, extend, replace, or restart a machine. Keep the current Mac owner when the rental lacks a required capability.

## Read-only check

From the Mac provider directory run

```sh
python3 -B execution_graphics.py --data "$HOME/.local/share/biome-room/data"
```

An empty array means the Mac found no eligible running primary. A row reports the unprivileged worker's access. It contains the browser version, Python modules, NVIDIA driver and memory sample, CUDA toolchain version if installed, graphics and compute libraries, Vulkan manifest accessibility, render-node permissions, namespace result and shared memory. The GPU query columns are name, driver, compute capability, total MiB, free MiB and utilization. The inventory creates no CUDA context or WebGL page. It cannot establish successful rendering. The driver can run a verified CUDA executable without a compiler on the execution host.

## Template and host contract

1. Keep the host's supported NVIDIA driver and [NVIDIA Container Toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/docker-specialized.html). Select exactly the primary's GPU UUID. Expose `compute,utility,graphics` when the primary container is created. The first two capabilities alone omit the graphics driver stack. The JPEG stream has no hardware video encoder dependency.
2. [The image layer](deploy/execution-nvidia.Dockerfile) targets a root-managed Debian 12 amd64 primary with Python 3.11, a normal sandboxed Chromium package, GLVND, GBM, Vulkan, NumPy and Pillow. The base image must already support the primary, SSH and the pinned numerical catalog. At image build time set `BASE` to that approved base image digest and `RENDER_GID` to the group of the assigned render device. The image saves resolved packages in `/usr/share/biome-room-packages.txt`. Retain the output image digest and package list alongside the deployment receipt. The base default is for dependency checks only.
3. Use a provider configuration permitting Chromium's normal sandbox, the assigned NVIDIA device, and the associated DRM render node when required by that driver. Keep the provider's security policy intact. A namespace denial can indicate a sandbox incompatibility. A successful namespace check alone cannot establish browser compatibility. Only the dedicated `biome-room` account may inherit explicitly assigned render-group membership when SSH runs as root. Keep the controller, auxiliary marker, solver store and model secrets private.
4. Maintain a bounded cgroup v2 with CPU, memory and PID telemetry, working pidfds, a private writable temporary area supporting the staged executables, and sufficient shared memory for the observed scene. Reserve primary CPU, RAM and VRAM before sizing the remaining allocation for Chromium, Node, the CUDA worker and the Python service together. With 16,750 MiB free and a 16 GiB primary reserve, the entire auxiliary tree has only 366 MiB left. A declared 2 GiB Room allocation fails that example even if idle.
5. Use the exact independently qualified `variational-v2` catalog matching the driver, GPU UUID, source, kernel and primary. The guard copies hash-verified files from `/workspace/biome-rental-cpu-runtime` into a private temporary tree. The original installation remains inaccessible to the browser account. A changed driver, primary or runtime requires fresh evidence.

A template build can run off the rental from this directory with an approved base and matching group. It neither updates a live container nor supplies a primary model.

```sh
docker build -f deploy/execution-nvidia.Dockerfile \
  --build-arg BASE="$APPROVED_PRIMARY_DIGEST" --build-arg RENDER_GID="$RENDER_GID" \
  --iidfile "$PRIVATE_STAGE/room-image-id" deploy
```

## Admission and rollback

The Mac first checks the inventory, spare resources, existing lease deadline, stop marker and credit floor. The guard repeats admission at launch. On Linux the real Room uses [Chromium's headless hardware path](https://chromium.googlesource.com/chromium/src/+/main/docs/gpu/using-gpu-hardware-in-headless-chrome.md) with ANGLE Vulkan because its private environment has no X display. The supervisor verifies a Chromium GPU process within this exact process tree, its PID start time and NVIDIA device descriptor. The director also checks the Room's actual WebGL adapter. A software renderer, lost identity or unverified driver cannot qualify a remote run. CUDA acceptance, image delivery and sensory responsiveness need separate enrolled measurements.

To withdraw this target, retire the remote owner through the director and return to the Mac at a verified checkpoint. Keep the journal and its command receipts. Confirm the guard's quiescence receipt or wait for the prior grant to expire before reacquiring ownership. Do not kill the primary to reclaim an auxiliary slot. If the template was changed in a separately authorized deployment, restore the previously recorded image digest through that deployment's own normal lifecycle. The read-only check requires no rollback.

## Existing Ubuntu primary, 28 December 2026

The live inspection from 15:33:45–15:33:57 UTC returned Ubuntu 24.04.1, Python 3.12.3 and an RTX 2080 Ti with driver 595.91.07 and CUDA 12.8.93. The worker could load the compute libraries and read the NVIDIA ICD. The primary container had `NVIDIA_DRIVER_CAPABILITIES=compute,utility`. The [NVIDIA driver capability table](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/docker-specialized.html) specifies `graphics` for OpenGL, EGL and Vulkan. Setting an environment variable inside the already running process cannot inject the omitted driver mounts.

The worker ran as UID 65534. It could not open `renderD134` for reading and writing (group 109, mode 0660). The user namespace probe returned EPERM. There was no browser, NumPy or Pillow and seven standard graphics or browser dependencies were absent. GPU utilization was 0% at the sample. Of 22,528 MiB total, 16,750 MiB was free, leaving 366 MiB above the primary reserve. The Room allowance alone is 2,048 MiB before the numerical allocation. See the [full inventory and separate enrolled receipts](benchmarks/results/execution-host-20261228.json).

[The Ubuntu 24.04 layer](deploy/execution-nvidia-ubuntu.Dockerfile) is an alternative to the Debian layer for the observed base OS. Supply an authorized primary image digest and an independently verified Google Chrome stable amd64 package. Put only the Dockerfile and the package named `google-chrome-stable.deb` in a private build context. The build checks the given digest, package identity and device group. The provider must supply the assigned GPU, graphics capability, legitimate render group access and a working Chromium sandbox when the container is created. Keep the primary's hooks, inference software and SSH setup. Check the device group against that actual host. Group 109 describes the sampled system only.

```sh
docker build -f "$PRIVATE_STAGE/execution-nvidia-ubuntu.Dockerfile" \
  --build-arg BASE="$APPROVED_PRIMARY_DIGEST" --build-arg RENDER_GID="$RENDER_GID" \
  --build-arg CHROME_SHA256="$APPROVED_CHROME_SHA256" \
  --iidfile "$PRIVATE_STAGE/room-image-id" "$PRIVATE_STAGE"
```

No container builder was available in the verification workspace. The recipe passed shell syntax checks. No new GPU or image was commissioned. The current lease was left intact. The Mac must retain ownership while any of the graphics, capacity, solver-release or enrolled checks is missing.


## Software presentation on an existing CUDA numerical host

The preflight now reports two independent, **unqualified** render candidates. A
software visual driver must not be confused with GPU rendering. [Mesa
lavapipe](https://docs.mesa3d.org/sourcetree.html) is a CPU Vulkan rasterizer;
[private Mesa installations](https://docs.mesa3d.org/install.html) can be
selected through its documented loader environment. This can avoid NVIDIA
graphics mounts for presentation, while the existing CUDA solver still needs
its own verified executable/device/primary reserve and admission guard.

An approved user-space archive of a pinned browser, signed distribution
dependencies and Mesa libraries can supply missing files without changing
the primary environment. It **cannot** supply the Chromium sandbox when the
provider denies user namespaces and has not installed a valid root-owned
setuid helper. [Chromium's normal Linux sandbox
contract](https://chromium.googlesource.com/chromium/src/+/main/docs/linux/sandboxing.md)
must remain intact. The earlier isolated neutral SwiftShader transport
fixture used a disposable unsafe/no-sandbox test mode; it is not production
qualification. [Chromium explicitly treats fallback SwiftShader WebGL as a
lower-security opt-in](https://chromium.googlesource.com/chromium/src/+/main/docs/gpu/swiftshader.md).
Do not reuse those flags, chmod a helper, change host policy, or try to add
graphics driver capabilities to an already running container.

A software-only candidate needs actual normal-sandbox browser boot and
WebGL adapter verification, real enrolled owner/eye/tactile frames, actual
CUDA numerical receipts, unchanged full material/geometry, spare CPU/RAM and
primary response measurements before an explicit placement profile could be
qualified. The production hardware-only selector remains unchanged.


Fresh read-only inspection of the existing matched lease on 28 December
confirmed the unprivileged worker had no browser, no installed Chrome
sandbox helper, no Mesa lavapipe ICD, no browser graphics libraries, and
no NumPy/Pillow. Its user namespace probe was EPERM despite a host-visible
enabled user namespace setting, nonzero namespace limit and no Ubuntu
AppArmor restriction. The NVIDIA container capabilities remained
compute,utility, and the assigned DRM render node was inaccessible.
CUDA/NVML were present. The cgroup CPU quota was about 8.78 cores and
memory limit 98.08 GB (current 4.46 GB); GPU free memory was 16,750 MiB.
The 366 MiB residual reported earlier is relative to the configured 16 GiB
graphics reserve, not proof of insufficient physical memory. Actual
primary-demand receipts must determine a future qualified reserve.
Neither visual backend is ready on this container. No packages,
privileges, sandbox policy, rental lifecycle or primary process changed.
