"""Native half of the USB scanner bridge.

Revo Scan reads a USB scanner's cameras through Windows Media Foundation,
which Wine does not implement for capture devices. The Windows-side shim
(``src/mf_shim``) answers those calls by talking to this helper over a
loopback TCP socket; this helper drives the real cameras through V4L2 and
forwards UVC extension-unit requests.

Only cameras of allow-listed USB vendors are exposed, the socket listens on
127.0.0.1 only, and every connection must present the per-launch token.
"""

from __future__ import annotations

import ctypes
import errno
import fcntl
import hmac
import mmap
import os
import select
import socket
import struct
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable

# USB vendor IDs whose cameras are offered to Revo Scan (Revopoint scanners
# enumerate with Rockchip's vendor ID). Other webcams stay invisible.
ALLOWED_VENDORS = frozenset({0x2207})

MAGIC = b"RSUB"
TOKEN_LENGTH = 32

OP_LIST = 1
OP_OPEN = 2
OP_SET_FORMAT = 3
OP_START = 4
OP_STOP = 5
OP_XU = 6
OP_ATTACH = 7

FRAME_MAGIC = 0x4D415246  # "FRAM"
FRAME_HEADER = struct.Struct("<IIQI")

UVC_SET_CUR = 0x01
UVC_GET_CUR = 0x81
UVC_GET_MIN = 0x82
UVC_GET_MAX = 0x83
UVC_GET_RES = 0x84
UVC_GET_LEN = 0x85
UVC_GET_INFO = 0x86
UVC_GET_DEF = 0x87


def _ioc(direction: int, kind: str, number: int, size: int) -> int:
    return (direction << 30) | (size << 16) | (ord(kind) << 8) | number


_IOC_WRITE, _IOC_READ = 1, 2
VIDIOC_QUERYCAP = _ioc(_IOC_READ, "V", 0, 104)
VIDIOC_ENUM_FMT = _ioc(_IOC_READ | _IOC_WRITE, "V", 2, 64)
VIDIOC_S_FMT = _ioc(_IOC_READ | _IOC_WRITE, "V", 5, 208)
VIDIOC_REQBUFS = _ioc(_IOC_READ | _IOC_WRITE, "V", 8, 20)
VIDIOC_QUERYBUF = _ioc(_IOC_READ | _IOC_WRITE, "V", 9, 88)
VIDIOC_QBUF = _ioc(_IOC_READ | _IOC_WRITE, "V", 15, 88)
VIDIOC_DQBUF = _ioc(_IOC_READ | _IOC_WRITE, "V", 17, 88)
VIDIOC_STREAMON = _ioc(_IOC_WRITE, "V", 18, 4)
VIDIOC_STREAMOFF = _ioc(_IOC_WRITE, "V", 19, 4)
VIDIOC_S_PARM = _ioc(_IOC_READ | _IOC_WRITE, "V", 22, 204)
VIDIOC_ENUM_FRAMESIZES = _ioc(_IOC_READ | _IOC_WRITE, "V", 74, 44)
VIDIOC_ENUM_FRAMEINTERVALS = _ioc(_IOC_READ | _IOC_WRITE, "V", 75, 52)
UVCIOC_CTRL_QUERY = _ioc(_IOC_READ | _IOC_WRITE, "u", 0x21, 16)

V4L2_BUF_TYPE_VIDEO_CAPTURE = 1
V4L2_MEMORY_MMAP = 1
V4L2_FRMSIZE_TYPE_DISCRETE = 1
V4L2_FRMIVAL_TYPE_DISCRETE = 1
_V4L2_BUFFER = struct.Struct("<5I4x2q2I8B2IQ3I4x")
_BUFFER_COUNT = 4


def fourcc(text: str) -> int:
    return struct.unpack("<I", text.encode("ascii"))[0]


def guid_text(raw: bytes) -> str:
    """Format 16 little-endian GUID bytes the way Windows prints them."""
    a, b, c = struct.unpack_from("<IHH", raw, 0)
    tail = raw[8:16].hex()
    return f"{a:08x}-{b:04x}-{c:04x}-{tail[:4]}-{tail[4:]}"


def guid_bytes(text: str) -> bytes:
    parts = text.split("-")
    return (
        struct.pack("<IHH", int(parts[0], 16), int(parts[1], 16), int(parts[2], 16))
        + bytes.fromhex(parts[3] + parts[4])
    )


