#include "gpu_property_map.h"

#include <stdio.h>
#include <string.h>

int apply_gpu_map(VkPhysicalDeviceProperties *properties, const GpuMap *mapping) {
    if (!properties || !mapping || !mapping->enabled) return 0;
    if (mapping->target_vendor_id != REVOSCAN_GPU_TARGET_VENDOR_AMD) return 0;
    if (!REVOSCAN_GPU_IS_SOURCE_VENDOR(mapping->source_vendor_id)) return 0;
    if (properties->vendorID != mapping->source_vendor_id ||
        properties->deviceID != mapping->source_device_id) return 0;
    if (mapping->target_name[0] == '\0' ||
        !memchr(mapping->target_name, '\0', sizeof(mapping->target_name))) return 0;

    properties->vendorID = mapping->target_vendor_id;
    if (mapping->target_device_id != 0)
        properties->deviceID = mapping->target_device_id;
    properties->deviceType = VK_PHYSICAL_DEVICE_TYPE_DISCRETE_GPU;
    snprintf(properties->deviceName, sizeof(properties->deviceName), "%s", mapping->target_name);
    return 1;
}

uint32_t select_mapped_devices(const GpuDeviceId *devices, uint32_t count,
                               const GpuMap *mapping, uint32_t *keep) {
    if (!devices || !keep) return 0;
    uint32_t kept = 0;
    if (mapping && mapping->enabled) {
        for (uint32_t i = 0; i < count; ++i) {
            if (devices[i].vendor_id == mapping->source_vendor_id &&
                devices[i].device_id == mapping->source_device_id)
                keep[kept++] = i;
        }
    }
    if (kept == 0) {
        for (uint32_t i = 0; i < count; ++i) keep[i] = i;
        kept = count;
    }
    return kept;
}
