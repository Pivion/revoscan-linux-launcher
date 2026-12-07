/* Wire protocol shared with src/revoscan_launcher/usb_bridge.py. */
#ifndef REVOSCAN_MF_SHIM_PROTOCOL_H
#define REVOSCAN_MF_SHIM_PROTOCOL_H

#define SHIM_MAGIC "RSUB"
#define SHIM_TOKEN_LENGTH 32

#define SHIM_OP_LIST 1
#define SHIM_OP_OPEN 2
#define SHIM_OP_SET_FORMAT 3
#define SHIM_OP_START 4
#define SHIM_OP_STOP 5
#define SHIM_OP_XU 6
#define SHIM_OP_ATTACH 7

#define SHIM_FRAME_MAGIC 0x4D415246u /* "FRAM" */
#define SHIM_MAX_FRAME (64u * 1024u * 1024u)
#define SHIM_MAX_REPLY (1u * 1024u * 1024u)
#define SHIM_MAX_XU 4

#define SHIM_UVC_SET_CUR 0x01
#define SHIM_UVC_GET_CUR 0x81
#define SHIM_UVC_GET_LEN 0x85

#define SHIM_FOURCC(a, b, c, d) \
    ((UINT32)(BYTE)(a) | ((UINT32)(BYTE)(b) << 8) | ((UINT32)(BYTE)(c) << 16) | ((UINT32)(BYTE)(d) << 24))

#endif
