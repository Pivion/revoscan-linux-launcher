#define VK_NO_PROTOTYPES
#include <vulkan/vulkan.h>
#include <vulkan/vk_layer.h>
#include "gpu_map_config.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#if defined(_WIN32)
#define LAYER_EXPORT __declspec(dllexport)
#else
#define LAYER_EXPORT __attribute__((visibility("default")))
#endif

static PFN_vkGetInstanceProcAddr g_next_gipa;
static PFN_vkGetDeviceProcAddr g_next_gdpa;
static PFN_vkGetPhysicalDeviceProperties g_next_props;
static PFN_vkGetPhysicalDeviceProperties2 g_next_props2;
static PFN_vkGetPhysicalDeviceProperties2KHR g_next_props2_khr;
static PFN_vkEnumeratePhysicalDevices g_next_enum;
static PFN_vkEnumeratePhysicalDeviceGroups g_next_enum_groups;
static VkInstance g_instance;
static int g_hiding_logged;
static GpuMap g_mapping;
static int g_mapping_loaded;

static void load_mapping_from_env(void) {
    if (g_mapping_loaded) return;
    g_mapping_loaded = 1;
    if (!parse_gpu_map(getenv("REVOSCAN_MAP_SOURCE_VENDOR"),
                       getenv("REVOSCAN_MAP_SOURCE_DEVICE"),
                       getenv("REVOSCAN_MAP_TARGET_VENDOR"),
                       getenv("REVOSCAN_MAP_TARGET_NAME"),
                       getenv("REVOSCAN_MAP_TARGET_DEVICE"),
                       &g_mapping)) {
        memset(&g_mapping, 0, sizeof(g_mapping));
        return;
    }
    fprintf(stderr, "[revoscan-gpu-map] opt-in mapping enabled for %04x:%04x -> %s\n",
            g_mapping.source_vendor_id, g_mapping.source_device_id,
            g_mapping.target_name);
}

static void apply_mapping(VkPhysicalDeviceProperties *properties) {
    if (!properties || !g_mapping.enabled) return;
    uint32_t original_vendor = properties->vendorID;
    uint32_t original_device = properties->deviceID;
    VkPhysicalDeviceType original_type = properties->deviceType;
    char original_name[VK_MAX_PHYSICAL_DEVICE_NAME_SIZE];
    snprintf(original_name, sizeof(original_name), "%s", properties->deviceName);
    if (!apply_gpu_map(properties, &g_mapping)) return;
    fprintf(stderr,
            "[revoscan-gpu-map] Vulkan identity %04x:%04x '%s' type=%d -> %04x:%04x '%s' type=%d%s\n",
            original_vendor, original_device, original_name, (int)original_type,
            properties->vendorID, properties->deviceID, properties->deviceName,
            (int)properties->deviceType,
            properties->deviceID == original_device ? " (deviceID preserved)" : "");
}

static VKAPI_ATTR void VKAPI_CALL layer_get_properties(
    VkPhysicalDevice physicalDevice, VkPhysicalDeviceProperties *pProperties) {
    if (!g_next_props && g_next_gipa)
        g_next_props = (PFN_vkGetPhysicalDeviceProperties)
            g_next_gipa(g_instance, "vkGetPhysicalDeviceProperties");
    if (g_next_props) g_next_props(physicalDevice, pProperties);
    apply_mapping(pProperties);
}

static VKAPI_ATTR void VKAPI_CALL layer_get_properties2(
    VkPhysicalDevice physicalDevice, VkPhysicalDeviceProperties2 *pProperties) {
    if (g_next_props2) g_next_props2(physicalDevice, pProperties);
    else if (g_next_props2_khr) g_next_props2_khr(physicalDevice, pProperties);
    else if (g_next_gipa) {
        PFN_vkGetPhysicalDeviceProperties2 fn = (PFN_vkGetPhysicalDeviceProperties2)
            g_next_gipa(g_instance, "vkGetPhysicalDeviceProperties2");
        if (fn) fn(physicalDevice, pProperties);
    }
    apply_mapping(&pProperties->properties);
}

static VKAPI_ATTR void VKAPI_CALL layer_get_properties2_khr(
    VkPhysicalDevice physicalDevice, VkPhysicalDeviceProperties2KHR *pProperties) {
    layer_get_properties2(physicalDevice, (VkPhysicalDeviceProperties2 *)pProperties);
}

/* Most devices a single instance is expected to expose; beyond this the layer
 * stops filtering rather than guess. Matches VK_MAX_DEVICE_GROUP_SIZE. */
