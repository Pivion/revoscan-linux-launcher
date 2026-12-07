/* Declarations the pinned mingw-w64 headers (Ubuntu 22.04) do not yet carry. */
#ifndef REVOSCAN_MF_COMPAT_H
#define REVOSCAN_MF_COMPAT_H

#ifndef MF_E_INVALIDREQUEST
#define MF_E_INVALIDREQUEST ((HRESULT)0xC00D36B2L)
#endif
#ifndef MF_E_SHUTDOWN
#define MF_E_SHUTDOWN ((HRESULT)0xC00D3E85L)
#endif
#ifndef MF_E_INVALID_STATE_TRANSITION
#define MF_E_INVALID_STATE_TRANSITION ((HRESULT)0xC00D3E82L)
#endif
#ifndef MF_E_VIDEO_RECORDING_DEVICE_INVALIDATED
#define MF_E_VIDEO_RECORDING_DEVICE_INVALIDATED ((HRESULT)0xC00D3EA2L)
#endif
#ifndef MF_E_HW_MFT_FAILED_START_STREAMING
#define MF_E_HW_MFT_FAILED_START_STREAMING ((HRESULT)0xC00D3704L)
#endif

#ifndef __IMFMediaStream_INTERFACE_DEFINED__
#define __IMFMediaStream_INTERFACE_DEFINED__
typedef struct IMFMediaStream IMFMediaStream;
typedef struct IMFMediaStreamVtbl {
    HRESULT (WINAPI *QueryInterface)(IMFMediaStream *, REFIID, void **);
    ULONG (WINAPI *AddRef)(IMFMediaStream *);
    ULONG (WINAPI *Release)(IMFMediaStream *);
    HRESULT (WINAPI *GetEvent)(IMFMediaStream *, DWORD, IMFMediaEvent **);
    HRESULT (WINAPI *BeginGetEvent)(IMFMediaStream *, IMFAsyncCallback *, IUnknown *);
    HRESULT (WINAPI *EndGetEvent)(IMFMediaStream *, IMFAsyncResult *, IMFMediaEvent **);
    HRESULT (WINAPI *QueueEvent)(IMFMediaStream *, MediaEventType, REFGUID, HRESULT, const PROPVARIANT *);
    HRESULT (WINAPI *GetMediaSource)(IMFMediaStream *, IMFMediaSource **);
    HRESULT (WINAPI *GetStreamDescriptor)(IMFMediaStream *, IMFStreamDescriptor **);
    HRESULT (WINAPI *RequestSample)(IMFMediaStream *, IUnknown *);
} IMFMediaStreamVtbl;
struct IMFMediaStream { const IMFMediaStreamVtbl *lpVtbl; };
#define IMFMediaStream_AddRef(This) (This)->lpVtbl->AddRef(This)
#define IMFMediaStream_Release(This) (This)->lpVtbl->Release(This)
static const GUID IID_IMFMediaStream =
    {0xd182108f, 0x4ec6, 0x443f, {0xaa, 0x42, 0xa7, 0x11, 0x06, 0xec, 0x82, 0x5f}};
#endif

HRESULT WINAPI MFEnumDeviceSources(IMFAttributes *attributes, IMFActivate ***sources, UINT32 *count);
HRESULT WINAPI MFCreateDeviceSource(IMFAttributes *attributes, IMFMediaSource **source);

#endif
