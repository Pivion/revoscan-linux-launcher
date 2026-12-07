/*
 * Media Foundation video-capture shim for Wine.
 *
 * Wine's mf.dll answers MFEnumDeviceSources/MFCreateDeviceSource with "not
 * implemented" for video capture devices. This DLL takes mf.dll's place
 * (every other export is forwarded to the real one, see build-mf-shim.sh) and
 * implements those two calls on top of the launcher's native USB bridge
 * (src/revoscan_launcher/usb_bridge.py), reached over a loopback socket:
 *
 *   REVOSCAN_USB_BRIDGE=<port>:<32-char token>   required, else no devices
 *   REVOSCAN_USB_SHIM_LOG=<windows path>         optional diagnostic log
 *
 * Each camera becomes an IMFActivate -> IMFMediaSource with one stream; the
 * source also answers IKsControl::KsProperty for UVC extension units.
 */
#define COBJMACROS
#define CONST_VTABLE
#define WIN32_LEAN_AND_MEAN
#include <winsock2.h>
#include <ws2tcpip.h>
#include <windows.h>
#include <objbase.h>
#include <mfapi.h>
#include <mfidl.h>
#include <mfobjects.h>
#include <mferror.h>
#include <setupapi.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "mf_compat.h"
#include "mf_shim_protocol.h"

static const GUID IID_IKsControl_local =
    {0x28f54685, 0x06fd, 0x11d2, {0xb2, 0x7a, 0x00, 0xa0, 0xc9, 0x22, 0x31, 0x96}};
static const GUID KSCATEGORY_VIDEO_CAMERA_local =
    {0xe5323777, 0xf976, 0x4f5b, {0x9b, 0x55, 0xb9, 0x46, 0x99, 0xc4, 0x6e, 0x44}};

static const GUID IID_IKsTopologyInfo_local =
    {0x720d4ac0, 0x7533, 0x11d0, {0xa5, 0xd6, 0x28, 0xdb, 0x04, 0xc1, 0x00, 0x00}};
static const GUID KSNODETYPE_DEV_SPECIFIC_local =
    {0x941c7ac0, 0xc559, 0x11d0, {0x8a, 0x2b, 0x00, 0xa0, 0xc9, 0x25, 0x5a, 0xc1}};

typedef struct KsTopologyInfo KsTopologyInfo;
typedef struct KsTopologyInfoVtbl {
    HRESULT (WINAPI *QueryInterface)(KsTopologyInfo *, REFIID, void **);
    ULONG (WINAPI *AddRef)(KsTopologyInfo *);
    ULONG (WINAPI *Release)(KsTopologyInfo *);
    HRESULT (WINAPI *get_NumCategories)(KsTopologyInfo *, DWORD *);
    HRESULT (WINAPI *get_Category)(KsTopologyInfo *, DWORD, GUID *);
    HRESULT (WINAPI *get_NumConnections)(KsTopologyInfo *, DWORD *);
    HRESULT (WINAPI *get_ConnectionInfo)(KsTopologyInfo *, DWORD, void *);
    HRESULT (WINAPI *get_NodeName)(KsTopologyInfo *, DWORD, WCHAR *, DWORD, DWORD *);
    HRESULT (WINAPI *get_NumNodes)(KsTopologyInfo *, DWORD *);
    HRESULT (WINAPI *get_NodeType)(KsTopologyInfo *, DWORD, GUID *);
    HRESULT (WINAPI *CreateNodeInstance)(KsTopologyInfo *, DWORD, REFIID, void **);
} KsTopologyInfoVtbl;
struct KsTopologyInfo { const KsTopologyInfoVtbl *lpVtbl; };

/* IAMCameraControl and IAMVideoProcAmp share one vtable shape. */
static const GUID IID_IAMCameraControl_local =
    {0xc6e13370, 0x30ac, 0x11d0, {0xa1, 0x8c, 0x00, 0xa0, 0xc9, 0x11, 0x89, 0x56}};
static const GUID IID_IAMVideoProcAmp_local =
    {0xc6e13360, 0x30ac, 0x11d0, {0xa1, 0x8c, 0x00, 0xa0, 0xc9, 0x11, 0x89, 0x56}};
typedef struct AmControl AmControl;
typedef struct AmControlVtbl {
    HRESULT (WINAPI *QueryInterface)(AmControl *, REFIID, void **);
    ULONG (WINAPI *AddRef)(AmControl *);
    ULONG (WINAPI *Release)(AmControl *);
    HRESULT (WINAPI *GetRange)(AmControl *, long, long *, long *, long *, long *, long *);
    HRESULT (WINAPI *Set)(AmControl *, long, long, long);
    HRESULT (WINAPI *Get)(AmControl *, long, long *, long *);
} AmControlVtbl;
struct AmControl { const AmControlVtbl *lpVtbl; };

#define KSPROPERTY_TYPE_GET 0x00000001u
#define KSPROPERTY_TYPE_SET 0x00000002u

typedef struct KsControl KsControl;
typedef struct KsControlVtbl {
    HRESULT (WINAPI *QueryInterface)(KsControl *, REFIID, void **);
    ULONG (WINAPI *AddRef)(KsControl *);
    ULONG (WINAPI *Release)(KsControl *);
    HRESULT (WINAPI *KsProperty)(KsControl *, void *, ULONG, void *, ULONG, ULONG *);
    HRESULT (WINAPI *KsMethod)(KsControl *, void *, ULONG, void *, ULONG, ULONG *);
    HRESULT (WINAPI *KsEvent)(KsControl *, void *, ULONG, void *, ULONG, ULONG *);
} KsControlVtbl;
struct KsControl { const KsControlVtbl *lpVtbl; };

/* ------------------------------------------------------------------ log */

static CRITICAL_SECTION g_log_cs;
static char g_log_path[MAX_PATH];
static LONG g_initialised;

static void shim_init(void) {
    if (InterlockedCompareExchange(&g_initialised, 1, 0) != 0) return;
    InitializeCriticalSection(&g_log_cs);
    GetEnvironmentVariableA("REVOSCAN_USB_SHIM_LOG", g_log_path, sizeof(g_log_path));
}

static void shim_log(const char *format, ...) {
    va_list args;
    FILE *file;
    if (!g_log_path[0]) return;
    EnterCriticalSection(&g_log_cs);
    file = fopen(g_log_path, "a");
    if (file) {
        fprintf(file, "[%lu %04lx] ", (unsigned long)GetTickCount(), (unsigned long)GetCurrentThreadId());
        va_start(args, format);
        vfprintf(file, format, args);
        va_end(args);
        fputc('\n', file);
        fclose(file);
    }
    LeaveCriticalSection(&g_log_cs);
}

static const char *guid_str(REFGUID guid, char *buffer) {
    if (!guid) return "(null)";
    sprintf(buffer, "{%08lx-%04x-%04x-%02x%02x-%02x%02x%02x%02x%02x%02x}",
            (unsigned long)guid->Data1, guid->Data2, guid->Data3,
            guid->Data4[0], guid->Data4[1], guid->Data4[2], guid->Data4[3],
            guid->Data4[4], guid->Data4[5], guid->Data4[6], guid->Data4[7]);
    return buffer;
}

static void hex_str(const BYTE *data, ULONG length, char *buffer, ULONG max_bytes) {
    ULONG i, shown = length < max_bytes ? length : max_bytes;
    for (i = 0; i < shown; i++) sprintf(buffer + 2 * i, "%02x", data[i]);
    buffer[2 * shown] = 0;
}

/* --------------------------------------------------------------- bridge */

static int bridge_recv_all(SOCKET sock, void *buffer, int length) {
    char *cursor = buffer;
    while (length > 0) {
        int got = recv(sock, cursor, length, 0);
        if (got <= 0) return 0;
        cursor += got;
        length -= got;
    }
    return 1;
}

static int bridge_send_all(SOCKET sock, const void *buffer, int length) {
    const char *cursor = buffer;
    while (length > 0) {
        int sent = send(sock, cursor, length, 0);
        if (sent <= 0) return 0;
        cursor += sent;
        length -= sent;
    }
    return 1;
}

static SOCKET bridge_connect(void) {
    char setting[128], hello[4 + SHIM_TOKEN_LENGTH];
    char *colon;
    WSADATA wsa;
    struct sockaddr_in address;
    SOCKET sock;
    int flag = 1;

    if (!GetEnvironmentVariableA("REVOSCAN_USB_BRIDGE", setting, sizeof(setting))) return INVALID_SOCKET;
    colon = strchr(setting, ':');
    if (!colon || strlen(colon + 1) != SHIM_TOKEN_LENGTH) return INVALID_SOCKET;
    *colon = 0;
    if (WSAStartup(MAKEWORD(2, 2), &wsa)) return INVALID_SOCKET;
    sock = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
    if (sock == INVALID_SOCKET) return INVALID_SOCKET;
    memset(&address, 0, sizeof(address));
    address.sin_family = AF_INET;
    address.sin_port = htons((unsigned short)atoi(setting));
    address.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    if (connect(sock, (struct sockaddr *)&address, sizeof(address))) {
        closesocket(sock);
        return INVALID_SOCKET;
    }
    setsockopt(sock, IPPROTO_TCP, TCP_NODELAY, (const char *)&flag, sizeof(flag));
    memcpy(hello, SHIM_MAGIC, 4);
    memcpy(hello + 4, colon + 1, SHIM_TOKEN_LENGTH);
    if (!bridge_send_all(sock, hello, sizeof(hello))) {
        closesocket(sock);
        return INVALID_SOCKET;
    }
    return sock;
}

/* Sends one request; on success returns a malloc'd reply (may be NULL when
 * empty) and its length. Returns the bridge status (0 ok, <0 errno, 1 I/O). */
static int bridge_call(SOCKET sock, UINT32 opcode, const void *payload, UINT32 length,
                       BYTE **reply, UINT32 *reply_length) {
    UINT32 header[2] = {opcode, length};
    struct { INT32 status; UINT32 length; } answer;
    BYTE *data = NULL;

    if (reply) *reply = NULL;
    if (reply_length) *reply_length = 0;
    if (!bridge_send_all(sock, header, sizeof(header))) return 1;
    if (length && !bridge_send_all(sock, payload, (int)length)) return 1;
    if (!bridge_recv_all(sock, &answer, sizeof(answer))) return 1;
    if (answer.length > SHIM_MAX_REPLY) return 1;
    if (answer.length) {
        data = malloc(answer.length);
        if (!data || !bridge_recv_all(sock, data, (int)answer.length)) {
            free(data);
            return 1;
        }
    }
    if (reply && answer.status == 0) {
        *reply = data;
        if (reply_length) *reply_length = answer.length;
    } else {
        free(data);
    }
    return answer.status;
}