@dataclass(frozen=True)
class ExtensionUnit:
    unit_id: int
    guid: str
    controls: int


@dataclass(frozen=True)
class Mode:
    fourcc: int
    width: int
    height: int
    fps_num: int
    fps_den: int


@dataclass(frozen=True)
class Camera:
    node: Path
    name: str
    vendor_id: int
    product_id: int
    interface: int
    serial: str
    usb_path: str
    extension_units: list[ExtensionUnit] = field(default_factory=list)


def parse_extension_units(descriptors: bytes) -> dict[int, list[ExtensionUnit]]:
    """Map VideoControl interface number -> its UVC extension units."""
    units: dict[int, list[ExtensionUnit]] = {}
    offset = 0
    control_interface: int | None = None
    while offset + 2 <= len(descriptors):
        length = descriptors[offset]
        kind = descriptors[offset + 1]
        if length < 2 or offset + length > len(descriptors):
            break
        body = descriptors[offset:offset + length]
        if kind == 0x04 and length >= 9:
            is_video_control = body[5] == 0x0E and body[6] == 0x01
            control_interface = body[2] if is_video_control else None
        elif kind == 0x24 and control_interface is not None and length >= 21 and body[2] == 0x06:
            units.setdefault(control_interface, []).append(
                ExtensionUnit(unit_id=body[3], guid=guid_text(body[4:20]), controls=body[20])
            )
        offset += length
    return units


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""


def discover_cameras(
    sysfs: Path = Path("/sys"),
    dev: Path = Path("/dev"),
    vendors: Iterable[int] = ALLOWED_VENDORS,
) -> list[Camera]:
    """Find capture nodes that belong to allow-listed USB devices."""
    allowed = set(vendors)
    cameras: list[Camera] = []
    root = Path(sysfs) / "class/video4linux"
    try:
        entries = sorted(root.iterdir(), key=lambda p: (len(p.name), p.name))
    except OSError:
        return []
    for entry in entries:
        if _read_text(entry / "index") != "0":
            continue  # metadata node, not a capture node
        try:
            interface_dir = (entry / "device").resolve()
        except OSError:
            continue
        usb_dir = interface_dir.parent
        try:
            vendor_id = int(_read_text(usb_dir / "idVendor"), 16)
            product_id = int(_read_text(usb_dir / "idProduct"), 16)
            interface = int(_read_text(interface_dir / "bInterfaceNumber"), 16)
        except ValueError:
            continue
        if vendor_id not in allowed:
            continue
        try:
            descriptors = (usb_dir / "descriptors").read_bytes()
        except OSError:
            descriptors = b""
        cameras.append(
            Camera(
                node=Path(dev) / entry.name,
                name=_read_text(interface_dir / "interface") or entry.name,
                vendor_id=vendor_id,
                product_id=product_id,
                interface=interface,
                serial=_read_text(usb_dir / "serial"),
                usb_path=usb_dir.name,
                extension_units=parse_extension_units(descriptors).get(interface, []),
            )
        )
    return cameras


def _enumerate(fd: int, request: int, buffer: bytearray, ioctl) -> bool:
    try:
        ioctl(fd, request, buffer)
    except OSError:
        return False
    return True


def enumerate_modes(fd: int, ioctl=fcntl.ioctl) -> list[Mode]:
    modes: list[Mode] = []
    format_index = 0
    while True:
        fmt = bytearray(64)
        struct.pack_into("<II", fmt, 0, format_index, V4L2_BUF_TYPE_VIDEO_CAPTURE)
        if not _enumerate(fd, VIDIOC_ENUM_FMT, fmt, ioctl):
            break
        pixel_format = struct.unpack_from("<I", fmt, 44)[0]
        size_index = 0
        while True:
            size = bytearray(44)
            struct.pack_into("<II", size, 0, size_index, pixel_format)
            if not _enumerate(fd, VIDIOC_ENUM_FRAMESIZES, size, ioctl):
                break
            size_index += 1
            kind, width, height = struct.unpack_from("<III", size, 8)
            if kind != V4L2_FRMSIZE_TYPE_DISCRETE:
                continue
            rates: list[tuple[int, int]] = []
            rate_index = 0
            while True:
                rate = bytearray(52)
                struct.pack_into("<IIII", rate, 0, rate_index, pixel_format, width, height)
                if not _enumerate(fd, VIDIOC_ENUM_FRAMEINTERVALS, rate, ioctl):
                    break
                rate_index += 1
                rate_kind, numerator, denominator = struct.unpack_from("<III", rate, 16)
                if rate_kind == V4L2_FRMIVAL_TYPE_DISCRETE and numerator and denominator:
                    rates.append((denominator, numerator))
            for fps_num, fps_den in rates or [(30, 1)]:
                modes.append(Mode(pixel_format, width, height, fps_num, fps_den))
        format_index += 1
    return modes