#define MAX_ENUMERATED_DEVICES 32u

/* Fills visible[] with the devices that stay visible while a mapping is
 * active. Returns 0 when the layer must not filter (no mapping, enumeration
 * failed, or nothing would be hidden); the caller then passes through. */
static int visible_devices(VkInstance instance, VkPhysicalDevice *visible, uint32_t *visible_count) {
    if (!g_mapping.enabled || !g_next_enum || !g_next_props) return 0;
    VkPhysicalDevice all[MAX_ENUMERATED_DEVICES];
    uint32_t total = MAX_ENUMERATED_DEVICES;
    if (g_next_enum(instance, &total, all) != VK_SUCCESS || total == 0) return 0;

    GpuDeviceId ids[MAX_ENUMERATED_DEVICES];
    uint32_t keep[MAX_ENUMERATED_DEVICES];
    for (uint32_t i = 0; i < total; ++i) {
        VkPhysicalDeviceProperties properties;
        memset(&properties, 0, sizeof(properties));
        g_next_props(all[i], &properties);
        ids[i].vendor_id = properties.vendorID;
        ids[i].device_id = properties.deviceID;
    }
    uint32_t kept = select_mapped_devices(ids, total, &g_mapping, keep);
    if (kept == total) return 0;
    for (uint32_t i = 0; i < kept; ++i) visible[i] = all[keep[i]];
    *visible_count = kept;
    if (!g_hiding_logged) {
        g_hiding_logged = 1;
        fprintf(stderr,
                "[revoscan-gpu-map] hiding %u other Vulkan device(s); only %04x:%04x stays visible\n",
                total - kept, g_mapping.source_vendor_id, g_mapping.source_device_id);
    }
    return 1;
}

static VKAPI_ATTR VkResult VKAPI_CALL layer_enumerate_physical_devices(
    VkInstance instance, uint32_t *pPhysicalDeviceCount, VkPhysicalDevice *pPhysicalDevices) {
    if (!g_next_enum) return VK_ERROR_INITIALIZATION_FAILED;
    VkPhysicalDevice visible[MAX_ENUMERATED_DEVICES];
    uint32_t visible_count = 0;
    if (!pPhysicalDeviceCount || !visible_devices(instance, visible, &visible_count))
        return g_next_enum(instance, pPhysicalDeviceCount, pPhysicalDevices);
    if (!pPhysicalDevices) {
        *pPhysicalDeviceCount = visible_count;
        return VK_SUCCESS;
    }
    uint32_t written = *pPhysicalDeviceCount < visible_count ? *pPhysicalDeviceCount : visible_count;
    memcpy(pPhysicalDevices, visible, written * sizeof(visible[0]));
    *pPhysicalDeviceCount = written;
    return written < visible_count ? VK_INCOMPLETE : VK_SUCCESS;
}

/* Device groups must agree with vkEnumeratePhysicalDevices: Wine rejects a
 * group that names a device it did not enumerate. */
static VKAPI_ATTR VkResult VKAPI_CALL layer_enumerate_physical_device_groups(
    VkInstance instance, uint32_t *pGroupCount, VkPhysicalDeviceGroupProperties *pGroups) {
    if (!g_next_enum_groups) return VK_ERROR_INITIALIZATION_FAILED;
    VkPhysicalDevice visible[MAX_ENUMERATED_DEVICES];
    uint32_t visible_count = 0;
    if (!pGroupCount || !visible_devices(instance, visible, &visible_count))
        return g_next_enum_groups(instance, pGroupCount, pGroups);

    VkPhysicalDeviceGroupProperties all[MAX_ENUMERATED_DEVICES];
    uint32_t total = MAX_ENUMERATED_DEVICES;
    memset(all, 0, sizeof(all));
    for (uint32_t i = 0; i < total; ++i)
        all[i].sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_GROUP_PROPERTIES;
    if (g_next_enum_groups(instance, &total, all) != VK_SUCCESS)
        return g_next_enum_groups(instance, pGroupCount, pGroups);

    /* Drop hidden devices from each group, then drop groups left empty. */
    uint32_t kept_groups = 0;
    for (uint32_t i = 0; i < total; ++i) {
        uint32_t members = 0;
        for (uint32_t j = 0; j < all[i].physicalDeviceCount; ++j) {
            for (uint32_t k = 0; k < visible_count; ++k) {
                if (all[i].physicalDevices[j] == visible[k]) {
                    all[i].physicalDevices[members++] = all[i].physicalDevices[j];
                    break;
                }
            }
        }
        if (members == 0) continue;
        all[i].physicalDeviceCount = members;
        all[kept_groups++] = all[i];
    }
    if (!pGroups) {
        *pGroupCount = kept_groups;
        return VK_SUCCESS;
    }
    uint32_t written = *pGroupCount < kept_groups ? *pGroupCount : kept_groups;
    for (uint32_t i = 0; i < written; ++i) {
        /* Keep the caller's sType/pNext; fill in only the group contents. */
        pGroups[i].physicalDeviceCount = all[i].physicalDeviceCount;
        memcpy(pGroups[i].physicalDevices, all[i].physicalDevices, sizeof(all[i].physicalDevices));
        pGroups[i].subsetAllocation = all[i].subsetAllocation;
    }
    *pGroupCount = written;
    return written < kept_groups ? VK_INCOMPLETE : VK_SUCCESS;
}