struct camera_mode { UINT32 fourcc, width, height, fps_num, fps_den; };

struct camera {
    UINT32 index;
    UINT16 vendor_id, product_id;
    BYTE interface_number;
    char name[64], serial[64], usb_path[32];
    UINT32 xu_count;
    GUID xu[SHIM_MAX_XU];
    UINT32 mode_count;
    struct camera_mode *modes;
};

static void cameras_free(struct camera *cameras, UINT32 count) {
    UINT32 i;
    if (!cameras) return;
    for (i = 0; i < count; i++) free(cameras[i].modes);
    free(cameras);
}

static int cameras_list(struct camera **out, UINT32 *out_count) {
    SOCKET sock = bridge_connect();
    BYTE *reply = NULL, *cursor, *end;
    UINT32 length = 0, count, i, j;
    struct camera *cameras;
    int status;

    *out = NULL;
    *out_count = 0;
    if (sock == INVALID_SOCKET) return 0;
    status = bridge_call(sock, SHIM_OP_LIST, NULL, 0, &reply, &length);
    closesocket(sock);
    if (status || length < 4) { free(reply); return 0; }
    cursor = reply;
    end = reply + length;
    memcpy(&count, cursor, 4);
    cursor += 4;
    if (count > 16) { free(reply); return 0; }
    cameras = calloc(count ? count : 1, sizeof(*cameras));
    for (i = 0; cameras && i < count; i++) {
        struct camera *camera = &cameras[i];
        UINT32 units, modes;
        if (end - cursor < 172 + 4) goto fail;
        memcpy(&camera->index, cursor, 4);
        memcpy(&camera->vendor_id, cursor + 4, 2);
        memcpy(&camera->product_id, cursor + 6, 2);
        camera->interface_number = cursor[8];
        memcpy(camera->name, cursor + 12, 64); camera->name[63] = 0;
        memcpy(camera->serial, cursor + 76, 64); camera->serial[63] = 0;
        memcpy(camera->usb_path, cursor + 140, 32); camera->usb_path[31] = 0;
        cursor += 172;
        memcpy(&units, cursor, 4); cursor += 4;
        if ((UINT32)(end - cursor) < units * 16 + 4) goto fail;
        for (j = 0; j < units; j++) {
            if (j < SHIM_MAX_XU) memcpy(&camera->xu[j], cursor, 16);
            cursor += 16;
        }
        camera->xu_count = units < SHIM_MAX_XU ? units : SHIM_MAX_XU;
        memcpy(&modes, cursor, 4); cursor += 4;
        if (modes > 1024 || (UINT32)(end - cursor) < modes * 20) goto fail;
        camera->modes = calloc(modes ? modes : 1, sizeof(*camera->modes));
        if (!camera->modes) goto fail;
        memcpy(camera->modes, cursor, modes * 20);
        camera->mode_count = modes;
        cursor += modes * 20;
    }
    free(reply);
    *out = cameras;
    *out_count = count;
    return 1;
fail:
    free(reply);
    cameras_free(cameras, count);
    return 0;
}

static void camera_symbolic_link(const struct camera *camera, WCHAR *buffer, int size) {
    char guid[64], text[260];
    unsigned hash = 2166136261u;
    const char *c;
    for (c = camera->usb_path; *c; c++) hash = (hash ^ (unsigned char)*c) * 16777619u;
    guid_str(&KSCATEGORY_VIDEO_CAMERA_local, guid);
    sprintf(text, "\\\\?\\usb#vid_%04x&pid_%04x&mi_%02x#7&%08x&0&%04x#%s\\global",
            camera->vendor_id, camera->product_id, camera->interface_number,
            hash, camera->interface_number, guid);
    MultiByteToWideChar(CP_UTF8, 0, text, -1, buffer, size);
}

/* ------------------------------------------------------------- source */

#define TOKEN_CAPACITY 64

struct source;

struct stream {
    IMFMediaStream IMFMediaStream_iface;
    LONG refcount;
    struct source *source;
    IMFMediaEventQueue *queue;
    IMFStreamDescriptor *descriptor;
};

struct source {
    IMFMediaSource IMFMediaSource_iface;
    KsControl KsControl_iface;
    KsTopologyInfo KsTopologyInfo_iface;
    AmControl CameraControl_iface;
    AmControl VideoProcAmp_iface;
    LONG refcount;
    CRITICAL_SECTION cs;
    struct camera camera;
    IMFMediaEventQueue *queue;
    IMFPresentationDescriptor *descriptor;
    struct stream *stream;
    SOCKET control;
    SOCKET frames;
    HANDLE thread;
    BOOL shut_down, started, stream_announced;
    IUnknown *tokens[TOKEN_CAPACITY];
    unsigned token_head, token_count;
    LONGLONG start_time;
};

static struct stream *impl_from_IMFMediaStream(IMFMediaStream *iface) {
    return CONTAINING_RECORD(iface, struct stream, IMFMediaStream_iface);
}
static struct source *impl_from_IMFMediaSource(IMFMediaSource *iface) {
    return CONTAINING_RECORD(iface, struct source, IMFMediaSource_iface);
}
static struct source *impl_from_KsControl(KsControl *iface) {
    return CONTAINING_RECORD(iface, struct source, KsControl_iface);
}

static HRESULT WINAPI stream_QueryInterface(IMFMediaStream *iface, REFIID riid, void **out) {
    char text[64];
    if (IsEqualIID(riid, &IID_IMFMediaStream) || IsEqualIID(riid, &IID_IMFMediaEventGenerator) ||
        IsEqualIID(riid, &IID_IUnknown)) {
        *out = iface;
        IMFMediaStream_AddRef(iface);
        return S_OK;
    }
    shim_log("stream QI unsupported %s", guid_str(riid, text));
    *out = NULL;
    return E_NOINTERFACE;
}
static ULONG WINAPI stream_AddRef(IMFMediaStream *iface) {
    return InterlockedIncrement(&impl_from_IMFMediaStream(iface)->refcount);
}
static ULONG WINAPI stream_Release(IMFMediaStream *iface) {
    struct stream *stream = impl_from_IMFMediaStream(iface);
    ULONG refcount = InterlockedDecrement(&stream->refcount);
    if (!refcount) {
        if (stream->queue) IMFMediaEventQueue_Release(stream->queue);
        if (stream->descriptor) IMFStreamDescriptor_Release(stream->descriptor);
        free(stream);
    }
    return refcount;
}
static HRESULT WINAPI stream_GetEvent(IMFMediaStream *iface, DWORD flags, IMFMediaEvent **event) {
    return IMFMediaEventQueue_GetEvent(impl_from_IMFMediaStream(iface)->queue, flags, event);
}
static HRESULT WINAPI stream_BeginGetEvent(IMFMediaStream *iface, IMFAsyncCallback *callback, IUnknown *state) {
    return IMFMediaEventQueue_BeginGetEvent(impl_from_IMFMediaStream(iface)->queue, callback, state);
}
static HRESULT WINAPI stream_EndGetEvent(IMFMediaStream *iface, IMFAsyncResult *result, IMFMediaEvent **event) {
    return IMFMediaEventQueue_EndGetEvent(impl_from_IMFMediaStream(iface)->queue, result, event);
}
static HRESULT WINAPI stream_QueueEvent(IMFMediaStream *iface, MediaEventType type, REFGUID ext,
                                        HRESULT status, const PROPVARIANT *value) {
    return IMFMediaEventQueue_QueueEventParamVar(impl_from_IMFMediaStream(iface)->queue, type, ext, status, value);
}
static HRESULT WINAPI stream_GetMediaSource(IMFMediaStream *iface, IMFMediaSource **out) {
    struct stream *stream = impl_from_IMFMediaStream(iface);
    if (!stream->source || stream->source->shut_down) return MF_E_SHUTDOWN;
    *out = &stream->source->IMFMediaSource_iface;
    IMFMediaSource_AddRef(*out);
    return S_OK;
}
static HRESULT WINAPI stream_GetStreamDescriptor(IMFMediaStream *iface, IMFStreamDescriptor **out) {
    struct stream *stream = impl_from_IMFMediaStream(iface);
    *out = stream->descriptor;
    IMFStreamDescriptor_AddRef(*out);
    return S_OK;
}
static HRESULT WINAPI stream_RequestSample(IMFMediaStream *iface, IUnknown *token) {
    struct stream *stream = impl_from_IMFMediaStream(iface);
    struct source *source = stream->source;
    HRESULT hr = S_OK;
    if (!source || source->shut_down) return MF_E_SHUTDOWN;
    EnterCriticalSection(&source->cs);
    if (!source->started) hr = MF_E_INVALIDREQUEST;
    else if (source->token_count == TOKEN_CAPACITY) hr = MF_E_BUFFERTOOSMALL;
    else {
        unsigned slot = (source->token_head + source->token_count) % TOKEN_CAPACITY;
        source->tokens[slot] = token;
        if (token) IUnknown_AddRef(token);
        source->token_count++;
    }
    LeaveCriticalSection(&source->cs);
    return hr;
}
static const IMFMediaStreamVtbl stream_vtbl = {
    stream_QueryInterface, stream_AddRef, stream_Release,
    stream_GetEvent, stream_BeginGetEvent, stream_EndGetEvent, stream_QueueEvent,
    stream_GetMediaSource, stream_GetStreamDescriptor, stream_RequestSample,
};

static void source_drop_tokens(struct source *source) {
    while (source->token_count) {
        IUnknown *token = source->tokens[source->token_head];
        if (token) IUnknown_Release(token);
        source->token_head = (source->token_head + 1) % TOKEN_CAPACITY;
        source->token_count--;
    }
}