class V4l2Camera:
    """One capture node: format selection, streaming and extension units."""

    def __init__(self, info: Camera) -> None:
        self.info = info
        self._fd: int | None = None
        self._lock = threading.Lock()
        self._sinks: list[Callable[[memoryview, int, int], None]] = []
        self._thread: threading.Thread | None = None
        self._running = False
        self._maps: list[mmap.mmap] = []
        fd = os.open(info.node, os.O_RDWR | os.O_NONBLOCK)
        try:
            self.modes = enumerate_modes(fd)
        finally:
            os.close(fd)

    def _open(self) -> int:
        if self._fd is None:
            self._fd = os.open(self.info.node, os.O_RDWR | os.O_NONBLOCK)
        return self._fd

    def set_format(self, mode: Mode) -> tuple[Mode, int]:
        fd = self._open()
        fmt = bytearray(208)
        struct.pack_into("<I", fmt, 0, V4L2_BUF_TYPE_VIDEO_CAPTURE)
        struct.pack_into("<III", fmt, 8, mode.width, mode.height, mode.fourcc)
        fcntl.ioctl(fd, VIDIOC_S_FMT, fmt)
        width, height, pixel_format = struct.unpack_from("<III", fmt, 8)
        size_image = struct.unpack_from("<I", fmt, 28)[0]
        parm = bytearray(204)
        struct.pack_into("<I", parm, 0, V4L2_BUF_TYPE_VIDEO_CAPTURE)
        struct.pack_into("<II", parm, 12, mode.fps_den, mode.fps_num)
        fps_num, fps_den = mode.fps_num, mode.fps_den
        try:
            fcntl.ioctl(fd, VIDIOC_S_PARM, parm)
            numerator, denominator = struct.unpack_from("<II", parm, 12)
            if numerator and denominator:
                fps_num, fps_den = denominator, numerator
        except OSError:
            pass
        return Mode(pixel_format, width, height, fps_num, fps_den), size_image

    def xu_query(self, unit: int, selector: int, query: int, data: bytes) -> bytes:
        fd = self._open()
        buffer = ctypes.create_string_buffer(bytes(data), max(len(data), 1))
        request = struct.pack(
            "<BBBxH2xQ", unit, selector, query, len(data), ctypes.addressof(buffer)
        )
        fcntl.ioctl(fd, UVCIOC_CTRL_QUERY, request)
        return buffer.raw[: len(data)]

    def attach(self, sink) -> None:
        with self._lock:
            self._sinks.append(sink)

    def detach(self, sink) -> None:
        with self._lock:
            if sink in self._sinks:
                self._sinks.remove(sink)

    def start(self) -> None:
        if self._running:
            return
        fd = self._open()
        request = bytearray(20)
        struct.pack_into("<III", request, 0, _BUFFER_COUNT, V4L2_BUF_TYPE_VIDEO_CAPTURE, V4L2_MEMORY_MMAP)
        fcntl.ioctl(fd, VIDIOC_REQBUFS, request)
        count = struct.unpack_from("<I", request, 0)[0]
        self._maps = []
        for index in range(count):
            buffer = bytearray(_V4L2_BUFFER.size)
            struct.pack_into("<II", buffer, 0, index, V4L2_BUF_TYPE_VIDEO_CAPTURE)
            struct.pack_into("<I", buffer, 60, V4L2_MEMORY_MMAP)
            fcntl.ioctl(fd, VIDIOC_QUERYBUF, buffer)
            offset = struct.unpack_from("<I", buffer, 64)[0]
            length = struct.unpack_from("<I", buffer, 72)[0]
            self._maps.append(mmap.mmap(fd, length, mmap.MAP_SHARED, mmap.PROT_READ | mmap.PROT_WRITE, offset=offset))
            fcntl.ioctl(fd, VIDIOC_QBUF, buffer)
        fcntl.ioctl(fd, VIDIOC_STREAMON, struct.pack("<i", V4L2_BUF_TYPE_VIDEO_CAPTURE))
        self._running = True
        self._thread = threading.Thread(target=self._capture, name=f"capture-{self.info.node.name}", daemon=True)
        self._thread.start()

    def _capture(self) -> None:
        fd = self._fd
        poller = select.poll()
        poller.register(fd, select.POLLIN | select.POLLERR)
        while self._running:
            if not poller.poll(200):
                continue
            buffer = bytearray(_V4L2_BUFFER.size)
            struct.pack_into("<II", buffer, 0, 0, V4L2_BUF_TYPE_VIDEO_CAPTURE)
            struct.pack_into("<I", buffer, 60, V4L2_MEMORY_MMAP)
            try:
                fcntl.ioctl(fd, VIDIOC_DQBUF, buffer)
            except OSError as exc:
                if exc.errno in (errno.EAGAIN, errno.EINTR):
                    continue
                break  # device unplugged or stream torn down
            index, _, used = struct.unpack_from("<III", buffer, 0)
            seconds, micros = struct.unpack_from("<qq", buffer, 24)
            sequence = struct.unpack_from("<I", buffer, 56)[0]
            view = memoryview(self._maps[index])[:used]
            with self._lock:
                sinks = list(self._sinks)
            for sink in sinks:
                sink(view, seconds * 1_000_000 + micros, sequence)
            view.release()
            try:
                fcntl.ioctl(fd, VIDIOC_QBUF, buffer)
            except OSError:
                break
        self._running = False

    def stop(self) -> None:
        was_running = self._running or self._thread is not None
        self._running = False
        if self._thread is not None:
            self._thread.join(timeout=3)
            self._thread = None
        if not was_running or self._fd is None:
            return
        try:
            fcntl.ioctl(self._fd, VIDIOC_STREAMOFF, struct.pack("<i", V4L2_BUF_TYPE_VIDEO_CAPTURE))
        except OSError:
            pass
        for mapped in self._maps:
            mapped.close()
        self._maps = []
        request = bytearray(20)
        struct.pack_into("<III", request, 0, 0, V4L2_BUF_TYPE_VIDEO_CAPTURE, V4L2_MEMORY_MMAP)
        try:
            fcntl.ioctl(self._fd, VIDIOC_REQBUFS, request)
        except OSError:
            pass

    def close(self) -> None:
        self.stop()
        if self._fd is not None:
            os.close(self._fd)
            self._fd = None