static VKAPI_ATTR PFN_vkVoidFunction VKAPI_CALL layer_get_physdev_proc_addr(
    VkInstance instance, const char *pName) {
    if (!pName) return NULL;
    if (strcmp(pName, "vkGetPhysicalDeviceProperties") == 0)
        return (PFN_vkVoidFunction)layer_get_properties;
    if (strcmp(pName, "vkGetPhysicalDeviceProperties2") == 0)
        return (PFN_vkVoidFunction)layer_get_properties2;
    if (strcmp(pName, "vkGetPhysicalDeviceProperties2KHR") == 0)
        return (PFN_vkVoidFunction)layer_get_properties2_khr;
    return g_next_gipa ? g_next_gipa(instance, pName) : NULL;
}

static VKAPI_ATTR VkResult VKAPI_CALL layer_create_device(
    VkPhysicalDevice physicalDevice,
    const VkDeviceCreateInfo *pCreateInfo,
    const VkAllocationCallbacks *pAllocator,
    VkDevice *pDevice) {
    const VkBaseInStructure *base = (const VkBaseInStructure *)pCreateInfo->pNext;
    VkLayerDeviceCreateInfo *chainInfo = NULL;
    while (base) {
        if (base->sType == VK_STRUCTURE_TYPE_LOADER_DEVICE_CREATE_INFO) {
            VkLayerDeviceCreateInfo *candidate = (VkLayerDeviceCreateInfo *)base;
            if (candidate->function == VK_LAYER_LINK_INFO) {
                chainInfo = candidate;
                break;
            }
        }
        base = base->pNext;
    }
    if (!chainInfo || !chainInfo->u.pLayerInfo) {
        fprintf(stderr, "[revoscan-gpu-map] device loader link info missing\\n");
        return VK_ERROR_INITIALIZATION_FAILED;
    }
    VkLayerDeviceLink *link = chainInfo->u.pLayerInfo;
    g_next_gdpa = link->pfnNextGetDeviceProcAddr;
    PFN_vkCreateDevice next_create = (PFN_vkCreateDevice)
        link->pfnNextGetInstanceProcAddr(g_instance, "vkCreateDevice");
    chainInfo->u.pLayerInfo = link->pNext;
    if (!next_create) return VK_ERROR_INITIALIZATION_FAILED;
    return next_create(physicalDevice, pCreateInfo, pAllocator, pDevice);
}

static VKAPI_ATTR PFN_vkVoidFunction VKAPI_CALL layer_get_device_proc_addr(
    VkDevice device, const char *pName) {
    if (!g_next_gdpa || !pName) return NULL;
    return g_next_gdpa(device, pName);
}

