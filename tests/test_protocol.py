import socket
import struct
import unittest

from common.protocol import FrameLengthError, InvalidJSONError, encode_message, recv_message


class FramingTest(unittest.TestCase):
    def test_fragmented_and_back_to_back(self):
        a, b = socket.socketpair()
        with a, b:
            frame = encode_message({"type": "LIST"})
            self.assertEqual(frame[:4], b"\x00\x00\x00\x0f")
            for byte in frame:
                a.send(bytes([byte]))
            self.assertEqual(recv_message(b), {"type": "LIST"})
            a.sendall(encode_message({"n": 1}) + encode_message({"n": "دو"}))
            self.assertEqual(recv_message(b), {"n": 1})
            self.assertEqual(recv_message(b), {"n": "دو"})

    def test_bad_frames(self):
        a, b = socket.socketpair()
        with a, b:
            a.sendall(struct.pack("!I", 0))
            with self.assertRaises(FrameLengthError):
                recv_message(b)
            a.sendall(struct.pack("!I", 3) + b"[1]")
            with self.assertRaises(InvalidJSONError):
                recv_message(b)


if __name__ == "__main__":
    unittest.main()