def open_system_cameras() -> list[V4l2Camera]:
    cameras = []
    for info in discover_cameras():
        try:
            cameras.append(V4l2Camera(info))
        except OSError:
            continue  # no permission or node vanished
    return cameras


def recv_exact(sock: socket.socket, length: int) -> bytes:
    chunks = bytearray()
    while len(chunks) < length:
        chunk = sock.recv(length - len(chunks))
        if not chunk:
            raise ConnectionError("peer closed the connection")
        chunks += chunk
    return bytes(chunks)


def _fixed(text: str, size: int) -> bytes:
    return text.encode("utf-8", errors="replace")[: size - 1].ljust(size, b"\0")


def _unfixed(raw: bytes) -> str:
    return raw.split(b"\0", 1)[0].decode("utf-8", errors="replace")


_LIST_ENTRY = struct.Struct("<IHHB3x64s64s32s")


def encode_list(cameras) -> bytes:
    out = bytearray(struct.pack("<I", len(cameras)))
    for index, camera in enumerate(cameras):
        info = camera.info
        out += _LIST_ENTRY.pack(
            index, info.vendor_id, info.product_id, info.interface,
            _fixed(info.name, 64), _fixed(info.serial, 64), _fixed(info.usb_path, 32),
        )
        out += struct.pack("<I", len(info.extension_units))
        for unit in info.extension_units:
            out += guid_bytes(unit.guid)
        out += struct.pack("<I", len(camera.modes))
        for mode in camera.modes:
            out += struct.pack("<5I", mode.fourcc, mode.width, mode.height, mode.fps_num, mode.fps_den)
    return bytes(out)


