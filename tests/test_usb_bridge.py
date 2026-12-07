import socket
import struct
import tempfile
import threading
import unittest
from pathlib import Path

from revoscan_launcher import usb_bridge as ub


def _xu_descriptor(unit_id: int, guid_le: bytes, controls: int) -> bytes:
    # bLength, CS_INTERFACE, VC_EXTENSION_UNIT, bUnitID, guid[16], bNumControls,
    # bNrInPins=1, baSourceID, bControlSize=2, bmControls[2], iExtension
    body = bytes([0x24, 0x06, unit_id]) + guid_le + bytes([controls, 1, 2, 2, 0xFF, 0x3F, 0])
    return bytes([len(body) + 1]) + body


def _interface_descriptor(number: int, cls: int, sub: int) -> bytes:
    return bytes([9, 0x04, number, 0, 0, cls, sub, 0, 0])


GUID_TEXT = "c2211a6d-787e-3c4a-ac06-7e434b676f9a"
GUID_LE = bytes.fromhex("6d1a21c27e784a3cac067e434b676f9a")


class DescriptorTests(unittest.TestCase):
    def test_guid_text_round_trip(self):
        self.assertEqual(ub.guid_text(GUID_LE), GUID_TEXT)

    def test_extension_units_are_grouped_by_video_control_interface(self):
        blob = (
            bytes([18, 0x01]) + bytes(16)  # device descriptor
            + _interface_descriptor(0, 0x0E, 0x01)
            + _xu_descriptor(4, GUID_LE, 14)
            + _interface_descriptor(1, 0x0E, 0x02)
            + bytes([11, 0x24, 0x06, 1, 0, 0, 0, 0, 0, 0, 0])  # FORMAT_MJPEG in VS: not an XU
            + _interface_descriptor(2, 0x0E, 0x01)
            + _xu_descriptor(4, GUID_LE, 14)
            + _interface_descriptor(4, 0x03, 0x00)
        )
        units = ub.parse_extension_units(blob)
        self.assertEqual(set(units), {0, 2})
        self.assertEqual(units[0], [ub.ExtensionUnit(unit_id=4, guid=GUID_TEXT, controls=14)])

    def test_truncated_descriptors_do_not_raise(self):
        self.assertEqual(ub.parse_extension_units(bytes([9, 0x04, 0])), {})
        self.assertEqual(ub.parse_extension_units(bytes([0, 0, 0])), {})