static DWORD WINAPI source_frame_thread(void *arg) {
    struct source *source = arg;
    struct { UINT32 magic, length; UINT64 timestamp; UINT32 sequence; } __attribute__((packed)) header;
    unsigned long delivered = 0, dropped = 0;

    for (;;) {
        IMFMediaBuffer *buffer = NULL;
        IMFSample *sample = NULL;
        IUnknown *token = NULL;
        BYTE *data = NULL;
        BOOL wanted = FALSE;

        if (!bridge_recv_all(source->frames, &header, sizeof(header))) break;
        if (header.magic != SHIM_FRAME_MAGIC || header.length > SHIM_MAX_FRAME) break;
        if (FAILED(MFCreateMemoryBuffer(header.length ? header.length : 1, &buffer))) break;
        if (FAILED(IMFMediaBuffer_Lock(buffer, &data, NULL, NULL)) ||
            !bridge_recv_all(source->frames, data, (int)header.length)) {
            IMFMediaBuffer_Release(buffer);
            break;
        }
        IMFMediaBuffer_Unlock(buffer);
        IMFMediaBuffer_SetCurrentLength(buffer, header.length);

        EnterCriticalSection(&source->cs);
        if (source->started && source->token_count) {
            token = source->tokens[source->token_head];
            source->token_head = (source->token_head + 1) % TOKEN_CAPACITY;
            source->token_count--;
            wanted = TRUE;
        }
        LeaveCriticalSection(&source->cs);

        if (wanted && SUCCEEDED(MFCreateSample(&sample))) {
            IMFSample_AddBuffer(sample, buffer);
            IMFSample_SetSampleTime(sample, MFGetSystemTime() - source->start_time);
            if (token) IMFSample_SetUnknown(sample, &MFSampleExtension_Token, token);
            IMFMediaEventQueue_QueueEventParamUnk(source->stream->queue, MEMediaSample, &GUID_NULL,
                                                  S_OK, (IUnknown *)sample);
            IMFSample_Release(sample);
            if (!(delivered++ % 100))
                shim_log("%s: delivered %lu frames (dropped %lu), last %u bytes",
                         source->camera.name, delivered, dropped, (unsigned)header.length);
        } else {
            dropped++;
        }
        if (token) IUnknown_Release(token);
        IMFMediaBuffer_Release(buffer);
    }
    shim_log("%s: frame thread ends (delivered %lu, dropped %lu)", source->camera.name, delivered, dropped);
    return 0;
}

static HRESULT WINAPI source_QueryInterface(IMFMediaSource *iface, REFIID riid, void **out) {
    struct source *source = impl_from_IMFMediaSource(iface);
    char text[64];
    if (IsEqualIID(riid, &IID_IMFMediaSource) || IsEqualIID(riid, &IID_IMFMediaEventGenerator) ||
        IsEqualIID(riid, &IID_IUnknown)) {
        *out = iface;
    } else if (IsEqualIID(riid, &IID_IKsControl_local)) {
        *out = &source->KsControl_iface;
    } else if (IsEqualIID(riid, &IID_IKsTopologyInfo_local)) {
        *out = &source->KsTopologyInfo_iface;
    } else if (IsEqualIID(riid, &IID_IAMCameraControl_local)) {
        *out = &source->CameraControl_iface;
    } else if (IsEqualIID(riid, &IID_IAMVideoProcAmp_local)) {
        *out = &source->VideoProcAmp_iface;
    } else {
        shim_log("%s: source QI unsupported %s", source->camera.name, guid_str(riid, text));
        *out = NULL;
        return E_NOINTERFACE;
    }
    IMFMediaSource_AddRef(iface);
    return S_OK;
}
static ULONG WINAPI source_AddRef(IMFMediaSource *iface) {
    return InterlockedIncrement(&impl_from_IMFMediaSource(iface)->refcount);
}

static void source_teardown(struct source *source) {
    SOCKET control, frames;
    EnterCriticalSection(&source->cs);
    source->shut_down = TRUE;
    source->started = FALSE;
    source_drop_tokens(source);
    control = source->control;
    frames = source->frames;
    source->control = source->frames = INVALID_SOCKET;
    LeaveCriticalSection(&source->cs);
    if (control != INVALID_SOCKET) {
        bridge_call(control, SHIM_OP_STOP, NULL, 0, NULL, NULL);
        closesocket(control);
    }
    if (frames != INVALID_SOCKET) {
        shutdown(frames, SD_BOTH);
        closesocket(frames);
    }
    if (source->thread) {
        WaitForSingleObject(source->thread, 5000);
        CloseHandle(source->thread);
        source->thread = NULL;
    }
}

static ULONG WINAPI source_Release(IMFMediaSource *iface) {
    struct source *source = impl_from_IMFMediaSource(iface);
    ULONG refcount = InterlockedDecrement(&source->refcount);
    if (!refcount) {
        shim_log("%s: source destroyed", source->camera.name);
        source_teardown(source);
        if (source->stream) {
            source->stream->source = NULL;
            IMFMediaStream_Release(&source->stream->IMFMediaStream_iface);
        }
        if (source->queue) IMFMediaEventQueue_Release(source->queue);
        if (source->descriptor) IMFPresentationDescriptor_Release(source->descriptor);
        DeleteCriticalSection(&source->cs);
        free(source->camera.modes);
        free(source);
    }
    return refcount;
}
static HRESULT WINAPI source_GetEvent(IMFMediaSource *iface, DWORD flags, IMFMediaEvent **event) {
    return IMFMediaEventQueue_GetEvent(impl_from_IMFMediaSource(iface)->queue, flags, event);
}
static HRESULT WINAPI source_BeginGetEvent(IMFMediaSource *iface, IMFAsyncCallback *callback, IUnknown *state) {
    return IMFMediaEventQueue_BeginGetEvent(impl_from_IMFMediaSource(iface)->queue, callback, state);
}
static HRESULT WINAPI source_EndGetEvent(IMFMediaSource *iface, IMFAsyncResult *result, IMFMediaEvent **event) {
    return IMFMediaEventQueue_EndGetEvent(impl_from_IMFMediaSource(iface)->queue, result, event);
}
static HRESULT WINAPI source_QueueEvent(IMFMediaSource *iface, MediaEventType type, REFGUID ext,
                                        HRESULT status, const PROPVARIANT *value) {
    return IMFMediaEventQueue_QueueEventParamVar(impl_from_IMFMediaSource(iface)->queue, type, ext, status, value);
}
static HRESULT WINAPI source_GetCharacteristics(IMFMediaSource *iface, DWORD *characteristics) {
    if (impl_from_IMFMediaSource(iface)->shut_down) return MF_E_SHUTDOWN;
    *characteristics = MFMEDIASOURCE_IS_LIVE;
    return S_OK;
}
static HRESULT WINAPI source_CreatePresentationDescriptor(IMFMediaSource *iface, IMFPresentationDescriptor **out) {
    struct source *source = impl_from_IMFMediaSource(iface);
    if (source->shut_down) return MF_E_SHUTDOWN;
    return IMFPresentationDescriptor_Clone(source->descriptor, out);
}

static HRESULT source_selected_mode(IMFPresentationDescriptor *descriptor, struct camera_mode *mode) {
    IMFStreamDescriptor *stream_descriptor = NULL;
    IMFMediaTypeHandler *handler = NULL;
    IMFMediaType *type = NULL;
    BOOL selected;
    GUID subtype;
    UINT64 size = 0, rate = 0;
    HRESULT hr;

    hr = IMFPresentationDescriptor_GetStreamDescriptorByIndex(descriptor, 0, &selected, &stream_descriptor);
    if (FAILED(hr)) return hr;
    hr = IMFStreamDescriptor_GetMediaTypeHandler(stream_descriptor, &handler);
    if (SUCCEEDED(hr)) hr = IMFMediaTypeHandler_GetCurrentMediaType(handler, &type);
    if (SUCCEEDED(hr)) hr = IMFMediaType_GetGUID(type, &MF_MT_SUBTYPE, &subtype);
    if (SUCCEEDED(hr)) hr = IMFMediaType_GetUINT64(type, &MF_MT_FRAME_SIZE, &size);
    if (SUCCEEDED(hr)) {
        IMFMediaType_GetUINT64(type, &MF_MT_FRAME_RATE, &rate);
        mode->fourcc = subtype.Data1 == SHIM_FOURCC('Y', 'U', 'Y', '2') ? SHIM_FOURCC('Y', 'U', 'Y', 'V') : subtype.Data1;
        mode->width = (UINT32)(size >> 32);
        mode->height = (UINT32)size;
        mode->fps_num = rate ? (UINT32)(rate >> 32) : 30;
        mode->fps_den = rate ? (UINT32)rate : 1;
        if (!mode->fps_den) mode->fps_den = 1;
    }
    if (type) IMFMediaType_Release(type);
    if (handler) IMFMediaTypeHandler_Release(handler);
    IMFStreamDescriptor_Release(stream_descriptor);
    return hr;
}

static HRESULT WINAPI source_Start(IMFMediaSource *iface, IMFPresentationDescriptor *descriptor,
                                   const GUID *time_format, const PROPVARIANT *position) {
    struct source *source = impl_from_IMFMediaSource(iface);
    struct camera_mode mode;
    PROPVARIANT empty;
    BYTE *reply = NULL;
    UINT32 reply_length = 0, index;
    BOOL announce;
    HRESULT hr;
    int status;

    (void)time_format; (void)position;
    if (source->shut_down) return MF_E_SHUTDOWN;
    hr = source_selected_mode(descriptor ? descriptor : source->descriptor, &mode);
    if (FAILED(hr)) return hr;

    EnterCriticalSection(&source->cs);
    if (!source->started) {
        status = bridge_call(source->control, SHIM_OP_SET_FORMAT, &mode, sizeof(mode), &reply, &reply_length);
        shim_log("%s: set format %.4s %ux%u @%u/%u -> %d", source->camera.name, (char *)&mode.fourcc,
                 mode.width, mode.height, mode.fps_num, mode.fps_den, status);
        free(reply);
        if (!status && source->frames == INVALID_SOCKET) {
            source->frames = bridge_connect();
            index = source->camera.index;
            if (source->frames == INVALID_SOCKET ||
                bridge_call(source->frames, SHIM_OP_ATTACH, &index, sizeof(index), NULL, NULL)) {
                status = 1;
            } else {
                source->thread = CreateThread(NULL, 0, source_frame_thread, source, 0, NULL);
            }
        }
        if (!status) status = bridge_call(source->control, SHIM_OP_START, NULL, 0, NULL, NULL);
        shim_log("%s: start -> %d", source->camera.name, status);
        if (status) {
            LeaveCriticalSection(&source->cs);
            return status == -16 ? MF_E_HW_MFT_FAILED_START_STREAMING : E_FAIL;
        }
        source->start_time = MFGetSystemTime();
        source->started = TRUE;
    }
    announce = !source->stream_announced;
    source->stream_announced = TRUE;
    LeaveCriticalSection(&source->cs);

    PropVariantInit(&empty);
    empty.vt = VT_I8;
    empty.hVal.QuadPart = 0;
    IMFMediaEventQueue_QueueEventParamUnk(source->queue, announce ? MENewStream : MEUpdatedStream, &GUID_NULL,
                                          S_OK, (IUnknown *)&source->stream->IMFMediaStream_iface);
    IMFMediaEventQueue_QueueEventParamVar(source->queue, MESourceStarted, &GUID_NULL, S_OK, &empty);
    IMFMediaEventQueue_QueueEventParamVar(source->stream->queue, MEStreamStarted, &GUID_NULL, S_OK, &empty);
    return S_OK;
}