def decode_list(payload: bytes) -> list[dict]:
    count = struct.unpack_from("<I", payload, 0)[0]
    offset = 4
    cameras = []
    for _ in range(count):
        index, vendor, product, interface, name, serial, usb_path = _LIST_ENTRY.unpack_from(payload, offset)
        offset += _LIST_ENTRY.size
        units = struct.unpack_from("<I", payload, offset)[0]
        offset += 4
        guids = [guid_text(payload[offset + 16 * i: offset + 16 * (i + 1)]) for i in range(units)]
        offset += 16 * units
        mode_count = struct.unpack_from("<I", payload, offset)[0]
        offset += 4
        modes = [struct.unpack_from("<5I", payload, offset + 20 * i) for i in range(mode_count)]
        offset += 20 * mode_count
        cameras.append(
            {
                "index": index, "vendor_id": vendor, "product_id": product, "interface": interface,
                "name": _unfixed(name), "serial": _unfixed(serial), "usb_path": _unfixed(usb_path),
                "xu_guids": guids, "modes": modes,
            }
        )
    return cameras


class _Connection:
    def __init__(self, server: "BridgeServer", sock: socket.socket) -> None:
        self.server = server
        self.sock = sock
        self.camera = None
        self.started = False
        self.sink = None
        self.send_lock = threading.Lock()

    def _reply(self, status: int, payload: bytes = b"") -> None:
        with self.send_lock:
            self.sock.sendall(struct.pack("<iI", status, len(payload)) + payload)

    def _send_frame(self, data, timestamp: int, sequence: int) -> None:
        try:
            with self.send_lock:
                self.sock.sendall(FRAME_HEADER.pack(FRAME_MAGIC, len(data), timestamp, sequence))
                self.sock.sendall(data)
        except OSError:
            if self.camera is not None and self.sink is not None:
                self.camera.detach(self.sink)

    def run(self) -> None:
        try:
            self.sock.settimeout(10)
            hello = recv_exact(self.sock, len(MAGIC) + TOKEN_LENGTH)
            token = hello[len(MAGIC):]
            if hello[: len(MAGIC)] != MAGIC or not hmac.compare_digest(token, self.server.token):
                return
            self.sock.settimeout(None)
            self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            while True:
                opcode, length = struct.unpack("<II", recv_exact(self.sock, 8))
                if length > 1 << 20:
                    return
                payload = recv_exact(self.sock, length)
                self.server.touch()
                try:
                    self._dispatch(opcode, payload)
                except OSError as exc:
                    self._reply(-(exc.errno or errno.EIO))
                except (struct.error, ValueError, IndexError):
                    self._reply(-errno.EINVAL)
        except (ConnectionError, OSError):
            pass
        finally:
            self._cleanup()

    def _dispatch(self, opcode: int, payload: bytes) -> None:
        if opcode == OP_LIST:
            self._reply(0, encode_list(self.server.cameras(refresh=True)))
            return
        if opcode in (OP_OPEN, OP_ATTACH):
            index = struct.unpack("<I", payload)[0]
            cameras = self.server.cameras()
            if index >= len(cameras):
                self._reply(-errno.ENODEV)
                return
            self.camera = cameras[index]
            self.server.retain(self.camera)
            if opcode == OP_ATTACH:
                self.sink = self._send_frame
                self.camera.attach(self.sink)
            self._reply(0)
            return
        if self.camera is None:
            self._reply(-errno.ENOTCONN)
            return
        if opcode == OP_SET_FORMAT:
            mode, size_image = self.camera.set_format(Mode(*struct.unpack("<5I", payload)))
            self._reply(0, struct.pack("<6I", mode.fourcc, mode.width, mode.height, mode.fps_num, mode.fps_den, size_image))
        elif opcode == OP_START:
            self.camera.start()
            self.started = True
            self._reply(0)
        elif opcode == OP_STOP:
            self.camera.stop()
            self.started = False
            self._reply(0)
        elif opcode == OP_XU:
            guid = guid_text(payload[:16])
            selector, query, size = struct.unpack_from("<BBH", payload, 16)
            data = payload[20:20 + size]
            if len(data) != size:
                raise ValueError("short extension-unit payload")
            unit = next((u for u in self.camera.info.extension_units if u.guid == guid), None)
            if unit is None:
                self._reply(-errno.ENOENT)
                return
            if query not in (UVC_GET_LEN, UVC_GET_INFO):
                # The kernel requires the exact control size; Windows callers
                # pass larger read buffers and expect the real length back.
                key = (id(self.camera), unit.unit_id, selector)
                length = self.server.xu_lengths.get(key)
                if length is None:
                    raw = self.camera.xu_query(unit.unit_id, selector, UVC_GET_LEN, bytes(2))
                    length = struct.unpack("<H", raw)[0]
                    self.server.xu_lengths[key] = length
                if length and length != size:
                    data = data[:length].ljust(length, b"\0")
            self._reply(0, self.camera.xu_query(unit.unit_id, selector, query, data))
        else:
            self._reply(-errno.ENOSYS)

    def _cleanup(self) -> None:
        camera = self.camera
        if camera is not None:
            if self.sink is not None:
                camera.detach(self.sink)
            if self.started:
                try:
                    camera.stop()
                except OSError:
                    pass
            self.server.release(camera)
        try:
            self.sock.close()
        except OSError:
            pass
        self.server.connection_closed(self)