class SysfsDiscoveryTests(unittest.TestCase):
    def _fake_sysfs(self, root: Path, vendor: str = "2207") -> None:
        usb = root / "devices/usb6/6-1"
        (usb / "6-1:1.0").mkdir(parents=True)
        (usb / "6-1:1.2").mkdir(parents=True)
        (usb / "idVendor").write_text(vendor + "\n")
        (usb / "idProduct").write_text("110c\n")
        (usb / "serial").write_text("SERIAL123\n")
        (usb / "descriptors").write_bytes(
            _interface_descriptor(0, 0x0E, 0x01) + _xu_descriptor(4, GUID_LE, 14)
        )
        for number, name in ((0, "POP4-REVO-DepthCam"), (2, "POP4-REVO-RGBCam")):
            iface = usb / f"6-1:1.{number}"
            (iface / "interface").write_text(name + "\n")
            (iface / "bInterfaceNumber").write_text(f"{number:02x}\n")
        cls = root / "class/video4linux"
        cls.mkdir(parents=True)
        for node, iface, index in (("video0", 0, 0), ("video1", 0, 1), ("video2", 2, 0)):
            entry = cls / node
            entry.mkdir()
            (entry / "index").write_text(f"{index}\n")
            (entry / "device").symlink_to(usb / f"6-1:1.{iface}")

    def test_finds_capture_nodes_of_allowed_vendor_only(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self._fake_sysfs(root)
            cameras = ub.discover_cameras(sysfs=root, dev=Path("/dev"))
        self.assertEqual([c.node for c in cameras], [Path("/dev/video0"), Path("/dev/video2")])
        depth = cameras[0]
        self.assertEqual(depth.name, "POP4-REVO-DepthCam")
        self.assertEqual((depth.vendor_id, depth.product_id, depth.interface), (0x2207, 0x110C, 0))
        self.assertEqual(depth.serial, "SERIAL123")
        self.assertEqual(depth.usb_path, "6-1")
        self.assertEqual(depth.extension_units[0].unit_id, 4)
        self.assertEqual(cameras[1].extension_units, [])

    def test_other_vendors_are_not_exposed(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self._fake_sysfs(root, vendor="046d")
            self.assertEqual(ub.discover_cameras(sysfs=root, dev=Path("/dev")), [])


class FakeV4l2:
    """Answers the enumeration ioctls for one MJPG 1280x1024@30 mode."""

    def __call__(self, fd, request, buffer):
        if request == ub.VIDIOC_ENUM_FMT:
            index = struct.unpack_from("<I", buffer, 0)[0]
            if index > 0:
                raise OSError(22, "EINVAL")
            struct.pack_into("<I", buffer, 44, ub.fourcc("MJPG"))
        elif request == ub.VIDIOC_ENUM_FRAMESIZES:
            index = struct.unpack_from("<I", buffer, 0)[0]
            if index > 0:
                raise OSError(22, "EINVAL")
            struct.pack_into("<III", buffer, 8, 1, 1280, 1024)
        elif request == ub.VIDIOC_ENUM_FRAMEINTERVALS:
            index = struct.unpack_from("<I", buffer, 0)[0]
            if index > 0:
                raise OSError(22, "EINVAL")
            struct.pack_into("<III", buffer, 16, 1, 1, 30)
        else:
            raise AssertionError(hex(request))
        return 0


class FormatTests(unittest.TestCase):
    def test_ioctl_numbers_match_the_kernel_abi(self):
        self.assertEqual(ub.VIDIOC_ENUM_FMT, 0xC0405602)
        self.assertEqual(ub.VIDIOC_ENUM_FRAMESIZES, 0xC02C564A)
        self.assertEqual(ub.VIDIOC_ENUM_FRAMEINTERVALS, 0xC034564B)
        self.assertEqual(ub.VIDIOC_S_FMT, 0xC0D05605)
        self.assertEqual(ub.VIDIOC_S_PARM, 0xC0CC5616)
        self.assertEqual(ub.VIDIOC_REQBUFS, 0xC0145608)
        self.assertEqual(ub.VIDIOC_QUERYBUF, 0xC0585609)
        self.assertEqual(ub.VIDIOC_QBUF, 0xC058560F)
        self.assertEqual(ub.VIDIOC_DQBUF, 0xC0585611)
        self.assertEqual(ub.VIDIOC_STREAMON, 0x40045612)
        self.assertEqual(ub.VIDIOC_STREAMOFF, 0x40045613)
        self.assertEqual(ub.UVCIOC_CTRL_QUERY, 0xC0107521)

    def test_enumerates_formats_sizes_and_rates(self):
        modes = ub.enumerate_modes(3, ioctl=FakeV4l2())
        self.assertEqual(modes, [ub.Mode(ub.fourcc("MJPG"), 1280, 1024, 30, 1)])

    def test_fourcc(self):
        self.assertEqual(ub.fourcc("Y16 "), 0x20363159)


class FakeCamera:
    def __init__(self):
        self.info = ub.Camera(
            node=Path("/dev/video0"), name="POP4-REVO-DepthCam", vendor_id=0x2207,
            product_id=0x110C, interface=0, serial="S1", usb_path="6-1",
            extension_units=[ub.ExtensionUnit(4, GUID_TEXT, 14)],
        )
        self.modes = [ub.Mode(ub.fourcc("MJPG"), 1280, 1024, 30, 1)]
        self.xu_calls = []
        self.xu_length = 4
        self.started = False
        self.sinks = []

    def set_format(self, mode):
        self.format = mode
        return mode, 123456

    def xu_query(self, unit, selector, query, data):
        self.xu_calls.append((unit, selector, query, bytes(data)))
        if query == ub.UVC_GET_LEN:
            return struct.pack("<H", self.xu_length)
        if len(data) != self.xu_length:
            raise OSError(105, "ENOBUFS")
        return bytes([7] * len(data))

    def start(self):
        self.started = True

    def stop(self):
        self.started = False

    def attach(self, sink):
        self.sinks.append(sink)

    def detach(self, sink):
        if sink in self.sinks:
            self.sinks.remove(sink)

    def close(self):
        pass


class ProtocolTests(unittest.TestCase):
    TOKEN = "ab" * 16

    def setUp(self):
        self.camera = FakeCamera()
        self.server = ub.BridgeServer(self.TOKEN, open_cameras=lambda: [self.camera])
        self.port = self.server.start()
        self.addCleanup(self.server.stop)

    def _connect(self, token=None):
        sock = socket.create_connection(("127.0.0.1", self.port), timeout=5)
        self.addCleanup(sock.close)
        sock.sendall(ub.MAGIC + (token or self.TOKEN).encode("ascii"))
        return sock

    def _call(self, sock, opcode, payload=b""):
        sock.sendall(struct.pack("<II", opcode, len(payload)) + payload)
        status, length = struct.unpack("<iI", ub.recv_exact(sock, 8))
        return status, ub.recv_exact(sock, length)

    def test_server_listens_on_loopback_only(self):
        self.assertEqual(self.server.address[0], "127.0.0.1")

    def test_wrong_token_is_disconnected(self):
        sock = self._connect(token="00" * 16)
        try:
            sock.sendall(struct.pack("<II", ub.OP_LIST, 0))
            reply = sock.recv(8)
        except (ConnectionResetError, BrokenPipeError):
            reply = b""  # a reset is also a refusal
        self.assertEqual(reply, b"")

    def test_list_describes_cameras_and_modes(self):
        status, payload = self._call(self._connect(), ub.OP_LIST)
        self.assertEqual(status, 0)
        cameras = ub.decode_list(payload)
        self.assertEqual(len(cameras), 1)
        entry = cameras[0]
        self.assertEqual(entry["name"], "POP4-REVO-DepthCam")
        self.assertEqual((entry["vendor_id"], entry["product_id"], entry["interface"]), (0x2207, 0x110C, 0))
        self.assertEqual(entry["serial"], "S1")
        self.assertEqual(entry["usb_path"], "6-1")
        self.assertEqual(entry["xu_guids"], [GUID_TEXT])
        self.assertEqual(entry["modes"], [(ub.fourcc("MJPG"), 1280, 1024, 30, 1)])

    def test_open_set_format_and_extension_unit_query(self):
        sock = self._connect()
        self.assertEqual(self._call(sock, ub.OP_OPEN, struct.pack("<I", 0))[0], 0)
        status, payload = self._call(
            sock, ub.OP_SET_FORMAT, struct.pack("<5I", ub.fourcc("MJPG"), 1280, 1024, 30, 1)
        )
        self.assertEqual(status, 0)
        self.assertEqual(struct.unpack("<6I", payload), (ub.fourcc("MJPG"), 1280, 1024, 30, 1, 123456))
        request = bytes.fromhex("6d1a21c27e784a3cac067e434b676f9a") + struct.pack("<BBH", 3, ub.UVC_GET_CUR, 4) + bytes(4)
        status, payload = self._call(sock, ub.OP_XU, request)
        self.assertEqual((status, payload), (0, bytes([7] * 4)))
        self.assertEqual(self.camera.xu_calls[-1], (4, 3, ub.UVC_GET_CUR, bytes(4)))

    def _xu(self, sock, query, data):
        request = GUID_LE + struct.pack("<BBH", 2, query, len(data)) + data
        return self._call(sock, ub.OP_XU, request)

    def test_oversized_read_buffer_is_trimmed_to_the_control_length(self):
        # Windows callers pass a generous buffer; the kernel insists on the exact size.
        self.camera.xu_length = 60
        sock = self._connect()
        self._call(sock, ub.OP_OPEN, struct.pack("<I", 0))
        status, payload = self._xu(sock, ub.UVC_GET_CUR, bytes(1024))
        self.assertEqual((status, payload), (0, bytes([7] * 60)))

    def test_short_write_is_zero_padded_and_long_write_trimmed(self):
        self.camera.xu_length = 8
        sock = self._connect()
        self._call(sock, ub.OP_OPEN, struct.pack("<I", 0))
        self.assertEqual(self._xu(sock, ub.UVC_SET_CUR, b"\x01\x02")[0], 0)
        self.assertEqual(self.camera.xu_calls[-1], (4, 2, ub.UVC_SET_CUR, b"\x01\x02" + bytes(6)))
        self.assertEqual(self._xu(sock, ub.UVC_SET_CUR, bytes(range(12)))[0], 0)
        self.assertEqual(self.camera.xu_calls[-1], (4, 2, ub.UVC_SET_CUR, bytes(range(8))))

    def test_length_query_is_passed_through_unchanged(self):
        self.camera.xu_length = 60
        sock = self._connect()
        self._call(sock, ub.OP_OPEN, struct.pack("<I", 0))
        status, payload = self._xu(sock, ub.UVC_GET_LEN, bytes(2))
        self.assertEqual((status, payload), (0, struct.pack("<H", 60)))

    def test_extension_unit_query_with_unknown_guid_fails(self):
        sock = self._connect()
        self._call(sock, ub.OP_OPEN, struct.pack("<I", 0))
        request = bytes(16) + struct.pack("<BBH", 3, ub.UVC_GET_CUR, 1) + bytes(1)
        status, _ = self._call(sock, ub.OP_XU, request)
        self.assertLess(status, 0)
        self.assertEqual(self.camera.xu_calls, [])

    def test_commands_before_open_fail_cleanly(self):
        status, _ = self._call(self._connect(), ub.OP_START)
        self.assertLess(status, 0)

    def test_open_out_of_range_fails(self):
        status, _ = self._call(self._connect(), ub.OP_OPEN, struct.pack("<I", 9))
        self.assertLess(status, 0)

    def test_attached_connection_receives_frames(self):
        control = self._connect()
        self._call(control, ub.OP_OPEN, struct.pack("<I", 0))
        stream = self._connect()
        self.assertEqual(self._call(stream, ub.OP_ATTACH, struct.pack("<I", 0))[0], 0)
        self.assertEqual(self._call(control, ub.OP_START)[0], 0)
        self.assertTrue(self.camera.started)
        self.assertEqual(len(self.camera.sinks), 1)
        self.camera.sinks[0](b"frame-bytes", 1234567, 9)
        header = ub.recv_exact(stream, ub.FRAME_HEADER.size)
        magic, length, timestamp, sequence = ub.FRAME_HEADER.unpack(header)
        self.assertEqual((magic, length, timestamp, sequence), (ub.FRAME_MAGIC, 11, 1234567, 9))
        self.assertEqual(ub.recv_exact(stream, length), b"frame-bytes")
        self.assertEqual(self._call(control, ub.OP_STOP)[0], 0)
        self.assertFalse(self.camera.started)

    def test_closing_the_stream_connection_detaches_it(self):
        control = self._connect()
        self._call(control, ub.OP_OPEN, struct.pack("<I", 0))
        stream = self._connect()
        self._call(stream, ub.OP_ATTACH, struct.pack("<I", 0))
        stream.close()
        done = threading.Event()

        def wait():
            while self.camera.sinks:
                threading.Event().wait(0.01)
            done.set()

        threading.Thread(target=wait, daemon=True).start()
        self.assertTrue(done.wait(5))

    def test_idle_time_tracks_client_activity(self):
        self.assertGreaterEqual(self.server.idle_seconds(), 0.0)
        sock = self._connect()
        self._call(sock, ub.OP_LIST)
        self.assertLess(self.server.idle_seconds(), 5.0)


if __name__ == "__main__":
    unittest.main()