static HRESULT WINAPI source_Stop(IMFMediaSource *iface) {
    struct source *source = impl_from_IMFMediaSource(iface);
    int status = 0;
    if (source->shut_down) return MF_E_SHUTDOWN;
    EnterCriticalSection(&source->cs);
    if (source->started) {
        status = bridge_call(source->control, SHIM_OP_STOP, NULL, 0, NULL, NULL);
        source->started = FALSE;
        source_drop_tokens(source);
    }
    LeaveCriticalSection(&source->cs);
    shim_log("%s: stop -> %d", source->camera.name, status);
    IMFMediaEventQueue_QueueEventParamVar(source->queue, MESourceStopped, &GUID_NULL, S_OK, NULL);
    IMFMediaEventQueue_QueueEventParamVar(source->stream->queue, MEStreamStopped, &GUID_NULL, S_OK, NULL);
    return S_OK;
}
static HRESULT WINAPI source_Pause(IMFMediaSource *iface) {
    (void)iface;
    return MF_E_INVALID_STATE_TRANSITION;
}
static HRESULT WINAPI source_Shutdown(IMFMediaSource *iface) {
    struct source *source = impl_from_IMFMediaSource(iface);
    if (source->shut_down) return MF_E_SHUTDOWN;
    shim_log("%s: shutdown", source->camera.name);
    source_teardown(source);
    IMFMediaEventQueue_Shutdown(source->queue);
    IMFMediaEventQueue_Shutdown(source->stream->queue);
    return S_OK;
}
static const IMFMediaSourceVtbl source_vtbl = {
    source_QueryInterface, source_AddRef, source_Release,
    source_GetEvent, source_BeginGetEvent, source_EndGetEvent, source_QueueEvent,
    source_GetCharacteristics, source_CreatePresentationDescriptor,
    source_Start, source_Stop, source_Pause, source_Shutdown,
};

/* ---------------------------------------------------------- IKsControl */

static HRESULT WINAPI ks_QueryInterface(KsControl *iface, REFIID riid, void **out) {
    return IMFMediaSource_QueryInterface(&impl_from_KsControl(iface)->IMFMediaSource_iface, riid, out);
}
static ULONG WINAPI ks_AddRef(KsControl *iface) {
    return IMFMediaSource_AddRef(&impl_from_KsControl(iface)->IMFMediaSource_iface);
}
static ULONG WINAPI ks_Release(KsControl *iface) {
    return IMFMediaSource_Release(&impl_from_KsControl(iface)->IMFMediaSource_iface);
}

static int source_xu(struct source *source, const GUID *set, BYTE selector, BYTE query,
                     const BYTE *data, UINT16 size, BYTE **reply, UINT32 *reply_length) {
    BYTE *request = malloc(20 + size);
    int status;
    if (!request) return 1;
    memcpy(request, set, 16);
    request[16] = selector;
    request[17] = query;
    memcpy(request + 18, &size, 2);
    if (size) memcpy(request + 20, data, size);
    EnterCriticalSection(&source->cs);
    status = source->control == INVALID_SOCKET ? 1
        : bridge_call(source->control, SHIM_OP_XU, request, 20u + size, reply, reply_length);
    LeaveCriticalSection(&source->cs);
    free(request);
    return status;
}

static HRESULT WINAPI ks_KsProperty(KsControl *iface, void *property, ULONG property_length,
                                    void *data, ULONG data_length, ULONG *returned) {
    struct source *source = impl_from_KsControl(iface);
    struct { GUID set; ULONG id; ULONG flags; ULONG node; ULONG reserved; } request;
    char guid[64], hex[2 * 64 + 1];
    BYTE *reply = NULL;
    UINT32 reply_length = 0, i;
    BOOL is_xu = FALSE;
    int status;

    if (returned) *returned = 0;
    if (!property || property_length < 24) return E_INVALIDARG;
    memset(&request, 0, sizeof(request));
    memcpy(&request, property, property_length < sizeof(request) ? property_length : sizeof(request));
    for (i = 0; i < source->camera.xu_count; i++)
        if (IsEqualGUID(&request.set, &source->camera.xu[i])) is_xu = TRUE;
    if (!is_xu) {
        shim_log("%s: KsProperty unsupported set %s id %lu flags %#lx node %lu len %lu",
                 source->camera.name, guid_str(&request.set, guid), (unsigned long)request.id,
                 (unsigned long)request.flags, (unsigned long)request.node, (unsigned long)data_length);
        return HRESULT_FROM_WIN32(ERROR_SET_NOT_FOUND);
    }
    if (data_length > 0xffff) return E_INVALIDARG;

    if (request.flags & KSPROPERTY_TYPE_SET) {
        status = source_xu(source, &request.set, (BYTE)request.id, SHIM_UVC_SET_CUR, data,
                           (UINT16)data_length, &reply, &reply_length);
        hex_str(data, data_length, hex, 64);
        shim_log("%s: XU set sel %lu node %lu len %lu data %s -> %d", source->camera.name,
                 (unsigned long)request.id, (unsigned long)request.node, (unsigned long)data_length, hex, status);
        free(reply);
        return status ? HRESULT_FROM_WIN32(ERROR_GEN_FAILURE) : S_OK;
    }
    if (!(request.flags & KSPROPERTY_TYPE_GET)) {
        shim_log("%s: XU sel %lu unsupported flags %#lx", source->camera.name,
                 (unsigned long)request.id, (unsigned long)request.flags);
        return HRESULT_FROM_WIN32(ERROR_NOT_SUPPORTED);
    }
    if (!data || !data_length) {
        BYTE length_bytes[2] = {0, 0};
        status = source_xu(source, &request.set, (BYTE)request.id, SHIM_UVC_GET_LEN, length_bytes, 2,
                           &reply, &reply_length);
        if (!status && reply_length == 2 && returned) *returned = reply[0] | (reply[1] << 8);
        shim_log("%s: XU get-len sel %lu -> %d (%lu)", source->camera.name, (unsigned long)request.id,
                 status, returned ? (unsigned long)*returned : 0ul);
        free(reply);
        return status ? HRESULT_FROM_WIN32(ERROR_GEN_FAILURE) : HRESULT_FROM_WIN32(ERROR_MORE_DATA);
    }
    status = source_xu(source, &request.set, (BYTE)request.id, SHIM_UVC_GET_CUR, data,
                       (UINT16)data_length, &reply, &reply_length);
    if (!status && reply) {
        memcpy(data, reply, reply_length < data_length ? reply_length : data_length);
        if (returned) *returned = reply_length < data_length ? reply_length : data_length;
    }
    hex_str(reply ? reply : (const BYTE *)"", reply ? reply_length : 0, hex, 64);
    shim_log("%s: XU get sel %lu node %lu len %lu -> %d data %s", source->camera.name,
             (unsigned long)request.id, (unsigned long)request.node, (unsigned long)data_length, status, hex);
    free(reply);
    return status ? HRESULT_FROM_WIN32(ERROR_GEN_FAILURE) : S_OK;
}
static HRESULT WINAPI ks_KsMethod(KsControl *iface, void *method, ULONG method_length,
                                  void *data, ULONG data_length, ULONG *returned) {
    (void)iface; (void)method; (void)method_length; (void)data; (void)data_length;
    if (returned) *returned = 0;
    shim_log("KsMethod (unsupported)");
    return HRESULT_FROM_WIN32(ERROR_NOT_SUPPORTED);
}
static HRESULT WINAPI ks_KsEvent(KsControl *iface, void *event, ULONG event_length,
                                 void *data, ULONG data_length, ULONG *returned) {
    (void)iface; (void)event; (void)event_length; (void)data; (void)data_length;
    if (returned) *returned = 0;
    shim_log("KsEvent (unsupported)");
    return HRESULT_FROM_WIN32(ERROR_NOT_SUPPORTED);
}
static const KsControlVtbl ks_vtbl = {
    ks_QueryInterface, ks_AddRef, ks_Release, ks_KsProperty, ks_KsMethod, ks_KsEvent,
};

/* ------------------------------------------------------ IKsTopologyInfo */

