"""Photo rental sizing from observed native CUDA memory, not image changes.

The calibration is the measured 624x1024 single still on the pinned
Z-Image Turbo 4-bit runtime (MFLUX 0.25.0 / MLX CUDA 0.32.2): a successful
RGB still and a depth+pose still which exhausted a 32607 MiB RTX5090.
These are numerical hardware observations, not user content or policy caps.
New comparable native receipts can increase the required capacity. A smaller
card is never tried merely to discover the same observed failure again.
"""
import math,json
from pathlib import Path

MiB=1024**2
BASE_TOKENS=39*64
# Native measured GPU occupied, unavailable driver/host memory, and peak
# MLX bytes before encoder release. Both measured stills used the same
# 624x1024 shape, two rank-compatible adapters, five actual denoise steps.
RGB_USED_MIB=31860
DRIVER_MIB=32607-31860-250
RGB_PRE_PEAK_BYTES=13498474368
GUIDED_PRE_PEAK_BYTES=20960947248
GUIDED_PRE_CACHE_BYTES=2307263536
GUIDED_FAILED_TOTAL_MIB=32607
RGB_RESIDENT_BYTES=6195989256
GUIDED_RESIDENT_BYTES=9326592952

def ceil_mib(n):return math.ceil(n/MiB)

def tokens(manifest):
    # Z-Image VAE /8, transformer patch size 2.
    return math.ceil(manifest["width"]/16)*math.ceil(manifest["height"]/16)

def profile(manifest,job_root):
    guided=bool(manifest.get("controls"))
    token_count=tokens(manifest)
    # Separate resident model weights from image-token-dependent working
    # memory. Linear interpolation/extrapolation is an estimate, not a
    # guaranteed allocation forecast; actual idle memory is checked first.
    ratio=token_count/BASE_TOKENS
    extra=0
    if guided:
        # Measured peak increase from native control encoding + its retained
        # allocator cache, in addition to the successful RGB device peak.
        # Two controls were measured: a single control uses the same resident
        # ControlNet, so share this conservative calibrated baseline.
        extra=ceil_mib(GUIDED_PRE_PEAK_BYTES-RGB_PRE_PEAK_BYTES)+ceil_mib(GUIDED_PRE_CACHE_BYTES)
    fixed=ceil_mib(GUIDED_RESIDENT_BYTES if guided else RGB_RESIDENT_BYTES)
    minimum=math.ceil(fixed+(RGB_USED_MIB+extra-fixed)*ratio)+DRIVER_MIB
    if guided and token_count>=BASE_TOKENS:minimum=max(minimum,GUIDED_FAILED_TOTAL_MIB+1)
    evidence=[]
    for path in Path(job_root).glob("*/manifest.json"):
        try:
            j=json.loads(path.read_text())
            f=json.loads(path.with_name("photo-manifest.json").read_text())
            progress=j.get("photoProgress") or {}
            mem=progress.get("memory") or {}
            total=mem.get("gpuTotalMiB")
            used=mem.get("gpuUsedMiB")
            free=mem.get("gpuFreeMiB")
            if bool(f.get("controls"))!=guided or tokens(f)!=token_count:continue
            if type(total)!=int or total<=0:continue
            # A genuine OOM is a lower bound, even when allocator peak is
            # censored by the failed allocation, not a completed estimate.
            if progress.get("nativeFailed") and "out of memory" in str(j.get("remoteFailure","")).lower():
                minimum=max(minimum,total+1)
                evidence.append({"kind":"observed-oom","gpuTotalMiB":total})
            elif j.get("remotePhotoVerified") and type(used)==type(free)==int and 0<=used<=total and 0<=free<=total:
                minimum=max(minimum,total-free)
                evidence.append({"kind":"verified-native","gpuUsedMiB":used,"gpuTotalMiB":total})
        except (OSError,ValueError,TypeError,KeyError,OverflowError):continue
    return dict(schema=1,guideMode="depth+pose" if guided else "rgb",imageTokens=token_count,
                minimumGpuMiB=minimum,minimumFreeMiB=minimum-DRIVER_MIB,
                estimatedResidentMiB=fixed,
                nativeComputeCapability=800,nativeCuda=13.0,
                calibration=dict(rgbGpuUsedMiB=RGB_USED_MIB,driverReserveMiB=DRIVER_MIB,
                  controlTransientMiB=extra,observedGuidedFailureMiB=GUIDED_FAILED_TOTAL_MIB if guided else None),
                evidence=evidence)

def quote_policy(capacity):
    return dict(minGpuRam=capacity["minimumGpuMiB"],minCuda=capacity["nativeCuda"],
                minCpuRam=16000,minComputeCap=capacity["nativeComputeCapability"],selection="lowest-rate")

def parse_device(text):
    rows=text.strip().splitlines()
    if len(rows)!=1:raise RuntimeError("Expected the single GPU selected by the workload capacity policy")
    total,free,cap=(v.strip() for v in rows[0].split(","))
    major,minor=map(int,cap.split("."))
    return dict(totalMiB=int(total),freeMiB=int(free),computeCapability=major*100+minor*10)

def validate_device(capacity,device):
    """Reject only measured hardware insufficient for this frozen workload."""
    if device["computeCapability"]<capacity["nativeComputeCapability"]:
        raise RuntimeError("Native BF16 inference requires CUDA compute capability 8.0 or newer")
    if device["totalMiB"]<capacity["minimumGpuMiB"] or device["freeMiB"]<capacity["minimumFreeMiB"]:
        raise RuntimeError(f"Reported GPU capacity is insufficient for native {capacity['guideMode']} still: {device['freeMiB']} MiB free of {device['totalMiB']} MiB; measured profile requests {capacity['minimumFreeMiB']} MiB free")