static VKAPI_ATTR VkResult VKAPI_CALL layer_create_instance(
    const VkInstanceCreateInfo *pCreateInfo,
    const VkAllocationCallbacks *pAllocator,
    VkInstance *pInstance) {
    const VkBaseInStructure *base = (const VkBaseInStructure *)pCreateInfo->pNext;
    VkLayerInstanceCreateInfo *chainInfo = NULL;
    while (base) {
        if (base->sType == VK_STRUCTURE_TYPE_LOADER_INSTANCE_CREATE_INFO) {
            VkLayerInstanceCreateInfo *candidate = (VkLayerInstanceCreateInfo *)base;
            if (candidate->function == VK_LAYER_LINK_INFO) {
                chainInfo = candidate;
                break;
            }
        }
        base = base->pNext;
    }
    if (!chainInfo || !chainInfo->u.pLayerInfo) {
        fprintf(stderr, "[revoscan-gpu-map] loader link info missing\n");
        return VK_ERROR_INITIALIZATION_FAILED;
    }
    VkLayerInstanceLink *link = chainInfo->u.pLayerInfo;
    g_next_gipa = link->pfnNextGetInstanceProcAddr;
    load_mapping_from_env();
    PFN_vkCreateInstance next_create = (PFN_vkCreateInstance)
        g_next_gipa(VK_NULL_HANDLE, "vkCreateInstance");
    chainInfo->u.pLayerInfo = link->pNext;
    if (!next_create) return VK_ERROR_INITIALIZATION_FAILED;
    VkResult result = next_create(pCreateInfo, pAllocator, pInstance);
    if (result == VK_SUCCESS) {
        g_instance = *pInstance;
        g_next_props = (PFN_vkGetPhysicalDeviceProperties)
            g_next_gipa(g_instance, "vkGetPhysicalDeviceProperties");
        g_next_props2 = (PFN_vkGetPhysicalDeviceProperties2)
            g_next_gipa(g_instance, "vkGetPhysicalDeviceProperties2");
        g_next_props2_khr = (PFN_vkGetPhysicalDeviceProperties2KHR)
            g_next_gipa(g_instance, "vkGetPhysicalDeviceProperties2KHR");
        g_next_enum = (PFN_vkEnumeratePhysicalDevices)
            g_next_gipa(g_instance, "vkEnumeratePhysicalDevices");
        g_next_enum_groups = (PFN_vkEnumeratePhysicalDeviceGroups)
            g_next_gipa(g_instance, "vkEnumeratePhysicalDeviceGroups");
        if (!g_next_enum_groups)
            g_next_enum_groups = (PFN_vkEnumeratePhysicalDeviceGroups)
                g_next_gipa(g_instance, "vkEnumeratePhysicalDeviceGroupsKHR");
    }
    return result;
}

LAYER_EXPORT VKAPI_ATTR PFN_vkVoidFunction VKAPI_CALL vkGetInstanceProcAddr(
    VkInstance instance, const char *pName) {
    if (!pName) return NULL;
    if (strcmp(pName, "vkCreateInstance") == 0)
        return (PFN_vkVoidFunction)layer_create_instance;
    if (strcmp(pName, "vkCreateDevice") == 0)
        return (PFN_vkVoidFunction)layer_create_device;
    if (strcmp(pName, "vkGetDeviceProcAddr") == 0)
        return (PFN_vkVoidFunction)layer_get_device_proc_addr;
    if (strcmp(pName, "vkEnumeratePhysicalDevices") == 0)
        return (PFN_vkVoidFunction)layer_enumerate_physical_devices;
    if (strcmp(pName, "vkEnumeratePhysicalDeviceGroups") == 0 ||
        strcmp(pName, "vkEnumeratePhysicalDeviceGroupsKHR") == 0)
        return (PFN_vkVoidFunction)layer_enumerate_physical_device_groups;
    if (strcmp(pName, "vkGetPhysicalDeviceProperties") == 0)
        return (PFN_vkVoidFunction)layer_get_properties;
    if (strcmp(pName, "vkGetPhysicalDeviceProperties2") == 0)
        return (PFN_vkVoidFunction)layer_get_properties2;
    if (strcmp(pName, "vkGetPhysicalDeviceProperties2KHR") == 0)
        return (PFN_vkVoidFunction)layer_get_properties2_khr;
    return g_next_gipa ? g_next_gipa(instance, pName) : NULL;
}

LAYER_EXPORT VKAPI_ATTR VkResult VKAPI_CALL vkNegotiateLoaderLayerInterfaceVersion(
    VkNegotiateLayerInterface *pVersionStruct) {
    if (!pVersionStruct || pVersionStruct->sType != LAYER_NEGOTIATE_INTERFACE_STRUCT)
        return VK_ERROR_INITIALIZATION_FAILED;
    if (pVersionStruct->loaderLayerInterfaceVersion > CURRENT_LOADER_LAYER_INTERFACE_VERSION)
        pVersionStruct->loaderLayerInterfaceVersion = CURRENT_LOADER_LAYER_INTERFACE_VERSION;
    pVersionStruct->pfnGetInstanceProcAddr = vkGetInstanceProcAddr;
    pVersionStruct->pfnGetDeviceProcAddr = layer_get_device_proc_addr;
    pVersionStruct->pfnGetPhysicalDeviceProcAddr = layer_get_physdev_proc_addr;
    return VK_SUCCESS;
}