/* One topology node per UVC extension unit; node N is extension unit N. */
static struct source *impl_from_KsTopologyInfo(KsTopologyInfo *iface) {
    return CONTAINING_RECORD(iface, struct source, KsTopologyInfo_iface);
}
static HRESULT WINAPI topo_QueryInterface(KsTopologyInfo *iface, REFIID riid, void **out) {
    return IMFMediaSource_QueryInterface(&impl_from_KsTopologyInfo(iface)->IMFMediaSource_iface, riid, out);
}
static ULONG WINAPI topo_AddRef(KsTopologyInfo *iface) {
    return IMFMediaSource_AddRef(&impl_from_KsTopologyInfo(iface)->IMFMediaSource_iface);
}
static ULONG WINAPI topo_Release(KsTopologyInfo *iface) {
    return IMFMediaSource_Release(&impl_from_KsTopologyInfo(iface)->IMFMediaSource_iface);
}
static HRESULT WINAPI topo_get_NumCategories(KsTopologyInfo *iface, DWORD *count) {
    (void)iface;
    shim_log("topology: get_NumCategories");
    *count = 0;
    return S_OK;
}
static HRESULT WINAPI topo_get_Category(KsTopologyInfo *iface, DWORD index, GUID *category) {
    (void)iface; (void)index; (void)category;
    return E_INVALIDARG;
}
static HRESULT WINAPI topo_get_NumConnections(KsTopologyInfo *iface, DWORD *count) {
    (void)iface;
    shim_log("topology: get_NumConnections");
    *count = 0;
    return S_OK;
}
static HRESULT WINAPI topo_get_ConnectionInfo(KsTopologyInfo *iface, DWORD index, void *info) {
    (void)iface; (void)index; (void)info;
    return E_INVALIDARG;
}
static HRESULT WINAPI topo_get_NodeName(KsTopologyInfo *iface, DWORD node, WCHAR *name, DWORD size, DWORD *needed) {
    static const WCHAR label[] = L"Extension Unit";
    (void)iface;
    shim_log("topology: get_NodeName %lu", (unsigned long)node);
    if (needed) *needed = sizeof(label);
    if (!name || size < sizeof(label)) return HRESULT_FROM_WIN32(ERROR_MORE_DATA);
    memcpy(name, label, sizeof(label));
    return S_OK;
}
static HRESULT WINAPI topo_get_NumNodes(KsTopologyInfo *iface, DWORD *count) {
    struct source *source = impl_from_KsTopologyInfo(iface);
    *count = source->camera.xu_count;
    shim_log("%s: topology get_NumNodes -> %lu", source->camera.name, (unsigned long)*count);
    return S_OK;
}
static HRESULT WINAPI topo_get_NodeType(KsTopologyInfo *iface, DWORD node, GUID *type) {
    struct source *source = impl_from_KsTopologyInfo(iface);
    if (node >= source->camera.xu_count) return E_INVALIDARG;
    *type = KSNODETYPE_DEV_SPECIFIC_local;
    return S_OK;
}
static HRESULT WINAPI topo_CreateNodeInstance(KsTopologyInfo *iface, DWORD node, REFIID riid, void **out) {
    struct source *source = impl_from_KsTopologyInfo(iface);
    char text[64];
    shim_log("%s: topology CreateNodeInstance node %lu %s", source->camera.name, (unsigned long)node,
             guid_str(riid, text));
    if (node >= source->camera.xu_count) return E_INVALIDARG;
    return IMFMediaSource_QueryInterface(&source->IMFMediaSource_iface, riid, out);
}
static const KsTopologyInfoVtbl topo_vtbl = {
    topo_QueryInterface, topo_AddRef, topo_Release,
    topo_get_NumCategories, topo_get_Category, topo_get_NumConnections, topo_get_ConnectionInfo,
    topo_get_NodeName, topo_get_NumNodes, topo_get_NodeType, topo_CreateNodeInstance,
};

/* ------------------------------------- IAMCameraControl/IAMVideoProcAmp */

/* Offered so the SDK can open the camera. No standard control is mapped yet:
 * every property reports "not supported", and each request is logged. */
#define E_PROP_ID_UNSUPPORTED_local HRESULT_FROM_WIN32(ERROR_NOT_FOUND)

static struct source *source_from_am(AmControl *iface, const char **kind) {
    struct source *source = CONTAINING_RECORD(iface, struct source, CameraControl_iface);
    if (iface == &source->CameraControl_iface) {
        *kind = "CameraControl";
        return source;
    }
    *kind = "VideoProcAmp";
    return CONTAINING_RECORD(iface, struct source, VideoProcAmp_iface);
}
static HRESULT WINAPI am_QueryInterface(AmControl *iface, REFIID riid, void **out) {
    const char *kind;
    return IMFMediaSource_QueryInterface(&source_from_am(iface, &kind)->IMFMediaSource_iface, riid, out);
}
static ULONG WINAPI am_AddRef(AmControl *iface) {
    const char *kind;
    return IMFMediaSource_AddRef(&source_from_am(iface, &kind)->IMFMediaSource_iface);
}
static ULONG WINAPI am_Release(AmControl *iface) {
    const char *kind;
    return IMFMediaSource_Release(&source_from_am(iface, &kind)->IMFMediaSource_iface);
}
static HRESULT WINAPI am_GetRange(AmControl *iface, long property, long *minimum, long *maximum,
                                  long *step, long *fallback, long *caps) {
    const char *kind;
    struct source *source = source_from_am(iface, &kind);
    (void)minimum; (void)maximum; (void)step; (void)fallback; (void)caps;
    shim_log("%s: %s GetRange property %ld (unsupported)", source->camera.name, kind, property);
    return E_PROP_ID_UNSUPPORTED_local;
}
static HRESULT WINAPI am_Set(AmControl *iface, long property, long value, long flags) {
    const char *kind;
    struct source *source = source_from_am(iface, &kind);
    shim_log("%s: %s Set property %ld value %ld flags %#lx (unsupported)", source->camera.name, kind,
             property, value, (unsigned long)flags);
    return E_PROP_ID_UNSUPPORTED_local;
}
static HRESULT WINAPI am_Get(AmControl *iface, long property, long *value, long *flags) {
    const char *kind;
    struct source *source = source_from_am(iface, &kind);
    (void)value; (void)flags;
    shim_log("%s: %s Get property %ld (unsupported)", source->camera.name, kind, property);
    return E_PROP_ID_UNSUPPORTED_local;
}
static const AmControlVtbl am_vtbl = {
    am_QueryInterface, am_AddRef, am_Release, am_GetRange, am_Set, am_Get,
};

/* ------------------------------------------------------ source creation */

static const GUID frame_rate_range_min = /* MF_MT_FRAME_RATE_RANGE_MIN */
    {0xd2e7558c, 0xdc1f, 0x403f, {0x9a, 0x72, 0xd2, 0x8b, 0xb1, 0xeb, 0x3b, 0x5e}};
static const GUID frame_rate_range_max = /* MF_MT_FRAME_RATE_RANGE_MAX */
    {0xe3371d41, 0xb4cf, 0x4a05, {0xbd, 0x4e, 0x20, 0xb8, 0x8b, 0xb2, 0xc4, 0xd6}};

static HRESULT media_type_from_mode(const struct camera_mode *mode, IMFMediaType **out) {
    GUID subtype = MFVideoFormat_Base;
    IMFMediaType *type;
    UINT32 fourcc = mode->fourcc, bytes_per_pixel = 0;
    HRESULT hr = MFCreateMediaType(&type);
    if (FAILED(hr)) return hr;
    if (fourcc == SHIM_FOURCC('Y', 'U', 'Y', 'V')) fourcc = SHIM_FOURCC('Y', 'U', 'Y', '2');
    if (fourcc == SHIM_FOURCC('Y', 'U', 'Y', '2') || fourcc == SHIM_FOURCC('Y', '1', '6', ' ')) bytes_per_pixel = 2;
    subtype.Data1 = fourcc;
    IMFMediaType_SetGUID(type, &MF_MT_MAJOR_TYPE, &MFMediaType_Video);
    IMFMediaType_SetGUID(type, &MF_MT_SUBTYPE, &subtype);
    IMFMediaType_SetUINT64(type, &MF_MT_FRAME_SIZE, ((UINT64)mode->width << 32) | mode->height);
    IMFMediaType_SetUINT64(type, &MF_MT_FRAME_RATE, ((UINT64)mode->fps_num << 32) | mode->fps_den);
    /* Capture drivers on Windows always report the rate range; the SDK reads it. */
    IMFMediaType_SetUINT64(type, &frame_rate_range_min, ((UINT64)mode->fps_num << 32) | mode->fps_den);
    IMFMediaType_SetUINT64(type, &frame_rate_range_max, ((UINT64)mode->fps_num << 32) | mode->fps_den);
    IMFMediaType_SetUINT64(type, &MF_MT_PIXEL_ASPECT_RATIO, ((UINT64)1 << 32) | 1);
    IMFMediaType_SetUINT32(type, &MF_MT_INTERLACE_MODE, MFVideoInterlace_Progressive);
    IMFMediaType_SetUINT32(type, &MF_MT_ALL_SAMPLES_INDEPENDENT, 1);
    if (bytes_per_pixel) {
        IMFMediaType_SetUINT32(type, &MF_MT_FIXED_SIZE_SAMPLES, 1);
        IMFMediaType_SetUINT32(type, &MF_MT_DEFAULT_STRIDE, mode->width * bytes_per_pixel);
        IMFMediaType_SetUINT32(type, &MF_MT_SAMPLE_SIZE, mode->width * mode->height * bytes_per_pixel);
    }
    *out = type;
    return S_OK;
}

static HRESULT source_create(const struct camera *camera, IMFMediaSource **out) {
    struct source *source;
    struct stream *stream;
    IMFMediaType **types = NULL;
    IMFMediaTypeHandler *handler = NULL;
    IMFStreamDescriptor *stream_descriptor = NULL;
    UINT32 i, created = 0, index;
    HRESULT hr = E_OUTOFMEMORY;

    *out = NULL;
    if (!camera->mode_count) return MF_E_INVALIDMEDIATYPE;
    source = calloc(1, sizeof(*source));
    stream = calloc(1, sizeof(*stream));
    types = calloc(camera->mode_count, sizeof(*types));
    if (!source || !stream || !types) goto fail_early;

    source->IMFMediaSource_iface.lpVtbl = &source_vtbl;
    source->KsControl_iface.lpVtbl = &ks_vtbl;
    source->KsTopologyInfo_iface.lpVtbl = &topo_vtbl;
    source->CameraControl_iface.lpVtbl = &am_vtbl;
    source->VideoProcAmp_iface.lpVtbl = &am_vtbl;
    source->refcount = 1;
    source->control = source->frames = INVALID_SOCKET;
    InitializeCriticalSection(&source->cs);
    source->camera = *camera;
    source->camera.modes = malloc(camera->mode_count * sizeof(*camera->modes));
    if (!source->camera.modes) { DeleteCriticalSection(&source->cs); goto fail_early; }
    memcpy(source->camera.modes, camera->modes, camera->mode_count * sizeof(*camera->modes));
    stream->IMFMediaStream_iface.lpVtbl = &stream_vtbl;
    stream->refcount = 1;
    stream->source = source;
    source->stream = stream;

    for (i = 0; i < camera->mode_count; i++) {
        hr = media_type_from_mode(&camera->modes[i], &types[i]);
        if (FAILED(hr)) goto fail;
        created++;
    }
    hr = MFCreateStreamDescriptor(0, camera->mode_count, types, &stream_descriptor);
    if (FAILED(hr)) goto fail;
    hr = IMFStreamDescriptor_GetMediaTypeHandler(stream_descriptor, &handler);
    if (FAILED(hr)) goto fail;
    IMFMediaTypeHandler_SetCurrentMediaType(handler, types[0]);
    IMFMediaTypeHandler_Release(handler);
    stream->descriptor = stream_descriptor;
    IMFStreamDescriptor_AddRef(stream_descriptor);
    hr = MFCreatePresentationDescriptor(1, &stream_descriptor, &source->descriptor);
    if (FAILED(hr)) goto fail;
    IMFPresentationDescriptor_SelectStream(source->descriptor, 0);
    hr = MFCreateEventQueue(&source->queue);
    if (SUCCEEDED(hr)) hr = MFCreateEventQueue(&stream->queue);
    if (FAILED(hr)) goto fail;

    source->control = bridge_connect();
    index = camera->index;
    if (source->control == INVALID_SOCKET ||
        bridge_call(source->control, SHIM_OP_OPEN, &index, sizeof(index), NULL, NULL)) {
        hr = MF_E_VIDEO_RECORDING_DEVICE_INVALIDATED;
        goto fail;
    }
    for (i = 0; i < created; i++) IMFMediaType_Release(types[i]);
    free(types);
    IMFStreamDescriptor_Release(stream_descriptor);
    shim_log("%s: source created (%u modes, %u extension units)", camera->name,
             (unsigned)camera->mode_count, (unsigned)camera->xu_count);
    *out = &source->IMFMediaSource_iface;
    return S_OK;

fail:
    for (i = 0; i < created; i++) IMFMediaType_Release(types[i]);
    free(types);
    if (stream_descriptor) IMFStreamDescriptor_Release(stream_descriptor);
    shim_log("%s: source creation failed %#lx", camera->name, (unsigned long)hr);
    IMFMediaSource_Release(&source->IMFMediaSource_iface);
    return hr;
fail_early:
    free(source);
    free(stream);
    free(types);
    return hr;
}

