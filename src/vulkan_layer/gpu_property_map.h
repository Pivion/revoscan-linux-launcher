#ifndef REVOSCAN_GPU_PROPERTY_MAP_H
#define REVOSCAN_GPU_PROPERTY_MAP_H

#include <stdint.h>
#include <vulkan/vulkan.h>

/* The only identity the layer will report: Revo Scan accepts AMD cards only. */
#define REVOSCAN_GPU_TARGET_VENDOR_AMD 0x1002u
#define REVOSCAN_GPU_SOURCE_VENDOR_INTEL 0x8086u
#define REVOSCAN_GPU_SOURCE_VENDOR_NVIDIA 0x10deu

/* Physical adapters the layer may rewrite: AMD, Intel, and (experimental) NVIDIA. */
#define REVOSCAN_GPU_IS_SOURCE_VENDOR(id) \
    ((id) == REVOSCAN_GPU_TARGET_VENDOR_AMD || \
     (id) == REVOSCAN_GPU_SOURCE_VENDOR_INTEL || \
     (id) == REVOSCAN_GPU_SOURCE_VENDOR_NVIDIA)

typedef struct GpuMap {
    int enabled;
    uint32_t source_vendor_id;
    uint32_t source_device_id;
    uint32_t target_vendor_id;
    uint32_t target_device_id;
    char target_name[VK_MAX_PHYSICAL_DEVICE_NAME_SIZE];
} GpuMap;

/* Returns 1 only when an explicitly configured source adapter was mapped. */
int apply_gpu_map(VkPhysicalDeviceProperties *properties, const GpuMap *mapping);

/* Real (unmapped) identity of one enumerated physical device. */
typedef struct GpuDeviceId {
    uint32_t vendor_id;
    uint32_t device_id;
} GpuDeviceId;

/* Chooses which enumerated devices stay visible. Revo Scan only inspects
 * Vulkan device 0, so an active mapping keeps the configured source adapter(s)
 * and hides the rest. With no mapping, or when no device matches the source,
 * every device is kept. Writes the kept indices, in order, to keep[] (capacity
 * count) and returns how many were written. */
uint32_t select_mapped_devices(const GpuDeviceId *devices, uint32_t count,
                               const GpuMap *mapping, uint32_t *keep);

#endif
