/* Manual probe for the Media Foundation shim, run under Wine:
 *   probe.exe [camera-index [type-index [frames]]]
 * Lists capture devices and native types, then reads frames through a
 * source reader and tries one extension-unit length query. */
#define COBJMACROS
#include <windows.h>
#include <mfapi.h>
#include <mfidl.h>
#include <mfreadwrite.h>
#include <stdio.h>
#include <stdlib.h>

#include "mf_compat.h"

static const GUID IID_IKsControl_local =
    {0x28f54685, 0x06fd, 0x11d2, {0xb2, 0x7a, 0x00, 0xa0, 0xc9, 0x22, 0x31, 0x96}};
static const GUID XU = {0xc2211a6d, 0x787e, 0x3c4a, {0xac, 0x06, 0x7e, 0x43, 0x4b, 0x67, 0x6f, 0x9a}};

typedef struct Ks Ks;
struct KsVtbl {
    HRESULT (WINAPI *QueryInterface)(Ks *, REFIID, void **);
    ULONG (WINAPI *AddRef)(Ks *);
    ULONG (WINAPI *Release)(Ks *);
    HRESULT (WINAPI *KsProperty)(Ks *, void *, ULONG, void *, ULONG, ULONG *);
};
struct Ks { const struct KsVtbl *lpVtbl; };

int main(int argc, char **argv) {
    UINT32 want = argc > 1 ? (UINT32)atoi(argv[1]) : 0, count = 0, i;
    DWORD type_index = argc > 2 ? (DWORD)atoi(argv[2]) : 0;
    int frames = argc > 3 ? atoi(argv[3]) : 5, got = 0;
    IMFAttributes *attributes = NULL;
    IMFActivate **devices = NULL;
    IMFMediaSource *source = NULL;
    IMFSourceReader *reader = NULL;
    IMFMediaType *type = NULL;
    Ks *ks = NULL;
    HRESULT hr;

    CoInitializeEx(NULL, COINIT_MULTITHREADED);
    MFStartup(MF_VERSION, MFSTARTUP_FULL);
    MFCreateAttributes(&attributes, 1);
    IMFAttributes_SetGUID(attributes, &MF_DEVSOURCE_ATTRIBUTE_SOURCE_TYPE, &MF_DEVSOURCE_ATTRIBUTE_SOURCE_TYPE_VIDCAP_GUID);
    hr = MFEnumDeviceSources(attributes, &devices, &count);
    printf("MFEnumDeviceSources hr=%#lx count=%u\n", (unsigned long)hr, (unsigned)count);
    for (i = 0; i < count; i++) {
        WCHAR name[128] = {0}, link[300] = {0};
        IMFActivate_GetString(devices[i], &MF_DEVSOURCE_ATTRIBUTE_FRIENDLY_NAME, name, 128, NULL);
        IMFActivate_GetString(devices[i], &MF_DEVSOURCE_ATTRIBUTE_SOURCE_TYPE_VIDCAP_SYMBOLIC_LINK, link, 300, NULL);
        printf("  [%u] %ls | %ls\n", (unsigned)i, name, link);
    }
    if (want >= count) return count ? 1 : 2;
    hr = IMFActivate_ActivateObject(devices[want], &IID_IMFMediaSource, (void **)&source);
    printf("ActivateObject hr=%#lx\n", (unsigned long)hr);
    if (FAILED(hr)) return 3;

    if (SUCCEEDED(IMFMediaSource_QueryInterface(source, &IID_IKsControl_local, (void **)&ks))) {
        struct { GUID set; ULONG id, flags, node, reserved; } request = {XU, 3, 1, 2, 0};
        BYTE data[64] = {0};
        ULONG returned = 0;
        hr = ks->lpVtbl->KsProperty(ks, &request, sizeof(request), NULL, 0, &returned);
        printf("XU selector 3 length query hr=%#lx len=%lu\n", (unsigned long)hr, (unsigned long)returned);
        if (returned && returned <= sizeof(data)) {
            hr = ks->lpVtbl->KsProperty(ks, &request, sizeof(request), data, returned, &returned);
            printf("XU selector 3 get hr=%#lx returned=%lu first=%02x%02x%02x%02x\n", (unsigned long)hr,
                   (unsigned long)returned, data[0], data[1], data[2], data[3]);
        }
        ks->lpVtbl->Release(ks);
    } else {
        printf("no IKsControl\n");
    }

    hr = MFCreateSourceReaderFromMediaSource(source, NULL, &reader);
    printf("MFCreateSourceReaderFromMediaSource hr=%#lx\n", (unsigned long)hr);
    if (FAILED(hr)) return 4;
    for (i = 0; SUCCEEDED(IMFSourceReader_GetNativeMediaType(reader, MF_SOURCE_READER_FIRST_VIDEO_STREAM, i, &type)); i++) {
        GUID subtype = {0};
        UINT64 size = 0, rate = 0;
        IMFMediaType_GetGUID(type, &MF_MT_SUBTYPE, &subtype);
        IMFMediaType_GetUINT64(type, &MF_MT_FRAME_SIZE, &size);
        IMFMediaType_GetUINT64(type, &MF_MT_FRAME_RATE, &rate);
        printf("  type %u: %.4s %ux%u @%u/%u\n", (unsigned)i, (char *)&subtype.Data1, (unsigned)(size >> 32),
               (unsigned)size, (unsigned)(rate >> 32), (unsigned)rate);
        if (i == type_index) {
            hr = IMFSourceReader_SetCurrentMediaType(reader, MF_SOURCE_READER_FIRST_VIDEO_STREAM, NULL, type);
            printf("  SetCurrentMediaType(%u) hr=%#lx\n", (unsigned)i, (unsigned long)hr);
        }
        IMFMediaType_Release(type);
    }
    while (got < frames) {
        IMFSample *sample = NULL;
        DWORD stream = 0, flags = 0, length = 0;
        LONGLONG time = 0;
        hr = IMFSourceReader_ReadSample(reader, MF_SOURCE_READER_FIRST_VIDEO_STREAM, 0, &stream, &flags, &time, &sample);
        if (FAILED(hr)) { printf("ReadSample hr=%#lx\n", (unsigned long)hr); break; }
        if (sample) {
            IMFSample_GetTotalLength(sample, &length);
            printf("  frame %d: %lu bytes at %lld flags %#lx\n", got, (unsigned long)length, (long long)time, (unsigned long)flags);
            IMFSample_Release(sample);
            got++;
        } else if (flags) {
            printf("  no sample, flags %#lx\n", (unsigned long)flags);
            if (flags & (MF_SOURCE_READERF_ERROR | MF_SOURCE_READERF_ENDOFSTREAM)) break;
        }
    }
    IMFSourceReader_Release(reader);
    IMFMediaSource_Shutdown(source);
    IMFMediaSource_Release(source);
    MFShutdown();
    printf("done: %d frame(s)\n", got);
    return got == frames ? 0 : 5;
}