static HRESULT source_create_for_link(const WCHAR *link, IMFMediaSource **out) {
    struct camera *cameras;
    UINT32 count, i;
    HRESULT hr = MF_E_NOT_FOUND;
    WCHAR candidate[260];

    *out = NULL;
    if (!cameras_list(&cameras, &count)) return MF_E_NOT_FOUND;
    for (i = 0; i < count; i++) {
        camera_symbolic_link(&cameras[i], candidate, 260);
        if (!lstrcmpiW(candidate, link)) {
            hr = source_create(&cameras[i], out);
            break;
        }
    }
    cameras_free(cameras, count);
    return hr;
}

/* ---------------------------------------------------------- IMFActivate */

struct activate {
    IMFActivate IMFActivate_iface;
    LONG refcount;
    IMFAttributes *attributes;
    IMFMediaSource *source;
    WCHAR link[260];
};

static struct activate *impl_from_IMFActivate(IMFActivate *iface) {
    return CONTAINING_RECORD(iface, struct activate, IMFActivate_iface);
}
static HRESULT WINAPI activate_QueryInterface(IMFActivate *iface, REFIID riid, void **out) {
    if (IsEqualIID(riid, &IID_IMFActivate) || IsEqualIID(riid, &IID_IMFAttributes) ||
        IsEqualIID(riid, &IID_IUnknown)) {
        *out = iface;
        IMFActivate_AddRef(iface);
        return S_OK;
    }
    *out = NULL;
    return E_NOINTERFACE;
}
static ULONG WINAPI activate_AddRef(IMFActivate *iface) {
    return InterlockedIncrement(&impl_from_IMFActivate(iface)->refcount);
}
static ULONG WINAPI activate_Release(IMFActivate *iface) {
    struct activate *activate = impl_from_IMFActivate(iface);
    ULONG refcount = InterlockedDecrement(&activate->refcount);
    if (!refcount) {
        if (activate->source) IMFMediaSource_Release(activate->source);
        IMFAttributes_Release(activate->attributes);
        free(activate);
    }
    return refcount;
}

#define ATTR(iface) (impl_from_IMFActivate(iface)->attributes)
static HRESULT WINAPI activate_GetItem(IMFActivate *i, REFGUID k, PROPVARIANT *v) { return IMFAttributes_GetItem(ATTR(i), k, v); }
static HRESULT WINAPI activate_GetItemType(IMFActivate *i, REFGUID k, MF_ATTRIBUTE_TYPE *t) { return IMFAttributes_GetItemType(ATTR(i), k, t); }
static HRESULT WINAPI activate_CompareItem(IMFActivate *i, REFGUID k, REFPROPVARIANT v, BOOL *r) { return IMFAttributes_CompareItem(ATTR(i), k, v, r); }
static HRESULT WINAPI activate_Compare(IMFActivate *i, IMFAttributes *o, MF_ATTRIBUTES_MATCH_TYPE t, BOOL *r) { return IMFAttributes_Compare(ATTR(i), o, t, r); }
static HRESULT WINAPI activate_GetUINT32(IMFActivate *i, REFGUID k, UINT32 *v) { return IMFAttributes_GetUINT32(ATTR(i), k, v); }
static HRESULT WINAPI activate_GetUINT64(IMFActivate *i, REFGUID k, UINT64 *v) { return IMFAttributes_GetUINT64(ATTR(i), k, v); }
static HRESULT WINAPI activate_GetDouble(IMFActivate *i, REFGUID k, double *v) { return IMFAttributes_GetDouble(ATTR(i), k, v); }
static HRESULT WINAPI activate_GetGUID(IMFActivate *i, REFGUID k, GUID *v) { return IMFAttributes_GetGUID(ATTR(i), k, v); }
static HRESULT WINAPI activate_GetStringLength(IMFActivate *i, REFGUID k, UINT32 *l) { return IMFAttributes_GetStringLength(ATTR(i), k, l); }
static HRESULT WINAPI activate_GetString(IMFActivate *i, REFGUID k, WCHAR *v, UINT32 s, UINT32 *l) { return IMFAttributes_GetString(ATTR(i), k, v, s, l); }
static HRESULT WINAPI activate_GetAllocatedString(IMFActivate *i, REFGUID k, WCHAR **v, UINT32 *l) { return IMFAttributes_GetAllocatedString(ATTR(i), k, v, l); }
static HRESULT WINAPI activate_GetBlobSize(IMFActivate *i, REFGUID k, UINT32 *s) { return IMFAttributes_GetBlobSize(ATTR(i), k, s); }
static HRESULT WINAPI activate_GetBlob(IMFActivate *i, REFGUID k, UINT8 *b, UINT32 s, UINT32 *l) { return IMFAttributes_GetBlob(ATTR(i), k, b, s, l); }
static HRESULT WINAPI activate_GetAllocatedBlob(IMFActivate *i, REFGUID k, UINT8 **b, UINT32 *s) { return IMFAttributes_GetAllocatedBlob(ATTR(i), k, b, s); }
static HRESULT WINAPI activate_GetUnknown(IMFActivate *i, REFGUID k, REFIID r, void **o) { return IMFAttributes_GetUnknown(ATTR(i), k, r, o); }
static HRESULT WINAPI activate_SetItem(IMFActivate *i, REFGUID k, REFPROPVARIANT v) { return IMFAttributes_SetItem(ATTR(i), k, v); }
static HRESULT WINAPI activate_DeleteItem(IMFActivate *i, REFGUID k) { return IMFAttributes_DeleteItem(ATTR(i), k); }
static HRESULT WINAPI activate_DeleteAllItems(IMFActivate *i) { return IMFAttributes_DeleteAllItems(ATTR(i)); }
static HRESULT WINAPI activate_SetUINT32(IMFActivate *i, REFGUID k, UINT32 v) { return IMFAttributes_SetUINT32(ATTR(i), k, v); }
static HRESULT WINAPI activate_SetUINT64(IMFActivate *i, REFGUID k, UINT64 v) { return IMFAttributes_SetUINT64(ATTR(i), k, v); }
static HRESULT WINAPI activate_SetDouble(IMFActivate *i, REFGUID k, double v) { return IMFAttributes_SetDouble(ATTR(i), k, v); }
static HRESULT WINAPI activate_SetGUID(IMFActivate *i, REFGUID k, REFGUID v) { return IMFAttributes_SetGUID(ATTR(i), k, v); }
static HRESULT WINAPI activate_SetString(IMFActivate *i, REFGUID k, const WCHAR *v) { return IMFAttributes_SetString(ATTR(i), k, v); }
static HRESULT WINAPI activate_SetBlob(IMFActivate *i, REFGUID k, const UINT8 *b, UINT32 s) { return IMFAttributes_SetBlob(ATTR(i), k, b, s); }
static HRESULT WINAPI activate_SetUnknown(IMFActivate *i, REFGUID k, IUnknown *u) { return IMFAttributes_SetUnknown(ATTR(i), k, u); }
static HRESULT WINAPI activate_LockStore(IMFActivate *i) { return IMFAttributes_LockStore(ATTR(i)); }
static HRESULT WINAPI activate_UnlockStore(IMFActivate *i) { return IMFAttributes_UnlockStore(ATTR(i)); }
static HRESULT WINAPI activate_GetCount(IMFActivate *i, UINT32 *c) { return IMFAttributes_GetCount(ATTR(i), c); }
static HRESULT WINAPI activate_GetItemByIndex(IMFActivate *i, UINT32 n, GUID *k, PROPVARIANT *v) { return IMFAttributes_GetItemByIndex(ATTR(i), n, k, v); }
static HRESULT WINAPI activate_CopyAllItems(IMFActivate *i, IMFAttributes *d) { return IMFAttributes_CopyAllItems(ATTR(i), d); }

static HRESULT WINAPI activate_ActivateObject(IMFActivate *iface, REFIID riid, void **out) {
    struct activate *activate = impl_from_IMFActivate(iface);
    HRESULT hr;
    if (!activate->source) {
        hr = source_create_for_link(activate->link, &activate->source);
        if (FAILED(hr)) return hr;
    }
    return IMFMediaSource_QueryInterface(activate->source, riid, out);
}
static HRESULT WINAPI activate_ShutdownObject(IMFActivate *iface) {
    struct activate *activate = impl_from_IMFActivate(iface);
    if (activate->source) {
        IMFMediaSource_Shutdown(activate->source);
        IMFMediaSource_Release(activate->source);
        activate->source = NULL;
    }
    return S_OK;
}
static HRESULT WINAPI activate_DetachObject(IMFActivate *iface) {
    struct activate *activate = impl_from_IMFActivate(iface);
    if (activate->source) {
        IMFMediaSource_Release(activate->source);
        activate->source = NULL;
    }
    return S_OK;
}
static const IMFActivateVtbl activate_vtbl = {
    activate_QueryInterface, activate_AddRef, activate_Release,
    activate_GetItem, activate_GetItemType, activate_CompareItem, activate_Compare,
    activate_GetUINT32, activate_GetUINT64, activate_GetDouble, activate_GetGUID,
    activate_GetStringLength, activate_GetString, activate_GetAllocatedString,
    activate_GetBlobSize, activate_GetBlob, activate_GetAllocatedBlob, activate_GetUnknown,
    activate_SetItem, activate_DeleteItem, activate_DeleteAllItems,
    activate_SetUINT32, activate_SetUINT64, activate_SetDouble, activate_SetGUID,
    activate_SetString, activate_SetBlob, activate_SetUnknown,
    activate_LockStore, activate_UnlockStore, activate_GetCount, activate_GetItemByIndex,
    activate_CopyAllItems,
    activate_ActivateObject, activate_ShutdownObject, activate_DetachObject,
};