class BridgeServer:
    def __init__(self, token: str, open_cameras=open_system_cameras) -> None:
        if len(token) != TOKEN_LENGTH:
            raise ValueError("token must be 32 characters")
        self.token = token.encode("ascii")
        self._open_cameras = open_cameras
        self._cameras: list | None = None
        self._users: dict[int, int] = {}
        self.xu_lengths: dict[tuple[int, int, int], int] = {}
        self._lock = threading.Lock()
        self._connections: set[_Connection] = set()
        self._last_activity = time.monotonic()
        self._listener: socket.socket | None = None
        self._stopping = False
        self.address: tuple[str, int] = ("127.0.0.1", 0)

    def start(self) -> int:
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind(("127.0.0.1", 0))
        listener.listen(8)
        self._listener = listener
        self.address = listener.getsockname()
        threading.Thread(target=self._accept, name="usb-bridge-accept", daemon=True).start()
        return self.address[1]

    def _accept(self) -> None:
        while not self._stopping:
            try:
                sock, _ = self._listener.accept()
            except OSError:
                return
            connection = _Connection(self, sock)
            with self._lock:
                self._connections.add(connection)
            threading.Thread(target=connection.run, name="usb-bridge-client", daemon=True).start()

    def cameras(self, refresh: bool = False) -> list:
        with self._lock:
            in_use = any(self._users.values())
            if self._cameras is None or (refresh and not in_use):
                for camera in self._cameras or []:
                    camera.close()
                self._cameras = list(self._open_cameras())
                self._users = {}
                self.xu_lengths = {}
            return self._cameras

    def retain(self, camera) -> None:
        with self._lock:
            self._users[id(camera)] = self._users.get(id(camera), 0) + 1

    def release(self, camera) -> None:
        with self._lock:
            remaining = self._users.get(id(camera), 1) - 1
            self._users[id(camera)] = max(remaining, 0)
            if remaining <= 0:
                try:
                    camera.close()
                except OSError:
                    pass

    def touch(self) -> None:
        self._last_activity = time.monotonic()

    def connection_closed(self, connection: _Connection) -> None:
        with self._lock:
            self._connections.discard(connection)
        self.touch()

    def idle_seconds(self) -> float:
        with self._lock:
            if self._connections:
                return 0.0
        return time.monotonic() - self._last_activity

    def stop(self) -> None:
        self._stopping = True
        if self._listener is not None:
            try:
                self._listener.close()
            except OSError:
                pass
        with self._lock:
            connections = list(self._connections)
            cameras = list(self._cameras or [])
        for connection in connections:
            try:
                connection.sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        for camera in cameras:
            try:
                camera.close()
            except OSError:
                pass


def run_bridge(token: str, idle_timeout: float = 120.0, output=None) -> int:
    """Serve until no client has talked to the bridge for ``idle_timeout`` s."""
    output = output or sys.stdout
    server = BridgeServer(token)
    port = server.start()
    print(f"REVOSCAN_USB_BRIDGE_PORT={port}", file=output, flush=True)
    try:
        while server.idle_seconds() < idle_timeout:
            time.sleep(1.0)
    except KeyboardInterrupt:
        pass
    finally:
        server.stop()
    return 0