static HRESULT activate_create(const struct camera *camera, IMFActivate **out) {
    struct activate *activate = calloc(1, sizeof(*activate));
    WCHAR name[64];
    HRESULT hr;
    if (!activate) return E_OUTOFMEMORY;
    hr = MFCreateAttributes(&activate->attributes, 3);
    if (FAILED(hr)) { free(activate); return hr; }
    activate->IMFActivate_iface.lpVtbl = &activate_vtbl;
    activate->refcount = 1;
    camera_symbolic_link(camera, activate->link, 260);
    MultiByteToWideChar(CP_UTF8, 0, camera->name, -1, name, 64);
    IMFAttributes_SetGUID(activate->attributes, &MF_DEVSOURCE_ATTRIBUTE_SOURCE_TYPE,
                          &MF_DEVSOURCE_ATTRIBUTE_SOURCE_TYPE_VIDCAP_GUID);
    IMFAttributes_SetString(activate->attributes, &MF_DEVSOURCE_ATTRIBUTE_FRIENDLY_NAME, name);
    IMFAttributes_SetString(activate->attributes, &MF_DEVSOURCE_ATTRIBUTE_SOURCE_TYPE_VIDCAP_SYMBOLIC_LINK,
                            activate->link);
    *out = &activate->IMFActivate_iface;
    return S_OK;
}

/* ------------------------------------------------------- PnP identity */

/*
 * After opening a camera the SDK looks it up as a PnP device: it enumerates
 * the Camera device class, takes the device ID and asks for the parent (the
 * composite USB device, whose ID ends in the serial number). Wine has neither
 * a device node for a V4L2 camera nor CM_Get_Parent, so the shim registers
 * volatile Enum entries for the bridge's cameras and answers the parent
 * questions itself by patching those three imports of 3DCamera.dll.
 */
#define KNOWN_CAMERAS 8
#define FAKE_PARENT_BASE 0x52560000u
#define FAKE_INTERFACE_BASE 0x52570000u /* the USB interface node between a HID device and the composite */

struct known_camera {
    WCHAR device_id[128];
    WCHAR parent_id[160];
};
static struct known_camera g_known[KNOWN_CAMERAS];
static unsigned g_known_count;
static CRITICAL_SECTION g_pnp_cs;
static LONG g_pnp_ready, g_hooks_installed;

typedef DWORD (WINAPI *cm_get_parent_fn)(DWORD *, DWORD, ULONG);
typedef DWORD (WINAPI *cm_get_id_size_fn)(ULONG *, DWORD, ULONG);
typedef DWORD (WINAPI *cm_get_id_fn)(DWORD, WCHAR *, ULONG, ULONG);
static cm_get_parent_fn real_CM_Get_Parent;
static cm_get_id_size_fn real_CM_Get_Device_ID_Size;
static cm_get_id_fn real_CM_Get_Device_IDW;

static void pnp_init(void) {
    if (InterlockedCompareExchange(&g_pnp_ready, 1, 0) == 0) InitializeCriticalSection(&g_pnp_cs);
}

static void pnp_set_string(HKEY key, const WCHAR *name, const WCHAR *value) {
    RegSetValueExW(key, name, 0, REG_SZ, (const BYTE *)value, (lstrlenW(value) + 1) * sizeof(WCHAR));
}

static void pnp_register_parent(const WCHAR *parent_id);

static void pnp_register(const struct camera *cameras, UINT32 count) {
    static const WCHAR camera_class[] = L"{ca3e7ab9-b4c3-4ae6-8251-579ef933890f}";
    UINT32 i;
    pnp_init();
    EnterCriticalSection(&g_pnp_cs);
    g_known_count = 0;
    for (i = 0; i < count && g_known_count < KNOWN_CAMERAS; i++) {
        const struct camera *camera = &cameras[i];
        struct known_camera *known = &g_known[g_known_count++];
        WCHAR path[260], name[64], serial[64], hardware[160];
        unsigned hash = 2166136261u;
        const char *c;
        HKEY key;
        int length;

        for (c = camera->usb_path; *c; c++) hash = (hash ^ (unsigned char)*c) * 16777619u;
        MultiByteToWideChar(CP_UTF8, 0, camera->name, -1, name, 64);
        MultiByteToWideChar(CP_UTF8, 0, camera->serial[0] ? camera->serial : camera->usb_path, -1, serial, 64);
        swprintf(known->device_id, 128, L"USB\\VID_%04X&PID_%04X&MI_%02X\\7&%08X&0&%04X",
                 camera->vendor_id, camera->product_id, camera->interface_number, hash, camera->interface_number);
        swprintf(known->parent_id, 160, L"USB\\VID_%04X&PID_%04X\\%ls",
                 camera->vendor_id, camera->product_id, serial);
        swprintf(path, 260, L"System\\CurrentControlSet\\Enum\\%ls", known->device_id);
        if (RegCreateKeyExW(HKEY_LOCAL_MACHINE, path, 0, NULL, REG_OPTION_VOLATILE, KEY_ALL_ACCESS, NULL,
                            &key, NULL)) continue;
        pnp_set_string(key, L"ClassGUID", camera_class);
        pnp_set_string(key, L"Class", L"Camera");
        pnp_set_string(key, L"DeviceDesc", L"USB Video Device");
        pnp_set_string(key, L"FriendlyName", name);
        pnp_set_string(key, L"Mfg", L"Revopoint");
        pnp_set_string(key, L"Service", L"usbvideo");
        length = swprintf(hardware, 158, L"USB\\VID_%04X&PID_%04X&MI_%02X",
                          camera->vendor_id, camera->product_id, camera->interface_number);
        hardware[length + 1] = 0; /* REG_MULTI_SZ: double terminator */
        RegSetValueExW(key, L"HardwareID", 0, REG_MULTI_SZ, (const BYTE *)hardware,
                       (length + 2) * sizeof(WCHAR));
        RegCloseKey(key);
        if (i == 0 || lstrcmpiW(known->parent_id, g_known[0].parent_id)) pnp_register_parent(known->parent_id);
    }
    LeaveCriticalSection(&g_pnp_cs);
}

/* The SDK then asks for the parent's USB device interface. Register the
 * parent device and that interface through Wine's own setupapi. */
static void pnp_register_parent(const WCHAR *parent_id) {
    static const GUID usb_class = {0x36fc9e60, 0xc465, 0x11cf, {0x80, 0x56, 0x44, 0x45, 0x53, 0x54, 0x00, 0x00}};
    static const GUID usb_device_interface =
        {0xa5dcbf10, 0x6530, 0x11d2, {0x90, 0x1f, 0x00, 0xc0, 0x4f, 0xb9, 0x51, 0xed}};
    SP_DEVINFO_DATA device;
    SP_DEVICE_INTERFACE_DATA iface;
    HDEVINFO set = SetupDiCreateDeviceInfoListExW(&usb_class, NULL, NULL, NULL);
    BOOL created, registered = FALSE, linked;
    DWORD error = 0;
    if (set == INVALID_HANDLE_VALUE) return;
    memset(&device, 0, sizeof(device));
    device.cbSize = sizeof(device);
    memset(&iface, 0, sizeof(iface));
    iface.cbSize = sizeof(iface);
    created = SetupDiCreateDeviceInfoW(set, parent_id, &usb_class, L"USB Composite Device", NULL, 0, &device);
    if (created) registered = SetupDiRegisterDeviceInfo(set, &device, 0, NULL, NULL, NULL);
    else {
        error = GetLastError();
        created = SetupDiOpenDeviceInfoW(set, parent_id, NULL, 0, &device);
    }
    linked = created && SetupDiCreateDeviceInterfaceW(set, &device, &usb_device_interface, NULL, 0, &iface);
    if (linked) {
        /* Wine treats an interface as present only when its volatile Control
         * key says it is linked (normally written by the device's driver). */
        WCHAR path[400], flat[160];
        DWORD one = 1;
        HKEY key;
        int i;
        lstrcpynW(flat, parent_id, 160);
        for (i = 0; flat[i]; i++) if (flat[i] == '\\') flat[i] = '#';
        swprintf(path, 400, L"System\\CurrentControlSet\\Control\\DeviceClasses\\"
                 L"{a5dcbf10-6530-11d2-901f-00c04fb951ed}\\##?#%ls#{A5DCBF10-6530-11D2-901F-00C04FB951ED}\\#\\Control",
                 flat);
        if (!RegCreateKeyExW(HKEY_LOCAL_MACHINE, path, 0, NULL, REG_OPTION_VOLATILE, KEY_ALL_ACCESS, NULL,
                             &key, NULL)) {
            RegSetValueExW(key, L"Linked", 0, REG_DWORD, (const BYTE *)&one, sizeof(one));
            RegCloseKey(key);
        }
    }
    shim_log("parent device: created/opened %d (error %#lx) registered %d interface %d (error %#lx)",
             created, (unsigned long)error, registered, linked, linked ? 0ul : (unsigned long)GetLastError());
    SetupDiDestroyDeviceInfoList(set);
}

static int pnp_parent_of(const WCHAR *device_id) {
    unsigned i;
    int found = -1;
    EnterCriticalSection(&g_pnp_cs);
    for (i = 0; i < g_known_count; i++)
        if (!lstrcmpiW(g_known[i].device_id, device_id)) found = (int)i;
    LeaveCriticalSection(&g_pnp_cs);
    return found;
}

/* A HID device of the same scanner: "HID\VID_xxxx&PID_xxxx&MI_xx\..." whose
 * vendor/product match a known camera. Returns that camera's index or -1. */
static int pnp_hid_sibling(const WCHAR *device_id) {
    unsigned i;
    int found = -1;
    if (CompareStringW(LOCALE_INVARIANT, NORM_IGNORECASE, device_id, 4, L"HID\\", 4) != CSTR_EQUAL) return -1;
    EnterCriticalSection(&g_pnp_cs);
    for (i = 0; i < g_known_count && found < 0; i++)
        /* "USB\VID_xxxx&PID_xxxx" is 21 characters; compare the part after the bus name. */
        if (CompareStringW(LOCALE_INVARIANT, NORM_IGNORECASE, device_id + 4, 17,
                           g_known[i].device_id + 4, 17) == CSTR_EQUAL) found = (int)i;
    LeaveCriticalSection(&g_pnp_cs);
    return found;
}

static DWORD WINAPI hook_CM_Get_Parent(DWORD *parent, DWORD child, ULONG flags) {
    WCHAR id[200];
    int index;
    if (!parent) return 0x03; /* CR_INVALID_POINTER */
    if (child >= FAKE_INTERFACE_BASE && child < FAKE_INTERFACE_BASE + KNOWN_CAMERAS) {
        *parent = FAKE_PARENT_BASE + (child - FAKE_INTERFACE_BASE);
        return 0;
    }
    if (child >= FAKE_PARENT_BASE && child < FAKE_PARENT_BASE + KNOWN_CAMERAS) return 0x0d;
    if (real_CM_Get_Device_IDW && !real_CM_Get_Device_IDW(child, id, 200, 0)) {
        if ((index = pnp_parent_of(id)) >= 0) {
            *parent = FAKE_PARENT_BASE + (DWORD)index;
            shim_log("CM_Get_Parent(camera %d) -> scanner", index);
            return 0; /* CR_SUCCESS */
        }
        if ((index = pnp_hid_sibling(id)) >= 0) {
            *parent = FAKE_INTERFACE_BASE + (DWORD)index;
            shim_log("CM_Get_Parent(scanner HID) -> its USB interface");
            return 0;
        }
    }
    return real_CM_Get_Parent ? real_CM_Get_Parent(parent, child, flags) : 0x0d; /* CR_NO_SUCH_DEVNODE */
}

static BOOL pnp_fake_parent(DWORD devinst, WCHAR *out, ULONG size) {
    BOOL ok = FALSE;
    EnterCriticalSection(&g_pnp_cs);
    if (devinst >= FAKE_PARENT_BASE && devinst < FAKE_PARENT_BASE + g_known_count) {
        lstrcpynW(out, g_known[devinst - FAKE_PARENT_BASE].parent_id, (int)size);
        ok = TRUE;
    } else if (devinst >= FAKE_INTERFACE_BASE && devinst < FAKE_INTERFACE_BASE + g_known_count) {
        /* Same composite as the camera; only the interface number is unknown to us. */
        WCHAR id[128];
        WCHAR *mi;
        lstrcpynW(id, g_known[devinst - FAKE_INTERFACE_BASE].device_id, 128);
        mi = wcsstr(id, L"&MI_");
        if (mi) { mi[4] = 'F'; mi[5] = 'F'; }
        lstrcpynW(out, id, (int)size);
        ok = TRUE;
    }
    LeaveCriticalSection(&g_pnp_cs);
    return ok;
}

static DWORD WINAPI hook_CM_Get_Device_ID_Size(ULONG *length, DWORD devinst, ULONG flags) {
    WCHAR id[160];
    if (length && pnp_fake_parent(devinst, id, 160)) {
        *length = (ULONG)lstrlenW(id);
        return 0;
    }
    return real_CM_Get_Device_ID_Size ? real_CM_Get_Device_ID_Size(length, devinst, flags) : 0x0d;
}

static DWORD WINAPI hook_CM_Get_Device_IDW(DWORD devinst, WCHAR *buffer, ULONG length, ULONG flags) {
    WCHAR id[160];
    if (buffer && pnp_fake_parent(devinst, id, 160)) {
        if (length < (ULONG)lstrlenW(id)) return 0x1a; /* CR_BUFFER_SMALL */
        lstrcpynW(buffer, id, (int)length + 1);
        shim_log("CM_Get_Device_ID(scanner node %#lx)", (unsigned long)devinst);
        return 0;
    }
    return real_CM_Get_Device_IDW ? real_CM_Get_Device_IDW(devinst, buffer, length, flags) : 0x0d;
}

static void patch_import(HMODULE module, const char *dll, const char *function, void *replacement, void **original) {
    BYTE *base = (BYTE *)module;
    IMAGE_DOS_HEADER *dos = (IMAGE_DOS_HEADER *)base;
    IMAGE_NT_HEADERS *nt = (IMAGE_NT_HEADERS *)(base + dos->e_lfanew);
    IMAGE_DATA_DIRECTORY *directory = &nt->OptionalHeader.DataDirectory[IMAGE_DIRECTORY_ENTRY_IMPORT];
    IMAGE_IMPORT_DESCRIPTOR *descriptor;

    if (!directory->VirtualAddress) return;
    for (descriptor = (IMAGE_IMPORT_DESCRIPTOR *)(base + directory->VirtualAddress); descriptor->Name; descriptor++) {
        IMAGE_THUNK_DATA *names, *slots;
        if (lstrcmpiA((const char *)(base + descriptor->Name), dll) || !descriptor->OriginalFirstThunk) continue;
        names = (IMAGE_THUNK_DATA *)(base + descriptor->OriginalFirstThunk);
        slots = (IMAGE_THUNK_DATA *)(base + descriptor->FirstThunk);
        for (; names->u1.AddressOfData; names++, slots++) {
            IMAGE_IMPORT_BY_NAME *by_name;
            DWORD protection;
            if (IMAGE_SNAP_BY_ORDINAL(names->u1.Ordinal)) continue;
            by_name = (IMAGE_IMPORT_BY_NAME *)(base + names->u1.AddressOfData);
            if (strcmp((const char *)by_name->Name, function)) continue;
            if ((void *)slots->u1.Function == replacement) return;
            if (!VirtualProtect(&slots->u1.Function, sizeof(void *), PAGE_READWRITE, &protection)) return;
            *original = (void *)slots->u1.Function;
            slots->u1.Function = (ULONG_PTR)replacement;
            VirtualProtect(&slots->u1.Function, sizeof(void *), protection, &protection);
            shim_log("patched %s!%s", dll, function);
            return;
        }
    }
}

static void pnp_install_hooks(void) {
    HMODULE sdk = GetModuleHandleW(L"3DCamera.dll");
    if (!sdk || InterlockedCompareExchange(&g_hooks_installed, 1, 0) != 0) return;
    patch_import(sdk, "SETUPAPI.dll", "CM_Get_Device_IDW", hook_CM_Get_Device_IDW, (void **)&real_CM_Get_Device_IDW);
    patch_import(sdk, "SETUPAPI.dll", "CM_Get_Device_ID_Size", hook_CM_Get_Device_ID_Size,
                 (void **)&real_CM_Get_Device_ID_Size);
    patch_import(sdk, "SETUPAPI.dll", "CM_Get_Parent", hook_CM_Get_Parent, (void **)&real_CM_Get_Parent);
}

/* -------------------------------------------------------------- exports */

static BOOL wants_video_capture(IMFAttributes *attributes) {
    GUID type;
    return attributes &&
           SUCCEEDED(IMFAttributes_GetGUID(attributes, &MF_DEVSOURCE_ATTRIBUTE_SOURCE_TYPE, &type)) &&
           IsEqualGUID(&type, &MF_DEVSOURCE_ATTRIBUTE_SOURCE_TYPE_VIDCAP_GUID);
}

HRESULT WINAPI shim_MFEnumDeviceSources(IMFAttributes *attributes, IMFActivate ***sources, UINT32 *count) {
    struct camera *cameras = NULL;
    IMFActivate **list;
    UINT32 found = 0, created = 0, i;

    shim_init();
    if (!sources || !count) return E_INVALIDARG;
    *sources = NULL;
    *count = 0;
    if (!wants_video_capture(attributes)) return S_OK;
    if (!cameras_list(&cameras, &found) || !found) {
        cameras_free(cameras, found);
        return S_OK;
    }
    pnp_register(cameras, found);
    pnp_install_hooks();
    list = CoTaskMemAlloc(found * sizeof(*list));
    if (!list) { cameras_free(cameras, found); return E_OUTOFMEMORY; }
    for (i = 0; i < found; i++)
        if (SUCCEEDED(activate_create(&cameras[i], &list[created]))) created++;
    cameras_free(cameras, found);
    if (!created) { CoTaskMemFree(list); return S_OK; }
    *sources = list;
    *count = created;
    shim_log("MFEnumDeviceSources: %u capture device(s)", (unsigned)created);
    return S_OK;
}

HRESULT WINAPI shim_MFCreateDeviceSource(IMFAttributes *attributes, IMFMediaSource **source) {
    WCHAR link[260];
    HRESULT hr;

    shim_init();
    if (!source) return E_POINTER;
    *source = NULL;
    if (!wants_video_capture(attributes)) return E_INVALIDARG;
    hr = IMFAttributes_GetString(attributes, &MF_DEVSOURCE_ATTRIBUTE_SOURCE_TYPE_VIDCAP_SYMBOLIC_LINK,
                                 link, 260, NULL);
    if (FAILED(hr)) return hr;
    hr = source_create_for_link(link, source);
    shim_log("MFCreateDeviceSource -> %#lx", (unsigned long)hr);
    return hr;
}

/* Every other mf.dll export is a generated thunk (mf_forward.c) that jumps
 * through this table to the real Wine mf.dll, loaded by its system32 path. */
extern void *shim_forward_slots[];
extern const char *const shim_forward_names[];
extern const unsigned shim_forward_count;

long __stdcall shim_forward_unavailable(void) {
    return (long)E_NOTIMPL;
}

static void forward_bind(HINSTANCE self) {
    WCHAR path[MAX_PATH];
    HMODULE real = NULL;
    unsigned i;
    UINT length = GetSystemDirectoryW(path, MAX_PATH - 8);
    if (length && length < MAX_PATH - 8) {
        lstrcatW(path, L"\\mf.dll");
        real = LoadLibraryExW(path, NULL, 0);
        if (real == (HMODULE)self) real = NULL; /* never forward to ourselves */
    }
    for (i = 0; i < shim_forward_count; i++) {
        void *target = real ? (void *)GetProcAddress(real, shim_forward_names[i]) : NULL;
        shim_forward_slots[i] = target ? target : (void *)shim_forward_unavailable;
    }
}

BOOL WINAPI DllMain(HINSTANCE instance, DWORD reason, void *reserved) {
    (void)reserved;
    if (reason == DLL_PROCESS_ATTACH) {
        DisableThreadLibraryCalls(instance);
        forward_bind(instance);
    }
    return TRUE;
}
